"""Đường ống chính: tải study -> kiểm tra -> mô hình -> tạo SEG/SR -> gửi về PACS."""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

import redis
import requests
from lung_storage import read_json, study_lock, write_json

from . import audit, config, control, dicom_out
from . import predict as predict_module
from .schema import AnalysisResult
from .series import read_dicom_dir, select_ct_series
from .validate import validate

UID_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")


def _noop(_step: str) -> None:
    pass


def _write_status(study_dir: Path, uid: str, orthanc_id: str, step: str, step_seconds: dict[str, float], run_id: str) -> None:
    """Ghi trạng thái PROCESSING hiện tại để Backend hiển thị theo thời gian thực."""
    study_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "study_uid": uid,
        "orthanc_id": orthanc_id,
        "status": "PROCESSING",
        "step": step,
        "step_seconds": dict(step_seconds),
        "updated_at": audit.now_iso(),
    }
    write_json(study_dir / "status.json", payload)


def _load_pending_outputs(study_dir: Path, out_dir: Path, run_id: str, step_seconds: dict[str, float]):
    """Nếu pending.json khớp run_id thì tái sử dụng SEG/SR sẵn có, bỏ qua tải lại DICOM."""
    saved_json = study_dir / "pending.json"
    pending = read_json(saved_json)
    if pending.get("run_id") != run_id:
        return None
    previous = AnalysisResult.model_validate(pending)
    existing = [path for path in (out_dir / "result_seg.dcm", out_dir / "result_sr.dcm")
                if path.is_file()]
    if not (out_dir / "result_sr.dcm").is_file() or (previous.findings and len(existing) != 2):
        raise RuntimeError("Thiếu tệp kết quả của lần gửi trước")
    for key in ("Tải ảnh", "Kiểm tra đầu vào", "Suy luận", "Tạo SEG/SR"):
        if key in previous.step_seconds:
            step_seconds[key] = previous.step_seconds[key]
    return previous, existing


def _produce_or_reuse_outputs(
    series,
    study_dir: Path,
    out_dir: Path,
    result: AnalysisResult,
    predict_fn,
    step_seconds: dict[str, float],
    mark_step,
):
    """Tái sử dụng SEG/SR đã tạo khi retry sau lỗi mạng để không sinh SOPInstanceUID mới."""
    saved_json = study_dir / "pending.json"
    existing = [path for path in (out_dir / "result_seg.dcm", out_dir / "result_sr.dcm")
                if path.is_file()]
    pending = read_json(saved_json)
    if pending.get("run_id") == result.run_id:
        previous = AnalysisResult.model_validate(pending)
        if not (out_dir / "result_sr.dcm").is_file() or (previous.findings and len(existing) != 2):
            raise RuntimeError("Thiếu tệp kết quả của lần gửi trước")
        for key in ("Suy luận", "Tạo SEG/SR"):
            if key in previous.step_seconds:
                step_seconds[key] = previous.step_seconds[key]
        return previous, existing
    # Một lần phân tích mới không tái sử dụng SEG/SR của lần trước.
    for path in existing:
        path.unlink()

    mark_step("Đang chạy mô hình")
    t0 = time.perf_counter()
    pred = predict_fn(series)
    step_seconds["Suy luận"] = round(time.perf_counter() - t0, 3)

    mark_step("Đang tạo DICOM SEG và SR")
    t1 = time.perf_counter()
    paths = dicom_out.write_outputs(series, pred, out_dir)
    step_seconds["Tạo SEG/SR"] = round(time.perf_counter() - t1, 3)

    result = result.model_copy(update=dict(
        status="COMPLETED", model_name=pred.model_name, model_version=pred.model_version,
        is_dummy=pred.is_dummy, findings=pred.findings, step_seconds=dict(step_seconds),
    ))
    write_json(saved_json, result.model_dump(mode="json"))
    return result, paths


def run_pipeline(orthanc_id, client, predict_fn=None, is_enabled_fn=None, progress=_noop,
                 run_id=None, last_attempt=False) -> AnalysisResult:
    predict_fn = predict_fn or predict_module.predict
    is_enabled_fn = is_enabled_fn or control.is_enabled
    started = time.perf_counter()
    uid = client.study_uid(orthanc_id)
    if not UID_RE.fullmatch(uid) or len(uid) > 64:
        raise ValueError("StudyInstanceUID không hợp lệ")

    study_dir = Path(config.SHARED_DIR) / uid
    with study_lock(study_dir):
        # Celery giữ nguyên task id khi retry. Lệnh chạy trực tiếp cũng có thể tiếp tục lần gửi lỗi.
        run_id = run_id or read_json(study_dir / "pending.json").get("run_id") or uuid.uuid4().hex
        return _run(orthanc_id, client, predict_fn, is_enabled_fn, progress, started,
                    uid, study_dir, run_id, last_attempt)


def _run(orthanc_id, client, predict_fn, is_enabled_fn, progress, started,
         uid, study_dir, run_id, last_attempt):
    dicom_dir, out_dir = study_dir / "dicom", study_dir / "out"
    status_path = study_dir / "status.json"
    result = AnalysisResult(run_id=run_id, study_instance_uid=uid, status="SKIPPED", processed_at=audit.now_iso())
    step_seconds: dict[str, float] = {}
    uploaded = []
    retrying = False

    def mark_step(label: str) -> None:
        progress(label)
        _write_status(study_dir, uid, orthanc_id, label, step_seconds, run_id)

    try:
        if not is_enabled_fn():
            result.skip_reason = "ANALYSIS_DISABLED"
            return result

        reused = _load_pending_outputs(study_dir, out_dir, run_id, step_seconds)
        if reused is not None:
            result, paths = reused
        else:
            mark_step("Đang tải study từ PACS")
            t0 = time.perf_counter()
            if dicom_dir.exists():
                shutil.rmtree(dicom_dir)
            client.download_study(orthanc_id, dicom_dir)
            series = select_ct_series(read_dicom_dir(dicom_dir))
            step_seconds["Tải ảnh"] = round(time.perf_counter() - t0, 3)

            mark_step("Đang kiểm tra điều kiện đầu vào")
            t1 = time.perf_counter()
            check = validate(series)
            step_seconds["Kiểm tra đầu vào"] = round(time.perf_counter() - t1, 3)
            if not check.ok:
                result.skip_reason = ",".join(check.reasons)   # FR-VAL-002: không phân tích, không trả kết quả
                return result

            result, paths = _produce_or_reuse_outputs(
                series, study_dir, out_dir, result, predict_fn, step_seconds, mark_step
            )

        mark_step("Đang gửi kết quả về PACS")
        t2 = time.perf_counter()
        for p in paths:
            uploaded.append(client.upload_instance(p).get("ID"))
        step_seconds["Trả kết quả"] = round(time.perf_counter() - t2, 3)
        return result

    except (requests.RequestException, redis.RedisError) as exc:
        retrying = not last_attempt
        result = result.model_copy(update=dict(status="FAILED", skip_reason=type(exc).__name__, findings=[]))
        if retrying:
            raise
        return result
    except Exception as exc:                             # lỗi khác: ghi nhận, không gửi gì về PACS
        result = result.model_copy(update=dict(status="FAILED", findings=[], skip_reason=f"{type(exc).__name__}: {exc}"[:300]))
        return result
    finally:
        result.processing_seconds = round(time.perf_counter() - started, 2)
        result.step_seconds = dict(step_seconds)
        if not retrying:
            write_json(study_dir / "ai_result.json", result.model_dump(mode="json"))
            (study_dir / "pending.json").unlink(missing_ok=True)
            # Nhật ký vẫn giữ các quyết định của lần phân tích trước.
            (study_dir / "review.json").unlink(missing_ok=True)
        audit.log({
            "run_id": run_id,
            "study_uid": uid, "orthanc_id": orthanc_id, "status": "RETRY" if retrying else result.status,
            "reason": result.skip_reason, "model": f"{result.model_name} {result.model_version}".strip(),
            "is_dummy": result.is_dummy, "n_findings": len(result.findings),
            "uploaded": uploaded, "seconds": result.processing_seconds,
            "step_seconds": step_seconds,
        })
        status_path.unlink(missing_ok=True)
        if config.CLEANUP_DICOM:
            shutil.rmtree(dicom_dir, ignore_errors=True)  # NFR-SEC-003: luôn xóa ảnh CT thô ngay cả khi retry
            if not retrying:
                shutil.rmtree(out_dir, ignore_errors=True)
