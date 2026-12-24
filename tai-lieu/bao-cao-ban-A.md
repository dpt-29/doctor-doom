# LungAssist · Kiểm thử Monitor Dashboard, OHIF và luồng xử lý

**24/12/2026 · Nhánh `doctor-strange` · Nền ban đầu `2defabe`**

## Kết quả

Chrome đã hiển thị lớp SEG trên ảnh CT và hai nhóm số đo TID 1500 trong OHIF. Khi đưa ca BENCH-500 vào Orthanc, danh sách tự hiện tiến độ và chuyển sang Hoàn tất. Cả bốn cỡ ca 512 × 512 đều trả kết quả. Mọi ảnh, mã ca và quyết định trong lần kiểm thử này đều là dữ liệu tổng hợp. Mô hình `dummy-nodule-detector` tạo nốt giả lập.

![Ca 500 lát tự xuất hiện trên Monitor Dashboard](kiem-thu-monitor/monitor.png)

## Cách xem trên máy Windows đã chuẩn bị

Mở [Dashboard](http://localhost:3000/) và chọn **SEED-CT-OK** để xem hai nốt. Bấm **Mở OHIF**, nhấp đúp series SEG 901, chọn **Yes**, rồi nhấp đúp series SR 902 để xem số đo. Có thể dùng **Đọc số đo SR** trên đầu trang để xem tất cả các báo cáo của ca.

Nếu dịch vụ đã dừng, chạy trong thư mục `doctor-strange` bằng PowerShell.

```powershell
.\demo.cmd
```

Dùng Ctrl+C trong cửa sổ đang chạy hoặc `.\demo.cmd --stop` tại cửa sổ khác để dừng. Lệnh khởi động tạo ba ca mẫu khi kho ảnh trống. Dữ liệu nằm trong `.e2e-deps/demo` và được giữ qua lần khởi động tiếp theo. Redis giả lập và hàng đợi trong bộ nhớ sẽ mất trạng thái khi khởi động lại. Chỉ dùng tài khoản demo và dữ liệu tổng hợp trong môi trường này.

- [Chế độ mẫu chỉ xem](http://localhost:3000/?mock=1) dùng tệp tĩnh. Các UID mẫu chỉ mở được ảnh nếu PACS có đúng ca. Dùng danh sách trực tiếp cho bài kiểm thử ảnh.
- [OHIF](http://localhost:3001/) dùng DICOMweb tại `/dicom-web/`. Nginx trên cổng 3000 chuyển các yêu cầu `/api/` tới FastAPI.
- Bộ chạy Windows dùng Python 3.12, Orthanc 1.13.1, DICOMweb 1.24, Nginx 1.30.9, OHIF 3.11.0 và Celery với broker trong bộ nhớ. Máy này đã có bộ công cụ bên trong `.e2e-deps`. Git bỏ qua bộ công cụ, dữ liệu PACS, môi trường Python và nhật ký. Bản clone mới có thể dùng Docker Compose như bên dưới.

## Kết quả theo chức năng

| Kiểm tra | Quan sát |
|---|---|
| Danh sách, tìm kiếm, lọc, thu gọn | Giữ ca đang mở và bộ lọc qua lần làm mới. Tự dừng khi ẩn tab. Chu kỳ 4 giây lúc chờ và 2 giây khi đang xử lý. |
| Trạng thái AI | Đọc cả `redis_ok` và `enabled`. Khi mô phỏng mất Redis, công tắc bị khóa và hiển thị trạng thái chưa rõ. Khi mất API có nút thử lại và liên kết mở mẫu. |
| Duyệt và chạy lại | Xác nhận rồi bác bỏ nốt trên SEED-CT-OK, kiểm tra sự kiện REVIEWED. Chạy lại SEED-CT-PAUSED sau khi bật AI và quan sát COMPLETED. |
| Ảnh và báo cáo | CT 40 lát, SEG có hai vùng màu. SR đọc được đúng hai nhóm đo. Ảnh chụp đính kèm bên dưới. |
| Dữ liệu mẫu và di động | Chrome ở 390 × 844 không tràn chiều ngang. Chế độ mẫu không gọi API ghi. |
| Kiểm thử mã | 51/51 pytest, gồm 8 kiểm tra cấu hình Dashboard. Một cảnh báo DeprecationWarning từ FastAPI/OpenTelemetry. Đã kiểm tra cú pháp 31 tệp Python và 5 tệp JS/CJS. |
| Triển khai | Docker Compose CLI xác thực cấu hình 7 dịch vụ. Nginx trên Windows qua kiểm tra cú pháp và chạy proxy thật với đích cục bộ. Máy thiếu Docker Engine và WSL nên chưa xác minh khởi động container, DNS nội bộ Docker hay Redis thật. |

[Danh sách và bảng duyệt](kiem-thu-monitor/dashboard-live.png) · [Giao diện di động](kiem-thu-monitor/dashboard-mobile.png) · [Thống kê](kiem-thu-monitor/throughput.png)

Khi chạy lại ca đã có SEG và SR trên Windows, tên thư mục trong ZIP của Orthanc từng gây lỗi đường dẫn quá dài. Worker hiện giải nén theo số thứ tự ngắn, giữ nguyên nội dung DICOM. Bài thử trên Chrome đối chiếu mã tác vụ vừa gửi với mã lần xử lý trả về từ danh sách. Lần kiểm tra sau sửa lỗi đã hoàn tất, trả đủ hai nốt, không mang quyết định cũ sang lần mới. Nhật ký vẫn giữ sự kiện thất bại trước đó.

### Xử lý SEG và SR

Bản OHIF 3.11.0 gặp lỗi khi trình theo dõi phép đo tìm hình học trong từng mục NUM của Comprehensive3DSR tham chiếu SEG. Phần mở rộng trong `ohif/app-config.js` nhận diện riêng Comprehensive3DSR từ LungAssist và hiển thị trình đọc DICOMweb trong ô SR theo đúng StudyInstanceUID và SeriesInstanceUID. Các báo cáo này ở chế độ chỉ đọc. Không nhập chúng thành chú thích hình học có thể chỉnh sửa. Kiểm tra lại phần mở rộng khi đổi phiên bản OHIF.

![SEG 901 trên ảnh CT tổng hợp](kiem-thu-monitor/ohif-seg.png)

![Hai nhóm đo của SR 902 trong OHIF](kiem-thu-monitor/ohif-sr.png)

## Thời gian đo trên máy Windows

Mỗi hàng là một lượt chạy với Orthanc thật, StableAge 2 giây, Gateway kiểm tra mỗi 0,5 giây, một worker và ảnh CT tổng hợp 512 × 512. Các số liệu được ghi trước khi rút ngắn đường dẫn giải nén cho ca chạy lại. Tất cả số đo trong bảng tính bằng giây. Các cột bước được làm tròn đến mili giây. Thời gian đầu cuối bắt đầu ở lần tải lên đầu tiên và kết thúc khi API trả trạng thái cuối. Nó bao gồm cả thời gian chờ Orthanc và hàng đợi.

| Lát | Tải lên | Tải và đọc CT | Kiểm tra | Suy luận giả lập | SEG/SR | Gửi về PACS | Tổng worker | Đầu cuối |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 50 | 1,09 | 4,885 | 0,000 | 0,157 | 0,196 | 0,143 | 5,43 | 10,17 |
| 150 | 3,64 | 13,226 | 0,000 | 0,525 | 0,237 | 0,165 | 14,20 | 21,88 |
| 300 | 5,73 | 28,362 | 0,000 | 0,854 | 0,454 | 0,080 | 29,79 | 40,10 |
| 500 | 10,27 | 45,450 | 0,000 | 1,434 | 0,673 | 0,149 | 47,73 | 61,78 |

Bước tải và đọc CT chiếm khoảng 95% thời gian worker ở ca 500 lát. Khi tối ưu nên đo riêng tải ZIP, giải nén và đọc header trước khi đổi kiến trúc lưu trữ. Kết quả phụ thuộc máy, cấu hình và mô hình. Compose mặc định để StableAge 10 giây nên thời gian chờ có thể khác.

## Giao ước giữa Gateway, worker và API

- Gateway gửi mã Orthanc qua Celery. Worker lấy DICOM qua `OrthancClient` và trả SEG/SR về Orthanc. Nhóm dùng phương án chuẩn hóa lưu trữ với volume chung và `lung_storage.py`. Không cần MinIO trong cấu hình này.
- Worker khóa theo UID và ghi JSON nguyên tử. `pending.json` giữ kết quả chờ gửi lại. Mỗi lần phân tích có một `run_id`. Khi xem danh sách, chỉ lần hoàn tất khớp mã mới hiển thị nốt và quyết định. Nhật ký giữ quyết định theo lần chạy.
- `GET /api/studies` trả `{"studies": [...]}`. Khi duyệt, gửi `run_id` của hàng hiện tại cùng `finding_id`, `decision` và `note` tới `POST /api/studies/{study_uid}/review`. Mã cũ trả HTTP 409. Nút phân tích lại dùng `orthanc_id`.
- Trạng thái và điều khiển AI dùng `GET /api/system/status` và `POST /api/system/toggle` với giá trị `enabled` tường minh. Tắt AI tác động đến ca khi worker bắt đầu xử lý. Việc đang chạy vẫn tiếp tục.
- `GET /api/audit?limit=100` giới hạn số dòng hiển thị. Thống kê tổng hợp toàn bộ nhật ký. Biểu đồ theo bước chỉ tính các lượt hoàn tất có thời gian tương ứng.

## Kiểm tra lại

Chạy các lệnh sau trong thư mục dự án trên máy Windows đã chuẩn bị. Bài thử trình duyệt dùng Node, Playwright và Chrome. Tham số `--seeded` có thao tác ghi và bật/tắt AI, chỉ chạy trong môi trường demo riêng có các ca SEED hoặc BENCH.

```powershell
.\.e2e-deps\python\Scripts\python.exe -m pytest -q tests/
.\.e2e-deps\python\Scripts\python.exe tests/benchmark_sizes.py --mode orthanc --orthanc http://127.0.0.1:18042 --backend http://127.0.0.1:3000
$nodeHome = "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\node"
$env:NODE_PATH = "$nodeHome\node_modules"
& "$nodeHome\bin\node.exe" tests/browser_smoke.cjs --seeded
```

Khi dùng máy có Docker Engine, dừng demo Windows trước để giải phóng cổng 3000 và 3001. Từ thư mục gốc, cài `tests/requirements.txt` trong môi trường Python 3.12 rồi chạy các lệnh sau. Đợi các dịch vụ sẵn sàng và Gateway bắt đầu theo dõi trước khi tạo dữ liệu.

```powershell
docker compose config -q
docker compose up -d --build
docker compose ps
docker compose logs --tail 15 gateway
python tests/seed_synthetic.py
python tests/benchmark_sizes.py --mode orthanc --sizes 50 150 300 500 --resolution 512
```

Cổng công khai của Compose chỉ lắng nghe trên loopback. Bộ thử dùng tài khoản demo và mô hình giả lập, chưa có đăng nhập người dùng hay kiểm chứng lâm sàng.
