# Giải thích chi tiết từng file và từng hàm trong `hospital-ct-app`

Tài liệu đi kèm gói `hospital-ct-app-upgrade.zip` (34 file, 22 test). Mục tiêu: đọc xong bạn biết **mỗi file để làm gì, mỗi hàm làm gì, ai gọi nó, nó gọi ai, khi lỗi thì chuyện gì xảy ra, và muốn đổi một hành vi thì sửa ở đâu**.

## Mục lục

1. Bức tranh tổng thể (5 dịch vụ, sơ đồ, hành trình một ca, bản đồ 34 file)
2. Hạ tầng và cấu hình: `docker-compose.yml`, Dockerfile, `requirements.txt`, `.gitignore`
3. Đường ống xử lý (`ai_worker/pipeline/`): `config`, `schema`, `series`, `validate`, `predict`
4. Đầu ra và điều phối: `dicom_out`, `pacs`, `control`, `audit`, `runner`, `tasks`
5. `gateway/gateway.py` và `backend/main.py`
6. Bộ test (harness): từng file, từng test
7. Những hành vi cần biết (kể cả điểm yếu hiện có)
8. Muốn đổi X thì sửa ở đâu
9. Bảng file với yêu cầu SRS
10. Thuật ngữ

**Cách đọc.** Mỗi file có: vai trò, ai gọi nó và nó gọi gì, rồi từng hàm/lớp với mục đích, tham số, giá trị trả về, cách hoạt động theo từng bước, và lưu ý. Mũi tên → nghĩa là "gọi" hoặc "dẫn tới".

---

## 1. Bức tranh tổng thể

### 1.1 Năm dịch vụ chạy trong Docker

| Dịch vụ | Làm gì | Nói chuyện với ai |
|---|---|---|
| `orthanc` | PACS thử: nhận ảnh, lưu ảnh, có giao diện web và DICOMweb | Máy chụp hoặc script gửi ảnh vào; gateway và worker gọi REST |
| `redis` | Hàng đợi công việc (broker), nơi lưu kết quả task, khoá chống trùng, công tắc tắt/bật | gateway, ai_worker, backend |
| `gateway` | Theo dõi Orthanc, thấy ca mới "ổn định" thì đẩy vào hàng đợi | Orthanc (đọc), Redis (ghi) |
| `ai_worker` | Lấy ca từ hàng đợi, tải ảnh, kiểm tra, chạy mô hình, tạo SEG/SR, gửi về Orthanc | Redis, Orthanc, ổ đĩa `shared_data` |
| `backend` | API quản trị: chạy lại thủ công một ca, xem tiến độ. **Không** dành cho bác sĩ đọc phim | Redis |

Bác sĩ **không** dùng dịch vụ nào trong số này trực tiếp. Bác sĩ mở viewer của PACS và thấy sẵn các series kết quả.

### 1.2 Sơ đồ

```
Máy chụp / script ──ảnh──► Orthanc ──(study ổn định)──► gateway ──task──► Redis ──► ai_worker
                              ▲                                                       │
                              │            tải study → kiểm tra → predict() → tạo SEG + SR
                              └───────────── SEG + SR (series mới, cùng study) ◄──────┘
                              │
                          viewer ──► bác sĩ đọc phim

Quản trị: backend (API) · shared_data/audit/audit.jsonl (nhật ký) · Redis key lungassist:enabled (công tắc)
```

### 1.3 Hành trình một ca từ đầu đến cuối

| # | Chuyện gì xảy ra | Hàm/file chịu trách nhiệm |
|---|---|---|
| 1 | Ảnh CT của một study được gửi vào Orthanc (cổng 4242 hoặc REST `POST /instances`) | Máy chụp, hoặc `upload()` trong `tests/e2e_orthanc.py` |
| 2 | Sau 10 giây không có ảnh mới (`ORTHANC__STABLE_AGE`), Orthanc ghi một sự kiện `StableStudy` vào "nhật ký thay đổi" của nó | Orthanc |
| 3 | Gateway cứ mỗi 3 giây hỏi Orthanc "có thay đổi gì mới không", bắt đầu từ số thứ tự đã nhớ | `gateway.main()` → `poll_once()` |
| 4 | Thấy `StableStudy` thì lấy StudyInstanceUID, thử đặt khoá `lungassist:seen:<uid>` trong Redis; **chỉ lần đầu đặt được** thì mới gửi task `analyze_study` | `gateway.dispatch()` |
| 5 | Worker nhận task, tạo kết nối Orthanc và chạy đường ống | `tasks.analyze_study()` → `runner.run_pipeline()` |
| 6 | Kiểm tra UID hợp lệ → kiểm tra công tắc → tải study (zip) → đọc DICOM → chọn series CT | `runner.run_pipeline()`, `pacs.download_study()`, `series.read_dicom_dir()`, `series.select_ct_series()` |
| 7 | Kiểm tra điều kiện đầu vào. Không đạt thì dừng, không gửi gì | `validate.validate()` |
| 8 | Chạy mô hình, ra danh sách nốt và mặt nạ | `predict.predict()` (hiện là mô hình giả) |
| 9 | Tạo file DICOM SEG và SR | `dicom_out.write_outputs()` |
| 10 | Gửi từng file về Orthanc | `pacs.upload_instance()` |
| 11 | Ghi nhật ký; xoá ảnh tạm | `audit.log()`, khối `finally` trong `run_pipeline()` |
| 12 | Orthanc nhận SEG và SR nên lại báo `StableStudy` lần nữa; gateway thấy khoá đã có nên **bỏ qua** (chặn vòng lặp vô tận) | `gateway.dispatch()` |
| 13 | Bác sĩ mở study trong viewer thấy 3 series: CT gốc, SEG, SR | Viewer |

### 1.4 Bản đồ 34 file

| File | Loại | Vai trò một dòng | Có test? |
|---|---|---|---|
| `docker-compose.yml` | Hạ tầng | Khai báo và nối 5 dịch vụ | e2e (chạy tay) |
| `.gitignore` | Hạ tầng | Không đưa file rác và dữ liệu vào git | không |
| `shared_data/.gitkeep` | Hạ tầng | Giữ thư mục rỗng trong git | không |
| `ai_worker/Dockerfile`, `requirements.txt` | Hạ tầng | Đóng gói worker | không |
| `ai_worker/tasks.py` | Điều phối | Định nghĩa task Celery `analyze_study` | `test_celery_task.py` |
| `ai_worker/pipeline/__init__.py` | Hạ tầng | File rỗng, biến thư mục thành package Python | không |
| `ai_worker/pipeline/config.py` | Cấu hình | Đọc biến môi trường | gián tiếp |
| `ai_worker/pipeline/schema.py` | Hợp đồng | Định nghĩa dạng dữ liệu kết quả | gián tiếp |
| `ai_worker/pipeline/series.py` | Xử lý | Đọc DICOM, chọn series CT, đổi toạ độ | gián tiếp |
| `ai_worker/pipeline/validate.py` | Xử lý | Kiểm tra điều kiện đầu vào | `test_validate.py` |
| `ai_worker/pipeline/predict.py` | **Điểm chèn mô hình** | Mô hình giả; S và Q thay | `test_model_contract.py` |
| `ai_worker/pipeline/dicom_out.py` | Đầu ra | Tạo DICOM SEG và SR | `test_dicom_out.py` |
| `ai_worker/pipeline/pacs.py` | Giao tiếp | Gọi Orthanc REST | `test_pipeline_http.py` |
| `ai_worker/pipeline/control.py` | Điều khiển | Công tắc tắt/bật | `test_gateway_backend.py` |
| `ai_worker/pipeline/audit.py` | Truy vết | Ghi nhật ký mỗi study | `test_pipeline_http.py` |
| `ai_worker/pipeline/runner.py` | **Trung tâm** | Đường ống từ đầu đến cuối | `test_pipeline_http.py` |
| `gateway/Dockerfile`, `requirements.txt` | Hạ tầng | Đóng gói gateway | không |
| `gateway/gateway.py` | Điều phối | Phát hiện ca mới, chống trùng | `test_gateway_backend.py` |
| `backend/Dockerfile`, `requirements.txt` | Hạ tầng | Đóng gói backend | không |
| `backend/main.py` | API quản trị | Chạy lại thủ công, xem tiến độ | `test_gateway_backend.py` |
| `tests/requirements.txt` | Test | Thư viện cho test | không |
| `tests/conftest.py` | Test | Cấu hình dùng chung cho mọi test | không |
| `tests/synth_ct.py` | Test | Tạo ca CT tổng hợp | được dùng ở hầu hết test |
| `tests/fake_orthanc.py` | Test | Orthanc giả trong bộ nhớ | `test_pipeline_http.py`, `test_gateway_backend.py`, `test_celery_task.py` |
| `tests/test_*.py` (6 file) | Test | 22 test tự động | chính chúng |
| `tests/e2e_orthanc.py` | Test | Kiểm thử đầu-cuối với Orthanc thật (chạy tay) | không |

---

## 2. Hạ tầng và cấu hình

### 2.1 `docker-compose.yml`

**Vai trò:** mô tả cả hệ thống: dịch vụ nào, dùng image nào, cổng nào, biến môi trường nào, thư mục nào được chia sẻ. Một lệnh `docker compose up -d --build` dựng tất cả.

**Dịch vụ `orthanc`**

| Mục | Giá trị | Ý nghĩa |
|---|---|---|
| `image` | `orthancteam/orthanc` | Image Orthanc do nhóm Orthanc duy trì |
| `ports` | `8042:8042`, `4242:4242` | 8042 là giao diện web, REST và DICOMweb; 4242 là cổng giao thức DICOM để máy chụp gửi ảnh |
| `ORTHANC__NAME` | `LungAssist-Test-PACS` | Tên hiển thị của PACS thử |
| `ORTHANC__REGISTERED_USERS` | `{"demo": "demo"}` | Tài khoản đăng nhập. Bật thiết lập này đồng nghĩa với việc **bật yêu cầu đăng nhập**. Chỉ để dev |
| `ORTHANC__STABLE_AGE` | `"10"` | Một study được coi là "ổn định" sau 10 giây không có ảnh mới. Đây là điều kiện để Orthanc sinh sự kiện `StableStudy` mà gateway chờ. Mặc định của Orthanc dài hơn (60 giây) nên đặt 10 cho nhanh khi thử |
| `DICOM_WEB_PLUGIN_ENABLED` | `"true"` | Bật DICOMweb ở đường dẫn `/dicom-web/` |
| `STONE_WEB_VIEWER_PLUGIN_ENABLED` | `"true"` | Bật viewer Stone có sẵn |
| `volumes` | `orthanc-data:/var/lib/orthanc/db` | Lưu cơ sở dữ liệu của Orthanc để tắt máy bật lại không mất ảnh |
| `restart` | `unless-stopped` | Tự khởi động lại khi lỗi hoặc khi máy khởi động lại |

**Dịch vụ `redis`:** `redis:7-alpine`, **không có `ports`**. Chỉ các dịch vụ trong cùng compose gọi được. Nếu từ máy bạn cần dùng `redis-cli`, dùng `docker compose exec redis redis-cli ...`.

**Dịch vụ `gateway`:** build từ `./gateway`. Biến môi trường: `REDIS_URL`, `ORTHANC_URL`, `ORTHANC_USER`, `ORTHANC_PASSWORD`. Biến `POLL_SECONDS` không khai báo nên dùng mặc định 3 giây. `depends_on: redis, orthanc` chỉ bảo đảm **thứ tự khởi động**, không bảo đảm dịch vụ kia đã sẵn sàng; vì vậy gateway tự chờ Orthanc trong `main()`.

**Dịch vụ `ai_worker`:** build từ `./ai_worker`. Ngoài các biến kết nối, có `SHARED_DIR=/shared_data`, `MAX_SLICE_THICKNESS_MM=2.5`, `MIN_SLICES=30`. Biến `CLEANUP_DICOM` không khai báo nên dùng mặc định `true`. Volume `./shared_data:/shared_data` nối thư mục trên máy bạn vào trong container: ảnh tạm, `ai_result.json` và `audit/audit.jsonl` nằm ở đó.

**Dịch vụ `backend`:** build từ `./backend`, mở cổng `8000`, `CORS_ORIGINS=http://localhost:3000` (chỉ trang chạy ở địa chỉ này mới được gọi API từ trình duyệt).

**Volume `orthanc-data`:** volume do Docker quản lý (không phải thư mục trên máy). Muốn xoá sạch dữ liệu Orthanc: `docker compose down -v`.

### 2.2 Ba file `Dockerfile`

Cả ba cùng một khuôn:

```
FROM python:3.12-slim        # nền: Python 3.12 bản gọn
WORKDIR /app                 # làm việc trong /app
COPY requirements.txt .      # chép danh sách thư viện trước
RUN pip install ...          # cài thư viện (bước nặng, Docker nhớ lại nếu requirements không đổi)
COPY . .                     # sau đó mới chép mã nguồn
CMD [...]                    # lệnh chạy khi container khởi động
```

Chép `requirements.txt` trước mã nguồn là để sửa code không làm Docker cài lại thư viện từ đầu.

| Dockerfile | Lệnh chạy | Ý nghĩa |
|---|---|---|
| `ai_worker/Dockerfile` | `celery -A tasks.celery_app worker --loglevel=info --concurrency=1` | Chạy worker Celery; **`--concurrency=1` nghĩa là xử lý đúng một ca tại một thời điểm** (an toàn cho bộ nhớ và GPU sau này) |
| `gateway/Dockerfile` | `python gateway.py` | Chạy vòng lặp theo dõi Orthanc |
| `backend/Dockerfile` | `uvicorn main:app --host 0.0.0.0 --port 8000` | Chạy API; không còn `--reload` |

### 2.3 Các file `requirements.txt` (phiên bản đã ghim đúng bộ đã chạy test)

| File | Thư viện | Dùng để |
|---|---|---|
| `ai_worker` | `celery[redis]` | Nhận task từ hàng đợi Redis; kéo theo thư viện `redis` |
| | `numpy` | Mảng ảnh và phép tính toạ độ |
| | `pydicom` | Đọc và ghi file DICOM |
| | `highdicom` | Tạo DICOM SEG và SR đúng chuẩn |
| | `pydantic` | Định nghĩa và kiểm tra dạng dữ liệu kết quả |
| | `requests` | Gọi REST của Orthanc |
| `gateway` | `celery[redis]` | Gửi task vào hàng đợi; kéo theo `redis` (gateway dùng cả hai) |
| | `requests` | Gọi REST của Orthanc |
| `backend` | `fastapi`, `uvicorn` | Khung API và máy chủ chạy API |
| | `celery[redis]` | Gửi task, đọc trạng thái task |
| `tests` | `pytest` | Chạy test |
| | `fakeredis` | Redis giả trong bộ nhớ để test không cần Redis thật |
| | `httpx` | Thư viện mà `TestClient` của FastAPI cần |

### 2.4 `.gitignore` và `shared_data/.gitkeep`

`.gitignore` bỏ qua: `__pycache__/`, `.pytest_cache/`, `.venv/` và **mọi thứ trong `shared_data/`** trừ `.gitkeep`. Lý do chính: `shared_data/` sẽ chứa nhật ký và kết quả liên quan tới ca bệnh, không nên đưa vào git. `.gitkeep` là file rỗng chỉ để git giữ thư mục `shared_data/` tồn tại.

---

## 3. Đường ống xử lý (`ai_worker/pipeline/`)

### 3.1 `config.py`: cấu hình từ biến môi trường

**Vai trò:** một chỗ duy nhất đọc biến môi trường. Các file khác viết `config.TÊN` thay vì tự đọc. Giá trị được đọc **một lần lúc khởi động** nên đổi biến môi trường thì phải khởi động lại container.

| Biến | Mặc định | Dùng ở đâu | Ý nghĩa |
|---|---|---|---|
| `ORTHANC_URL` | `http://orthanc:8042` | `tasks.py` | Địa chỉ Orthanc (tên dịch vụ trong compose) |
| `ORTHANC_USER`, `ORTHANC_PASSWORD` | `demo`, `demo` | `tasks.py` | Tài khoản đăng nhập Orthanc |
| `SHARED_DIR` | `/shared_data` | `runner.py`, `audit.py` | Thư mục làm việc chung (ảnh tạm, kết quả, nhật ký) |
| `REDIS_URL` | `redis://redis:6379/0` | `tasks.py`, `control.py` | Địa chỉ Redis |
| `MAX_SLICE_THICKNESS_MM` | `2.5` | `validate.py` | Độ dày lát cắt tối đa chấp nhận. **Giả định** (tham số T trong SRS) |
| `MIN_SLICES` | `30` | `validate.py` | Số lát tối thiểu. **Giả định** (tham số S trong SRS) |
| `CLEANUP_DICOM` | `true` | `runner.py` | Có xoá ảnh DICOM tạm sau khi xong không (NFR-SEC-003) |
| `KILL_SWITCH_KEY` | `lungassist:enabled` | `control.py` | Tên khoá Redis làm công tắc. Hằng số, không đổi bằng biến môi trường |

### 3.2 `schema.py`: hợp đồng dữ liệu kết quả

**Vai trò:** định nghĩa "một kết quả phân tích trông như thế nào". Mô hình AI, đường ống, file `ai_result.json` và API đều dùng cùng một dạng này. Dùng `pydantic` nên dữ liệu sai dạng sẽ bị từ chối ngay (ví dụ độ tin cậy ngoài khoảng 0 đến 1).

**`SCHEMA_VERSION = "1.0"`**: số phiên bản của hợp đồng; đổi dạng dữ liệu thì tăng số này để các bên biết.

**Lớp `Finding`** (một nốt phổi)

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `id` | số nguyên | Số nhãn của nốt (1, 2, 3...). Trùng với giá trị trong mặt nạ và với số segment của SEG |
| `center_patient_mm` | 3 số thực | Tâm nốt theo **toạ độ bệnh nhân DICOM (hệ LPS), đơn vị mm** |
| `slice_index` | số nguyên | Chỉ số lát chứa tâm nốt (0 là lát đầu sau khi sắp xếp). Chỉ để tham khảo |
| `diameter_mm` | số thực | Đường kính, mm |
| `volume_mm3` | số thực hoặc rỗng | Thể tích, mm³ |
| `nodule_type` | một trong `solid`, `part_solid`, `ground_glass`, `unknown` | Loại nốt (đặc, bán đặc, kính mờ, chưa rõ) |
| `confidence` | số thực 0 đến 1 | Độ tin cậy của mô hình; ngoài khoảng sẽ bị từ chối |

**Lớp `AnalysisResult`** (kết quả cả một ca)

| Trường | Ý nghĩa |
|---|---|
| `schema_version` | Phiên bản hợp đồng |
| `study_instance_uid` | Mã định danh DICOM của ca |
| `status` | `COMPLETED` (xong), `SKIPPED` (bị bỏ qua, nguyên nhân ở `skip_reason`), `FAILED` (lỗi) |
| `skip_reason` | Với `SKIPPED`: mã lý do, ví dụ `SLICE_THICKNESS_EXCEEDED` hoặc `ANALYSIS_DISABLED`. Với `FAILED`: thông báo lỗi (cắt tối đa 300 ký tự). Một trường dùng cho cả hai mục đích |
| `model_name`, `model_version` | Mô hình nào đã tạo kết quả (để truy vết) |
| `is_dummy` | `True` nếu là mô hình giả. Tránh nhầm kết quả giả với kết quả thật |
| `for_reference_only` | Mặc định `True`: chỉ để tham khảo, chưa được bác sĩ xác nhận (FR-OUT-006) |
| `findings` | Danh sách `Finding` |
| `processed_at` | Thời điểm bắt đầu xử lý (ISO 8601, UTC) |
| `processing_seconds` | Tổng thời gian xử lý, giây |

### 3.3 `series.py`: đọc DICOM và hiểu hình học của ảnh

**Vai trò:** biến một thư mục đầy file DICOM thành một đối tượng `Series` đã sắp xếp, có hàm đổi vị trí điểm ảnh sang toạ độ bệnh nhân.

**`read_dicom_dir(directory) -> list`**

- **Mục đích:** đọc mọi file DICOM trong thư mục (kể cả thư mục con).
- **Cách làm:** duyệt tất cả file theo thứ tự tên; thử đọc bằng `pydicom.dcmread`; file không phải DICOM, file hỏng hoặc không đọc được thì **bỏ qua im lặng**; chỉ giữ file có đủ `SOPInstanceUID` và `SeriesInstanceUID`.
- **Trả về:** danh sách `Dataset` của pydicom (đã đọc cả dữ liệu điểm ảnh, nên tốn bộ nhớ với ca lớn).
- **Ai gọi:** `run_pipeline`.

**Lớp `Series`** (dataclass): đại diện một chuỗi lát cắt CT.

| Trường | Ý nghĩa |
|---|---|
| `datasets` | Các lát đã sắp xếp theo vị trí dọc trục z |
| `study_uid`, `series_uid`, `frame_of_reference_uid` | Các mã định danh DICOM |
| `rows`, `cols` | Số hàng, số cột của mỗi lát |
| `row_spacing` | `PixelSpacing[0]`: khoảng cách (mm) giữa hai **hàng** liền nhau |
| `col_spacing` | `PixelSpacing[1]`: khoảng cách (mm) giữa hai **cột** liền nhau |
| `row_dir` | Hướng (vector đơn vị) mà chỉ số **cột** tăng; lấy từ `ImageOrientationPatient[0:3]` |
| `col_dir` | Hướng mà chỉ số **hàng** tăng; lấy từ `ImageOrientationPatient[3:6]` |
| `normal` | Vector pháp tuyến của mặt phẳng ảnh (tích có hướng của hai hướng trên); chỉ hướng "dọc cơ thể" của các lát |
| `positions` | Mảng `(n, 3)`: vị trí góc của từng lát (`ImagePositionPatient`) |

| Thành phần | Mục đích và cách hoạt động |
|---|---|
| `n_slices` (thuộc tính) | Số lát = số phần tử của `datasets` |
| `slice_spacing` (thuộc tính) | Khoảng cách **trung vị** giữa hai lát liền nhau (mm). Chiếu vị trí các lát lên `normal`, lấy hiệu hai lát liền nhau, lấy trung vị. Dưới 2 lát thì trả 0. Dùng trung vị để một vài lát thiếu không làm lệch kết quả |
| `slice_gaps()` | Trả mảng khoảng cách giữa **từng cặp** lát liền nhau. `validate` dùng để phát hiện lát thiếu |
| `voxel_to_patient(k, r, c)` | Đổi (lát `k`, hàng `r`, cột `c`) sang (x, y, z) mm của bệnh nhân. Công thức: `positions[k] + c × col_spacing × row_dir + r × row_spacing × col_dir`. Ví dụ ảnh thẳng, lát đầu ở (-25, -25, 0), khoảng cách điểm 0,8 mm: ô hàng 25, cột 38 nằm ở x = -25 + 38×0,8 = 5,4 và y = -25 + 25×0,8 = -5 |
| `load_hu()` | Ghép các lát thành khối `(n, hàng, cột)` kiểu số thực, đã nhân `RescaleSlope` và cộng `RescaleIntercept` để ra đơn vị **HU** (độ đậm của mô trong CT). **Hiện chưa có chỗ nào gọi**; dành cho mô hình thật |

**`select_ct_series(datasets) -> Series | None`**

1. Bỏ các ảnh không phải CT (`Modality` khác `CT`). Việc này loại luôn các SEG và SR do hệ thống tự tạo nếu study đã có kết quả cũ.
2. Bỏ ảnh thiếu `ImagePositionPatient`, `ImageOrientationPatient` hoặc `PixelData`.
3. Nhóm theo `SeriesInstanceUID`, **chọn nhóm có nhiều lát nhất** (thường bỏ qua ảnh định vị, scout).
4. Tính hướng và pháp tuyến từ lát đầu tiên, sắp xếp các lát theo vị trí dọc `normal`.
5. Trả `None` nếu không còn nhóm nào.

**Giới hạn:** giả định mọi lát cùng hướng với lát đầu; không hỗ trợ DICOM CT nhiều khung (enhanced multi-frame); thiếu `FrameOfReferenceUID` hoặc `PixelSpacing` sẽ gây lỗi và ca bị đánh dấu `FAILED`.

### 3.4 `validate.py`: kiểm tra điều kiện đầu vào

**Vai trò:** bảo đảm chỉ chạy mô hình trên ảnh đủ điều kiện. Không đạt thì dừng, **không phân tích, không gửi gì về PACS**.

**Lớp `ValidationResult`:** `ok` (đạt hay không), `reasons` (danh sách mã lý do), `stats` (số liệu đã đo: số lát, khoảng cách lát, độ dày ghi trong DICOM). Hiện `stats` chỉ để tham khảo khi test hoặc gỡ lỗi, **chưa được ghi vào nhật ký**.

**`validate(series) -> ValidationResult`**

| Bước | Điều kiện | Mã lý do |
|---|---|---|
| 1 | `series` là `None` (không có series CT nào) | `NO_CT_SERIES` (dừng ngay) |
| 2 | Số lát < `MIN_SLICES` | `TOO_FEW_SLICES` |
| 3 | Độ dày hiệu dụng > `MAX_SLICE_THICKNESS_MM`, với độ dày hiệu dụng = **lớn hơn** giữa khoảng cách lát tính từ vị trí và thẻ `SliceThickness` | `SLICE_THICKNESS_EXCEEDED` |
| 4 | Có ít nhất 3 lát và khoảng cách lớn nhất giữa hai lát > 1,5 lần khoảng cách trung vị | `MISSING_SLICES` |

Có thể có **nhiều mã cùng lúc** (ví dụ lát dày và thiếu lát). Hàm được gọi bởi `run_pipeline`; kết quả `reasons` được nối bằng dấu phẩy vào `skip_reason`.

### 3.5 `predict.py`: điểm chèn mô hình AI

**Vai trò:** nơi **duy nhất** S và Q cần sửa. Hiện là mô hình giả luôn trả hai nốt cố định, để cả đường ống chạy được từ đầu đến cuối trước khi có mô hình thật.

**Hằng số:** `MODEL_NAME = "dummy-nodule-detector"`, `MODEL_VERSION = "0.0.1"`, `IS_DUMMY = True`. Mô hình thật phải đổi cả ba (đặc biệt `IS_DUMMY = False`).

**Lớp `Prediction`** (dataclass): đầu ra của mô hình.

| Trường | Ý nghĩa |
|---|---|
| `findings` | Danh sách `Finding` |
| `label_volume` | Mảng `uint8` hình `(n_lát, hàng, cột)`. 0 là nền; mỗi nốt là một số nhãn trùng với `Finding.id`. Có thể là `None` khi không có nốt |
| `model_name`, `model_version`, `is_dummy` | Lấy từ các hằng số ở trên |

**`_draw_sphere(label, series, center_kji, radius_mm, value)`** (hàm nội bộ): vẽ một khối cầu vào mặt nạ.
Tính khoảng cách từ mọi voxel tới tâm **theo mm** (có tính khoảng cách lát và khoảng cách điểm ảnh), voxel nào trong bán kính thì gán `value`. Nếu hai nốt chồng nhau, nốt vẽ sau ghi đè nốt vẽ trước.

**`predict(series) -> Prediction`** (bản giả)

1. Tạo mặt nạ rỗng cùng kích thước ảnh.
2. Có hai nốt cố định: nốt 1 ở vị trí tương đối (0,35 / 0,40 / 0,60) của (lát / hàng / cột), đường kính 8,4 mm, độ tin cậy 0,92; nốt 2 ở (0,65 / 0,60 / 0,35), đường kính 5,1 mm, độ tin cậy 0,78.
3. Vẽ từng nốt vào mặt nạ bằng `_draw_sphere`.
4. Tâm nốt đổi sang toạ độ bệnh nhân bằng `series.voxel_to_patient`; thể tích tính bằng **số voxel của mặt nạ × thể tích một voxel** (không dùng công thức hình cầu).
5. Trả `Prediction`.

**Điều S và Q phải giữ khi thay mô hình thật:** giữ nguyên tên hàm và chữ ký `predict(series)`; trả đúng kiểu `Prediction`; mỗi nốt có đúng một nhãn trong mặt nạ; đặt `IS_DUMMY = False` cùng tên và phiên bản mô hình thật. `tests/test_model_contract.py` kiểm tra các điều này. Dùng `series.load_hu()` để lấy ảnh HU và `series.voxel_to_patient()` để ra toạ độ.

---

## 4. Đầu ra và điều phối

### 4.1 `dicom_out.py`: tạo file DICOM kết quả

**Vai trò:** biến `Prediction` thành hai loại file DICOM chuẩn để viewer hiển thị: **SEG** (mặt nạ vùng nốt) và **SR** (báo cáo có cấu trúc: đường kính, thể tích từng nốt). **Không bao giờ sửa ảnh gốc**: chỉ tạo file mới với mã định danh mới.

**Hằng số:** `MANUFACTURER = "LungAssist"` (ghi vào file). `SOFTWARE_VERSION` được khai báo nhưng **chưa được dùng**; `import numpy` ở đầu file cũng chưa dùng tới.

**`_label(pred) -> str`:** tạo chuỗi mô tả dùng làm `SeriesDescription`: `"AI <tên mô hình> [DUMMY] - chi de tham khao"`. Viết không dấu để tránh lỗi bộ ký tự ở viewer cũ; chữ "chi de tham khao" là nhãn "chỉ để tham khảo" (FR-OUT-006).

**`build_seg(series, pred)`**

- Nếu không có nốt hoặc `label_volume` là `None` thì trả `None` (không thể có SEG rỗng).
- Mỗi nốt là **một segment** (`SegmentDescription`): số segment = `Finding.id`, nhãn `"Nodule <id>"`, phân loại SNOMED "cấu trúc bất thường về hình thái" và "nốt", loại thuật toán `AUTOMATIC`, kèm tên và phiên bản mô hình, họ thuật toán "trí tuệ nhân tạo".
- Tạo đối tượng `Segmentation` của highdicom: ảnh nguồn là toàn bộ lát CT, mảng điểm ảnh là `label_volume`, kiểu `BINARY`, **mã series mới** (`generate_uid()`), số series 901, mô tả series kết thúc bằng "(SEG)".
- highdicom **chỉ lưu những lát có nốt**, không lưu lát trống (với ảnh test 40 lát, SEG có 8 khung).

**`build_sr(series, pred, seg)`**

- Tạo "người quan sát" là một **thiết bị** (mô hình) với mã định danh ngẫu nhiên.
- **Có nốt:** mỗi nốt thành một nhóm đo thể tích (`VolumetricROIMeasurementsAndQualitativeEvaluations`): mã theo dõi `"Nodule <id>"`, **liên kết tới đúng segment trong SEG**, loại phát hiện "nốt", hai số đo là đường kính (mm) và thể tích (mm³). Gói tất cả vào `MeasurementReport` (mẫu **TID 1500**), lấy nút gốc.
- **Không có nốt:** TID 1500 bắt buộc có số đo nên không dùng được; thay bằng SR văn bản đơn giản gồm một dòng "Không phát hiện nốt phổi..." (không dấu) kèm `_label`. Cách này đáp ứng FR-OUT-009 để bác sĩ biết ca đã được phân tích.
- `evidence` (các đối tượng được tham chiếu) gồm **mọi lát CT** và SEG (nếu có).
- Đóng gói thành `Comprehensive3DSR`, mã series mới, số series 902, mô tả kết thúc bằng "(SR)".
- Mã thủ tục dùng "CT vùng cơ thể không xác định"; chưa có mã CT ngực chuẩn nên cần xác nhận với người hiểu DICOM SR.

**`write_outputs(series, pred, out_dir) -> list[Path]`**

1. Tạo thư mục `out_dir` nếu chưa có.
2. Gọi `build_seg` rồi `build_sr`.
3. Ghi `result_seg.dcm` (nếu có SEG) rồi `result_sr.dcm`.
4. Trả danh sách đường dẫn theo thứ tự **SEG trước, SR sau**. Ca không nốt chỉ trả SR.

**Lưu ý:** đường kính lấy từ mô hình, còn thể tích hiện lấy từ đếm voxel (ở mô hình giả); với mô hình thật nên bảo đảm hai số đo nhất quán với nhau.

### 4.2 `pacs.py`: giao tiếp với Orthanc

**Vai trò:** gom các lời gọi Orthanc của **worker** vào một lớp để sau này thay bằng lớp DICOM/DICOMweb cho PACS thật. (Gateway có phần gọi Orthanc riêng, xem mục 5.1.)

**Lớp `OrthancClient`**

| Hàm | Mục đích | Lời gọi Orthanc | Chi tiết |
|---|---|---|---|
| `__init__(base_url, user, password, timeout=60)` | Tạo máy khách | | Bỏ dấu `/` cuối địa chỉ; dùng một `requests.Session`; chỉ đặt đăng nhập khi có `user`; thời gian chờ mỗi lời gọi 60 giây |
| `_get(path, **kwargs)` | Gọi GET và kiểm tra lỗi | | Lỗi HTTP (401, 404, 500...) được ném thành `requests.HTTPError` |
| `study_uid(orthanc_id)` | Lấy StudyInstanceUID từ ID của Orthanc | `GET /studies/{id}` | Đọc `MainDicomTags.StudyInstanceUID` |
| `download_study(orthanc_id, dest)` | Tải cả study về thư mục | `GET /studies/{id}/archive` | Tải dạng **zip theo luồng** (từng mảng 1 MB) vào `dest/_study.zip`, giải nén, **xoá file zip**. `zipfile` tự loại đường dẫn tuyệt đối và `..` |
| `upload_instance(path)` | Gửi một file DICOM vào PACS | `POST /instances` | Nội dung là file nguyên bản, `Content-Type: application/dicom`; trả JSON gồm `ID` và `Status` (`Success` hoặc `AlreadyStored`) |
| `changes(since, limit=100)` | Đọc nhật ký thay đổi | `GET /changes` | **Hiện chưa có chỗ nào gọi** (gateway tự gọi) |
| `last_change_seq()` | Lấy số thứ tự thay đổi mới nhất | `GET /changes?last` | **Hiện chưa có chỗ nào gọi** |

Ghi chú: **ID của Orthanc** (dạng 5 nhóm 8 ký tự) khác **StudyInstanceUID** của DICOM. Orthanc dùng ID của nó trong đường dẫn REST; DICOM dùng UID làm định danh chuẩn.

### 4.3 `control.py`: công tắc tắt/bật

**`is_enabled(client=None) -> bool`**

- Đọc khoá Redis `lungassist:enabled`.
- **Chưa đặt khoá thì coi là đang bật.** Giá trị `"0"` là tắt; giá trị khác (ví dụ `"1"`) là bật.
- `client` cho phép truyền Redis giả khi test; nếu không truyền thì tạo kết nối từ `REDIS_URL`.
- Tắt: `docker compose exec redis redis-cli set lungassist:enabled 0`. Bật lại: đặt `1`.
- Công tắc chỉ dừng **việc phân tích mới**; PACS và việc đọc phim không bị ảnh hưởng (FR-ADM-005).

### 4.4 `audit.py`: nhật ký truy vết

| Hàm | Mục đích |
|---|---|
| `now_iso()` | Trả thời điểm hiện tại theo UTC, dạng ISO 8601 đến giây |
| `log(event)` | Thêm **một dòng JSON** vào `<SHARED_DIR>/audit/audit.jsonl`; tự tạo thư mục nếu thiếu |

Mỗi dòng gồm `ts` cùng các trường do `run_pipeline` truyền vào: `study_uid`, `orthanc_id`, `status`, `reason`, `model`, `is_dummy`, `n_findings`, `uploaded`, `seconds`. File chỉ được **ghi thêm** nhưng **chưa chống sửa** và chưa có cơ chế xoay vòng file (FR-AUD-002 chưa đạt).

### 4.5 `runner.py`: đường ống chính (đọc kỹ file này)

**`_noop(_step)`:** hàm rỗng, giá trị mặc định cho `progress` khi không cần báo tiến độ.

**`UID_RE`:** biểu thức chỉ chấp nhận UID gồm số và dấu chấm (ví dụ `1.2.840.113619...`).

**`run_pipeline(orthanc_id, client, predict_fn=None, is_enabled_fn=None, progress=_noop) -> AnalysisResult`**

Tham số:
- `orthanc_id`: ID study theo Orthanc.
- `client`: đối tượng `OrthancClient` (hoặc bản giả khi test).
- `predict_fn`, `is_enabled_fn`: để test thay mô hình hoặc công tắc; `None` thì dùng `predict.predict` và `control.is_enabled`. Hàm mặc định được chọn **lúc gọi**, không phải lúc định nghĩa, nên test thay thế được.
- `progress`: hàm nhận một chuỗi mô tả bước đang chạy (worker dùng để cập nhật trạng thái).

Các bước:

| # | Việc | Ghi chú |
|---|---|---|
| 1 | Lấy `uid` từ Orthanc, kiểm tra bằng `UID_RE` và độ dài ≤ 64 | Sai thì ném `ValueError`; chống dùng UID lạ để thoát khỏi thư mục làm việc. **Bước này nằm ngoài khối `try`** |
| 2 | Chuẩn bị: thư mục ca `SHARED_DIR/<uid>`, thư mục ảnh `dicom/`, thư mục kết quả `out/`; tạo `result` ban đầu trạng thái `SKIPPED` | |
| 3 | Công tắc tắt thì `skip_reason = ANALYSIS_DISABLED` và dừng | Chưa tải gì |
| 4 | Tải study, đọc DICOM, chọn series CT | `download_study`, `read_dicom_dir`, `select_ct_series` |
| 5 | `validate`; không đạt thì `skip_reason` là các mã lý do nối bằng dấu phẩy, dừng | Không gửi gì về PACS |
| 6 | **Nhánh dùng lại:** nếu `out/` đã có file `.dcm` **và** có `ai_result.json` (nghĩa là lần chạy trước đã tạo xong nhưng gửi lỗi), đọc lại kết quả cũ và dùng lại file cũ | Giữ nguyên SOPInstanceUID nên Orthanc không nhận trùng |
| 7 | **Nhánh bình thường:** gọi `predict_fn`, tạo SEG/SR, cập nhật `result` thành `COMPLETED`, ghi `ai_result.json` | |
| 8 | Gửi từng file về PACS bằng `upload_instance`, ghi lại ID trả về | |
| 9 | `finally` (luôn chạy): tính thời gian, ghi nhật ký, dọn ảnh tạm | Xem bảng dưới |

**Bảng các kết cục**

| Tình huống | `status` | Dòng nhật ký ghi | Gửi về PACS | Dọn ảnh tạm |
|---|---|---|---|---|
| Công tắc tắt | `SKIPPED` (`ANALYSIS_DISABLED`) | `SKIPPED` | Không | Có (không có gì để dọn) |
| Không đạt điều kiện | `SKIPPED` (mã lý do) | `SKIPPED` | Không | Xoá `dicom/` |
| Thành công | `COMPLETED` | `COMPLETED` | SEG và SR | Xoá `dicom/` và `out/`; **giữ** `ai_result.json` |
| Lỗi mạng hoặc PACS (`RequestException`) | (không trả) | `RETRY` | Có thể một phần | **Không** dọn, để lần thử sau dùng lại |
| Lỗi khác (mô hình lỗi, ảnh hỏng...) | `FAILED` (`skip_reason` là lỗi) | `FAILED` | Không | **Không dọn** (giữ ảnh để điều tra) |
| UID không hợp lệ, hoặc lỗi ngay ở bước 1 | (ngoại lệ) | **không có dòng nào** | Không | Không |

Ghi chú:
- Lỗi mạng được ném tiếp để Celery tự thử lại (xem `tasks.py`). Nhờ nhánh dùng lại ở bước 6, lần thử sau không sinh kết quả trùng.
- `SoftTimeLimitExceeded` (quá 14 phút) là một lớp `Exception` nên rơi vào nhánh `FAILED`.
- `ai_result.json` chỉ được ghi khi `COMPLETED`.
- Thư viện `json` được import nhưng chưa dùng.

### 4.6 `tasks.py`: task Celery

**`celery_app`:** ứng dụng Celery, dùng Redis làm hàng đợi và nơi lưu kết quả. Các thiết lập:

| Thiết lập | Giá trị | Ý nghĩa |
|---|---|---|
| `task_acks_late` | `True` | Chỉ báo "đã nhận xong" **sau khi chạy xong**; worker chết giữa chừng thì ca được giao lại, không mất ca |
| `task_reject_on_worker_lost` | `True` | Kết hợp với dòng trên: tiến trình bị giết (hết bộ nhớ...) thì ca quay lại hàng đợi |
| `worker_prefetch_multiplier` | `1` | Worker chỉ giữ một task tại một thời điểm, không "ôm" trước |
| `task_soft_time_limit` | `840` giây | Quá 14 phút thì ném ngoại lệ mềm vào task (rơi vào `FAILED`) |
| `task_time_limit` | `900` giây | Quá 15 phút thì giết hẳn |
| `result_expires` | `86400` giây | Kết quả task trong Redis hết hạn sau 1 ngày |
| `broker_connection_retry_on_startup` | `True` | Khi khởi động, nếu Redis chưa sẵn sàng thì thử lại thay vì thoát |

**`analyze_study(self, orthanc_study_id) -> dict`** (task tên `analyze_study`)

- Decorator: `bind=True` (nhận `self` để cập nhật trạng thái), `autoretry_for=(requests.RequestException,)` (lỗi mạng/PACS tự thử lại), `retry_backoff=True` và `retry_backoff_max=300` (thời gian chờ giữa các lần thử tăng dần, tối đa 300 giây), `max_retries=3`.
- Cách làm: tạo `OrthancClient` từ `config`; định nghĩa `progress(step)` gọi `self.update_state(state="PROCESSING", meta={"step": step})` để backend thấy đang ở bước nào; gọi `run_pipeline`; trả `model_dump(mode="json")` (đổi sang dạng JSON an toàn, ví dụ bộ ba toạ độ thành danh sách).
- Hết 3 lần thử mà vẫn lỗi mạng thì Celery đánh dấu task `FAILURE`; khi đó nhật ký chỉ có các dòng `RETRY`, không có dòng kết thúc.
- Worker chạy `--concurrency=1` nên **mỗi lúc chỉ một ca**.

---

## 5. `gateway/gateway.py` và `backend/main.py`

### 5.1 `gateway/gateway.py`: phát hiện ca mới và chống trùng

**Vai trò:** cầu nối giữa Orthanc và hàng đợi. Orthanc tự ghi một "nhật ký thay đổi" (mỗi thay đổi có một số thứ tự tăng dần). Gateway cứ hỏi nhật ký đó, thấy sự kiện `StableStudy` (study đã ổn định, không còn ảnh mới) thì đẩy ca vào hàng đợi.

**Hằng số đầu file**

| Tên | Giá trị | Ý nghĩa |
|---|---|---|
| `ORTHANC_URL`, `ORTHANC_USER`, `ORTHANC_PASSWORD`, `REDIS_URL` | từ biến môi trường | Kết nối |
| `POLL_SECONDS` | 3 (đổi được bằng biến môi trường) | Khoảng nghỉ giữa hai lần hỏi khi đã hết thay đổi mới |
| `SEEN_TTL_SECONDS` | 7 ngày | Thời gian nhớ "ca này đã đẩy rồi" |
| `LAST_SEQ_KEY` | `lungassist:last_seq` | Khoá Redis lưu số thứ tự thay đổi đã đọc đến đâu |

**`dispatch(r, celery_app, session, orthanc_id) -> bool`**

1. Hỏi Orthanc `GET /studies/{id}` để lấy StudyInstanceUID.
2. Thử đặt khoá `lungassist:seen:<uid>` trong Redis bằng lệnh `SET ... NX EX` (chỉ đặt được nếu **chưa tồn tại**, tự hết hạn sau 7 ngày). Đây là thao tác nguyên tử nên hai tiến trình không thể cùng "thắng".
3. Đặt được: gửi task `analyze_study` kèm ID Orthanc, ghi log "Đã đẩy study...", trả `True`.
4. Không đặt được (đã có khoá): ghi log "Bỏ qua study...", trả `False`.

Khoá này đảm nhiệm hai việc: **không xử lý trùng** (FR-INT-003) và **chặn vòng lặp**: kết quả AI gửi vào cùng study làm Orthanc báo `StableStudy` lần nữa, nhưng khoá đã có nên bị bỏ qua.

**`poll_once(r, celery_app, session, since) -> (số thứ tự mới, đã hết chưa)`**

1. Gọi `GET /changes?since=<since>&limit=100`.
2. Với mỗi thay đổi có `ChangeType == "StableStudy"` thì gọi `dispatch`. Các loại thay đổi khác (ảnh mới, series mới...) bị bỏ qua.
3. Lưu số thứ tự cuối cùng vào Redis (`lungassist:last_seq`) để khởi động lại không đọc lại từ đầu.
4. Trả `(Last, Done)`. `Done = True` nghĩa là đã đọc hết thay đổi hiện có.

**`main()`**

1. Kết nối Redis, tạo ứng dụng Celery (chỉ để gửi task), tạo phiên HTTP có đăng nhập.
2. **Xác định điểm bắt đầu:** nếu Redis đã nhớ số thứ tự thì dùng nó; nếu chưa (lần chạy đầu tiên) thì hỏi `GET /changes?last` để bắt đầu từ thay đổi **mới nhất**, **không xử lý lại các study cũ**. Nếu Orthanc chưa sẵn sàng thì thử lại mỗi 5 giây.
3. Vòng lặp vô tận: `poll_once`; nếu đã hết thay đổi thì nghỉ `POLL_SECONDS`. Gặp lỗi mạng (`requests.RequestException`) thì ghi cảnh báo, nghỉ 5 giây rồi thử lại **cùng số thứ tự**.

**Lưu ý:** gateway đẩy **mọi** study có sự kiện `StableStudy`, không lọc theo loại ảnh; việc loại ca không phải CT ngực do `validate` ở worker. Gateway dùng `redis` trực tiếp, và gọi REST Orthanc riêng (không dùng `pacs.py`).

### 5.2 `backend/main.py`: API quản trị

**Vai trò:** cửa nhỏ để quản trị chạy lại một ca và xem tiến độ. **Không có xác thực** (chỉ dùng trong môi trường dev). **Không** phục vụ bác sĩ đọc phim.

**Thiết lập đầu file**

- `app`: ứng dụng FastAPI.
- **CORS:** chỉ cho phép các địa chỉ liệt kê trong biến `CORS_ORIGINS` (mặc định `http://localhost:3000`), chỉ cho phương thức GET và POST.
- `celery_client`: Celery chỉ để gửi task và đọc trạng thái.
- `ORTHANC_ID_RE`: chỉ chấp nhận ID Orthanc đúng dạng 5 nhóm 8 ký tự hex cách nhau bằng dấu gạch ngang.

| Endpoint | Làm gì | Trả về |
|---|---|---|
| `GET /api/health` (`health`) | Kiểm tra API còn sống | `{"status": "ok"}` |
| `POST /api/studies/{orthanc_study_id}/analyze` (`trigger_analysis`) | **Chạy lại thủ công** một study (FR-INT-005). ID sai dạng bị từ chối. Đúng dạng thì gửi task `analyze_study` | `{"task_id": ..., "status": "QUEUED"}`; sai ID thì HTTP 422 |
| `GET /api/tasks/{task_id}` (`task_status`) | Xem tiến độ một task | `{"task_id", "status", "result"}` |

`status` của `task_status`: `PENDING` (đang chờ, **hoặc** task_id không tồn tại), `PROCESSING` (đang chạy; `result` có `step` là bước hiện tại), `RETRY`, `SUCCESS` (`result` là kết quả đầy đủ), `FAILURE` (`result` là `{"error": ...}`). **Chạy lại thủ công không đi qua khoá chống trùng**, nên sẽ tạo thêm một bộ SEG/SR mới trong PACS.

---

## 6. Bộ test (harness)

**Cách chạy:** từ thư mục gốc, `pytest tests -q`. Mong đợi: `22 passed`. Không cần Docker, Redis hay Orthanc thật.

**Cách tổ chức:** (1) test đơn vị cho từng khối nhỏ; (2) test tích hợp chạy cả đường ống với **Orthanc giả qua HTTP thật**; (3) test gateway và backend; (4) test task Celery; (5) kiểm thử đầu-cuối với Orthanc thật (chạy tay).

### 6.1 `tests/conftest.py`

- Thêm bốn thư mục (`ai_worker`, `gateway`, `backend`, `tests`) vào đường dẫn import, để test viết `from pipeline import ...`, `import gateway`, `import main`.
- Fixture tự động `shared_dir(tmp_path, monkeypatch)`: mỗi test dùng một thư mục tạm riêng làm `SHARED_DIR`, nên test không đụng tới dữ liệu thật và không ảnh hưởng nhau. Trả về đường dẫn đó để test đọc nhật ký hoặc kiểm tra file.

### 6.2 `tests/synth_ct.py`: ca CT tổng hợp

**`make_study(n_slices=40, thickness=1.5, rows=64, cols=64, pixel_spacing=(0.8, 0.8), study_uid=None, patient_id="SYNTH001")`**
Tạo danh sách `Dataset` của một series CT **giả**: ảnh ngẫu nhiên (số nguyên −900 đến −700, cố định hạt giống nên lặp lại được), mỗi lát có đủ các thẻ DICOM mà đường ống cần (mã study/series/instance, bệnh nhân giả `TEST^SYNTHETIC`, `Modality=CT`, `BodyPartExamined=CHEST`, vị trí `ImagePositionPatient = (−25, −25, k × thickness)`, hướng ảnh thẳng, khoảng cách điểm ảnh, dữ liệu điểm ảnh 16 bit có dấu, `RescaleIntercept=-1024`). Tham số `thickness` vừa là khoảng cách giữa lát vừa là `SliceThickness`. **Không phải ảnh bệnh nhân thật.**

**`to_bytes(ds) -> bytes`:** ghi `Dataset` thành nội dung file DICOM hoàn chỉnh trong bộ nhớ (có phần đầu file chuẩn).

### 6.3 `tests/fake_orthanc.py`: Orthanc giả

Một máy chủ HTTP nhỏ chạy trong một luồng của tiến trình test, trên cổng ngẫu nhiên của `127.0.0.1`, đủ các endpoint mà đường ống dùng.

| Thành phần | Làm gì |
|---|---|
| `__init__` | Tạo kho ảnh `instances` (SOPInstanceUID → nội dung), danh sách `changes`, danh sách `uploaded` (các instance được gửi lên), và núm `fail_posts` |
| `add_study(datasets, to_bytes)` | Nạp một study vào kho và thêm một sự kiện `StableStudy` vào nhật ký thay đổi. Trả về ID kiểu Orthanc |
| `orthanc_id(study_uid)` (hàm tĩnh) | Sinh ID giống dạng của Orthanc (băm SHA-1 của UID, chia 5 nhóm 8 ký tự) |
| `_study_instances(oid)` | Tìm mọi instance thuộc study có ID đó |
| `start()` | Dựng máy chủ và trả địa chỉ. Bên trong có lớp `H` xử lý: `GET /changes` (hỗ trợ `since`, `limit`, `?last`), `GET /studies/{id}`, `GET /studies/{id}/archive` (trả zip), `POST /instances` (lưu ảnh; trả `Success` hoặc `AlreadyStored`; nếu `fail_posts > 0` thì trả lỗi 503 và giảm số đếm) |
| `stop()` | Tắt máy chủ |

**Không giả lập:** đăng nhập (nhận mọi tài khoản), các endpoint series/tìm kiếm, DICOMweb, giao thức DICOM. Nên test này **không chứng minh** được Orthanc thật tương thích; đó là việc của `e2e_orthanc.py`.

### 6.4 Các file test

**`test_validate.py`**: bốn kịch bản bị chặn và một kịch bản qua.

| Test | Kiểm tra | Nếu hỏng nghĩa là |
|---|---|---|
| `test_valid_study_passes` | 40 lát, dày 1,5 mm: hợp lệ, không có lý do | Kiểm tra đầu vào chặn nhầm ca tốt |
| `test_thickness_too_large` | Lát dày 5 mm: có `SLICE_THICKNESS_EXCEEDED` | Ca lát dày lọt qua |
| `test_too_few_slices` | 10 lát: có `TOO_FEW_SLICES` | |
| `test_missing_slices_detected` | Bỏ một lát giữa chừng: có `MISSING_SLICES` | Lát thiếu không bị phát hiện |
| `test_no_ct_series` | Đổi `Modality` sang `MR`: lý do duy nhất là `NO_CT_SERIES` | Ảnh không phải CT vẫn được phân tích |

**`test_model_contract.py`**: hợp đồng mà mô hình thật phải giữ.

| Test | Kiểm tra |
|---|---|
| `test_prediction_contract` | Mặt nạ đúng hình `(n_lát, hàng, cột)`, kiểu `uint8`; tập nhãn trong mặt nạ **đúng bằng** tập `id` của các nốt; độ tin cậy trong 0 đến 1; đường kính dương |
| `test_dummy_flag_and_reference_only` | Kết quả mang `is_dummy=True` và `for_reference_only=True` (FR-OUT-006) |

**`test_dicom_out.py`**: chất lượng file DICOM đầu ra.

| Test | Kiểm tra |
|---|---|
| `test_seg_and_sr_are_new_series_same_study` | SEG và SR cùng StudyInstanceUID, **series mới**, mô tả có "tham khao"; **băm SHA-256 của ảnh gốc trước và sau không đổi** |
| `test_sr_has_measurements_for_each_nodule` | Nội dung SR nhắc tới cả "Nodule 1" và "Nodule 2" |
| `test_no_findings_still_returns_sr` | Không có nốt thì vẫn trả đúng một file `result_sr.dcm` (FR-OUT-009) |
| `test_seg_and_sr_round_trip` | Đọc ngược SEG bằng highdicom: số segment đúng, **số điểm ảnh mỗi nốt khớp với mặt nạ gốc**; SR có mẫu `1500` và đọc lại được không lỗi |

**`test_pipeline_http.py`**: chạy `run_pipeline` thật với `OrthancClient` thật nói chuyện qua HTTP với Orthanc giả. Có fixture `orthanc` (khởi động và tắt máy chủ giả), `_client(fake)` (tạo máy khách trỏ vào máy chủ giả) và `_modalities(fake, uid)` (liệt kê loại ảnh của một study để kiểm tra).

| Test | Kiểm tra | Yêu cầu |
|---|---|---|
| `test_happy_path_returns_seg_and_sr_and_keeps_originals` | Ca hợp lệ: `COMPLETED`, 2 nốt, study có 40 CT + 1 SEG + 1 SR; **ảnh gốc không đổi một byte** | FR-OUT-001, 004 |
| `test_invalid_study_is_not_analyzed` | Lát dày 5 mm: `SKIPPED` kèm lý do; **không gửi gì** về PACS | FR-VAL-002 |
| `test_kill_switch_stops_analysis` | Công tắc tắt: `SKIPPED` với `ANALYSIS_DISABLED`, không gửi gì | FR-ADM-005 |
| `test_model_error_sends_nothing` | Mô hình ném lỗi: `FAILED` kèm thông báo lỗi, không gửi gì | An toàn khi lỗi |
| `test_retry_after_pacs_error_does_not_duplicate_results` | PACS từ chối lần gửi đầu (503): ném `RequestException`; chạy lại thì `COMPLETED` và PACS chỉ có **đúng 1 SEG và 1 SR** | FR-OUT-007 |
| `test_audit_log_written` | Dòng nhật ký cuối có `COMPLETED` và tên mô hình | FR-AUD-001 |
| `test_temporary_images_are_removed_after_success` | Sau khi xong, `dicom/` và `out/` biến mất; `ai_result.json` còn | NFR-SEC-003 |

**`test_gateway_backend.py`**: có lớp `FakeCelery` (chỉ ghi lại các task được gửi).

| Test | Kiểm tra |
|---|---|
| `test_gateway_dispatches_each_study_once` | Gateway đẩy ca đúng 1 lần; sau đó mô phỏng "kết quả AI làm Orthanc báo ổn định lần nữa": **không đẩy lần hai** (chặn vòng lặp). Dùng Orthanc giả và `fakeredis` |
| `test_kill_switch_default_on_and_off` | Chưa đặt khoá là bật; `0` là tắt; `1` là bật |
| `test_backend_rejects_bad_ids_and_accepts_good_ones` | `/api/health` trả ok; ID dạng `../../etc`, và `not-an-id` bị từ chối; ID đúng dạng được nhận và task được gửi đúng một lần |

**`test_celery_task.py`**: `test_celery_task_runs_end_to_end`: chạy task `analyze_study` ở chế độ "eager" (chạy ngay trong tiến trình, kết quả lưu trong bộ nhớ, không cần Redis), nối với Orthanc giả. Kiểm tra kết quả `COMPLETED`, `is_dummy`, có 2 nốt và 2 file được gửi.

### 6.5 `tests/e2e_orthanc.py`: kiểm thử đầu-cuối với Orthanc thật

Chạy tay sau `docker compose up -d --build`. Không phải test của pytest.

| Hàm | Làm gì |
|---|---|
| `upload(session, base, datasets)` | Gửi từng lát vào Orthanc bằng `POST /instances`; trả ID study của Orthanc và băm SHA-256 của từng ảnh đã gửi |
| `modalities(session, base, study_id)` | Liệt kê loại series (`CT`, `SEG`, `SR`) hiện có trong study |
| `wait_for(session, base, study_id, wanted, timeout)` | Cứ 3 giây kiểm tra một lần cho đến khi đủ loại mong muốn hoặc hết thời gian |
| `main()` | Chạy hai kịch bản rồi in kết quả, thoát với mã 0 nếu đạt |

- **Kịch bản A** (study hợp lệ): chờ tối đa `--timeout` (mặc định 120 giây) cho tới khi có `SEG` và `SR`; sau đó tải lại từng ảnh gốc từ Orthanc và so băm với bản đã gửi.
- **Kịch bản B** (lát dày 5 mm): chờ 45 giây rồi kiểm tra **không có** `SEG` hay `SR`.
- Tuỳ chọn dòng lệnh: `--url`, `--user`, `--password`, `--timeout`.

---

## 7. Những hành vi cần biết (kể cả điểm yếu hiện có)

Phần này liệt kê thẳng những chỗ hệ thống **hành xử không như bạn có thể đoán**, hoặc chưa hoàn thiện. Không điểm nào làm hỏng luồng bình thường, nhưng nên biết trước khi demo hoặc đưa vào báo cáo. **Các điểm 2, 4, 5 và 10 đã được xác nhận bằng cách chạy thử trên Orthanc giả.**

### 7.1 Về xử lý ca

| # | Hành vi | Hệ quả | Gợi ý xử lý (chưa làm trong gói này) |
|---|---|---|---|
| 1 | Gateway đặt khoá "đã thấy" **trước khi** worker chạy | Ca bị bỏ qua vì **công tắc tắt**, hoặc ca `FAILED`, sẽ **không tự được xử lý lại** khi bạn bật công tắc hoặc sửa lỗi | Dùng API chạy lại thủ công (mục 5.2); hoặc cho worker xoá khoá khi kết cục là bỏ qua do tắt, hoặc lỗi |
| 2 | `validate` **không kiểm tra vùng chụp** (ngực hay bụng) | Một ca CT vùng khác, miễn có đủ lát mỏng, vẫn được đưa vào mô hình. SRS (FR-VAL-001) yêu cầu kiểm tra vùng chụp | Thêm kiểm tra thẻ `BodyPartExamined` (hoặc phân tích hình ảnh) vào `validate.py`, kèm mã lý do mới |
| 3 | Study có nhiều series CT: chỉ dùng **series có nhiều lát nhất** | Series khác bị bỏ qua, không báo | Ghi vào nhật ký series đã chọn |
| 4 | Ca `FAILED` hoặc đang chờ thử lại **giữ nguyên ảnh DICOM tạm** trên đĩa | Ảnh có thể ở lại `shared_data/<uid>/dicom/` lâu; chưa đạt hoàn toàn NFR-SEC-003 với ca lỗi | Chính sách dọn định kỳ, hoặc xoá sau N ngày |
| 5 | UID lạ, hoặc lỗi ngay ở bước lấy UID, **không ghi nhật ký** | Mất dấu vết một số lỗi | Chuyển bước này vào trong `try` |
| 6 | Hết 3 lần thử lại, nhật ký chỉ có các dòng `RETRY`, **không có dòng kết thúc** | Khó biết ca cuối cùng ra sao nếu chỉ đọc nhật ký | Thêm hàm xử lý khi hết lượt thử |
| 7 | `ai_result.json` chỉ ghi khi `COMPLETED` | Ca bị bỏ qua hoặc lỗi chỉ có dấu vết trong nhật ký và trạng thái task | Ghi cả trường hợp khác |
| 8 | `validate` có `stats` nhưng **không lưu** | Không biết ca bị loại có độ dày bao nhiêu | Ghi `stats` vào nhật ký |
| 9 | Toàn bộ series được đọc vào bộ nhớ (kể cả điểm ảnh) | Ca CT lớn (vài trăm lát) tốn nhiều RAM; chưa thử với ảnh thật | Đọc điểm ảnh khi cần; đo bộ nhớ với ca thật |

### 7.2 Về gateway và hàng đợi

| # | Hành vi | Hệ quả | Gợi ý |
|---|---|---|---|
| 10 | Nếu một sự kiện `StableStudy` trỏ tới study **đã bị xoá khỏi Orthanc**, `dispatch` gặp lỗi 404 | Gateway thử đi thử lại **cùng một lô** thay đổi, **bị kẹt** không đọc tiếp được | Coi 404 là "bỏ qua" và đi tiếp |
| 11 | Khoá "đã thấy" được đặt trước khi `send_task` | Hiếm khi: nếu gửi task thất bại ngay sau khi đặt khoá, ca bị coi là đã xử lý mà thật ra chưa được xếp hàng | Đặt khoá sau khi gửi task thành công, hoặc xoá khoá khi gửi lỗi |
| 12 | Gateway đẩy **mọi** study ổn định, kể cả không phải CT | Worker phải tải rồi mới loại | Lọc sớm theo thẻ ở mức study |
| 13 | Khoá "đã thấy" sống 7 ngày | Study nhận **thêm ảnh muộn** sau lần xử lý đầu sẽ không được xử lý lại | Cân nhắc khoá theo số lượng ảnh |

### 7.3 Về dữ liệu và bảo mật

| # | Hành vi | Ghi chú |
|---|---|---|
| 14 | SEG và SR **sao chép thông tin bệnh nhân** từ ảnh gốc | Cần thiết để PACS gắn kết quả vào đúng bệnh nhân và study |
| 15 | `audit.jsonl` chỉ ghi mã study (UID), **không ghi tên hay mã bệnh nhân** | Nhưng file chưa chống sửa, chưa xoay vòng, sẽ lớn dần |
| 16 | Backend chưa có xác thực; `demo/demo` chỉ để dev | Chỉ chạy trong mạng tin cậy khi phát triển |
| 17 | Mô hình giả luôn trả hai nốt cố định | Mọi ca đều "có nốt"; không dùng kết quả này để suy luận gì về chất lượng |

### 7.4 Chỗ thừa trong mã (vô hại)

`runner.py` import `json` nhưng không dùng; `dicom_out.py` khai báo `SOFTWARE_VERSION` và import `numpy` nhưng không dùng; `OrthancClient.changes()` và `last_change_seq()` chưa có nơi gọi; `Series.load_hu()` chưa có nơi gọi (dành cho mô hình thật); `ValidationResult.stats` chỉ dùng khi gỡ lỗi.

### 7.5 Dữ liệu nằm ở đâu

| Nơi | Chứa gì | Thời gian |
|---|---|---|
| Orthanc (`orthanc-data`) | Ảnh CT gốc và SEG/SR kết quả | Cho tới khi xoá |
| `shared_data/<uid>/dicom/` | Ảnh DICOM tạm do worker tải về | Xoá sau khi xong (trừ ca lỗi hoặc chờ thử lại) |
| `shared_data/<uid>/out/` | File SEG/SR tạm trước khi gửi | Xoá sau khi gửi xong |
| `shared_data/<uid>/ai_result.json` | Kết quả phân tích (nốt, mô hình, thời gian) | Giữ lại |
| `shared_data/audit/audit.jsonl` | Nhật ký mỗi study | Giữ lại, lớn dần |
| Redis: task | Trạng thái và kết quả task | 1 ngày |
| Redis: `lungassist:seen:<uid>` | Đã xử lý study này | 7 ngày |
| Redis: `lungassist:last_seq` | Gateway đọc tới thay đổi số mấy | Không hết hạn |
| Redis: `lungassist:enabled` | Công tắc | Không hết hạn |

---

## 8. Muốn đổi X thì sửa ở đâu

| Muốn... | Sửa ở | Cần làm thêm |
|---|---|---|
| Đổi độ dày lát tối đa hoặc số lát tối thiểu | Biến `MAX_SLICE_THICKNESS_MM`, `MIN_SLICES` của `ai_worker` trong `docker-compose.yml` | `docker compose up -d` để áp dụng |
| Thêm điều kiện kiểm tra đầu vào (ví dụ vùng chụp) | `validate.py` | Thêm test ở `test_validate.py` |
| **Thay mô hình thật** | `predict.py` (thân `predict`, ba hằng số); thêm thư viện vào `ai_worker/requirements.txt` | Chạy `test_model_contract.py` |
| Đổi hình dạng dữ liệu kết quả | `schema.py`, tăng `SCHEMA_VERSION` | Sửa `dicom_out.py` và test nếu thêm trường |
| Đổi nội dung số đo trong SR | `dicom_out.build_sr` | Cập nhật `test_dicom_out.py`; đối chiếu với viewer |
| Đổi tên hoặc mô tả series kết quả | `dicom_out._label` và các `series_description` | |
| Thêm kết quả loại khác (ảnh chú thích dự phòng) | `dicom_out.write_outputs` | FR-OUT-005 |
| Đổi cách tải ảnh, cách gửi kết quả, hoặc chuyển sang PACS thật | `pacs.py` **và** cách gateway phát hiện ca mới (`gateway.py`) | Test với PACS thật |
| Đổi thời gian chờ study ổn định | `ORTHANC__STABLE_AGE` trong compose | |
| Đổi tần suất gateway hỏi Orthanc | Biến `POLL_SECONDS` của gateway | |
| Tắt hoặc bật phân tích ngay | Khoá Redis `lungassist:enabled` (`0` là tắt) | Không cần khởi động lại |
| Cho phép nhiều ca chạy song song | `--concurrency` trong `ai_worker/Dockerfile` | Cân nhắc RAM và GPU |
| Đổi số lần thử lại, giới hạn thời gian | `tasks.py` (`max_retries`, `task_soft_time_limit`, `task_time_limit`) | |
| Giữ ảnh tạm lại để gỡ lỗi | Đặt `CLEANUP_DICOM=false` cho `ai_worker` | Nhớ dọn tay |
| Đổi tài khoản Orthanc | `ORTHANC__REGISTERED_USERS` và `ORTHANC_USER/PASSWORD` của gateway và worker | Phải khớp nhau |
| Cho một trang quản trị gọi API | `CORS_ORIGINS` của `backend` | |
| Thêm API quản trị mới | `backend/main.py` | Thêm test |
| Xem nhật ký truy vết | `shared_data/audit/audit.jsonl` | |
| Thêm kịch bản nghiệm thu mới | `tests/` (dùng `synth_ct.make_study` và `FakeOrthanc`) và `e2e_orthanc.py` | |

---

## 9. Bảng file với yêu cầu SRS

| Yêu cầu SRS | File chịu trách nhiệm | Trạng thái (xem tài liệu nâng cấp để biết chi tiết) |
|---|---|---|
| FR-INT-001 nhận study từ PACS | `gateway.py`, `pacs.py` | Một phần (đang dùng Orthanc REST) |
| FR-INT-003 không xử lý trùng | `gateway.dispatch` | Đạt, kèm điểm 1, 11, 13 ở mục 7 |
| FR-INT-005 chạy lại thủ công | `backend/main.py` | Đạt |
| FR-VAL-001, 002 kiểm tra điều kiện, không trả kết quả khi không đạt | `validate.py`, `runner.py` | Một phần: chưa kiểm tra vùng chụp (điểm 2) |
| FR-VAL-003 lát thiếu | `validate.py` | Đạt |
| FR-OUT-001, 002, 004 SEG, SR, series mới, ảnh gốc không đổi | `dicom_out.py`, `runner.py` | Đạt, có test |
| FR-OUT-006 nhãn "chỉ để tham khảo" | `schema.py`, `dicom_out._label` | Đạt |
| FR-OUT-007 thử lại khi PACS lỗi | `tasks.py`, `runner.py` | Đạt, có test |
| FR-OUT-009 ca không nốt | `dicom_out.build_sr` | Đạt |
| FR-DET-007 định danh nốt ổn định | `schema.Finding.id`, `predict.py` | Đạt |
| FR-ADM-005 công tắc tắt | `control.py`, `runner.py` | Đạt |
| FR-AUD-001 nhật ký mỗi study | `audit.py`, `runner.py` | Một phần (chưa có mã băm trọng số mô hình) |
| NFR-SEC-003 xoá ảnh tạm | `runner.py`, `config.CLEANUP_DICOM` | Đạt cho ca thành công; ca lỗi giữ ảnh (điểm 4) |
| NFR-REL-002 không mất ca | `tasks.py` | Một phần, chưa thử khi worker bị giết thật |
| NFR-SEC-001, 002 mã hoá, xác thực | | **Chưa làm** |
| FR-PRI cờ ưu tiên, FR-CMP so sánh ca cũ, FR-RPT báo cáo, FR-FB phản hồi | | **Chưa làm** |

---

## 10. Thuật ngữ

| Thuật ngữ | Nghĩa trong dự án này |
|---|---|
| **Study / Series / Instance** | Một lần chụp / một chuỗi ảnh trong lần chụp / một ảnh (một lát cắt) |
| **StudyInstanceUID** | Mã định danh DICOM chuẩn của một study; dùng làm khoá chống trùng và tên thư mục |
| **ID Orthanc** | Mã riêng của Orthanc cho một study (5 nhóm 8 ký tự hex); dùng trong đường dẫn REST |
| **SOPInstanceUID** | Mã định danh của một ảnh/đối tượng DICOM; nếu gửi lại cùng mã thì Orthanc coi là đã có (`AlreadyStored`) |
| **SEG** | DICOM Segmentation: lưu mặt nạ vùng nốt |
| **SR** | DICOM Structured Report: báo cáo có cấu trúc (đường kính, thể tích...) |
| **TID 1500** | Mẫu SR "Measurement Report" chuẩn của DICOM cho báo cáo số đo |
| **HU (Hounsfield Unit)** | Đơn vị độ đậm của mô trong ảnh CT |
| **LPS** | Hệ toạ độ bệnh nhân của DICOM: trục x hướng sang trái, y hướng ra sau, z hướng lên đầu |
| **ImagePositionPatient** | Vị trí (mm) góc của một lát trong hệ toạ độ bệnh nhân |
| **StableStudy** | Sự kiện của Orthanc: study đã một thời gian không nhận thêm ảnh nên coi là đã đủ |
| **Broker** | Thành phần trung chuyển công việc; ở đây là Redis |
| **Celery task** | Một công việc chạy nền do worker nhận từ hàng đợi |
| **Eager (chế độ)** | Chạy task ngay trong tiến trình hiện tại, không qua hàng đợi (dùng khi test) |
| **Kill switch / công tắc** | Khoá Redis để dừng phân tích mới ngay lập tức |
| **Idempotent (chống trùng)** | Gửi cùng một ca nhiều lần vẫn chỉ xử lý một lần |
| **Harness** | Bộ khung kiểm thử tự động (test, Orthanc giả, ca CT tổng hợp, script đầu-cuối) |
| **Mô hình giả (dummy)** | `predict()` hiện tại: trả hai nốt cố định để đường ống chạy thử, luôn gắn `is_dummy=True` |
