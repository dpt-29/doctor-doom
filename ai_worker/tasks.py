import redis
import requests
from celery import Celery

from pipeline import config
from pipeline.pacs import OrthancClient
from pipeline.runner import run_pipeline

celery_app = Celery("ai_tasks", broker=config.REDIS_URL, backend=config.REDIS_URL)
celery_app.conf.update(
    task_acks_late=True,                 # worker chết giữa chừng thì ca được giao lại, không mất ca
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=840,
    task_time_limit=900,
    result_expires=86400,
    broker_connection_retry_on_startup=True,
)


@celery_app.task(
    bind=True,
    name="analyze_study",
    autoretry_for=(requests.RequestException, redis.RedisError),   # lỗi mạng/PACS/Redis: thử lại có giãn cách
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=3,
)
def analyze_study(self, orthanc_study_id: str) -> dict:
    def progress(step: str) -> None:
        self.update_state(state="PROCESSING", meta={"step": step})

    with OrthancClient(config.ORTHANC_URL, config.ORTHANC_USER, config.ORTHANC_PASSWORD) as client:
        return run_pipeline(
            orthanc_study_id, client, progress=progress, run_id=self.request.id,
            last_attempt=self.request.retries >= 3,
        ).model_dump(mode="json")
