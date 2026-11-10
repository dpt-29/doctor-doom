import fakeredis
from fastapi.testclient import TestClient

import gateway
import main as backend
from fake_orthanc import FakeOrthanc
from pipeline import control
from synth_ct import make_study, to_bytes

import requests


class FakeCelery:
    def __init__(self):
        self.sent = []

    def send_task(self, name, args=None):
        self.sent.append((name, args))


def test_gateway_dispatches_each_study_once(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    monkeypatch.setattr(gateway, "ORTHANC_URL", url)
    try:
        oid = fake.add_study(make_study(5), to_bytes)
        r, celery, session = fakeredis.FakeStrictRedis(), FakeCelery(), requests.Session()

        last, done = gateway.poll_once(r, celery, session, since=0)
        assert celery.sent == [("analyze_study", [oid])] and done

        # Kết quả AI gửi về làm Orthanc báo study ổn định lần nữa: KHÔNG được xử lý lại
        fake.changes.append({"Seq": last + 1, "ChangeType": "StableStudy", "ID": oid, "ResourceType": "Study"})
        gateway.poll_once(r, celery, session, since=last)
        assert len(celery.sent) == 1
    finally:
        fake.stop()


def test_kill_switch_default_on_and_off():
    r = fakeredis.FakeStrictRedis()
    assert control.is_enabled(r) is True
    r.set("lungassist:enabled", "0")
    assert control.is_enabled(r) is False
    r.set("lungassist:enabled", "1")
    assert control.is_enabled(r) is True


def test_backend_rejects_bad_ids_and_accepts_good_ones(monkeypatch):
    sent = []

    class T:
        id = "task-1"

    monkeypatch.setattr(backend.celery_client, "send_task", lambda name, args=None: sent.append(args) or T())
    client = TestClient(backend.app)
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.post("/api/studies/..%2F..%2Fetc/analyze").status_code in (404, 422)
    assert client.post("/api/studies/not-an-id/analyze").status_code == 422
    good = "0a1b2c3d-0a1b2c3d-0a1b2c3d-0a1b2c3d-0a1b2c3d"
    assert client.post(f"/api/studies/{good}/analyze").json()["status"] == "QUEUED"
    assert sent == [[good]]
