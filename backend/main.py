import datetime
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Literal, Optional

import redis
import requests
from filelock import FileLock, Timeout
from lung_storage import append_event, read_json, study_lock, write_json
from celery import Celery
from celery.result import AsyncResult
from kombu.exceptions import OperationalError
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(title="LungAssist API (quản trị và theo dõi)")

# CORS: chỉ cho các địa chỉ khai báo (mặc định chỉ trang quản trị chạy ở cổng 3000)
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"])

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
SHARED_DIR = os.getenv("SHARED_DIR", "/shared_data")
ORTHANC_URL = os.getenv("ORTHANC_URL", "http://orthanc:8042")
ORTHANC_USER = os.getenv("ORTHANC_USER", "demo")
ORTHANC_PASSWORD = os.getenv("ORTHANC_PASSWORD", "demo")
OHIF_PUBLIC_URL = os.getenv("OHIF_PUBLIC_URL", "http://localhost:3001")
KILL_SWITCH_KEY = "lungassist:enabled"
PROCESSING_TTL_SECONDS = int(os.getenv("PROCESSING_TTL_SECONDS", "960"))

celery_client = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)
_redis_client = None  # cho phép test inject fakeredis

# ID study của Orthanc có dạng 5 nhóm 8 ký tự hex, ví dụ 0a1b2c3d-...  (chặn đầu vào lạ)
ORTHANC_ID_RE = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{8}){4}$")
# StudyInstanceUID chuẩn DICOM: chỉ gồm chữ số và dấu chấm, tối đa 64 ký tự (chặn path traversal)
DICOM_UID_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class ToggleRequest(BaseModel):
    enabled: Optional[bool] = None


class ReviewRequest(BaseModel):
    run_id: Optional[str] = Field(default=None, max_length=100)
    finding_id: int = Field(ge=1)
    decision: Literal["CONFIRMED", "REJECTED"]
    note: str = Field(default="", max_length=500)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _with_redis(fn):
    if _redis_client is not None:
        return fn(_redis_client)
    client = redis.Redis.from_url(
        REDIS_URL, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
    )
    try:
        return fn(client)
    finally:
        client.close()


def _read_enabled(r) -> bool:
    val = r.get(KILL_SWITCH_KEY)
    if val is None:
        return True
    if isinstance(val, bytes):
        val = val.decode("utf-8", errors="ignore")
    return str(val).strip().lower() not in ("0", "false", "off")


def _read_audit_events() -> list[dict]:
    path = Path(SHARED_DIR) / "audit" / "audit.jsonl"
    if not path.is_file():
        return []
    events = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                events.append(obj)
    return events


def _append_audit_event(event: dict) -> None:
    append_event(Path(SHARED_DIR), {"ts": _now_iso(), **event})


def _fetch_orthanc_studies() -> tuple[dict[str, dict], bool]:
    """Lấy danh sách study từ Orthanc; trả về ({study_uid: info}, orthanc_ok)."""
    url = f"{ORTHANC_URL.rstrip('/')}/studies"
    auth = (ORTHANC_USER, ORTHANC_PASSWORD) if ORTHANC_USER else None
    try:
        with requests.Session() as s:
            r = s.get(url, params={"expand": ""}, auth=auth, timeout=3)
            r.raise_for_status()
            rows = r.json()
    except (requests.RequestException, ValueError):
        return {}, False

    by_uid: dict[str, dict] = {}
    if isinstance(rows, list):
        for item in rows:
            if not isinstance(item, dict):
                continue
            tags = item.get("MainDicomTags") or {}
            ptags = item.get("PatientMainDicomTags") or {}
            uid = str(tags.get("StudyInstanceUID") or "").strip()
            if not uid:
                continue
            by_uid[uid] = {
                "orthanc_id": item.get("ID"),
                "patient_id": str(ptags.get("PatientID") or "").strip(),
            }
    return by_uid, True


def _ohif_url(study_uid: str) -> str:
    return f"{OHIF_PUBLIC_URL.rstrip('/')}/viewer?StudyInstanceUIDs={study_uid}"


def _is_processing_fresh(data: dict) -> bool:
    raw = data.get("updated_at")
    if not isinstance(raw, str) or not raw:
        return False
    try:
        ts = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - ts).total_seconds() <= PROCESSING_TTL_SECONDS


def _scan_processing_statuses() -> dict[str, dict]:
    """Đọc các file <SHARED_DIR>/<study_uid>/status.json của các ca đang chạy."""
    base = Path(SHARED_DIR)
    if not base.is_dir():
        return {}
    active: dict[str, dict] = {}
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        uid = entry.name
        if not DICOM_UID_RE.fullmatch(uid) or len(uid) > 64:
            continue
        data = read_json(entry / "status.json")
        if data and data.get("status") == "PROCESSING" and _is_processing_fresh(data):
            active[uid] = data
    return active


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/studies")
def list_studies():
    """Tổng hợp danh sách ca chụp từ audit.jsonl, ai_result.json, review.json và Orthanc."""
    events = _read_audit_events()
    latest_by_uid: dict[str, dict] = {}
    for ev in events:
        uid = ev.get("study_uid")
        if not isinstance(uid, str) or not uid:
            continue
        if ev.get("status") == "REVIEWED":
            continue
        latest_by_uid[uid] = ev

    orthanc_by_uid, _ = _fetch_orthanc_studies()
    processing_by_uid = _scan_processing_statuses()
    all_uids = set(latest_by_uid.keys()) | set(orthanc_by_uid.keys()) | set(processing_by_uid.keys())

    studies = []
    base = Path(SHARED_DIR)
    for uid in all_uids:
        ev = latest_by_uid.get(uid)
        o_info = orthanc_by_uid.get(uid) or {}
        proc = processing_by_uid.get(uid)
        study_dir = base / uid if (DICOM_UID_RE.fullmatch(uid) and len(uid) <= 64) else None

        ai_data = read_json(study_dir / "ai_result.json") if study_dir else None
        review_data = (read_json(study_dir / "review.json") if study_dir else None) or {}
        findings = ai_data.get("findings", []) if isinstance(ai_data, dict) and isinstance(ai_data.get("findings"), list) else []

        current_step = None
        if proc:
            status = "PROCESSING"
            orthanc_id = proc.get("orthanc_id") or (ev.get("orthanc_id") if ev else None) or o_info.get("orthanc_id")
            seconds = None
            step_seconds = proc.get("step_seconds") if isinstance(proc.get("step_seconds"), dict) else {}
            reason = None
            model = str(ev.get("model") or "") if ev else ""
            is_dummy = bool(ev.get("is_dummy", False)) if ev else False
            updated_at = str(proc.get("updated_at") or "")
            current_step = proc.get("step")
        elif ev:
            status = str(ev.get("status") or "PENDING")
            orthanc_id = ev.get("orthanc_id") or o_info.get("orthanc_id")
            seconds = ev.get("seconds")
            ev_steps = ev.get("step_seconds")
            ai_steps = ai_data.get("step_seconds") if isinstance(ai_data, dict) else None
            step_seconds = ev_steps if isinstance(ev_steps, dict) else (ai_steps if isinstance(ai_steps, dict) else {})
            reason = ev.get("reason")
            model = str(ev.get("model") or "")
            is_dummy = bool(ev.get("is_dummy", False))
            updated_at = str(ev.get("ts") or "")
        else:
            status = "PENDING"
            orthanc_id = o_info.get("orthanc_id")
            seconds = None
            step_seconds = {}
            reason = None
            model = ""
            is_dummy = False
            updated_at = ""

        run_id = (proc or ev or {}).get("run_id") or ""
        # Hai nguồn có thể thay đổi giữa hai lần đọc. Không trộn kết quả khác phiên.
        if status != "COMPLETED" or (ai_data or {}).get("run_id", "") != run_id:
            findings = []
            n_findings = 0
            review_data = {}
        else:
            review_data = {key: value for key, value in review_data.items()
                           if isinstance(value, dict) and value.get("run_id", "") == run_id}
            n_findings = len(findings)
        studies.append({
            "run_id": run_id,
            "study_uid": uid,
            "orthanc_id": orthanc_id,
            "patient_id": o_info.get("patient_id") or "",
            "status": status,
            "current_step": current_step,
            "n_findings": n_findings,
            "seconds": seconds,
            "step_seconds": step_seconds,
            "findings": findings,
            "review": review_data,
            "reason": reason,
            "model": model,
            "is_dummy": is_dummy,
            "updated_at": updated_at,
            "ohif_url": _ohif_url(uid),
        })

    studies.sort(key=lambda s: (s["updated_at"], s["study_uid"]), reverse=True)
    return {"studies": studies}


@app.post("/api/studies/{orthanc_study_id}/analyze")
def trigger_analysis(orthanc_study_id: str):
    """Chạy lại phân tích thủ công cho một study (FR-INT-005). Ca mới tự động vào qua gateway."""
    if not ORTHANC_ID_RE.fullmatch(orthanc_study_id):
        raise HTTPException(status_code=422, detail="ID study không hợp lệ")
    queue = Path(SHARED_DIR) / ".dispatch"
    queue.mkdir(parents=True, exist_ok=True)
    receipt = queue / f"{orthanc_study_id}.json"
    try:
        with FileLock(receipt.with_suffix(".lock"), timeout=2):
            previous = read_json(receipt)
            active = any(item.get("orthanc_id") == orthanc_study_id
                         for item in _scan_processing_statuses().values())
            if active:
                raise HTTPException(409, "Ca đang được phân tích")
            # Chặn nhấp đúp trong khoảng từ khi gửi đến khi worker ghi status.json.
            if previous.get("task_id") and time.time() - previous.get("sent", 0) < 900:
                finished = any(ev.get("run_id") == previous["task_id"]
                               and ev.get("status") in ("COMPLETED", "SKIPPED", "FAILED")
                               for ev in _read_audit_events())
                if not finished:
                    try:
                        finished = AsyncResult(previous["task_id"], app=celery_client).status in (
                            "FAILURE", "REVOKED", "SUCCESS"
                        )
                    except Exception:
                        pass
                if not finished:
                    return {"task_id": previous["task_id"], "status": "QUEUED"}
            task = celery_client.send_task("analyze_study", args=[orthanc_study_id])
            write_json(receipt, {"task_id": task.id, "sent": time.time()})
            return {"task_id": task.id, "status": "QUEUED"}
    except Timeout as exc:
        raise HTTPException(409, "Đang gửi yêu cầu cho ca này") from exc
    except (OSError, redis.RedisError, OperationalError) as exc:
        raise HTTPException(503, "Hàng đợi hiện không khả dụng") from exc


@app.get("/api/tasks/{task_id}")
def task_status(task_id: str):
    if not TASK_ID_RE.fullmatch(task_id):
        raise HTTPException(status_code=422, detail="ID tác vụ không hợp lệ")
    try:
        task = AsyncResult(task_id, app=celery_client)
        result = task.result
        status = task.status
    except (redis.RedisError, OperationalError, OSError) as exc:
        raise HTTPException(503, "Không thể lấy tiến độ từ hàng đợi") from exc
    if isinstance(result, Exception):
        result = {"error": str(result)}
    return {"task_id": task_id, "status": status, "result": result}


@app.get("/api/system/status")
def system_status():
    """Trạng thái công tắc AI toàn hệ thống (lungassist:enabled) và kết nối Redis/Orthanc."""
    redis_ok = True
    enabled = None
    try:
        enabled = _with_redis(_read_enabled)
    except Exception:
        redis_ok = False
    try:
        auth = (ORTHANC_USER, ORTHANC_PASSWORD) if ORTHANC_USER else None
        with requests.get(f"{ORTHANC_URL.rstrip('/')}/system", auth=auth, timeout=3) as response:
            orthanc_ok = response.ok
    except requests.RequestException:
        orthanc_ok = False
    status = {"enabled": enabled, "redis_ok": redis_ok, "orthanc_ok": orthanc_ok}
    if os.getenv("LUNGASSIST_DEMO") == "1":
        status["simulated"] = True
    return status


@app.post("/api/system/toggle")
def system_toggle(payload: Optional[ToggleRequest] = Body(default=None)):
    """Bật/tắt công tắc phân tích AI toàn hệ thống (lungassist:enabled trên Redis)."""
    def _apply(r) -> bool:
        target = payload.enabled if (payload is not None and payload.enabled is not None) else (not _read_enabled(r))
        r.set(KILL_SWITCH_KEY, "1" if target else "0")
        return target

    try:
        enabled = _with_redis(_apply)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Không kết nối được Redis") from exc
    return {"enabled": enabled}


@app.get("/api/audit")
def get_audit(limit: int = Query(default=100, ge=1, le=500)):
    """Đọc lịch sử log từ shared_data/audit/audit.jsonl kèm thống kê tốc độ xử lý."""
    events = _read_audit_events()
    by_status: dict[str, int] = {}
    durations: list[float] = []
    steps: dict[str, list[float]] = {}
    for ev in events:
        st = str(ev.get("status") or "UNKNOWN")
        by_status[st] = by_status.get(st, 0) + 1
        if st == "COMPLETED" and isinstance(ev.get("step_seconds"), dict):
            for key, value in ev["step_seconds"].items():
                if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                    steps.setdefault(key, []).append(value)
        sec = ev.get("seconds")
        if st != "REVIEWED" and isinstance(sec, (int, float)) and not isinstance(sec, bool) and math.isfinite(sec):
            durations.append(float(sec))

    stats = {
        "step_avg_seconds": {k: round(sum(v) / len(v), 3) for k, v in steps.items()},
        "total_events": len(events),
        "by_status": by_status,
        "avg_seconds": round(sum(durations) / len(durations), 2) if durations else None,
        "min_seconds": round(min(durations), 2) if durations else None,
        "max_seconds": round(max(durations), 2) if durations else None,
    }
    return {"events": list(reversed(events))[:limit], "stats": stats}


@app.post("/api/studies/{study_uid}/review")
def review_finding(study_uid: str, payload: ReviewRequest):
    """Lưu quyết định Xác nhận / Bác bỏ nốt của bác sĩ (review.json + ghi thêm audit)."""
    if not DICOM_UID_RE.fullmatch(study_uid) or len(study_uid) > 64:
        raise HTTPException(status_code=422, detail="StudyInstanceUID không hợp lệ")

    study_dir = Path(SHARED_DIR) / study_uid
    if not study_dir.is_dir():
        raise HTTPException(404, "Không tìm thấy ca")
    try:
        with study_lock(study_dir).acquire(timeout=0):
            return _save_review(study_dir, study_uid, payload)
    except Timeout as exc:
        raise HTTPException(409, "Ca đang được cập nhật, vui lòng tải lại") from exc


def _save_review(study_dir: Path, study_uid: str, payload: ReviewRequest):
    result = read_json(study_dir / "ai_result.json")
    run_id = result.get("run_id", "")
    latest = next((e for e in reversed(_read_audit_events())
                   if e.get("study_uid") == study_uid and e.get("status") != "REVIEWED"), {})
    if ((study_dir / "status.json").exists() or latest.get("status") != "COMPLETED"
            or latest.get("run_id", "") != run_id or result.get("status") != "COMPLETED"
            or (payload.run_id or "") != run_id):
        raise HTTPException(409, "Kết quả đã thay đổi. Hãy tải lại ca trước khi duyệt.")
    if not any(isinstance(f, dict) and f.get("id") == payload.finding_id
               for f in (result.get("findings") or [])):
        raise HTTPException(404, "Không tìm thấy nốt trong kết quả hiện tại")
    review_path = study_dir / "review.json"
    reviews = read_json(review_path)
    entry = {
        "run_id": run_id,
        "finding_id": payload.finding_id,
        "decision": payload.decision,
        "note": payload.note.strip(),
        "reviewed_at": _now_iso(),
    }
    reviews[str(payload.finding_id)] = entry
    write_json(review_path, reviews)
    _append_audit_event({"study_uid": study_uid, "status": "REVIEWED", **entry})
    return {"study_uid": study_uid, "review": reviews}
