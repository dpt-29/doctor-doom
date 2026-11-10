import os
import re

from celery import Celery
from celery.result import AsyncResult
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="LungAssist API (quản trị và theo dõi)")

# CORS: chỉ cho các địa chỉ khai báo (mặc định chỉ trang quản trị chạy ở cổng 3000)
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"])

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
celery_client = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)

# ID study của Orthanc có dạng 5 nhóm 8 ký tự hex, ví dụ 0a1b2c3d-...  (chặn đầu vào lạ)
ORTHANC_ID_RE = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{8}){4}$")


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/studies/{orthanc_study_id}/analyze")
async def trigger_analysis(orthanc_study_id: str):
    """Chạy lại phân tích thủ công cho một study (FR-INT-005). Ca mới tự động vào qua gateway."""
    if not ORTHANC_ID_RE.match(orthanc_study_id):
        raise HTTPException(status_code=422, detail="ID study không hợp lệ")
    task = celery_client.send_task("analyze_study", args=[orthanc_study_id])
    return {"task_id": task.id, "status": "QUEUED"}


@app.get("/api/tasks/{task_id}")
async def task_status(task_id: str):
    task = AsyncResult(task_id, app=celery_client)
    result = task.result
    if isinstance(result, Exception):
        result = {"error": str(result)}
    return {"task_id": task_id, "status": task.status, "result": result}
