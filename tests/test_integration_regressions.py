import io
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import pytest
import redis
import requests
from fastapi.testclient import TestClient

import main as backend
import benchmark_sizes
import gateway
import seed_synthetic
from fake_orthanc import FakeOrthanc
from lung_storage import read_json, write_json
from pipeline.pacs import OrthancClient
from pipeline.runner import run_pipeline
from synth_ct import make_study, to_bytes


@pytest.fixture
def system(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    monkeypatch.setattr(backend, "ORTHANC_URL", url)
    monkeypatch.setattr(backend, "_redis_client", fakeredis.FakeStrictRedis(decode_responses=True))
    try:
        with TestClient(backend.app) as web, OrthancClient(url) as pacs:
            yield fake, web, pacs
    finally:
        fake.stop()


def test_skipped_failed_and_new_run_never_inherit_findings_or_reviews(system, shared_dir):
    fake, web, pacs = system
    oid = fake.add_study(make_study(), to_bytes)
    run = run_pipeline(oid, pacs, is_enabled_fn=lambda: True)
    url = f"/api/studies/{run.study_instance_uid}/review"
    payload = {"finding_id": 1, "decision": "CONFIRMED", "run_id": run.run_id}
    assert web.post(url, json=dict(payload, finding_id=999)).status_code == 404
    assert web.post(url, json=payload).status_code == 200
    assert web.post(url, json=dict(payload, run_id="stale")).status_code == 409
    for enabled, status in [(False, "SKIPPED"), (True, "FAILED")]:
        run_pipeline(oid, pacs, predict_fn=Mock(side_effect=RuntimeError("error")),
                     is_enabled_fn=lambda: enabled)
        row = web.get("/api/studies").json()["studies"][0]
        assert row["status"] == status and row["n_findings"] == 0
        assert row["findings"] == [] and row["review"] == {}
        assert web.post(url, json=payload).status_code == 409
    new = run_pipeline(oid, pacs, is_enabled_fn=lambda: True)
    assert new.run_id != run.run_id
    assert web.post(url, json=payload).status_code == 409
    row = web.get("/api/studies").json()["studies"][0]
    assert len(row["findings"]) == 2 and row["review"] == {}
    assert row["run_id"] == new.run_id
    log = web.get("/api/audit?limit=1").json()
    assert len(log["events"]) == 1 and log["stats"]["by_status"]["REVIEWED"] == 1
    assert len(log["stats"]["step_avg_seconds"]) == 5


def test_redis_unavailable_means_unknown(system, monkeypatch):
    _, web, _ = system
    client = Mock()
    client.get.side_effect = client.set.side_effect = redis.ConnectionError("offline")
    monkeypatch.setattr(backend, "_redis_client", client)
    assert web.get("/api/system/status").json() == {"redis_ok": False, "orthanc_ok": True, "enabled": None}
    assert web.post("/api/system/toggle", json={"enabled": False}).status_code == 503


def test_duplicate_submission_and_active_study(system, monkeypatch):
    fake, web, pacs = system
    oid = fake.add_study(make_study(), to_bytes)
    route = f"/api/studies/{oid}/analyze"
    send = Mock(return_value=SimpleNamespace(id="task-a"))
    monkeypatch.setattr(backend.celery_client, "send_task", send)
    assert web.post(route).json()["task_id"] == web.post(route).json()["task_id"]
    assert send.call_count == 1
    from pipeline.predict import predict

    def inspect_progress(series):
        assert web.post(route).status_code == 409
        return predict(series)

    result = run_pipeline(oid, pacs, is_enabled_fn=lambda: True, run_id="task-a", predict_fn=inspect_progress)
    assert result.status == "COMPLETED"
    assert web.post(route).status_code == 200 and send.call_count == 2


def test_final_upload_error_is_failed_not_completed(system, shared_dir):
    fake, web, pacs = system
    oid = fake.add_study(make_study(), to_bytes)
    fake.fail_posts = 2
    with pytest.raises(requests.RequestException):
        run_pipeline(oid, pacs, is_enabled_fn=lambda: True, run_id="task-b")
    assert web.get("/api/studies").json()["studies"][0]["status"] == "RETRY"
    result = run_pipeline(oid, pacs, is_enabled_fn=lambda: True, run_id="task-b", last_attempt=True)
    assert result.status == "FAILED" and not result.findings
    assert not (shared_dir / result.study_instance_uid / "pending.json").exists()


def test_storage_write_rollback(tmp_path):
    path = tmp_path / "result.json"
    write_json(path, {"first": "đúng"})
    with pytest.raises(ValueError):
        write_json(path, {"second": float("nan")})
    assert read_json(path) == {"first": "đúng"}
    assert list(tmp_path.iterdir()) == [path]


def test_gateway_publish_error_can_retry(system, monkeypatch):
    fake, _, pacs = system
    monkeypatch.setattr(gateway, "ORTHANC_URL", pacs.base)
    oid = fake.add_study(make_study(4), to_bytes)
    r = fakeredis.FakeStrictRedis()
    celery = Mock()
    celery.send_task.side_effect = [ConnectionError("broker offline"), None]
    with pytest.raises(ConnectionError):
        gateway.dispatch(r, celery, pacs.session, oid)
    assert gateway.dispatch(r, celery, pacs.session, oid)


def test_remote_benchmark_separates_upload_and_processing(system, monkeypatch):
    _, _, pacs = system
    wait = Mock(return_value={"status": "COMPLETED", "seconds": 4.5, "step_seconds": {"Suy luận": 0.7}})
    monkeypatch.setattr(benchmark_sizes, "wait_study", wait)
    row, = benchmark_sizes.run_remote_benchmark(pacs.base, sizes=(4,), resolution=32)
    assert row["total_seconds"] == 4.5 and row["upload_seconds"] >= 0
    assert row["end_to_end_seconds"] >= row["upload_seconds"]
    assert row["step_seconds"]["Suy luận"] == 0.7


def test_seed_does_not_override_disabled_system():
    session = Mock()
    session.get.return_value.json.return_value = {"redis_ok": True, "orthanc_ok": True, "enabled": False}
    with pytest.raises(RuntimeError):
        seed_synthetic.seed_all(n_slices=1, session=session)
    session.post.assert_not_called()


def test_task_poll_returns_unavailable_during_redis_outage(monkeypatch):
    monkeypatch.setattr(backend, "AsyncResult", Mock(side_effect=redis.ConnectionError("offline")))
    with TestClient(backend.app) as web:
        assert web.get("/api/tasks/test-id").status_code == 503


def test_no_partial_retry_when_seg_is_missing(system, shared_dir):
    fake, web, pacs = system
    datasets = make_study()
    uid = str(datasets[0].StudyInstanceUID)
    oid = fake.add_study(datasets, to_bytes)
    fake.fail_posts = 1
    with pytest.raises(requests.RequestException):
        run_pipeline(oid, pacs, is_enabled_fn=lambda: True)
    (shared_dir / uid / "out" / "result_seg.dcm").unlink()
    assert run_pipeline(oid, pacs, is_enabled_fn=lambda: True).status == "FAILED"
    assert not fake.uploaded
    assert not web.get("/api/studies").json()["studies"][0]["findings"]


def test_pacs_flattens_long_series_paths_and_keeps_duplicate_basenames(tmp_path):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for index in range(2):
            z.writestr("SYNTHETIC/" + "series" * 50 + f"{index}/image.dcm", str(index))
    response = requests.Response()
    response.status_code = 200
    response._content = archive.getvalue()
    response._content_consumed = True
    with OrthancClient("http://localhost") as client:
        client.session.get = Mock(return_value=response)
        client.download_study("demo", tmp_path)
    files = sorted(tmp_path.iterdir())
    assert [f.read_bytes() for f in files] == [b"0", b"1"]
    assert all(len(f.name) < 16 for f in files)
