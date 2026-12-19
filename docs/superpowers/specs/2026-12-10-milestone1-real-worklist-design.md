# Thiết kế Mốc 1 (Pha 3): Luồng Dữ Liệu Thật, Trạm Làm Việc Bác Sĩ & Dữ Liệu Mẫu 2 Lớp

**Ngày lập:** 2026-12-10  
**Dự án:** LungAssist (`hospital-ct-app`)  
**Phạm vi:** Mốc 1 trong lộ trình 3 mốc (Mốc 1: Luồng dữ liệu thật & Bác sĩ làm thật → Mốc 2: Lõi AI thật & tối ưu tốc độ → Mốc 3: Đóng gói triển khai bệnh viện).

---

## 1. Mục tiêu & Lý do
Biến LungAssist từ giao diện demo tĩnh (`studies.mock.json`) thành một **luồng làm việc thật end-to-end cho bác sĩ**: nhanh, ít thao tác, không cần mở nhiều tab rời rạc, và giữ đúng nguyên tắc lâm sàng *"AI chỉ tham khảo, bác sĩ là người xác nhận cuối cùng"*.

### Mục tiêu cụ thể (Goals)
1. **Hết dữ liệu giả mặc định:** Dashboard mặc định lấy danh sách ca thật từ `backend` (`GET /api/studies`), chỉ chuyển sang mock khi mở `?mock=1`.
2. **Trải nghiệm 1 chạm cho bác sĩ:** Mở từng ca thấy ngay bảng tóm tắt nốt (lát cắt, đường kính mm, thể tích mm³, độ tin cậy), nút **Xác nhận / Bác bỏ** từng nốt (lưu audit), nút **Phân tích lại**, và nút **Mở trong OHIF** để xem phim CT + khoanh vùng SEG.
3. **Điều khiển hệ thống & giám sát không cần CLI:** Bật/tắt công tắc phân tích AI (`Kill Switch`) trực tiếp trên giao diện qua `GET /api/system/status` và `POST /api/system/toggle`, đồng thời theo dõi nhật ký và thống kê tốc độ xử lý qua `GET /api/audit`.
4. **Kiểm chứng đủ trạng thái không cần ảnh bệnh nhân thật:** Có script seed dữ liệu DICOM tổng hợp (`tests/seed_synthetic.py`) tái sử dụng `tests/synth_ct.py` để tạo đủ các kịch bản `COMPLETED`, `SKIPPED (SLICE_THICKNESS_EXCEEDED)`, `SKIPPED (ANALYSIS_DISABLED)` chạy thật qua Orthanc → Gateway → AI Worker → Dashboard → OHIF.

### Ngoài phạm vi Mốc 1 (Non-goals)
- Chưa thay mô hình `dummy-nodule-detector` bằng weights AI thật (thuộc Mốc 2).
- Chưa thêm đăng nhập/JWT hoặc tách secret `.env` cho triển khai bệnh viện (thuộc Mốc 3).
- Không thêm cơ sở dữ liệu mới (Postgres/SQLite); tái sử dụng trực tiếp `shared_data` + `Redis` + `Orthanc` đã có để giữ kiến trúc gọn nhẹ.

---

## 2. Phương án kiến trúc đã chọn (Approaches)
- **Phương án đã chọn — Tổng hợp trực tiếp từ `shared_data` + `Redis` + `Orthanc`:** `backend` mount chung volume `./shared_data:/shared_data` với `ai_worker`, đọc `audit.jsonl`, `ai_result.json`, `review.json` và đối chiếu nhẹ với Orthanc `/studies?expand` (có fallback an toàn nếu Orthanc tạm mất kết nối).
  - *Lý do chọn:* Không thêm dịch vụ DB mới, đồng bộ tức thì với `ai_worker` (một nguồn sự thật duy nhất), dễ test bằng `tmp_path` + `fakeredis` + `FakeOrthanc`.
- **Phương án loại bỏ — Thêm PostgreSQL/SQLite riêng cho `backend`:** Dư thừa hạ tầng cho giai đoạn hiện tại, phát sinh bài toán đồng bộ hai nơi giữa `ai_worker` và `backend`.

---

## 3. Thiết kế chi tiết các thành phần

### 3.1. Backend API ([backend/main.py](file:///c:/lab/hospital-ct-app/backend/main.py))
- **Cấu hình mới (biến môi trường):**
  - `SHARED_DIR` (mặc định `/shared_data`)
  - `ORTHANC_URL`, `ORTHANC_USER`, `ORTHANC_PASSWORD`
  - `OHIF_PUBLIC_URL` (mặc định `http://localhost:3001`)
  - `KILL_SWITCH_KEY` (`lungassist:enabled` — khớp 100% với `ai_worker/pipeline/control.py`)
- **Endpoints (6 nhóm API chốt cho cổng `:8000`):**
  1. `GET /api/studies`:
     - Đọc `audit/audit.jsonl` (lấy sự kiện pipeline mới nhất theo từng `study_uid`, bỏ qua dòng `"status": "REVIEWED"` để không đè trạng thái phân tích), ghép `findings` từ `<study_uid>/ai_result.json` và quyết định bác sĩ từ `<study_uid>/review.json`.
     - Nếu kết nối được Orthanc (`/studies?expand`), bổ sung `patient_id` và các ca mới vào Orthanc chưa có dòng audit (trạng thái `PENDING`).
     - Trả về `{"studies": [...]}` sắp xếp mới nhất lên đầu, mỗi phần tử gồm: `study_uid`, `orthanc_id`, `patient_id`, `status` (`COMPLETED` / `PROCESSING` / `SKIPPED` / `FAILED` / `PENDING`), `n_findings`, `seconds`, `findings`, `review`, `reason`, `model`, `is_dummy`, `updated_at`, `ohif_url`.
  2. `POST /api/studies/{orthanc_study_id}/analyze`:
     - Giữ nguyên endpoint ép chạy lại 1 ca chụp, kiểm tra regex `ORTHANC_ID_RE`, trả `{"task_id": ..., "status": "QUEUED"}`.
  3. `GET /api/tasks/{task_id}`:
     - Giữ nguyên endpoint xem trạng thái/tiến độ thời gian thực của ca đang chạy.
  4. `GET /api/system/status` & `POST /api/system/toggle`:
     - `GET /api/system/status`: đọc cờ `lungassist:enabled` trên Redis (mặc định `True` nếu chưa set) kèm kiểm tra nhanh `redis_ok`, `orthanc_ok`.
     - `POST /api/system/toggle`: nhận body tùy chọn `{"enabled": bool | null}` — đặt tường minh nếu có `enabled`, hoặc đảo trạng thái hiện tại nếu bỏ trống; trả `{"enabled": bool}`.
  5. `GET /api/audit`:
     - Đọc lịch sử log từ `shared_data/audit/audit.jsonl` (mới nhất lên đầu, hỗ trợ `?limit=100`) và trả kèm thống kê tốc độ xử lý (`total_events`, `by_status`, `avg_seconds`, `min_seconds`, `max_seconds`).
  6. `POST /api/studies/{study_uid}/review`:
     - Validate `study_uid` bằng regex DICOM UID (`^[0-9]+(\.[0-9]+)*$`, tối đa 64 ký tự) để chặn path traversal.
     - Payload: `{"finding_id": int, "decision": "CONFIRMED" | "REJECTED", "note": str = ""}`.
     - Lưu vào `SHARED_DIR/<study_uid>/review.json` và ghi thêm 1 dòng audit (`"status": "REVIEWED"`) vào `audit.jsonl` để đảm bảo truy vết bất biến.
  - CORS giữ `allow_methods=["GET", "POST"]`, `allow_headers=["*"]`.

### 3.2. Hạ tầng Docker ([docker-compose.yml](file:///c:/lab/hospital-ct-app/docker-compose.yml) & [backend/requirements.txt](file:///c:/lab/hospital-ct-app/backend/requirements.txt))
- Mount `./shared_data:/shared_data` vào service `backend`, truyền thêm `SHARED_DIR`, `ORTHANC_URL`, `ORTHANC_USER`, `ORTHANC_PASSWORD`, `OHIF_PUBLIC_URL`.
- Thêm `requests` vào `backend/requirements.txt` (để gọi Orthanc REST khi lấy `patient_id`).

### 3.3. Dashboard ([dashboard/](file:///c:/lab/hospital-ct-app/dashboard/))
- **Chế độ dữ liệu 2 lớp (`dashboard/config.js`):**
  - Mặc định gọi `http://localhost:8000` (`GET /api/studies`).
  - Khi URL có `?mock=1`, tự chuyển sang `./studies.mock.json` và ẩn các nút thao tác ghi (chỉ xem).
- **Trải nghiệm bác sĩ (`dashboard/index.html`, `dashboard/dashboard.js`, `dashboard/dashboard.css`):**
  - Thanh đầu trang có công tắc **AI đang bật / AI đang tắt** (gọi `GET /api/system/status` và `POST /api/system/toggle`) + nút **Làm mới**.
  - Bấm mở rộng mỗi ca hiện gọn: mã UID, lý do (nếu `SKIPPED`/`FAILED`), thời gian xử lý, và **bảng nốt phát hiện** (Lát cắt, Đường kính mm, Thể tích mm³, Độ tin cậy %, kèm 2 nút **Xác nhận** / **Bác bỏ** lưu trực tiếp qua `POST /api/studies/{uid}/review`).
  - Cột thao tác có nút **Mở trong OHIF** (1 chạm) và nút **Phân tích lại** (khi có `orthanc_id`, gọi `POST /api/studies/{orthanc_id}/analyze` và theo dõi `GET /api/tasks/{task_id}`).

### 3.4. Script Seed Dữ Liệu Tổng Hợp (`tests/seed_synthetic.py`)
- Tái sử dụng `make_study()` và `to_bytes()` từ [tests/synth_ct.py](file:///c:/lab/hospital-ct-app/tests/synth_ct.py).
- Đẩy 3 ca CT tổng hợp vào Orthanc đang chạy:
  1. `SEED-CT-OK` (40 lát, 1.5 mm) → đi hết pipeline → `COMPLETED` + mở được SEG/SR trên OHIF.
  2. `SEED-CT-THICK` (40 lát, 5.0 mm) → bị chặn ở `validate()` → `SKIPPED (SLICE_THICKNESS_EXCEEDED)`.
  3. `SEED-CT-PAUSED` (40 lát, 1.5 mm, tạm tắt Kill Switch qua `POST /api/system/toggle`, đẩy ca rồi bật lại) → `SKIPPED (ANALYSIS_DISABLED)` để test nút **Phân tích lại**.

---

## 4. Kế hoạch kiểm thử
- Mở rộng `tests/test_gateway_backend.py` (dùng `TestClient` + `tmp_path` + `fakeredis` + `FakeOrthanc`) kiểm thử đầy đủ:
  - `GET /api/studies` đọc đúng `audit.jsonl` + `ai_result.json` + `review.json` + ghép `patient_id` từ Orthanc + fallback khi Orthanc lỗi + không bị dòng `REVIEWED` ghi đè trạng thái `COMPLETED`.
  - `GET /api/system/status` & `POST /api/system/toggle` đọc và bật/tắt Kill Switch.
  - `GET /api/audit` đọc log và tính đúng thống kê tốc độ xử lý.
  - `POST /api/studies/{uid}/review` chặn UID sai định dạng, lưu đúng `review.json` và ghi thêm dòng audit.
  - Helper dựng dữ liệu & đẩy seed của `tests/seed_synthetic.py`.
- Kiểm tra cú pháp JS (`node --check dashboard/*.js`) và chạy toàn bộ `pytest` không cảnh báo rò rỉ.
