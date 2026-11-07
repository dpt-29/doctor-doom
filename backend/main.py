import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from celery import Celery
from celery.result import AsyncResult

app = FastAPI(title="Hospital CT Pre-screening API")

# Cho phép Frontend React của nhiều bác sĩ gọi API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
celery_client = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)

@app.post("/api/studies/{study_id}/analyze")
async def trigger_ai_analysis(study_id: str):
    """
    Kích hoạt chạy AI ngầm cho 1 ca chụp (Không làm đơ máy bác sĩ).
    """
    task = celery_client.send_task("run_ct_inference", args=[study_id])
    return {
        "message": "Đã đẩy ca chụp vào hàng đợi GPU",
        "study_id": study_id,
        "task_id": task.id,
        "status": "QUEUED"
    }

@app.get("/api/tasks/{task_id}")
async def get_analysis_status(task_id: str):
    """
    API để màn hình Bác sĩ kiểm tra tiến độ chạy AI và lấy kết quả.
    """
    task_result = AsyncResult(task_id, app=celery_client)
    return {
        "task_id": task_id,
        "status": task_result.status,       # PENDING -> PROCESSING -> SUCCESS
        "result": task_result.result        # Chứa tọa độ nốt phổi và slice_index khi xong
    }
