# Milestone 1 (Phase 3): Real Worklist, 6 Backend APIs & Synthetic Seed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect LungAssist Dashboard to live Backend APIs (`:8000`) backed by `shared_data`, `Redis`, and `Orthanc`, add doctor nodule review & AI Kill Switch controls, and provide a synthetic DICOM seed script for full end-to-end verification.

**Architecture:** `backend/main.py` mounts `./shared_data:/shared_data` and aggregates `audit/audit.jsonl`, `<study_uid>/ai_result.json`, `<study_uid>/review.json`, Redis (`lungassist:enabled`), and Orthanc `/studies?expand` without introducing a new database. The vanilla JS Dashboard defaults to `http://localhost:8000` with `?mock=1` opt-in, and `tests/seed_synthetic.py` reuses `tests/synth_ct.py` to seed 3 realistic CT test cases.

**Tech Stack:** Python 3.12+/3.13, FastAPI, Pydantic, Redis, Celery, Requests, Vanilla ES Modules (Dashboard), Pytest + FakeOrthanc + fakeredis.

**Spec:** `docs/superpowers/specs/2026-12-10-milestone1-real-worklist-design.md`

## Global Constraints
- No new database service (no Postgres/SQLite); reuse `shared_data`, `Redis`, and `Orthanc`.
- Keep `POST /api/studies/{orthanc_study_id}/analyze` and `GET /api/tasks/{task_id}` backwards-compatible.
- Validate `study_uid` with DICOM UID regex `^[0-9]+(\.[0-9]+)*$` (max 64 chars) to prevent path traversal.
- Kill Switch Redis key MUST be `lungassist:enabled` (matching `ai_worker/pipeline/control.py`).
- All verification uses `C:\Users\LEGION\miniconda3\python.exe` with strict `ResourceWarning` checks and `node --check` for JS.

## Review Focus
- `REVIEWED` entries appended to `audit.jsonl` must NEVER overwrite a study's pipeline status (`COMPLETED`/`SKIPPED`/`FAILED`) in `GET /api/studies`.
- Malformed or blank lines in `audit.jsonl`, or missing/corrupted `ai_result.json` / `review.json`, must be skipped gracefully without crashing `GET /api/studies` or `GET /api/audit`.
- Orthanc being unreachable or returning HTTP 5xx must not fail `GET /api/studies` (graceful fallback with empty Orthanc metadata) or `GET /api/system/status` (`orthanc_ok: false`).
- Path traversal attempts in `POST /api/studies/{study_uid}/review` (e.g., `../etc`, non-UID characters, > 64 chars) must return HTTP 422/404 and write nothing to disk.
- Dashboard `?mock=1` mode must disable/hide write actions (Kill Switch toggle, Xác nhận/Bác bỏ, Phân tích lại) while still displaying mock studies cleanly.

---

### Task 1: Backend 6 API Endpoints & Docker Config

**Files:**
- Modify: `backend/main.py`
- Modify: `backend/requirements.txt`
- Modify: `docker-compose.yml`
- Modify: `tests/fake_orthanc.py` (add `GET /studies?expand`)
- Test: `tests/test_gateway_backend.py`

**Interfaces:**
- Produces HTTP endpoints on `backend.app`:
  - `GET /api/studies` -> `{"studies": list[dict]}`
  - `POST /api/studies/{orthanc_study_id}/analyze` -> `{"task_id": str, "status": "QUEUED"}`
  - `GET /api/tasks/{task_id}` -> `{"task_id": str, "status": str, "result": Any}`
  - `GET /api/system/status` -> `{"enabled": bool, "redis_ok": bool, "orthanc_ok": bool}`
  - `POST /api/system/toggle` (body optional `{"enabled": bool | None}`) -> `{"enabled": bool}`
  - `GET /api/audit?limit=100` -> `{"events": list[dict], "stats": {"total_events": int, "by_status": dict, "avg_seconds": float | None, "min_seconds": float | None, "max_seconds": float | None}}`
  - `POST /api/studies/{study_uid}/review` (body `{"finding_id": int, "decision": "CONFIRMED"|"REJECTED", "note": str = ""}`) -> `{"study_uid": str, "review": dict}`

- [ ] **Step 1: Add `GET /studies?expand` to `tests/fake_orthanc.py`**
  Return list of `{"ID": oid, "MainDicomTags": {"StudyInstanceUID": uid}, "PatientMainDicomTags": {"PatientID": pid}}` deduplicated by study.
- [ ] **Step 2: Write unit tests in `tests/test_gateway_backend.py`**
  Cover all 6 endpoints + Review Focus edge cases (Orthanc fallback, malformed audit line, `REVIEWED` not overwriting `COMPLETED`, invalid `study_uid` rejected with 422, Redis toggle explicit & implicit).
- [ ] **Step 3: Implement endpoints in `backend/main.py`, add `requests` to `backend/requirements.txt`, and mount `./shared_data:/shared_data` + env vars in `docker-compose.yml`**
  Use injectable helper `_get_redis()` (closing connection when created per-call or using a clean client factory) and `_fetch_orthanc_studies()` with short timeout (`timeout=3`) and exception catch.
- [ ] **Step 4: Run pytest on `tests/test_gateway_backend.py`**
  Run: `& "C:\Users\LEGION\miniconda3\python.exe" -m pytest -v -W error::ResourceWarning tests/test_gateway_backend.py`
  Expected: all tests PASS with 0 ResourceWarnings.

---

### Task 2: Connect Dashboard to Live API (`?mock=1` Opt-in + Doctor Controls)

**Files:**
- Modify: `dashboard/config.js`
- Modify: `dashboard/index.html`
- Modify: `dashboard/dashboard.js`
- Modify: `dashboard/dashboard.css`

**Interfaces:**
- Consumes: `GET /api/studies`, `GET /api/system/status`, `POST /api/system/toggle`, `POST /api/studies/{orthanc_id}/analyze`, `GET /api/tasks/{task_id}`, `POST /api/studies/{study_uid}/review`.
- Exports from `dashboard/config.js`: `apiBase`, `studiesEndpoint`, `isMock`.

- [ ] **Step 1: Update `dashboard/config.js`**
  Detect `new URLSearchParams(location.search).get("mock") === "1"`. Default `apiBase = "http://localhost:8000"` and `studiesEndpoint = apiBase + "/api/studies"`; in mock mode `studiesEndpoint = "./studies.mock.json"`.
- [ ] **Step 2: Update `dashboard/index.html` & `dashboard/dashboard.css`**
  Add header AI Kill Switch toggle button (`#ai-toggle`) + refresh button (`#refresh`), add styles for nodule findings table inside expanded `<details>`, confirm/reject active badges, and re-analyze button.
- [ ] **Step 3: Update `dashboard/dashboard.js`**
  - Load system status (`GET /api/system/status`) and bind `#ai-toggle` (`POST /api/system/toggle`) in live mode.
  - Render per-study expanded details: UID, reason, processing seconds, and findings table (Lát cắt, Đường kính mm, Thể tích mm³, Độ tin cậy %, Xác nhận / Bác bỏ buttons wired to `POST /api/studies/{uid}/review`).
  - Render action cell: `Mở trong OHIF` link + `Phân tích lại` button (wired to `POST /api/studies/{orthanc_id}/analyze` with polling on `GET /api/tasks/{task_id}` until terminal state, then reload).
  - Hide/disable write buttons in `?mock=1` mode.
- [ ] **Step 4: Verify JS syntax**
  Run: `node --check dashboard/config.js; node --check dashboard/dashboard.js`
  Expected: exit code 0, no errors.

---

### Task 3: Synthetic DICOM Seed Script (`tests/seed_synthetic.py`) & Full Verification

**Files:**
- Create: `tests/seed_synthetic.py`
- Modify: `tests/test_gateway_backend.py` (add tests for `seed_synthetic` helpers against `FakeOrthanc` + `TestClient`)

**Interfaces:**
- Consumes: `tests/synth_ct.py` (`make_study`, `to_bytes`), Orthanc `POST /instances`, Backend `POST /api/system/toggle`.
- Produces: `build_seed_cases() -> list[dict]` and `seed_all(orthanc_url, auth, backend_url=None) -> list[dict]`, plus CLI `python tests/seed_synthetic.py`.

- [ ] **Step 1: Implement `tests/seed_synthetic.py`**
  Define 3 synthetic cases:
  1. `SEED-CT-OK`: 40 slices, `slice_thickness=1.5` → expected `COMPLETED`.
  2. `SEED-CT-THICK`: 40 slices, `slice_thickness=5.0` → expected `SKIPPED (SLICE_THICKNESS_EXCEEDED)`.
  3. `SEED-CT-PAUSED`: 40 slices, `slice_thickness=1.5`, temporarily toggles Kill Switch off via `POST /api/system/toggle` (`{"enabled": false}`), uploads to Orthanc, waits or restores Kill Switch (`{"enabled": true}`) in `finally`.
- [ ] **Step 2: Add unit tests for `seed_synthetic.py` in `tests/test_gateway_backend.py`**
  Verify `build_seed_cases()` builds 3 valid DICOM studies with expected patient IDs and slice thicknesses, and `seed_all()` uploads all instances to `FakeOrthanc` cleanly and restores Kill Switch state even on error.
- [ ] **Step 3: Full verification suite**
  Run:
  - `& "C:\Users\LEGION\miniconda3\python.exe" -m compileall -q ai_worker backend gateway tests`
  - `node --check dashboard/config.js; node --check dashboard/dashboard.js; node --check ohif/app-config.js; node --check ohif/sr/report.js`
  - `& "C:\Users\LEGION\miniconda3\python.exe" -m pytest -v -W error::ResourceWarning -W "ignore:unclosed database:ResourceWarning" tests/`
  Expected: 0 syntax errors, all tests PASS.
