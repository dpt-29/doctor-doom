"""Dịch vụ nhận ca mới: theo dõi Orthanc, thấy study "ổn định" thì đẩy vào hàng đợi.

- Khoá lặp (idempotency): mỗi StudyInstanceUID chỉ được đẩy một lần (FR-INT-003).
  Điều này cũng chặn vòng lặp: kết quả AI gửi về cùng study sẽ làm Orthanc báo study ổn định lần nữa.
- Lần chạy đầu tiên bắt đầu từ thay đổi MỚI NHẤT, không xử lý lại lịch sử.
"""
import logging
import os
import time

import redis
import requests
from celery import Celery

ORTHANC_URL = os.getenv("ORTHANC_URL", "http://orthanc:8042").rstrip("/")
ORTHANC_USER = os.getenv("ORTHANC_USER", "demo")
ORTHANC_PASSWORD = os.getenv("ORTHANC_PASSWORD", "demo")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "3"))
SEEN_TTL_SECONDS = 7 * 24 * 3600
LAST_SEQ_KEY = "lungassist:last_seq"

log = logging.getLogger("gateway")


def dispatch(r, celery_app, session, orthanc_id: str) -> bool:
    """Đẩy một study vào hàng đợi nếu chưa từng đẩy. Trả về True nếu có đẩy."""
    info = session.get(f"{ORTHANC_URL}/studies/{orthanc_id}", timeout=30)
    if info.status_code == 404:
        log.warning("Bỏ qua study %s (Orthanc trả về 404)", orthanc_id)
        return False
    info.raise_for_status()
    uid = (info.json().get("MainDicomTags") or {}).get("StudyInstanceUID")
    if not uid:
        log.warning("Bỏ qua study %s (thiếu StudyInstanceUID)", orthanc_id)
        return False
    if r.set(f"lungassist:seen:{uid}", "1", nx=True, ex=SEEN_TTL_SECONDS):
        try:
            celery_app.send_task("analyze_study", args=[orthanc_id])
        except Exception:
            r.delete(f"lungassist:seen:{uid}")
            raise
        log.info("Đã đẩy study %s vào hàng đợi", uid)
        return True
    log.info("Bỏ qua study %s (đã xử lý)", uid)
    return False


def poll_once(r, celery_app, session, since: int):
    """Đọc một lô thay đổi. Trả về (số thứ tự mới, đã hết thay đổi chưa)."""
    resp = session.get(f"{ORTHANC_URL}/changes", params={"since": since, "limit": 100}, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    for change in data["Changes"]:
        if change["ChangeType"] == "StableStudy":
            dispatch(r, celery_app, session, change["ID"])
    last = int(data["Last"])
    if last != since:
        r.set(LAST_SEQ_KEY, last)
    return last, bool(data["Done"])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    r = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=5, socket_timeout=5)
    celery_app = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)
    session = requests.Session()
    if ORTHANC_USER:
        session.auth = (ORTHANC_USER, ORTHANC_PASSWORD)

    last = None
    while last is None:                      # chờ Orthanc và Redis sẵn sàng
        try:
            saved = r.get(LAST_SEQ_KEY)
            if saved is not None:
                last = int(saved)
                break
            resp = session.get(f"{ORTHANC_URL}/changes?last", timeout=10)
            resp.raise_for_status()
            last = int(resp.json()["Last"])
            r.set(LAST_SEQ_KEY, last)
        except (requests.RequestException, redis.RedisError, OSError) as exc:
            log.warning("Chưa kết nối được Orthanc/Redis: %s", exc)
            time.sleep(5)

    log.info("Bắt đầu theo dõi từ thay đổi số %s", last)
    while True:
        try:
            last, done = poll_once(r, celery_app, session, last)
            if done:
                time.sleep(POLL_SECONDS)
        except (requests.RequestException, redis.RedisError, OSError) as exc:
            log.warning("Lỗi tạm thời khi theo dõi Orthanc/Redis: %s", exc)
            time.sleep(5)


if __name__ == "__main__":
    main()
