"""TDD tests for Stage 4 fixes: gateway, backend, worker, nginx, dashboard, and OHIF SR."""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import numpy as np
import pytest
import redis
import requests
from fastapi.testclient import TestClient

import gateway
import main as backend
import tasks
from fake_orthanc import FakeOrthanc
from lung_storage import write_json
from pipeline import control
from pipeline.pacs import OrthancClient
from pipeline.predict import _draw_sphere
from pipeline.runner import run_pipeline
from pipeline.series import select_ct_series
from pipeline.validate import validate
from synth_ct import make_study, to_bytes

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Gateway deadlock & resilience
# ---------------------------------------------------------------------------


def test_gateway_dispatch_skips_404_and_advances_seq(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    monkeypatch.setattr(gateway, "ORTHANC_URL", url)
    try:
        r = fakeredis.FakeStrictRedis()
        celery = Mock()
        fake.changes.append({
            "Seq": 1,
            "ChangeType": "StableStudy",
            "ID": "00000000-00000000-00000000-00000000-00000000",
            "ResourceType": "Study",
        })
        with requests.Session() as session:
            last, done = gateway.poll_once(r, celery, session, since=0)
        assert last == 1 and done is True
        assert int(r.get(gateway.LAST_SEQ_KEY)) == 1
        celery.send_task.assert_not_called()
    finally:
        fake.stop()


def test_gateway_dispatch_skips_missing_study_uid():
    r = fakeredis.FakeStrictRedis()
    celery = Mock()
    resp = Mock(status_code=200)
    resp.json.return_value = {"MainDicomTags": {}}
    session = Mock()
    session.get.return_value = resp
    assert gateway.dispatch(r, celery, session, "missing-uid-study") is False
    celery.send_task.assert_not_called()


def test_gateway_poll_once_skips_redis_set_when_last_unchanged():
    r = Mock()
    celery = Mock()
    resp = Mock(status_code=200)
    resp.json.return_value = {"Changes": [], "Last": 42, "Done": True}
    session = Mock()
    session.get.return_value = resp

    last, done = gateway.poll_once(r, celery, session, since=42)
    assert last == 42 and done is True
    r.set.assert_not_called()


def test_gateway_main_resilience_and_redis_timeouts(monkeypatch):
    redis_calls = []
    fake_redis = Mock()
    fake_redis.get.return_value = b"5"

    def fake_from_url(url, **kwargs):
        redis_calls.append((url, kwargs))
        return fake_redis

    monkeypatch.setattr(gateway.redis.Redis, "from_url", staticmethod(fake_from_url))
    monkeypatch.setattr(gateway, "ORTHANC_USER", "")
    monkeypatch.setattr(gateway, "Celery", Mock())

    sessions_created = []
    real_session_cls = requests.Session

    def make_session():
        s = real_session_cls()
        sessions_created.append(s)
        return s

    monkeypatch.setattr(gateway.requests, "Session", make_session)

    poll_calls = {"n": 0}

    def flaky_poll(r, celery_app, session, since):
        poll_calls["n"] += 1
        if poll_calls["n"] == 1:
            raise redis.ConnectionError("redis temporarily down")
        if poll_calls["n"] == 2:
            raise OSError("transient socket error")
        raise StopIteration("done")

    monkeypatch.setattr(gateway, "poll_once", flaky_poll)
    monkeypatch.setattr(gateway.time, "sleep", lambda _s: None)

    with pytest.raises(StopIteration):
        gateway.main()

    assert poll_calls["n"] == 3
    assert redis_calls[0][1].get("socket_connect_timeout") == 5
    assert redis_calls[0][1].get("socket_timeout") == 5
    assert sessions_created[0].auth is None


# ---------------------------------------------------------------------------
# 2. Stale status.json TTL, dead-task recovery & task_id validation
# ---------------------------------------------------------------------------


def test_stale_processing_status_ignored_by_list_and_analyze(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "SHARED_DIR", str(tmp_path))
    monkeypatch.setattr(backend, "ORTHANC_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(backend, "PROCESSING_TTL_SECONDS", 960)
    oid = "aaaaaaaa-bbbbbbbb-cccccccc-dddddddd-eeeeeeee"
    uid = "1.2.840.10008.99.1"
    stale_ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=1200)).isoformat(timespec="seconds")
    write_json(tmp_path / uid / "status.json", {
        "study_uid": uid,
        "orthanc_id": oid,
        "status": "PROCESSING",
        "step": "Đang chạy mô hình",
        "updated_at": stale_ts,
    })
    send = Mock(return_value=SimpleNamespace(id="task-fresh"))
    monkeypatch.setattr(backend.celery_client, "send_task", send)

    with TestClient(backend.app) as client:
        studies = client.get("/api/studies").json()["studies"]
        assert all(s["study_uid"] != uid for s in studies)
        res = client.post(f"/api/studies/{oid}/analyze")
        assert res.status_code == 200
        assert res.json()["task_id"] == "task-fresh"


def test_trigger_analysis_recovers_from_dead_celery_task(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "SHARED_DIR", str(tmp_path))
    oid = "11111111-22222222-33333333-44444444-55555555"
    send = Mock(side_effect=[SimpleNamespace(id="dead-task"), SimpleNamespace(id="new-task")])
    monkeypatch.setattr(backend.celery_client, "send_task", send)

    fake_result = Mock()
    fake_result.status = "FAILURE"
    monkeypatch.setattr(backend, "AsyncResult", Mock(return_value=fake_result))

    with TestClient(backend.app) as client:
        r1 = client.post(f"/api/studies/{oid}/analyze")
        assert r1.status_code == 200 and r1.json()["task_id"] == "dead-task"
        r2 = client.post(f"/api/studies/{oid}/analyze")
        assert r2.status_code == 200 and r2.json()["task_id"] == "new-task"
        assert send.call_count == 2


def test_task_status_validates_task_id(monkeypatch):
    fake_result = Mock(status="PENDING", result=None)
    monkeypatch.setattr(backend, "AsyncResult", Mock(return_value=fake_result))
    with TestClient(backend.app) as client:
        assert client.get("/api/tasks/valid-task_id.123").status_code == 200
        assert client.get("/api/tasks/bad$task!id").status_code == 422
        assert client.get("/api/tasks/" + "a" * 129).status_code == 422


# ---------------------------------------------------------------------------
# 3. DICOM tag guards, load_hu in-place, 0-mm validation, bounding-box sphere
# ---------------------------------------------------------------------------


def test_select_ct_series_skips_incomplete_tags():
    datasets = make_study(5, 1.5)
    # Remove required tags / corrupt lengths on individual copies
    bad_no_ps = make_study(3, 1.5)
    for d in bad_no_ps:
        del d.PixelSpacing
    assert select_ct_series(bad_no_ps) is None

    bad_no_for = make_study(3, 1.5)
    for d in bad_no_for:
        del d.FrameOfReferenceUID
    assert select_ct_series(bad_no_for) is None

    bad_no_suid = make_study(3, 1.5)
    for d in bad_no_suid:
        del d.StudyInstanceUID
    assert select_ct_series(bad_no_suid) is None

    bad_short_ps = make_study(3, 1.5)
    for d in bad_short_ps:
        d.PixelSpacing = [0.7]
    assert select_ct_series(bad_short_ps) is None

    bad_ipp = make_study(3, 1.5)
    for d in bad_ipp:
        d.ImagePositionPatient = [0.0, 0.0]
    assert select_ct_series(bad_ipp) is None

    bad_iop = make_study(3, 1.5)
    for d in bad_iop:
        d.ImageOrientationPatient = [1.0, 0.0, 0.0]
    assert select_ct_series(bad_iop) is None

    # Valid series mixed with invalid localizer still selects valid series
    mixed = bad_no_ps + datasets
    selected = select_ct_series(mixed)
    assert selected is not None and selected.n_slices == 5


def test_load_hu_in_place_matches_expected_hu():
    datasets = make_study(4, 1.5, rows=32, cols=32)
    series = select_ct_series(datasets)
    hu = series.load_hu()
    assert hu.shape == (4, 32, 32)
    assert hu.dtype == np.float32
    expected_0 = (
        datasets[0].pixel_array.astype(np.float32) * float(datasets[0].RescaleSlope)
        + float(datasets[0].RescaleIntercept)
    )
    np.testing.assert_allclose(hu[0], expected_0)


def test_validate_rejects_zero_slice_spacing():
    datasets = make_study(35, 1.5)
    for d in datasets:
        d.ImagePositionPatient = [0.0, 0.0, 0.0]
        d.SliceThickness = 0.0
    series = select_ct_series(datasets)
    res = validate(series)
    assert not res.ok
    assert "INVALID_SLICE_SPACING" in res.reasons


def test_draw_sphere_bounding_box_matches_exact_distance():
    datasets = make_study(20, 1.5, rows=64, cols=64)
    series = select_ct_series(datasets)
    label = np.zeros((20, 64, 64), dtype=np.uint8)
    center = (2, 3, 62)
    radius_mm = 4.2
    _draw_sphere(label, series, center, radius_mm, 7)

    # Compare against reference full-grid distance calculation
    dz = series.slice_spacing or 1.0
    kk, rr, cc = np.ogrid[:20, :64, :64]
    dist2 = (
        ((kk - center[0]) * dz) ** 2
        + ((rr - center[1]) * series.row_spacing) ** 2
        + ((cc - center[2]) * series.col_spacing) ** 2
    )
    expected = np.zeros((20, 64, 64), dtype=np.uint8)
    expected[dist2 <= radius_mm ** 2] = 7
    np.testing.assert_array_equal(label, expected)


# ---------------------------------------------------------------------------
# 4. Worker Redis timeout/retry & NFR-SEC-003 cleanup on retry
# ---------------------------------------------------------------------------


def test_control_is_enabled_passes_redis_timeouts(monkeypatch):
    captured = {}
    fake_client = Mock()
    fake_client.get.return_value = b"1"

    def fake_from_url(url, **kwargs):
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr(control.redis.Redis, "from_url", staticmethod(fake_from_url))
    assert control.is_enabled() is True
    assert captured.get("socket_connect_timeout") == 2
    assert captured.get("socket_timeout") == 2
    fake_client.close.assert_called_once()


def test_celery_task_autoretry_includes_redis_error():
    assert redis.RedisError in tasks.analyze_study.autoretry_for


def test_runner_retries_on_redis_error(shared_dir):
    fake = FakeOrthanc()
    url = fake.start()
    try:
        oid = fake.add_study(make_study(5), to_bytes)
        with OrthancClient(url) as client:
            def broken_redis():
                raise redis.ConnectionError("redis down")

            with pytest.raises(redis.RedisError):
                run_pipeline(oid, client, is_enabled_fn=broken_redis, last_attempt=False)

            res = run_pipeline(oid, client, is_enabled_fn=broken_redis, last_attempt=True)
            assert res.status == "FAILED"
            assert "ConnectionError" in (res.skip_reason or "")
    finally:
        fake.stop()


def test_runner_cleans_dicom_dir_on_retry_and_short_circuits_upload(shared_dir):
    fake = FakeOrthanc()
    url = fake.start()
    try:
        datasets = make_study(40, 1.5)
        uid = str(datasets[0].StudyInstanceUID)
        oid = fake.add_study(datasets, to_bytes)
        fake.fail_posts = 1

        with OrthancClient(url) as client:
            with pytest.raises(requests.RequestException):
                run_pipeline(oid, client, is_enabled_fn=lambda: True, run_id="retry-run-1")

            study_dir = shared_dir / uid
            # NFR-SEC-003: raw CT DICOMs must be cleaned even when retrying!
            assert not (study_dir / "dicom").exists()
            assert (study_dir / "out" / "result_seg.dcm").is_file()
            assert (study_dir / "out" / "result_sr.dcm").is_file()
            assert (study_dir / "pending.json").is_file()

            # On retry, neither download_study nor predict_fn should be called
            client.download_study = Mock(side_effect=AssertionError("should not re-download"))
            predict_mock = Mock(side_effect=AssertionError("should not re-run predict"))
            result = run_pipeline(
                oid, client, predict_fn=predict_mock, is_enabled_fn=lambda: True, run_id="retry-run-1"
            )
            assert result.status == "COMPLETED"
            assert len(fake.uploaded) == 2
            assert not (study_dir / "out").exists()
            assert not (study_dir / "pending.json").exists()
    finally:
        fake.stop()


# ---------------------------------------------------------------------------
# 5. Security headers in nginx configs
# ---------------------------------------------------------------------------


def test_security_headers_in_nginx_configs():
    for rel in ("dashboard/nginx.conf", "dashboard/nginx.iai.conf"):
        conf = (ROOT / rel).read_text(encoding="utf-8")
        assert 'add_header X-Frame-Options "DENY" always;' in conf, f"Missing X-Frame-Options in {rel}"

    ohif_conf = (ROOT / "ohif/nginx.conf").read_text(encoding="utf-8")
    m = re.search(r"location /dicom-web/\s*\{(.*?)\n    \}", ohif_conf, re.S)
    assert m is not None
    block = m.group(1)
    assert 'add_header X-Content-Type-Options "nosniff" always;' in block
    assert 'add_header Cache-Control "no-store" always;' in block


# ---------------------------------------------------------------------------
# 6. Dashboard CSS/JS & OHIF SR a11y/perf/UX fixes
# ---------------------------------------------------------------------------


def test_dashboard_css_contrast_and_mobile_scroll():
    css = (ROOT / "dashboard/dashboard.css").read_text(encoding="utf-8")
    assert "--border-strong: #7e91a3;" in css
    assert "--accent-border: #4e9e97;" in css
    assert "--dot-unknown: #6a7d8f;" in css
    assert ".details .scroll { width: 100%; max-width: 100%; }" in css
    assert "calc(100vw - 48px)" not in css


def test_dashboard_js_focus_multi_reason_sr_origin_audit_map_and_aria():
    js = (ROOT / "dashboard/dashboard.js").read_text(encoding="utf-8")
    # Focus preservation by study_uid + control selector
    assert "focusIndex" not in js
    assert "dataset.studyUid" in js
    assert "dataset.findingId" in js
    assert "dataset.decision" in js
    # Multi-reason split & INVALID_SLICE_SPACING
    assert '.split(",")' in js
    assert "INVALID_SLICE_SPACING" in js
    # SR link origin derived from viewerUrl
    assert "new URL(" in js
    # Audit O(1) Map + lastAuditView
    assert "lastAuditView" in js
    assert "new Map(" in js
    # Accessibility attributes
    assert 'th.scope = "col"' in js or '.scope = "col"' in js
    assert 'aria-label' in js


def test_ohif_sr_a11y_rules():
    html = (ROOT / "ohif/sr/index.html").read_text(encoding="utf-8")
    assert ":focus-visible" in html
    assert "prefers-reduced-motion: reduce" in html
    assert "padding: 4px 6px" in html or "padding:4px 6px" in html
