"""Đợi đúng UID ở trạng thái cuối thay vì đoán thời gian StableStudy của Orthanc."""
import time


def wait_study(session, backend, uid, timeout=180, interval=0.5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = session.get(backend.rstrip("/") + "/api/studies", timeout=10)
        result.raise_for_status()
        for row in result.json()["studies"]:
            if row["study_uid"] == uid and row["status"] in {"COMPLETED", "SKIPPED", "FAILED"}:
                return row
        time.sleep(interval)
    raise TimeoutError(f"Chưa nhận kết quả phân tích cho {uid} sau {timeout}s")
