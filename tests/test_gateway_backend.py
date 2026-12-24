import json

import fakeredis
import requests
from fastapi.testclient import TestClient

import gateway
import main as backend
import seed_synthetic
from fake_orthanc import FakeOrthanc
from pipeline import control
from synth_ct import make_study, to_bytes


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
        r, celery = fakeredis.FakeStrictRedis(), FakeCelery()
        with requests.Session() as session:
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


def test_system_status_and_toggle(monkeypatch):
    fake_redis = fakeredis.FakeStrictRedis(decode_responses=True)
    fake_orthanc = FakeOrthanc()
    url = fake_orthanc.start()
    monkeypatch.setattr(backend, "_redis_client", fake_redis)
    monkeypatch.setattr(backend, "ORTHANC_URL", url)
    try:
        client = TestClient(backend.app)
        status = client.get("/api/system/status")
        assert status.status_code == 200
        assert status.json() == {"enabled": True, "redis_ok": True, "orthanc_ok": True}

        # Đảo trạng thái tự động (không truyền body)
        r1 = client.post("/api/system/toggle")
        assert r1.status_code == 200 and r1.json() == {"enabled": False}
        assert control.is_enabled(fake_redis) is False

        # Đặt tường minh enabled=True
        r2 = client.post("/api/system/toggle", json={"enabled": True})
        assert r2.status_code == 200 and r2.json() == {"enabled": True}
        assert control.is_enabled(fake_redis) is True
    finally:
        fake_orthanc.stop()


def test_studies_aggregation_review_and_audit(tmp_path, monkeypatch):
    fake_orthanc = FakeOrthanc()
    url = fake_orthanc.start()
    monkeypatch.setattr(backend, "SHARED_DIR", str(tmp_path))
    monkeypatch.setattr(backend, "ORTHANC_URL", url)
    monkeypatch.setattr(backend, "OHIF_PUBLIC_URL", "http://localhost:3001")

    try:
        # 2 ca trong Orthanc: 1 ca đã xử lý xong, 1 ca mới vào chưa có audit (PENDING)
        study_ok = make_study(5, patient_id="BN-001", study_uid="1.2.840.10008.1.1")
        study_pending = make_study(5, patient_id="BN-002", study_uid="1.2.840.10008.2.2")
        oid_ok = fake_orthanc.add_study(study_ok, to_bytes)
        oid_pending = fake_orthanc.add_study(study_pending, to_bytes)

        uid_ok = "1.2.840.10008.1.1"
        audit_dir = tmp_path / "audit"
        audit_dir.mkdir(parents=True)
        # Ghi kèm 1 dòng hỏng để kiểm tra khả năng chịu lỗi
        (audit_dir / "audit.jsonl").write_text(
            "\n".join([
                "not-valid-json",
                json.dumps({
                    "ts": "2026-12-19T08:00:00+00:00",
                    "study_uid": uid_ok,
                    "orthanc_id": oid_ok,
                    "status": "COMPLETED",
                    "reason": None,
                    "model": "dummy-nodule-detector 0.0.1",
                    "is_dummy": True,
                    "n_findings": 1,
                    "seconds": 2.5,
                }),
                json.dumps({
                    "ts": "2026-12-19T08:01:00+00:00",
                    "study_uid": "1.2.840.10008.3.3",
                    "orthanc_id": "11111111-11111111-11111111-11111111-11111111",
                    "status": "SKIPPED",
                    "reason": "SLICE_THICKNESS_EXCEEDED",
                    "model": "",
                    "is_dummy": False,
                    "n_findings": 0,
                    "seconds": 0.5,
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        study_dir = tmp_path / uid_ok
        study_dir.mkdir(parents=True)
        (study_dir / "ai_result.json").write_text(
            json.dumps({
                "study_instance_uid": uid_ok,
                "status": "COMPLETED",
                "findings": [
                    {
                        "id": 1,
                        "center_patient_mm": [10.0, 20.0, 30.0],
                        "slice_index": 2,
                        "diameter_mm": 8.4,
                        "volume_mm3": 310.0,
                        "nodule_type": "unknown",
                        "confidence": 0.92,
                    }
                ],
            }),
            encoding="utf-8",
        )

        client = TestClient(backend.app)

        # Chặn UID sai định dạng / path traversal ở /review
        assert client.post("/api/studies/..%2Fetc/review", json={"finding_id": 1, "decision": "CONFIRMED"}).status_code in (404, 422)
        assert client.post("/api/studies/bad-uid/review", json={"finding_id": 1, "decision": "CONFIRMED"}).status_code == 422

        # Bác sĩ xác nhận nốt #1 -> lưu review.json và ghi thêm audit REVIEWED
        rev = client.post(
            f"/api/studies/{uid_ok}/review",
            json={"finding_id": 1, "decision": "CONFIRMED", "note": "Nốt đặc rõ"},
        )
        assert rev.status_code == 200
        assert rev.json()["review"]["1"]["decision"] == "CONFIRMED"
        assert (study_dir / "review.json").is_file()

        # GET /api/studies: REVIEWED không được đè trạng thái COMPLETED; ghép đủ patient_id & ca PENDING
        res = client.get("/api/studies")
        assert res.status_code == 200
        by_uid = {s["study_uid"]: s for s in res.json()["studies"]}
        assert by_uid[uid_ok]["status"] == "COMPLETED"
        assert by_uid[uid_ok]["patient_id"] == "BN-001"
        assert by_uid[uid_ok]["review"]["1"]["decision"] == "CONFIRMED"
        assert len(by_uid[uid_ok]["findings"]) == 1
        assert by_uid[uid_ok]["ohif_url"] == f"http://localhost:3001/viewer?StudyInstanceUIDs={uid_ok}"
        assert by_uid["1.2.840.10008.2.2"]["status"] == "PENDING"
        assert by_uid["1.2.840.10008.2.2"]["orthanc_id"] == oid_pending
        assert by_uid["1.2.840.10008.3.3"]["status"] == "SKIPPED"

        # GET /api/audit: đọc lịch sử mới nhất lên đầu & thống kê đúng tốc độ
        aud = client.get("/api/audit?limit=10")
        assert aud.status_code == 200
        data = aud.json()
        assert data["events"][0]["status"] == "REVIEWED"
        assert data["stats"]["total_events"] == 3
        assert data["stats"]["by_status"]["COMPLETED"] == 1
        assert data["stats"]["by_status"]["SKIPPED"] == 1
        assert data["stats"]["by_status"]["REVIEWED"] == 1
        assert data["stats"]["avg_seconds"] == 1.5
        assert data["stats"]["min_seconds"] == 0.5
        assert data["stats"]["max_seconds"] == 2.5
    finally:
        fake_orthanc.stop()


def test_studies_fallback_when_orthanc_unreachable(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "SHARED_DIR", str(tmp_path))
    monkeypatch.setattr(backend, "ORTHANC_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(backend, "_redis_client", fakeredis.FakeStrictRedis(decode_responses=True))
    client = TestClient(backend.app)

    res = client.get("/api/studies")
    assert res.status_code == 200
    assert res.json() == {"studies": []}

    st = client.get("/api/system/status")
    assert st.status_code == 200
    assert st.json()["orthanc_ok"] is False
    assert st.json()["redis_ok"] is True


def test_seed_synthetic_uploads_three_cases_and_restores_toggle(monkeypatch):
    cases = seed_synthetic.build_seed_cases(n_slices=4)
    assert [c["patient_id"] for c in cases] == ["SEED-CT-OK", "SEED-CT-THICK", "SEED-CT-PAUSED"]
    assert [c["thickness"] for c in cases] == [1.5, 5.0, 1.5]

    fake_orthanc = FakeOrthanc()
    url = fake_orthanc.start()
    toggled = []
    monkeypatch.setattr(seed_synthetic, "_set_ai_enabled", lambda _s, _u, enabled: toggled.append(enabled))
    try:
        seeded = seed_synthetic.seed_all(
            orthanc_url=url,
            auth=None,
            backend_url="http://localhost:8000",
            n_slices=4,
            pause_wait_seconds=0.0,
        )
        assert len(seeded) == 3
        assert len(fake_orthanc.uploaded) == 12
        # Đảm bảo đã tắt rồi bật lại Kill Switch đúng thứ tự
        assert toggled == [False, True]
    finally:
        fake_orthanc.stop()


def test_studies_exposes_step_seconds_and_live_processing(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "SHARED_DIR", str(tmp_path))
    monkeypatch.setattr(backend, "ORTHANC_URL", "http://127.0.0.1:1")

    uid_done = "1.2.840.10008.9.1"
    uid_running = "1.2.840.10008.9.2"
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True)
    (audit_dir / "audit.jsonl").write_text(
        json.dumps({
            "ts": "2026-12-21T08:00:00+00:00",
            "study_uid": uid_done,
            "orthanc_id": "aaaaaaaa-bbbbbbbb-cccccccc-dddddddd-eeeeeeee",
            "status": "COMPLETED",
            "n_findings": 2,
            "seconds": 1.25,
            "step_seconds": {"Tải ảnh": 0.4, "Suy luận": 0.5, "Trả kết quả": 0.35},
        }) + "\n",
        encoding="utf-8",
    )
    run_dir = tmp_path / uid_running
    run_dir.mkdir(parents=True)
    (run_dir / "status.json").write_text(
        json.dumps({
            "study_uid": uid_running,
            "orthanc_id": "11111111-22222222-33333333-44444444-55555555",
            "status": "PROCESSING",
            "step": "Đang chạy mô hình",
            "step_seconds": {"Tải ảnh": 0.31, "Kiểm tra đầu vào": 0.05},
            "updated_at": "2026-12-21T08:05:00+00:00",
        }),
        encoding="utf-8",
    )

    client = TestClient(backend.app)
    res = client.get("/api/studies")
    assert res.status_code == 200
    by_uid = {s["study_uid"]: s for s in res.json()["studies"]}
    assert by_uid[uid_done]["step_seconds"] == {"Tải ảnh": 0.4, "Suy luận": 0.5, "Trả kết quả": 0.35}
    assert by_uid[uid_running]["status"] == "PROCESSING"
    assert by_uid[uid_running]["current_step"] == "Đang chạy mô hình"
    assert by_uid[uid_running]["step_seconds"]["Tải ảnh"] == 0.31


def test_benchmark_sizes_local_and_report(tmp_path):
    import benchmark_sizes

    rows = benchmark_sizes.run_local_benchmark(sizes=(30, 50), shared_dir=tmp_path)
    assert len(rows) == 2
    assert [r["slices"] for r in rows] == [30, 50]
    for r in rows:
        assert r["status"] == "COMPLETED"
        assert "Tải ảnh" in r["step_seconds"] and "Suy luận" in r["step_seconds"]
    report = benchmark_sizes.format_report(rows)
    assert "30" in report and "50" in report and "Suy luận" in report


def test_benchmark_sizes_supports_512_resolution(tmp_path):
    import benchmark_sizes

    rows = benchmark_sizes.run_local_benchmark(sizes=(30,), resolution=512, shared_dir=tmp_path)
    assert len(rows) == 1
    assert rows[0]["resolution"] == "512x512"
    assert rows[0]["status"] == "COMPLETED"
    report = benchmark_sizes.format_report(rows)
    assert "512x512" in report
