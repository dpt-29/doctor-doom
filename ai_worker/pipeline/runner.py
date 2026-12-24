"""Đường ống chính: tải study -> kiểm tra -> mô hình -> tạo SEG/SR -> gửi về PACS."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import requests

from . import audit, config, control, dicom_out
from . import predict as predict_module
from .schema import AnalysisResult
from .series import read_dicom_dir, select_ct_series
from .validate import validate

UID_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")


def _noop(_step: str) -> None:
    pass


def _write_status(study_dir: Path, uid: str, orthanc_id: str, step: str, step_seconds: dict[str, float]) -> None:
    """Ghi trạng thái PROCESSING hiện tại để Backend hiển thị theo thời gian thực."""
    study_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "study_uid": uid,
        "orthanc_id": orthanc_id,
        "status": "PROCESSING",
        "step": step,
        "step_seconds": dict(step_seconds),
        "updated_at": audit.now_iso(),
    }
    (study_dir / "status.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _produce_or_reuse_outputs(
    series,
    study_dir: Path,
    out_dir: Path,
    result: AnalysisResult,
    predict_fn,
    progress,
    step_seconds: dict[str, float],
    mark_step,
):
    """Tái sử dụng SEG/SR đã tạo khi retry sau lỗi mạng để không sinh SOPInstanceUID mới."""
    saved_json = study_dir / "ai_result.json"
    existing = sorted(out_dir.glob("*.dcm")) if out_dir.exists() else []
    if existing and saved_json.exists():
        return AnalysisResult.model_validate_json(saved_json.read_text(encoding="utf-8")), existing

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
    saved_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result, paths


def run_pipeline(orthanc_id, client, predict_fn=None, is_enabled_fn=None, progress=_noop) -> AnalysisResult:
    predict_fn = predict_fn or predict_module.predict
    is_enabled_fn = is_enabled_fn or control.is_enabled
    started = time.perf_counter()
    uid = client.study_uid(orthanc_id)
    if not UID_RE.match(uid) or len(uid) > 64:          # chặn path traversal qua UID lạ
        raise ValueError("StudyInstanceUID không hợp lệ")

    study_dir = Path(config.SHARED_DIR) / uid
    dicom_dir, out_dir = study_dir / "dicom", study_dir / "out"
    status_path = study_dir / "status.json"
    result = AnalysisResult(study_instance_uid=uid, status="SKIPPED", processed_at=audit.now_iso())
    step_seconds: dict[str, float] = {}
    uploaded = []
    retrying = False

    def mark_step(label: str) -> None:
        progress(label)
        _write_status(study_dir, uid, orthanc_id, label, step_seconds)

    try:
        if not is_enabled_fn():
            result.skip_reason = "ANALYSIS_DISABLED"
            return result

        mark_step("Đang tải study từ PACS")
        t0 = time.perf_counter()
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
            series, study_dir, out_dir, result, predict_fn, progress, step_seconds, mark_step
        )

        mark_step("Đang gửi kết quả về PACS")
        t2 = time.perf_counter()
        for p in paths:
            uploaded.append(client.upload_instance(p).get("ID"))
        step_seconds["Trả kết quả"] = round(time.perf_counter() - t2, 3)
        return result

    except requests.RequestException:
        retrying = True
        raise                                            # để Celery thử lại
    except Exception as exc:                             # lỗi khác: ghi nhận, không gửi gì về PACS
        result = result.model_copy(update=dict(status="FAILED", skip_reason=f"{type(exc).__name__}: {exc}"[:300]))
        return result
    finally:
        result.processing_seconds = round(time.perf_counter() - started, 2)
        result.step_seconds = dict(step_seconds)
        if result.status == "COMPLETED" and (study_dir / "ai_result.json").is_file():
            (study_dir / "ai_result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
        status_path.unlink(missing_ok=True)
        audit.log({
            "study_uid": uid, "orthanc_id": orthanc_id, "status": "RETRY" if retrying else result.status,
            "reason": result.skip_reason, "model": f"{result.model_name} {result.model_version}".strip(),
            "is_dummy": result.is_dummy, "n_findings": len(result.findings),
            "uploaded": uploaded, "seconds": result.processing_seconds,
            "step_seconds": step_seconds,
        })
        if config.CLEANUP_DICOM and not retrying:
            shutil.rmtree(dicom_dir, ignore_errors=True)  # NFR-SEC-003: không giữ ảnh lâu hơn cần thiết
            if uploaded or result.status == "FAILED":
                shutil.rmtree(out_dir, ignore_errors=True)
