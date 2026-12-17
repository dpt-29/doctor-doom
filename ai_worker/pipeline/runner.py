"""Đường ống chính: tải study -> kiểm tra -> mô hình -> tạo SEG/SR -> gửi về PACS."""
from __future__ import annotations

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


def _produce_or_reuse_outputs(series, study_dir: Path, out_dir: Path, result: AnalysisResult, predict_fn, progress):
    """Tái sử dụng SEG/SR đã tạo khi retry sau lỗi mạng để không sinh SOPInstanceUID mới."""
    saved_json = study_dir / "ai_result.json"
    existing = sorted(out_dir.glob("*.dcm")) if out_dir.exists() else []
    if existing and saved_json.exists():
        return AnalysisResult.model_validate_json(saved_json.read_text(encoding="utf-8")), existing

    progress("Đang chạy mô hình")
    pred = predict_fn(series)
    progress("Đang tạo DICOM SEG và SR")
    paths = dicom_out.write_outputs(series, pred, out_dir)
    result = result.model_copy(update=dict(
        status="COMPLETED", model_name=pred.model_name, model_version=pred.model_version,
        is_dummy=pred.is_dummy, findings=pred.findings,
    ))
    saved_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result, paths


def run_pipeline(orthanc_id, client, predict_fn=None, is_enabled_fn=None, progress=_noop) -> AnalysisResult:
    predict_fn = predict_fn or predict_module.predict
    is_enabled_fn = is_enabled_fn or control.is_enabled
    started = time.time()
    uid = client.study_uid(orthanc_id)
    if not UID_RE.match(uid) or len(uid) > 64:          # chặn path traversal qua UID lạ
        raise ValueError("StudyInstanceUID không hợp lệ")

    study_dir = Path(config.SHARED_DIR) / uid
    dicom_dir, out_dir = study_dir / "dicom", study_dir / "out"
    result = AnalysisResult(study_instance_uid=uid, status="SKIPPED", processed_at=audit.now_iso())
    uploaded = []
    retrying = False

    try:
        if not is_enabled_fn():
            result.skip_reason = "ANALYSIS_DISABLED"
            return result

        progress("Đang tải study từ PACS")
        client.download_study(orthanc_id, dicom_dir)
        series = select_ct_series(read_dicom_dir(dicom_dir))

        progress("Đang kiểm tra điều kiện đầu vào")
        check = validate(series)
        if not check.ok:
            result.skip_reason = ",".join(check.reasons)   # FR-VAL-002: không phân tích, không trả kết quả
            return result

        result, paths = _produce_or_reuse_outputs(series, study_dir, out_dir, result, predict_fn, progress)

        progress("Đang gửi kết quả về PACS")
        for p in paths:
            uploaded.append(client.upload_instance(p).get("ID"))
        return result

    except requests.RequestException:
        retrying = True
        raise                                            # để Celery thử lại
    except Exception as exc:                             # lỗi khác: ghi nhận, không gửi gì về PACS
        result = result.model_copy(update=dict(status="FAILED", skip_reason=f"{type(exc).__name__}: {exc}"[:300]))
        return result
    finally:
        result.processing_seconds = round(time.time() - started, 2)
        audit.log({
            "study_uid": uid, "orthanc_id": orthanc_id, "status": "RETRY" if retrying else result.status,
            "reason": result.skip_reason, "model": f"{result.model_name} {result.model_version}".strip(),
            "is_dummy": result.is_dummy, "n_findings": len(result.findings),
            "uploaded": uploaded, "seconds": result.processing_seconds,
        })
        if config.CLEANUP_DICOM and not retrying:
            shutil.rmtree(dicom_dir, ignore_errors=True)  # NFR-SEC-003: không giữ ảnh lâu hơn cần thiết
            if uploaded or result.status == "FAILED":
                shutil.rmtree(out_dir, ignore_errors=True)
