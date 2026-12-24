"""Chạy đường ống thật (tải, kiểm tra, mô hình, tạo SEG/SR, gửi) với Orthanc GIẢ qua HTTP thật."""
import hashlib
import io

import pydicom
import pytest
import requests

from fake_orthanc import FakeOrthanc
from pipeline import config
from pipeline.pacs import OrthancClient
from pipeline.runner import run_pipeline
from synth_ct import make_study, to_bytes


@pytest.fixture
def orthanc():
    fake = FakeOrthanc()
    fake.url = fake.start()
    yield fake
    fake.stop()


def _client(fake):
    return OrthancClient(fake.url, "demo", "demo", timeout=10)


def _modalities(fake, study_uid):
    out = []
    for raw in fake.instances.values():
        ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
        if str(ds.StudyInstanceUID) == study_uid:
            out.append(ds.Modality)
    return sorted(out)


def test_happy_path_returns_seg_and_sr_and_keeps_originals(orthanc):
    datasets = make_study(40, 1.5)
    study_uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)
    originals = {sop: hashlib.sha256(raw).hexdigest() for sop, raw in orthanc.instances.items()}

    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)

    assert result.status == "COMPLETED" and result.is_dummy and result.for_reference_only
    assert len(result.findings) == 2
    mods = _modalities(orthanc, study_uid)
    assert mods.count("CT") == 40 and mods.count("SEG") == 1 and mods.count("SR") == 1
    for sop, digest in originals.items():                      # ảnh gốc không đổi một byte
        assert hashlib.sha256(orthanc.instances[sop]).hexdigest() == digest


def test_invalid_study_is_not_analyzed(orthanc):
    datasets = make_study(40, 5.0)                              # lát dày 5 mm
    oid = orthanc.add_study(datasets, to_bytes)
    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    assert result.status == "SKIPPED" and "SLICE_THICKNESS_EXCEEDED" in result.skip_reason
    assert orthanc.uploaded == []                               # không gửi gì về PACS


def test_kill_switch_stops_analysis(orthanc):
    oid = orthanc.add_study(make_study(40, 1.5), to_bytes)
    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: False)
    assert result.status == "SKIPPED" and result.skip_reason == "ANALYSIS_DISABLED"
    assert orthanc.uploaded == []


def test_model_error_sends_nothing(orthanc, shared_dir):
    datasets = make_study(40, 1.5)
    oid = orthanc.add_study(datasets, to_bytes)

    def broken_model(_series):
        raise RuntimeError("model crashed")

    result = run_pipeline(oid, _client(orthanc), predict_fn=broken_model, is_enabled_fn=lambda: True)
    assert result.status == "FAILED" and "model crashed" in result.skip_reason
    assert orthanc.uploaded == []
    study_dir = shared_dir / str(datasets[0].StudyInstanceUID)
    assert not (study_dir / "dicom").exists() and not (study_dir / "out").exists()   # NFR-SEC-003


def test_retry_after_pacs_error_does_not_duplicate_results(orthanc):
    datasets = make_study(40, 1.5)
    study_uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)

    orthanc.fail_posts = 1                                      # lần gửi đầu tiên bị PACS từ chối (503)
    with pytest.raises(requests.RequestException):
        run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)

    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)   # Celery thử lại
    assert result.status == "COMPLETED"
    mods = _modalities(orthanc, study_uid)
    assert mods.count("SEG") == 1 and mods.count("SR") == 1


def test_audit_log_written(orthanc, shared_dir):
    oid = orthanc.add_study(make_study(40, 1.5), to_bytes)
    run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    lines = (shared_dir / "audit" / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert '"status": "COMPLETED"' in lines[-1] and "dummy-nodule-detector" in lines[-1]


def test_temporary_images_are_removed_after_success(orthanc, shared_dir):
    datasets = make_study(40, 1.5)
    oid = orthanc.add_study(datasets, to_bytes)
    run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    study_dir = shared_dir / str(datasets[0].StudyInstanceUID)
    assert not (study_dir / "dicom").exists() and not (study_dir / "out").exists()   # NFR-SEC-003
    assert (study_dir / "ai_result.json").exists()


def test_pipeline_records_step_seconds_and_live_processing_status(orthanc, shared_dir):
    import json
    from pipeline import predict as predict_module

    datasets = make_study(40, 1.5)
    uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)
    seen_processing = {}

    def spy_predict(series):
        status_file = shared_dir / uid / "status.json"
        assert status_file.is_file()
        seen_processing.update(json.loads(status_file.read_text(encoding="utf-8")))
        return predict_module.predict(series)

    result = run_pipeline(oid, _client(orthanc), predict_fn=spy_predict, is_enabled_fn=lambda: True)

    assert seen_processing["status"] == "PROCESSING"
    assert "Tải ảnh" in seen_processing["step_seconds"]
    assert "Kiểm tra đầu vào" in seen_processing["step_seconds"]
    assert not (shared_dir / uid / "status.json").exists()

    expected_steps = {"Tải ảnh", "Kiểm tra đầu vào", "Suy luận", "Tạo SEG/SR", "Trả kết quả"}
    assert expected_steps.issubset(result.step_seconds.keys())
    audit_lines = (shared_dir / "audit" / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    last_event = json.loads(audit_lines[-1])
    assert expected_steps.issubset(last_event["step_seconds"].keys())


def test_read_dicom_dir_lazy_pixels_and_load_hu_512(tmp_path):
    import numpy as np
    from pipeline.series import read_dicom_dir, select_ct_series

    datasets = make_study(n_slices=5, thickness=1.5, rows=512, cols=512)
    for i, ds in enumerate(datasets):
        (tmp_path / f"{i:03d}.dcm").write_bytes(to_bytes(ds))

    loaded = read_dicom_dir(tmp_path)
    assert len(loaded) == 5
    # Đọc header trước, chưa nạp PixelData vào RAM cho đến khi thật sự cần load_hu()
    assert "PixelData" not in loaded[0]

    series = select_ct_series(loaded)
    assert series is not None and series.rows == 512 and series.cols == 512
    hu = series.load_hu()
    assert hu.shape == (5, 512, 512) and hu.dtype == np.float32


def test_512x512_pipeline_produces_compact_seg(orthanc):
    datasets = make_study(n_slices=35, thickness=1.5, rows=512, cols=512)
    study_uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)

    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)

    assert result.status == "COMPLETED"
    assert len(result.findings) == 2
    seg_datasets = [
        pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
        for raw in orthanc.instances.values()
        if str(pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True).StudyInstanceUID) == study_uid
        and pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True).Modality == "SEG"
    ]
    assert len(seg_datasets) == 1
    # omit_empty_frames=True: chỉ lưu các lát có nốt thay vì 35 * 2 = 70 frame
    assert int(seg_datasets[0].NumberOfFrames) < 35 * 2
