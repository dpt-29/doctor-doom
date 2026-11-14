# Nâng cấp Phase 1: từ bộ xương "JSON + NIfTI" sang đường ống PACS thật

**Orthanc (PACS thử) → hàng đợi → kiểm tra → mô hình → DICOM SEG/SR → trả về Orthanc → xem trên viewer**

Hướng dẫn từng bước, kèm toàn bộ code. Nâng cấp từ bản `hospital-ct-app` (Redis + FastAPI + Celery trả kết quả giả) để khớp với SRS của dự án.

> ### Trạng thái kiểm thử (đọc trước khi làm)
>
> **Đã chạy được:** 22 test tự động (Python 3.12, cài sạch từ các file `requirements.txt` đã ghim phiên bản) với **Orthanc giả** chạy qua HTTP thật. Có kiểm tra: study hợp lệ ra đúng 1 SEG + 1 SR cùng study, ảnh gốc không đổi một byte, study lát dày bị bỏ qua và không gửi gì về PACS, công tắc tắt hoạt động, thử lại sau lỗi PACS không sinh kết quả trùng, SEG/SR đọc ngược lại khớp từng pixel và SR theo mẫu TID 1500.
>
> **Chưa chạy được (môi trường mình thử không có Docker):** `docker compose` thật, Orthanc thật, viewer hiển thị SEG/SR, ảnh CT thật, GPU. **Bạn là người chạy lần đầu ở Bước 13.** Gặp lỗi thì dán nguyên thông báo lỗi để sửa tiếp.
>
> **Mô hình AI vẫn là mô hình giả** (luôn trả 2 nốt cố định, gắn nhãn `is_dummy`). Phần của S và Q vẫn là thay hàm `predict()` ở Bước 6.

## Mục lục

0. Những gì thay đổi và vì sao
1. Chuẩn bị
2. Bước 1: Tạo nhánh làm việc
3. Bước 2: `docker-compose.yml`
4. Bước 3: Hợp đồng kết quả (`schema.py`) và hệ toạ độ
5. Bước 4: Đọc series CT (`series.py`)
6. Bước 5: Kiểm tra điều kiện đầu vào (`validate.py`)
7. Bước 6: Điểm chèn mô hình (`predict.py`)
8. Bước 7: Tạo DICOM SEG và SR (`dicom_out.py`)
9. Bước 8: Nối PACS, công tắc, nhật ký, đường ống chính
10. Bước 9: Celery worker
11. Bước 10: Gateway nhận ca mới
12. Bước 11: Backend (bản sửa)
13. Bước 12: Bộ test (harness)
14. Bước 13: Chạy thật trên Docker và kiểm tra
15. Bước 14: Đối chiếu với SRS
16. Xử lý sự cố
17. Việc còn lại
18. Bàn giao cho S và Q

---

## 0. Những gì thay đổi và vì sao

| Bản cũ | Bản mới | Lý do (SRS) |
|---|---|---|
| Ca vào bằng thư mục `shared_data` và API | Ca vào từ **Orthanc**: gateway thấy study ổn định thì đẩy vào hàng đợi | Cốt lõi là nhận ảnh từ PACS (FR-INT-001) |
| Kết quả là JSON + mask NIfTI | Kết quả là **DICOM SEG + SR (TID 1500)** gửi ngược về Orthanc, cùng StudyInstanceUID, series mới | FR-OUT-001, 002, 004; ảnh gốc không đổi (CON-02) |
| Frontend React cho bác sĩ | **Không** có giao diện cho bác sĩ: bác sĩ xem trong viewer PACS. Backend chỉ để quản trị và theo dõi | NFR-USE-001, nguyên tắc 2.3 |
| "Harness" chỉ là khung chạy giả | Thêm **bộ test tự động** (5 kịch bản nghiệm thu trở lên) và Orthanc giả để chạy không cần Docker | SRS mục 10 |
| Không kiểm tra đầu vào | Kiểm tra: có CT, đủ số lát, độ dày, thiếu lát. Không đạt thì **không** phân tích và **không** gửi gì | FR-VAL-001, 002 |
| Kết quả giả không gắn nhãn | `is_dummy`, `model_version`, `schema_version`, `for_reference_only`; series mô tả "chi de tham khao" | FR-OUT-006 |
| Toạ độ `coord_xyz` không rõ nghĩa | Toạ độ **bệnh nhân (mm, hệ LPS của DICOM)** | SEG/SR đặt đúng vị trí |
| `study_id` ghép thẳng vào đường dẫn | Kiểm tra định dạng ID và UID (chặn `../`) | An toàn |
| Redis mở cổng ra máy, CORS `*` | Redis chỉ trong mạng nội bộ compose; CORS chỉ cho địa chỉ khai báo | NFR-SEC |
| Mất ca khi worker chết, trùng ca | `acks_late`, giới hạn thời gian, tự thử lại; khoá chống xử lý trùng theo StudyInstanceUID | NFR-REL-002, FR-INT-003 |
| Không có nhật ký, không có công tắc | Nhật ký JSON mỗi study; công tắc tắt/bật qua Redis | FR-AUD-001, FR-ADM-005 |
| Giữ ảnh trong `shared_data` mãi | Xoá ảnh DICOM tạm sau khi xử lý xong | NFR-SEC-003 |

**Sơ đồ mới**

```
Orthanc (PACS thử) ──study ổn định──► gateway ──► Redis (hàng đợi) ──► ai_worker
   ▲                                                                      │
   │                                          tải study → kiểm tra điều kiện → predict()
   │                                          → tạo SEG + SR → gửi về Orthanc
   └────────────────────────── series kết quả (cùng study) ◄───────────────┘
         │
         └──► viewer (Stone có sẵn; OHIF để xem SEG/SR) ──► bác sĩ đọc phim

backend (FastAPI): kiểm tra tiến độ, chạy lại thủ công một study (quản trị)
```

**Hai điểm cần hiểu**

- Dev dùng **Orthanc REST** để tải và gửi ảnh cho gọn. PACS thật sẽ dùng DICOM (C-STORE, C-FIND) hoặc DICOMweb. Lời gọi PACS của worker (tải ảnh, gửi kết quả) nằm trong `pipeline/pacs.py`, nên sau này chỉ cần viết một lớp mới có cùng các hàm. **Lưu ý:** `gateway/gateway.py` cũng gọi thẳng REST của Orthanc (`/changes` và `/studies/{id}`) để phát hiện ca mới, và `tests/e2e_orthanc.py` cũng vậy. Khi chuyển sang PACS thật, phải thay cả `pacs.py` lẫn cách gateway phát hiện ca mới (PACS khác có thể không có nguồn "thay đổi" như Orthanc).
- Kết quả gửi về Orthanc cũng làm Orthanc báo "study ổn định" lần nữa. Gateway chặn vòng lặp bằng khoá `lungassist:seen:<StudyInstanceUID>` (có test).

## 1. Chuẩn bị

- Docker Desktop (hoặc Docker Engine + Compose) đang chạy.
- Python 3.12 trên máy để chạy test (không bắt buộc cho phần Docker).
- Bản `hospital-ct-app` hiện tại đã commit vào git.

**Cấu trúc thư mục sau khi nâng cấp**

```
hospital-ct-app/
├── docker-compose.yml
├── .gitignore
├── shared_data/                  # thư mục chung: kết quả json, nhật ký (ảnh tạm tự xoá)
├── gateway/                      # MỚI: theo dõi Orthanc, đẩy ca vào hàng đợi
│   ├── Dockerfile
│   ├── requirements.txt
│   └── gateway.py
├── backend/                      # SỬA: chỉ dành cho quản trị
│   ├── Dockerfile
│   ├── requirements.txt
│   └── main.py
├── ai_worker/                    # SỬA LỚN: đường ống
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── tasks.py
│   └── pipeline/
│       ├── __init__.py
│       ├── config.py
│       ├── schema.py
│       ├── series.py
│       ├── validate.py
│       ├── predict.py            # ĐIỂM CHÈN MÔ HÌNH của S và Q
│       ├── dicom_out.py
│       ├── pacs.py
│       ├── control.py
│       ├── audit.py
│       └── runner.py
└── tests/                        # harness
    ├── requirements.txt
    ├── conftest.py
    ├── synth_ct.py
    ├── fake_orthanc.py
    ├── test_validate.py
    ├── test_model_contract.py
    ├── test_dicom_out.py
    ├── test_pipeline_http.py
    ├── test_gateway_backend.py
    ├── test_celery_task.py
    └── e2e_orthanc.py
```

Cách làm nhanh: giải nén gói `hospital-ct-app-upgrade.zip` kèm theo (đã gồm đúng các file bên dưới), hoặc tạo từng file theo các bước.

## 2. Bước 1: Tạo nhánh làm việc

```bash
cd hospital-ct-app
git checkout -b upgrade-pacs
```

Xoá `ai_worker/tasks.py` và `backend/main.py` cũ khi tới bước thay thế, vì bản mới thay hoàn toàn.

**Kiểm tra:** `git status` thấy đang ở nhánh `upgrade-pacs`.

## 3. Bước 2: `docker-compose.yml`

Thay toàn bộ file. Thay đổi chính: thêm `orthanc` và `gateway`, **bỏ cổng của Redis**, worker có đủ biến môi trường.

`docker-compose.yml`

```yaml
services:
  # PACS thử (Orthanc): nhận ảnh qua DICOM cổng 4242, giao diện web và DICOMweb ở cổng 8042
  orthanc:
    image: orthancteam/orthanc
    ports:
      - "8042:8042"
      - "4242:4242"
    environment:
      ORTHANC__NAME: "LungAssist-Test-PACS"
      ORTHANC__REGISTERED_USERS: |
        {"demo": "demo"}
      ORTHANC__STABLE_AGE: "10"          # study coi là "ổn định" sau 10 giây không có ảnh mới
      DICOM_WEB_PLUGIN_ENABLED: "true"
      STONE_WEB_VIEWER_PLUGIN_ENABLED: "true"
    volumes:
      - orthanc-data:/var/lib/orthanc/db
    restart: unless-stopped

  # Hàng đợi: KHÔNG mở cổng ra máy, chỉ các dịch vụ trong compose gọi được
  redis:
    image: redis:7-alpine
    restart: unless-stopped

  # Theo dõi Orthanc, đẩy ca mới vào hàng đợi
  gateway:
    build: ./gateway
    environment:
      REDIS_URL: redis://redis:6379/0
      ORTHANC_URL: http://orthanc:8042
      ORTHANC_USER: demo
      ORTHANC_PASSWORD: demo
    depends_on:
      - redis
      - orthanc
    restart: unless-stopped

  # Worker: kiểm tra, chạy mô hình, tạo SEG/SR, gửi về Orthanc
  ai_worker:
    build: ./ai_worker
    environment:
      REDIS_URL: redis://redis:6379/0
      ORTHANC_URL: http://orthanc:8042
      ORTHANC_USER: demo
      ORTHANC_PASSWORD: demo
      SHARED_DIR: /shared_data
      MAX_SLICE_THICKNESS_MM: "2.5"
      MIN_SLICES: "30"
    volumes:
      - ./shared_data:/shared_data
    depends_on:
      - redis
      - orthanc
    restart: unless-stopped

  # API quản trị và theo dõi (không dành cho bác sĩ đọc phim)
  backend:
    build: ./backend
    ports:
      - "8000:8000"
    environment:
      REDIS_URL: redis://redis:6379/0
      CORS_ORIGINS: http://localhost:3000
    depends_on:
      - redis
    restart: unless-stopped

volumes:
  orthanc-data:
```

Ghi chú:

- `ORTHANC__STABLE_AGE: "10"`: study được coi là "ổn định" sau 10 giây không có ảnh mới (mặc định của Orthanc dài hơn). Giá trị này chỉ để thử cho nhanh; PACS thật cần tuỳ chỉnh theo thời gian đẩy ảnh của máy chụp.
- `demo/demo` chỉ dùng khi phát triển. Đừng dùng cho dữ liệu thật.
- Không còn cờ `--reload`, vì đó là chế độ phát triển.

## 4. Bước 3: Hợp đồng kết quả và hệ toạ độ

`ai_worker/pipeline/__init__.py` để file rỗng. Tạo `ai_worker/pipeline/config.py`

```python
import os

ORTHANC_URL = os.getenv("ORTHANC_URL", "http://orthanc:8042")
ORTHANC_USER = os.getenv("ORTHANC_USER", "demo")
ORTHANC_PASSWORD = os.getenv("ORTHANC_PASSWORD", "demo")
SHARED_DIR = os.getenv("SHARED_DIR", "/shared_data")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

# Tham số GIẢ ĐỊNH, cần chốt với bác sĩ và IT (xem SRS: T, S). Đổi bằng biến môi trường.
MAX_SLICE_THICKNESS_MM = float(os.getenv("MAX_SLICE_THICKNESS_MM", "2.5"))
MIN_SLICES = int(os.getenv("MIN_SLICES", "30"))

# NFR-SEC-003: xoá ảnh DICOM đã tải về sau khi xử lý xong
CLEANUP_DICOM = os.getenv("CLEANUP_DICOM", "true").lower() == "true"

# Khoá Redis dùng làm công tắc tắt/bật phân tích (FR-ADM-005)
KILL_SWITCH_KEY = "lungassist:enabled"
```

Các tham số `MAX_SLICE_THICKNESS_MM` (2,5) và `MIN_SLICES` (30) là **giả định**, tương ứng tham số T và S trong SRS. Bác sĩ và IT phải chốt giá trị thật.

Tạo `ai_worker/pipeline/schema.py`

```python
"""Hợp đồng kết quả (schema) giữa đường ống, mô hình AI và các lớp phía sau."""
from typing import Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


class Finding(BaseModel):
    id: int
    # Tâm nốt theo TOẠ ĐỘ BỆNH NHÂN của DICOM (hệ LPS), đơn vị mm
    center_patient_mm: tuple[float, float, float]
    # Chỉ số lát cắt (0 là lát đầu sau khi sắp xếp theo vị trí), chỉ để tham khảo
    slice_index: int
    diameter_mm: float
    volume_mm3: Optional[float] = None
    nodule_type: Literal["solid", "part_solid", "ground_glass", "unknown"] = "unknown"
    confidence: float = Field(ge=0.0, le=1.0)


class AnalysisResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    study_instance_uid: str
    status: Literal["COMPLETED", "SKIPPED", "FAILED"]
    skip_reason: Optional[str] = None
    model_name: str = ""
    model_version: str = ""
    is_dummy: bool = False
    for_reference_only: bool = True   # FR-OUT-006: chỉ để tham khảo, chưa được bác sĩ xác nhận
    findings: list[Finding] = []
    processed_at: str = ""
    processing_seconds: Optional[float] = None
```

**Hệ toạ độ (quan trọng):** `center_patient_mm` là toạ độ **bệnh nhân theo DICOM (hệ LPS), đơn vị mm**, tính từ `ImagePositionPatient`, `ImageOrientationPatient` và `PixelSpacing` của chính ảnh. Không dùng toạ độ voxel làm hợp đồng, vì SEG và SR phải đặt đúng vị trí trên mọi viewer. `slice_index` chỉ để tham khảo.

**Kiểm tra:** `python -c "import ast;ast.parse(open('ai_worker/pipeline/schema.py').read())"` không báo lỗi.

## 5. Bước 4: Đọc series CT

`series.py` đọc cả thư mục DICOM, chọn series CT có nhiều lát nhất (bỏ qua ảnh định vị, SEG, SR), sắp xếp theo vị trí và có hàm đổi voxel sang toạ độ bệnh nhân.

`ai_worker/pipeline/series.py`

```python
"""Đọc một thư mục DICOM, chọn series CT chính và cung cấp hàm đổi toạ độ."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pydicom
from pydicom.errors import InvalidDicomError


def read_dicom_dir(directory: Path) -> list:
    """Đọc mọi file DICOM hợp lệ trong thư mục (đệ quy), bỏ qua file khác."""
    datasets = []
    for p in sorted(Path(directory).rglob("*")):
        if not p.is_file():
            continue
        try:
            ds = pydicom.dcmread(str(p))
        except (InvalidDicomError, OSError, ValueError):
            continue
        if "SOPInstanceUID" in ds and "SeriesInstanceUID" in ds:
            datasets.append(ds)
    return datasets


@dataclass
class Series:
    datasets: list                 # đã sắp xếp theo vị trí dọc trục z
    study_uid: str
    series_uid: str
    frame_of_reference_uid: str
    rows: int
    cols: int
    row_spacing: float             # PixelSpacing[0]: khoảng cách giữa hai hàng
    col_spacing: float             # PixelSpacing[1]: khoảng cách giữa hai cột
    row_dir: np.ndarray            # hướng tăng chỉ số cột (ImageOrientationPatient[0:3])
    col_dir: np.ndarray            # hướng tăng chỉ số hàng (ImageOrientationPatient[3:6])
    normal: np.ndarray
    positions: np.ndarray          # (n, 3) ImagePositionPatient của từng lát

    @property
    def n_slices(self) -> int:
        return len(self.datasets)

    @property
    def slice_spacing(self) -> float:
        """Khoảng cách trung vị giữa hai lát liên tiếp (mm)."""
        if self.n_slices < 2:
            return 0.0
        z = self.positions @ self.normal
        return float(np.median(np.diff(z)))

    def slice_gaps(self) -> np.ndarray:
        z = self.positions @ self.normal
        return np.diff(z)

    def voxel_to_patient(self, k: int, r: float, c: float) -> tuple[float, float, float]:
        """Lát k, hàng r, cột c  ->  toạ độ bệnh nhân (mm)."""
        p = self.positions[k] + c * self.col_spacing * self.row_dir + r * self.row_spacing * self.col_dir
        return float(p[0]), float(p[1]), float(p[2])

    def load_hu(self) -> np.ndarray:
        """Khối ảnh (n, hàng, cột) đã đổi sang đơn vị HU. Mô hình thật sẽ dùng hàm này."""
        slices = []
        for ds in self.datasets:
            arr = ds.pixel_array.astype(np.float32)
            arr = arr * float(getattr(ds, "RescaleSlope", 1)) + float(getattr(ds, "RescaleIntercept", 0))
            slices.append(arr)
        return np.stack(slices, axis=0)


def select_ct_series(datasets: list):
    """Chọn series CT có nhiều lát nhất. Trả về None nếu không có."""
    groups = defaultdict(list)
    for ds in datasets:
        if getattr(ds, "Modality", None) != "CT":
            continue
        if "ImagePositionPatient" not in ds or "ImageOrientationPatient" not in ds:
            continue
        if "PixelData" not in ds:
            continue
        groups[ds.SeriesInstanceUID].append(ds)
    if not groups:
        return None
    best = max(groups.values(), key=len)

    iop = np.array(best[0].ImageOrientationPatient, dtype=float)
    row_dir, col_dir = iop[:3], iop[3:]
    normal = np.cross(row_dir, col_dir)
    best.sort(key=lambda d: float(np.dot(np.array(d.ImagePositionPatient, dtype=float), normal)))
    positions = np.array([[float(x) for x in d.ImagePositionPatient] for d in best])
    first = best[0]
    return Series(
        datasets=best,
        study_uid=str(first.StudyInstanceUID),
        series_uid=str(first.SeriesInstanceUID),
        frame_of_reference_uid=str(first.FrameOfReferenceUID),
        rows=int(first.Rows),
        cols=int(first.Columns),
        row_spacing=float(first.PixelSpacing[0]),
        col_spacing=float(first.PixelSpacing[1]),
        row_dir=row_dir,
        col_dir=col_dir,
        normal=normal,
        positions=positions,
    )
```

Công thức quan trọng nằm trong `voxel_to_patient`: vị trí điểm ảnh = `ImagePositionPatient` + cột × `PixelSpacing[1]` × hướng hàng + hàng × `PixelSpacing[0]` × hướng cột.

## 6. Bước 5: Kiểm tra điều kiện đầu vào

`ai_worker/pipeline/validate.py`

```python
"""Kiểm tra điều kiện đầu vào (FR-VAL). Không đạt thì KHÔNG phân tích và KHÔNG trả kết quả AI."""
from dataclasses import dataclass, field

from . import config
from .series import Series


@dataclass
class ValidationResult:
    ok: bool
    reasons: list = field(default_factory=list)   # mã lý do, ví dụ SLICE_THICKNESS_EXCEEDED
    stats: dict = field(default_factory=dict)


def validate(series) -> ValidationResult:
    if series is None:
        return ValidationResult(False, ["NO_CT_SERIES"])

    reasons = []
    spacing = series.slice_spacing
    tag_thickness = float(getattr(series.datasets[0], "SliceThickness", 0) or 0)
    effective = max(spacing, tag_thickness)
    stats = {
        "n_slices": series.n_slices,
        "slice_spacing_mm": round(spacing, 3),
        "slice_thickness_tag_mm": tag_thickness,
    }

    if series.n_slices < config.MIN_SLICES:
        reasons.append("TOO_FEW_SLICES")
    if effective > config.MAX_SLICE_THICKNESS_MM:
        reasons.append("SLICE_THICKNESS_EXCEEDED")
    if series.n_slices >= 3 and spacing > 0:
        if float(series.slice_gaps().max()) > 1.5 * spacing:
            reasons.append("MISSING_SLICES")

    return ValidationResult(not reasons, reasons, stats)
```

Mã lý do: `NO_CT_SERIES`, `TOO_FEW_SLICES`, `SLICE_THICKNESS_EXCEEDED`, `MISSING_SLICES`. Không đạt thì đường ống dừng, ghi nhật ký và **không gửi gì về PACS**.

## 7. Bước 6: Điểm chèn mô hình

Đây là file duy nhất S và Q cần sửa. **Giữ nguyên chữ ký** `predict(series) -> Prediction`.

`ai_worker/pipeline/predict.py`

```python
"""ĐIỂM CHÈN MÔ HÌNH: S và Q chỉ cần thay thân hàm predict() và giữ nguyên chữ ký.

predict(series) -> Prediction
  - findings: danh sách nốt (xem schema.Finding)
  - label_volume: mảng uint8 (n_lát, hàng, cột); 0 là nền, giá trị = id của nốt
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np

from .schema import Finding
from .series import Series

MODEL_NAME = "dummy-nodule-detector"
MODEL_VERSION = "0.0.1"
IS_DUMMY = True


@dataclass
class Prediction:
    findings: list
    label_volume: Optional[np.ndarray]
    model_name: str = MODEL_NAME
    model_version: str = MODEL_VERSION
    is_dummy: bool = IS_DUMMY


def _draw_sphere(label, series: Series, center_kji, radius_mm, value):
    k0, r0, c0 = center_kji
    dz = series.slice_spacing or 1.0
    kk, rr, cc = np.ogrid[: label.shape[0], : label.shape[1], : label.shape[2]]
    dist2 = (((kk - k0) * dz) ** 2 + ((rr - r0) * series.row_spacing) ** 2 + ((cc - c0) * series.col_spacing) ** 2)
    label[dist2 <= radius_mm ** 2] = value


def predict(series: Series) -> Prediction:
    n, rows, cols = series.n_slices, series.rows, series.cols
    label = np.zeros((n, rows, cols), dtype=np.uint8)
    specs = [  # (vị trí tương đối, đường kính mm, độ tin cậy)
        ((0.35, 0.40, 0.60), 8.4, 0.92),
        ((0.65, 0.60, 0.35), 5.1, 0.78),
    ]
    findings = []
    for i, ((fk, fr, fc), diameter, conf) in enumerate(specs, start=1):
        k, r, c = int(n * fk), int(rows * fr), int(cols * fc)
        _draw_sphere(label, series, (k, r, c), diameter / 2.0, i)
        voxel_mm3 = (series.slice_spacing or 1.0) * series.row_spacing * series.col_spacing
        findings.append(Finding(
            id=i,
            center_patient_mm=series.voxel_to_patient(k, r, c),
            slice_index=k,
            diameter_mm=diameter,
            volume_mm3=float((label == i).sum() * voxel_mm3),
            nodule_type="unknown",
            confidence=conf,
        ))
    return Prediction(findings=findings, label_volume=label)
```

Hợp đồng:

- Đầu vào `series`: dùng `series.load_hu()` để lấy khối ảnh đơn vị HU, `series.row_spacing`, `series.col_spacing`, `series.slice_spacing` để đổi sang mm.
- Đầu ra `findings`: danh sách `Finding` với toạ độ bệnh nhân (mm) tính bằng `series.voxel_to_patient(k, r, c)`.
- Đầu ra `label_volume`: mảng `uint8` shape `(n_lát, hàng, cột)`, 0 là nền, giá trị bằng `id` của nốt. Mỗi nốt phải có đúng một nhãn.
- Mô hình thật phải đặt `IS_DUMMY = False`, `MODEL_NAME` và `MODEL_VERSION` thật.
- `tests/test_model_contract.py` kiểm tra hợp đồng này; mô hình thật phải qua test đó.

## 8. Bước 7: Tạo DICOM SEG và SR

Mỗi nốt là một segment trong **DICOM SEG**; **DICOM SR** theo mẫu TID 1500 (Measurement Report) ghi đường kính và thể tích, liên kết tới segment. Cả hai thuộc cùng StudyInstanceUID, là series mới, không đụng tới ảnh gốc.

`ai_worker/pipeline/dicom_out.py`

```python
"""Tạo kết quả DICOM (SEG + SR) từ dự đoán của mô hình. KHÔNG sửa ảnh gốc."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from highdicom import AlgorithmIdentificationSequence
from highdicom.seg import (
    Segmentation,
    SegmentAlgorithmTypeValues,
    SegmentationTypeValues,
    SegmentDescription,
)
from highdicom.sr import (
    Comprehensive3DSR,
    ContainerContentItem,
    RelationshipTypeValues,
    TextContentItem,
    Measurement,
    MeasurementReport,
    ObservationContext,
    ObserverContext,
    DeviceObserverIdentifyingAttributes,
    ReferencedSegment,
    TrackingIdentifier,
    VolumetricROIMeasurementsAndQualitativeEvaluations,
)
from pydicom.sr.codedict import codes
from pydicom.uid import generate_uid

from .predict import Prediction
from .series import Series

MANUFACTURER = "LungAssist"
SOFTWARE_VERSION = "0.1.0"


def _label(pred: Prediction) -> str:
    return "AI " + pred.model_name + (" DUMMY" if pred.is_dummy else "") + " - chi de tham khao"


def build_seg(series: Series, pred: Prediction):
    """Một segment cho mỗi nốt. Trả về None nếu không có nốt nào."""
    if not pred.findings or pred.label_volume is None:
        return None
    algorithm = AlgorithmIdentificationSequence(
        name=pred.model_name, version=pred.model_version, family=codes.cid7162.ArtificialIntelligence
    )
    descriptions = [
        SegmentDescription(
            segment_number=f.id,
            segment_label=f"Nodule {f.id}",
            segmented_property_category=codes.SCT.MorphologicallyAbnormalStructure,
            segmented_property_type=codes.SCT.Nodule,
            algorithm_type=SegmentAlgorithmTypeValues.AUTOMATIC,
            algorithm_identification=algorithm,
        )
        for f in pred.findings
    ]
    return Segmentation(
        source_images=series.datasets,
        pixel_array=pred.label_volume,
        segmentation_type=SegmentationTypeValues.BINARY,
        segment_descriptions=descriptions,
        series_instance_uid=generate_uid(),
        series_number=901,
        sop_instance_uid=generate_uid(),
        instance_number=1,
        manufacturer=MANUFACTURER,
        manufacturer_model_name=pred.model_name,
        software_versions=pred.model_version,
        device_serial_number="0001",
        content_label="LUNGASSIST",
        content_description=_label(pred),
        series_description=_label(pred) + " (SEG)",
    )


def build_sr(series: Series, pred: Prediction, seg):
    """DICOM SR theo mẫu TID 1500 (Measurement Report), liên kết với SEG."""
    observer = ObserverContext(
        observer_type=codes.cid270.Device,
        observer_identifying_attributes=DeviceObserverIdentifyingAttributes(
            uid=generate_uid(), name=pred.model_name
        ),
    )
    groups = []
    if seg is not None:
        for f in pred.findings:
            groups.append(
                VolumetricROIMeasurementsAndQualitativeEvaluations(
                    tracking_identifier=TrackingIdentifier(uid=generate_uid(), identifier=f"Nodule {f.id}"),
                    referenced_segment=ReferencedSegment.from_segmentation(seg, segment_number=f.id),
                    finding_type=codes.SCT.Nodule,
                    measurements=[
                        Measurement(
                            name=codes.SCT.Diameter,
                            value=round(f.diameter_mm, 2),
                            unit=codes.UCUM.Millimeter,
                        ),
                        Measurement(
                            name=codes.SCT.Volume,
                            value=round(f.volume_mm3 or 0.0, 2),
                            unit=codes.UCUM.CubicMillimeter,
                        ),
                    ],
                )
            )
    evidence = list(series.datasets) + ([seg] if seg is not None else [])
    if groups:
        content = MeasurementReport(
            observation_context=ObservationContext(observer_device_context=observer),
            procedure_reported=codes.LN.CTUnspecifiedBodyRegion,
            imaging_measurements=groups,
        )[0]
    else:
        # Không có nốt (FR-OUT-009): TID 1500 bắt buộc phải có số đo, nên dùng SR văn bản đơn giản
        content = ContainerContentItem(name=codes.DCM.ImagingMeasurementReport)
        content.ContentSequence = [
            TextContentItem(
                name=codes.DCM.Summary,
                value="Khong phat hien not phoi o muc kich thuoc va dieu kien da cau hinh. " + _label(pred),
                relationship_type=RelationshipTypeValues.CONTAINS,
            )
        ]
    return Comprehensive3DSR(
        evidence=evidence,
        content=content,
        series_instance_uid=generate_uid(),
        series_number=902,
        sop_instance_uid=generate_uid(),
        instance_number=1,
        manufacturer=MANUFACTURER,
        series_description=_label(pred) + " (SR)",
    )


def write_outputs(series: Series, pred: Prediction, out_dir: Path) -> list:
    """Ghi file SEG và SR (nếu có) vào out_dir, trả về danh sách đường dẫn."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    seg = build_seg(series, pred)
    sr = build_sr(series, pred, seg)
    paths = []
    if seg is not None:
        p = out_dir / "result_seg.dcm"
        seg.save_as(str(p))
        paths.append(p)
    p = out_dir / "result_sr.dcm"
    sr.save_as(str(p))
    paths.append(p)
    return paths
```

Ghi chú:

- Ca không có nốt: TID 1500 bắt buộc có số đo, nên SR trong trường hợp này là SR văn bản đơn giản, không theo TID 1500 (FR-OUT-009).
- Mã "CT unspecified body region" dùng chung vì chưa chốt mã LOINC chuẩn cho CT ngực. Hãy xác nhận với hồ sơ viewer.
- Mô tả series không dấu ("chi de tham khao") để tránh lỗi bộ ký tự ở viewer cũ.
- Nên đối chiếu với DICOM Conformance Statement của viewer đích xem hỗ trợ SR/SEG đến đâu.

## 9. Bước 8: Nối PACS, công tắc, nhật ký, đường ống chính

**`pacs.py`**: các lời gọi Orthanc của worker (tải study, gửi kết quả). Gateway có phần gọi Orthanc riêng của nó.

`ai_worker/pipeline/pacs.py`

```python
"""Máy khách PACS. Bản này nói chuyện với Orthanc qua REST (chỉ để dev/thử).

PACS thật sẽ dùng DICOM (C-STORE/C-FIND) hoặc DICOMweb. Giữ mọi lời gọi PACS
trong lớp này để sau chỉ cần viết một lớp mới có cùng các hàm.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import requests


class OrthancClient:
    def __init__(self, base_url: str, user: str = "", password: str = "", timeout: int = 60):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        if user:
            self.session.auth = (user, password)

    def _get(self, path: str, **kwargs):
        r = self.session.get(self.base + path, timeout=self.timeout, **kwargs)
        r.raise_for_status()
        return r

    def study_uid(self, orthanc_id: str) -> str:
        return self._get(f"/studies/{orthanc_id}").json()["MainDicomTags"]["StudyInstanceUID"]

    def download_study(self, orthanc_id: str, dest: Path) -> None:
        """Tải cả study (zip) và giải nén vào dest."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        zip_path = dest / "_study.zip"
        r = self._get(f"/studies/{orthanc_id}/archive", stream=True)
        with open(zip_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(dest)   # zipfile tự loại bỏ đường dẫn tuyệt đối và ".."
        zip_path.unlink()

    def upload_instance(self, path: Path) -> dict:
        """Gửi một file DICOM vào PACS (Orthanc: POST /instances)."""
        r = self.session.post(
            self.base + "/instances",
            data=Path(path).read_bytes(),
            headers={"Content-Type": "application/dicom"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()

    def changes(self, since: int, limit: int = 100) -> dict:
        return self._get("/changes", params={"since": since, "limit": limit}).json()

    def last_change_seq(self) -> int:
        return int(self._get("/changes?last").json()["Last"])
```

**`control.py`**: công tắc tắt/bật.

`ai_worker/pipeline/control.py`

```python
"""Công tắc tắt/bật phân tích (FR-ADM-005). Tắt: redis-cli set lungassist:enabled 0"""
import redis

from . import config


def is_enabled(client=None) -> bool:
    client = client or redis.Redis.from_url(config.REDIS_URL)
    value = client.get(config.KILL_SWITCH_KEY)
    if value is None:
        return True            # chưa đặt thì coi là đang bật
    if isinstance(value, bytes):
        value = value.decode()
    return value != "0"
```

**`audit.py`**: nhật ký mỗi study một dòng.

`ai_worker/pipeline/audit.py`

```python
"""Nhật ký truy vết (FR-AUD-001): mỗi study một dòng JSON, chỉ ghi thêm."""
import datetime
import json
from pathlib import Path

from . import config


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def log(event: dict) -> None:
    directory = Path(config.SHARED_DIR) / "audit"
    directory.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": now_iso(), **event}, ensure_ascii=False)
    with open(directory / "audit.jsonl", "a", encoding="utf-8") as f:
        f.write(line + "\n")
```

**`runner.py`**: đường ống chính. Đọc kỹ, đây là phần quan trọng nhất.

`ai_worker/pipeline/runner.py`

```python
"""Đường ống chính: tải study -> kiểm tra -> mô hình -> tạo SEG/SR -> gửi về PACS."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import requests

from . import audit, config, control, dicom_out
from . import predict as predict_module
from .schema import AnalysisResult
from .series import read_dicom_dir, select_ct_series
from .validate import validate

UID_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")


def _noop(_step: str) -> None:
    pass


def run_pipeline(orthanc_id, client, predict_fn=None, is_enabled_fn=None, progress=_noop) -> AnalysisResult:
    predict_fn = predict_fn or predict_module.predict
    is_enabled_fn = is_enabled_fn or control.is_enabled
    started = time.time()
    uid = client.study_uid(orthanc_id)
    if not UID_RE.match(uid) or len(uid) > 64:          # chặn path traversal qua UID lạ
        raise ValueError("StudyInstanceUID không hợp lệ")

    study_dir = Path(config.SHARED_DIR) / uid
    dicom_dir, out_dir = study_dir / "dicom", study_dir / "out"
    result = AnalysisResult(study_instance_uid=uid, status="SKIPPED", processed_at=audit.now_iso())
    uploaded = []
    retrying = False

    try:
        if not is_enabled_fn():
            result.skip_reason = "ANALYSIS_DISABLED"
            return result

        progress("Đang tải study từ PACS")
        client.download_study(orthanc_id, dicom_dir)
        series = select_ct_series(read_dicom_dir(dicom_dir))

        progress("Đang kiểm tra điều kiện đầu vào")
        check = validate(series)
        if not check.ok:
            result.skip_reason = ",".join(check.reasons)   # FR-VAL-002: không phân tích, không trả kết quả
            return result

        # Thử lại sau lỗi mạng: dùng lại file đã tạo để không sinh SOPInstanceUID mới (tránh trùng kết quả)
        saved_json = study_dir / "ai_result.json"
        existing = sorted(out_dir.glob("*.dcm")) if out_dir.exists() else []
        if existing and saved_json.exists():
            result = AnalysisResult.model_validate_json(saved_json.read_text(encoding="utf-8"))
            paths = existing
        else:
            progress("Đang chạy mô hình")
            pred = predict_fn(series)
            progress("Đang tạo DICOM SEG và SR")
            paths = dicom_out.write_outputs(series, pred, out_dir)
            result = result.model_copy(update=dict(
                status="COMPLETED", model_name=pred.model_name, model_version=pred.model_version,
                is_dummy=pred.is_dummy, findings=pred.findings,
            ))
            saved_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")

        progress("Đang gửi kết quả về PACS")
        for p in paths:
            uploaded.append(client.upload_instance(p).get("ID"))
        return result

    except requests.RequestException:
        retrying = True
        raise                                            # để Celery thử lại
    except Exception as exc:                             # lỗi khác: ghi nhận, không gửi gì về PACS
        result = result.model_copy(update=dict(status="FAILED", skip_reason=f"{type(exc).__name__}: {exc}"[:300]))
        return result
    finally:
        result.processing_seconds = round(time.time() - started, 2)
        audit.log({
            "study_uid": uid, "orthanc_id": orthanc_id, "status": "RETRY" if retrying else result.status,
            "reason": result.skip_reason, "model": f"{result.model_name} {result.model_version}".strip(),
            "is_dummy": result.is_dummy, "n_findings": len(result.findings),
            "uploaded": uploaded, "seconds": result.processing_seconds,
        })
        if config.CLEANUP_DICOM and not retrying and result.status != "FAILED":
            shutil.rmtree(dicom_dir, ignore_errors=True)  # NFR-SEC-003: không giữ ảnh lâu hơn cần thiết
            if uploaded:
                shutil.rmtree(out_dir, ignore_errors=True)
```

Các quyết định thiết kế trong `runner.py`:

- UID lạ bị từ chối, nên không thể dùng URL để thoát khỏi thư mục làm việc.
- Lỗi mạng hoặc PACS (`requests.RequestException`) được ném tiếp để Celery **thử lại**; các file kết quả đã tạo được giữ lại để lần thử sau dùng đúng SOPInstanceUID cũ, nên PACS không bị trùng series.
- Lỗi khác (ví dụ mô hình lỗi) cho trạng thái `FAILED` và **không gửi gì** về PACS.
- Nhật ký luôn được ghi (`finally`). Ảnh DICOM tạm bị xoá sau khi xong (`CLEANUP_DICOM`).

## 10. Bước 9: Celery worker

Thay `ai_worker/tasks.py`

```python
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
    autoretry_for=(requests.RequestException,),   # lỗi mạng/PACS: thử lại có giãn cách
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=3,
)
def analyze_study(self, orthanc_study_id: str) -> dict:
    client = OrthancClient(config.ORTHANC_URL, config.ORTHANC_USER, config.ORTHANC_PASSWORD)

    def progress(step: str) -> None:
        self.update_state(state="PROCESSING", meta={"step": step})

    return run_pipeline(orthanc_study_id, client, progress=progress).model_dump(mode="json")
```

`ai_worker/requirements.txt`

```text
celery[redis]==5.7.0
numpy==2.5.4
pydicom==3.0.2
highdicom==0.28.2
pydantic==2.14.3
requests==2.34.2
```

`ai_worker/Dockerfile`

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["celery", "-A", "tasks.celery_app", "worker", "--loglevel=info", "--concurrency=1"]
```

Phiên bản đã ghim đúng bộ đã chạy test. Nếu nâng cấp, chạy lại bộ test ở Bước 12.

## 11. Bước 10: Gateway nhận ca mới

`gateway/gateway.py`

```python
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
    info.raise_for_status()
    uid = info.json()["MainDicomTags"]["StudyInstanceUID"]
    if r.set(f"lungassist:seen:{uid}", "1", nx=True, ex=SEEN_TTL_SECONDS):
        celery_app.send_task("analyze_study", args=[orthanc_id])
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
    r.set(LAST_SEQ_KEY, data["Last"])
    return int(data["Last"]), bool(data["Done"])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    r = redis.Redis.from_url(REDIS_URL)
    celery_app = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)
    session = requests.Session()
    session.auth = (ORTHANC_USER, ORTHANC_PASSWORD)

    saved = r.get(LAST_SEQ_KEY)
    last = int(saved) if saved is not None else None
    while last is None:                      # chờ Orthanc sẵn sàng
        try:
            resp = session.get(f"{ORTHANC_URL}/changes?last", timeout=10)
            resp.raise_for_status()
            last = int(resp.json()["Last"])
            r.set(LAST_SEQ_KEY, last)
        except requests.RequestException as exc:
            log.warning("Chưa kết nối được Orthanc: %s", exc)
            time.sleep(5)

    log.info("Bắt đầu theo dõi từ thay đổi số %s", last)
    while True:
        try:
            last, done = poll_once(r, celery_app, session, last)
            if done:
                time.sleep(POLL_SECONDS)
        except requests.RequestException as exc:
            log.warning("Lỗi khi hỏi Orthanc: %s", exc)
            time.sleep(5)


if __name__ == "__main__":
    main()
```

`gateway/requirements.txt`

```text
celery[redis]==5.7.0
requests==2.34.2
```

`gateway/Dockerfile`

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "gateway.py"]
```

Lưu ý: lần chạy đầu tiên gateway bắt đầu từ thay đổi **mới nhất** của Orthanc, không xử lý lại các study cũ. Muốn xử lý một study cũ, dùng API chạy lại thủ công ở Bước 11.

## 12. Bước 11: Backend (bản sửa)

Thay `backend/main.py`. Thay đổi: kiểm tra định dạng ID, CORS chỉ cho địa chỉ khai báo, thêm `/api/health`, không còn trả lỗi thô.

`backend/main.py`

```python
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
```

`backend/requirements.txt`

```text
fastapi==0.162.0
uvicorn==0.50.0
celery[redis]==5.7.0
```

`backend/Dockerfile`

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```

## 13. Bước 12: Bộ test (harness)

**Cách chạy (không cần Docker):**

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r ai_worker/requirements.txt -r gateway/requirements.txt -r backend/requirements.txt -r tests/requirements.txt
pytest tests -q
```

**Kết quả mong đợi:** `22 passed`.

| File test | Kiểm tra gì | Yêu cầu SRS |
|---|---|---|
| `test_validate.py` | Lát dày, thiếu lát, ít lát, không phải CT bị chặn | FR-VAL-001, 002 |
| `test_model_contract.py` | Hợp đồng `predict()`, nhãn `is_dummy` | FR-OUT-006 |
| `test_dicom_out.py` | SEG/SR là series mới cùng study, ảnh gốc không đổi, ca không nốt vẫn có SR, đọc ngược khớp pixel | FR-OUT-001, 004, 009 |
| `test_pipeline_http.py` | Chạy đường ống đầy đủ với Orthanc giả: trả đúng SEG+SR, bỏ qua ca không đạt, công tắc, lỗi mô hình không gửi gì, thử lại không trùng, nhật ký, xoá ảnh tạm | FR-OUT, FR-VAL, FR-ADM-005, FR-AUD-001, NFR-SEC-003 |
| `test_gateway_backend.py` | Gateway chỉ đẩy mỗi study một lần (chặn vòng lặp), công tắc mặc định bật, backend chặn ID lạ | FR-INT-003 |
| `test_celery_task.py` | Task Celery chạy đầu-cuối (chế độ eager) | NFR-REL |
| `e2e_orthanc.py` | **Chạy tay** với Orthanc thật ở Bước 13 | Nghiệm thu |

**Các file của harness:**

`tests/requirements.txt`

```text
pytest
fakeredis
httpx
```

`tests/conftest.py`

```python
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "ai_worker", ROOT / "gateway", ROOT / "backend", ROOT / "tests"):
    sys.path.insert(0, str(p))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def shared_dir(tmp_path, monkeypatch):
    """Mỗi test dùng thư mục chung tạm riêng."""
    from pipeline import config
    monkeypatch.setattr(config, "SHARED_DIR", str(tmp_path / "shared"))
    return tmp_path / "shared"
```

`tests/synth_ct.py`

```python
"""Tạo ca CT ngực TỔNG HỢP (không phải ảnh thật) để chạy thử đường ống."""
import datetime
import io

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid, PYDICOM_IMPLEMENTATION_UID

CT_IMAGE_STORAGE = "1.2.840.10008.5.1.4.1.1.2"


def make_study(n_slices=40, thickness=1.5, rows=64, cols=64, pixel_spacing=(0.8, 0.8),
               study_uid=None, patient_id="SYNTH001"):
    """Trả về list[Dataset] của một series CT tổng hợp."""
    study_uid = study_uid or generate_uid()
    series_uid = generate_uid()
    for_uid = generate_uid()
    now = datetime.datetime.now()
    rng = np.random.default_rng(0)
    out = []
    for k in range(n_slices):
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CT_IMAGE_STORAGE
        sop_uid = generate_uid()
        meta.MediaStorageSOPInstanceUID = sop_uid
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        meta.ImplementationClassUID = PYDICOM_IMPLEMENTATION_UID

        ds = Dataset()
        ds.file_meta = meta
        ds.SOPClassUID = CT_IMAGE_STORAGE
        ds.SOPInstanceUID = sop_uid
        ds.StudyInstanceUID = study_uid
        ds.SeriesInstanceUID = series_uid
        ds.FrameOfReferenceUID = for_uid
        ds.PatientName = "TEST^SYNTHETIC"
        ds.PatientID = patient_id
        ds.PatientBirthDate = ""
        ds.PatientSex = "O"
        ds.StudyDate = now.strftime("%Y%m%d")
        ds.StudyTime = now.strftime("%H%M%S")
        ds.ContentDate = ds.StudyDate
        ds.ContentTime = ds.StudyTime
        ds.AccessionNumber = "ACC0001"
        ds.StudyID = "1"
        ds.ReferringPhysicianName = ""
        ds.Modality = "CT"
        ds.BodyPartExamined = "CHEST"
        ds.Manufacturer = "SYNTH"
        ds.SeriesNumber = 1
        ds.InstanceNumber = k + 1
        ds.SliceThickness = thickness
        ds.ImagePositionPatient = [-25.0, -25.0, float(k * thickness)]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.PixelSpacing = list(pixel_spacing)
        ds.Rows, ds.Columns = rows, cols
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1
        ds.RescaleIntercept = -1024
        ds.RescaleSlope = 1
        px = rng.integers(-900, -700, size=(rows, cols)).astype(np.int16)
        ds.PixelData = px.tobytes()
        out.append(ds)
    return out


def to_bytes(ds):
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()
```

`tests/fake_orthanc.py`

```python
"""Orthanc GIẢ chạy trong bộ nhớ, đủ các endpoint mà đường ống dùng. Chỉ để test, không cần Docker."""
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pydicom


class FakeOrthanc:
    def __init__(self):
        self.instances = {}      # sop_uid -> bytes
        self.changes = []        # [{"Seq", "ChangeType", "ID", ...}]
        self.uploaded = []       # sop_uid của các instance được POST /instances
        self.fail_posts = 0      # số lần POST đầu tiên sẽ trả lỗi 503 (để thử cơ chế thử lại)
        self._server = None

    # ---- tiện ích cho test ----
    def add_study(self, datasets, to_bytes):
        study_uid = str(datasets[0].StudyInstanceUID)
        for ds in datasets:
            self.instances[str(ds.SOPInstanceUID)] = to_bytes(ds)
        oid = self.orthanc_id(study_uid)
        self.changes.append({"Seq": len(self.changes) + 1, "ChangeType": "StableStudy",
                             "ID": oid, "ResourceType": "Study"})
        return oid

    @staticmethod
    def orthanc_id(study_uid):
        import hashlib
        h = hashlib.sha1(study_uid.encode()).hexdigest()
        return "-".join(h[i:i + 8] for i in range(0, 40, 8))

    def _study_instances(self, oid):
        out = []
        for raw in self.instances.values():
            ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
            if self.orthanc_id(str(ds.StudyInstanceUID)) == oid:
                out.append(raw)
        return out

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query, keep_blank_values=True)
                if u.path == "/changes":
                    if "last" in q:
                        last = fake.changes[-1]["Seq"] if fake.changes else 0
                        return self._json({"Changes": [], "Done": True, "Last": last})
                    since = int(q.get("since", ["0"])[0])
                    limit = int(q.get("limit", ["100"])[0])
                    sel = [c for c in fake.changes if c["Seq"] > since][:limit]
                    last = sel[-1]["Seq"] if sel else since
                    done = last >= (fake.changes[-1]["Seq"] if fake.changes else 0)
                    return self._json({"Changes": sel, "Done": done, "Last": last})
                parts = u.path.strip("/").split("/")
                if len(parts) == 2 and parts[0] == "studies":
                    insts = fake._study_instances(parts[1])
                    if not insts:
                        return self._json({}, 404)
                    ds = pydicom.dcmread(io.BytesIO(insts[0]), stop_before_pixels=True)
                    return self._json({"MainDicomTags": {"StudyInstanceUID": str(ds.StudyInstanceUID)}})
                if len(parts) == 3 and parts[0] == "studies" and parts[2] == "archive":
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w") as z:
                        for i, raw in enumerate(fake._study_instances(parts[1])):
                            z.writestr(f"study/{i:05d}.dcm", raw)
                    body = buf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._json({}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n)
                if fake.fail_posts > 0:
                    fake.fail_posts -= 1
                    return self._json({"error": "unavailable"}, 503)
                ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
                sop = str(ds.SOPInstanceUID)
                status = "AlreadyStored" if sop in fake.instances else "Success"
                fake.instances[sop] = raw
                fake.uploaded.append(sop)
                return self._json({"ID": sop[-12:], "Status": status})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self):
        if self._server:
            self._server.shutdown()
```

`tests/test_validate.py`

```python
"""Kịch bản 2 trong SRS: study không đạt điều kiện thì không phân tích (FR-VAL-001, FR-VAL-002)."""
from pipeline.series import select_ct_series
from pipeline.validate import validate
from synth_ct import make_study


def test_valid_study_passes():
    result = validate(select_ct_series(make_study(40, 1.5)))
    assert result.ok and result.reasons == []


def test_thickness_too_large():
    result = validate(select_ct_series(make_study(40, 5.0)))
    assert not result.ok and "SLICE_THICKNESS_EXCEEDED" in result.reasons


def test_too_few_slices():
    result = validate(select_ct_series(make_study(10, 1.5)))
    assert "TOO_FEW_SLICES" in result.reasons


def test_missing_slices_detected():
    ds = make_study(40, 1.5)
    del ds[20]            # bỏ một lát cắt giữa chừng
    result = validate(select_ct_series(ds))
    assert "MISSING_SLICES" in result.reasons


def test_no_ct_series():
    ds = make_study(40, 1.5)
    for d in ds:
        d.Modality = "MR"
    assert validate(select_ct_series(ds)).reasons == ["NO_CT_SERIES"]
```

`tests/test_model_contract.py`

```python
"""Hợp đồng mô hình: S và Q thay predict() thì các test này vẫn phải qua."""
import numpy as np

from pipeline.predict import predict
from pipeline.schema import AnalysisResult
from pipeline.series import select_ct_series
from synth_ct import make_study


def test_prediction_contract():
    series = select_ct_series(make_study(40, 1.5))
    pred = predict(series)
    assert pred.label_volume.shape == (series.n_slices, series.rows, series.cols)
    assert pred.label_volume.dtype == np.uint8
    ids = {f.id for f in pred.findings}
    assert ids == set(np.unique(pred.label_volume)) - {0}       # mỗi nốt có đúng một nhãn trong mặt nạ
    for f in pred.findings:
        assert 0.0 <= f.confidence <= 1.0 and f.diameter_mm > 0


def test_dummy_flag_and_reference_only():
    series = select_ct_series(make_study(40, 1.5))
    pred = predict(series)
    result = AnalysisResult(study_instance_uid="1.2.3", status="COMPLETED", is_dummy=pred.is_dummy,
                            findings=pred.findings)
    assert result.is_dummy and result.for_reference_only          # FR-OUT-006
```

`tests/test_dicom_out.py`

```python
"""Kịch bản 1 trong SRS: kết quả là series MỚI cùng StudyInstanceUID, ảnh gốc không đổi (FR-OUT-001, 004)."""
import hashlib

import pydicom

from pipeline import dicom_out
from pipeline.predict import Prediction, predict
from pipeline.series import select_ct_series
from synth_ct import make_study, to_bytes


def test_seg_and_sr_are_new_series_same_study(tmp_path):
    datasets = make_study(40, 1.5)
    before = [hashlib.sha256(to_bytes(d)).hexdigest() for d in datasets]
    series = select_ct_series(datasets)

    paths = dicom_out.write_outputs(series, predict(series), tmp_path)

    assert [p.name for p in paths] == ["result_seg.dcm", "result_sr.dcm"]
    for p in paths:
        ds = pydicom.dcmread(p)
        assert ds.StudyInstanceUID == series.study_uid          # cùng study
        assert ds.SeriesInstanceUID != series.series_uid        # series mới
        assert "tham khao" in ds.SeriesDescription               # nhãn "chỉ để tham khảo"
    assert before == [hashlib.sha256(to_bytes(d)).hexdigest() for d in datasets]   # ảnh gốc không đổi


def test_sr_has_measurements_for_each_nodule(tmp_path):
    series = select_ct_series(make_study(40, 1.5))
    pred = predict(series)
    paths = dicom_out.write_outputs(series, pred, tmp_path)
    sr = pydicom.dcmread(paths[1])
    text = str(sr.ContentSequence)
    assert text.count("Nodule 1") >= 1 and text.count("Nodule 2") >= 1


def test_no_findings_still_returns_sr(tmp_path):
    """FR-OUT-009: ca không có nốt vẫn có kết quả để bác sĩ biết ca đã được phân tích."""
    series = select_ct_series(make_study(40, 1.5))
    empty = Prediction(findings=[], label_volume=None)
    paths = dicom_out.write_outputs(series, empty, tmp_path)
    assert [p.name for p in paths] == ["result_sr.dcm"]


def test_seg_and_sr_round_trip(tmp_path):
    """Đọc ngược SEG/SR bằng highdicom: số pixel mỗi nốt khớp, SR theo mẫu TID 1500."""
    import highdicom as hd

    series = select_ct_series(make_study(40, 1.5))
    pred = predict(series)
    seg_path, sr_path = dicom_out.write_outputs(series, pred, tmp_path)

    seg = hd.seg.segread(str(seg_path))
    assert seg.number_of_segments == len(pred.findings)
    uids = [d.SOPInstanceUID for d in series.datasets]
    for f in pred.findings:
        got = seg.get_pixels_by_source_instance(source_sop_instance_uids=uids, segment_numbers=[f.id]).sum()
        assert int(got) == int((pred.label_volume == f.id).sum())

    sr = pydicom.dcmread(sr_path)
    assert sr.ContentTemplateSequence[0].TemplateIdentifier == "1500"
    hd.sr.srread(str(sr_path))           # đọc lại được, không lỗi cấu trúc
```

`tests/test_pipeline_http.py`

```python
"""Chạy đường ống thật (tải, kiểm tra, mô hình, tạo SEG/SR, gửi) với Orthanc GIẢ qua HTTP thật."""
import hashlib
import io

import pydicom
import pytest
import requests

from fake_orthanc import FakeOrthanc
from pipeline import config
from pipeline.pacs import OrthancClient
from pipeline.runner import run_pipeline
from synth_ct import make_study, to_bytes


@pytest.fixture
def orthanc():
    fake = FakeOrthanc()
    fake.url = fake.start()
    yield fake
    fake.stop()


def _client(fake):
    return OrthancClient(fake.url, "demo", "demo", timeout=10)


def _modalities(fake, study_uid):
    out = []
    for raw in fake.instances.values():
        ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
        if str(ds.StudyInstanceUID) == study_uid:
            out.append(ds.Modality)
    return sorted(out)


def test_happy_path_returns_seg_and_sr_and_keeps_originals(orthanc):
    datasets = make_study(40, 1.5)
    study_uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)
    originals = {sop: hashlib.sha256(raw).hexdigest() for sop, raw in orthanc.instances.items()}

    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)

    assert result.status == "COMPLETED" and result.is_dummy and result.for_reference_only
    assert len(result.findings) == 2
    mods = _modalities(orthanc, study_uid)
    assert mods.count("CT") == 40 and mods.count("SEG") == 1 and mods.count("SR") == 1
    for sop, digest in originals.items():                      # ảnh gốc không đổi một byte
        assert hashlib.sha256(orthanc.instances[sop]).hexdigest() == digest


def test_invalid_study_is_not_analyzed(orthanc):
    datasets = make_study(40, 5.0)                              # lát dày 5 mm
    oid = orthanc.add_study(datasets, to_bytes)
    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    assert result.status == "SKIPPED" and "SLICE_THICKNESS_EXCEEDED" in result.skip_reason
    assert orthanc.uploaded == []                               # không gửi gì về PACS


def test_kill_switch_stops_analysis(orthanc):
    oid = orthanc.add_study(make_study(40, 1.5), to_bytes)
    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: False)
    assert result.status == "SKIPPED" and result.skip_reason == "ANALYSIS_DISABLED"
    assert orthanc.uploaded == []


def test_model_error_sends_nothing(orthanc):
    oid = orthanc.add_study(make_study(40, 1.5), to_bytes)

    def broken_model(_series):
        raise RuntimeError("model crashed")

    result = run_pipeline(oid, _client(orthanc), predict_fn=broken_model, is_enabled_fn=lambda: True)
    assert result.status == "FAILED" and "model crashed" in result.skip_reason
    assert orthanc.uploaded == []


def test_retry_after_pacs_error_does_not_duplicate_results(orthanc):
    datasets = make_study(40, 1.5)
    study_uid = str(datasets[0].StudyInstanceUID)
    oid = orthanc.add_study(datasets, to_bytes)

    orthanc.fail_posts = 1                                      # lần gửi đầu tiên bị PACS từ chối (503)
    with pytest.raises(requests.RequestException):
        run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)

    result = run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)   # Celery thử lại
    assert result.status == "COMPLETED"
    mods = _modalities(orthanc, study_uid)
    assert mods.count("SEG") == 1 and mods.count("SR") == 1


def test_audit_log_written(orthanc, shared_dir):
    oid = orthanc.add_study(make_study(40, 1.5), to_bytes)
    run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    lines = (shared_dir / "audit" / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert '"status": "COMPLETED"' in lines[-1] and "dummy-nodule-detector" in lines[-1]


def test_temporary_images_are_removed_after_success(orthanc, shared_dir):
    datasets = make_study(40, 1.5)
    oid = orthanc.add_study(datasets, to_bytes)
    run_pipeline(oid, _client(orthanc), is_enabled_fn=lambda: True)
    study_dir = shared_dir / str(datasets[0].StudyInstanceUID)
    assert not (study_dir / "dicom").exists() and not (study_dir / "out").exists()   # NFR-SEC-003
    assert (study_dir / "ai_result.json").exists()
```

`tests/test_gateway_backend.py`

```python
import fakeredis
from fastapi.testclient import TestClient

import gateway
import main as backend
from fake_orthanc import FakeOrthanc
from pipeline import control
from synth_ct import make_study, to_bytes

import requests


class FakeCelery:
    def __init__(self):
        self.sent = []

    def send_task(self, name, args=None):
        self.sent.append((name, args))


def test_gateway_dispatches_each_study_once(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    monkeypatch.setattr(gateway, "ORTHANC_URL", url)
    try:
        oid = fake.add_study(make_study(5), to_bytes)
        r, celery, session = fakeredis.FakeStrictRedis(), FakeCelery(), requests.Session()

        last, done = gateway.poll_once(r, celery, session, since=0)
        assert celery.sent == [("analyze_study", [oid])] and done

        # Kết quả AI gửi về làm Orthanc báo study ổn định lần nữa: KHÔNG được xử lý lại
        fake.changes.append({"Seq": last + 1, "ChangeType": "StableStudy", "ID": oid, "ResourceType": "Study"})
        gateway.poll_once(r, celery, session, since=last)
        assert len(celery.sent) == 1
    finally:
        fake.stop()


def test_kill_switch_default_on_and_off():
    r = fakeredis.FakeStrictRedis()
    assert control.is_enabled(r) is True
    r.set("lungassist:enabled", "0")
    assert control.is_enabled(r) is False
    r.set("lungassist:enabled", "1")
    assert control.is_enabled(r) is True


def test_backend_rejects_bad_ids_and_accepts_good_ones(monkeypatch):
    sent = []

    class T:
        id = "task-1"

    monkeypatch.setattr(backend.celery_client, "send_task", lambda name, args=None: sent.append(args) or T())
    client = TestClient(backend.app)
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.post("/api/studies/..%2F..%2Fetc/analyze").status_code in (404, 422)
    assert client.post("/api/studies/not-an-id/analyze").status_code == 422
    good = "0a1b2c3d-0a1b2c3d-0a1b2c3d-0a1b2c3d-0a1b2c3d"
    assert client.post(f"/api/studies/{good}/analyze").json()["status"] == "QUEUED"
    assert sent == [[good]]
```

`tests/test_celery_task.py`

```python
"""Chạy task Celery ở chế độ eager (không cần Redis) với Orthanc giả."""
import pytest

import tasks
from fake_orthanc import FakeOrthanc
from pipeline import config, control
from synth_ct import make_study, to_bytes


def test_celery_task_runs_end_to_end(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    try:
        oid = fake.add_study(make_study(40, 1.5), to_bytes)
        monkeypatch.setattr(config, "ORTHANC_URL", url)
        monkeypatch.setattr(control, "is_enabled", lambda client=None: True)
        tasks.celery_app.conf.update(task_always_eager=True, task_eager_propagates=True,
                                     result_backend="cache+memory://")
        result = tasks.analyze_study.apply(args=[oid]).get()
        assert result["status"] == "COMPLETED" and result["is_dummy"] is True
        assert len(result["findings"]) == 2 and len(fake.uploaded) == 2
    finally:
        fake.stop()
```

`tests/e2e_orthanc.py`

```python
"""Kiểm thử đầu-cuối với Orthanc THẬT (chạy sau `docker compose up -d --build`).

Kịch bản A: study hợp lệ  -> phải xuất hiện thêm series SEG và SR, ảnh gốc không đổi.
Kịch bản B: lát dày 5 mm  -> KHÔNG được có series AI nào.
"""
import argparse
import hashlib
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from synth_ct import make_study, to_bytes  # noqa: E402


def upload(session, base, datasets):
    digests, study_id = {}, None
    for ds in datasets:
        raw = to_bytes(ds)
        r = session.post(f"{base}/instances", data=raw, headers={"Content-Type": "application/dicom"})
        r.raise_for_status()
        info = r.json()
        digests[info["ID"]] = hashlib.sha256(raw).hexdigest()
        study_id = info["ParentStudy"]
    return study_id, digests


def modalities(session, base, study_id):
    r = session.get(f"{base}/studies/{study_id}/series", params={"expand": 1})
    r.raise_for_status()
    return sorted(s["MainDicomTags"].get("Modality", "?") for s in r.json())


def wait_for(session, base, study_id, wanted, timeout):
    start = time.time()
    while time.time() - start < timeout:
        mods = modalities(session, base, study_id)
        if all(w in mods for w in wanted):
            return mods, time.time() - start
        time.sleep(3)
    return modalities(session, base, study_id), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8042")
    ap.add_argument("--user", default="demo")
    ap.add_argument("--password", default="demo")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    s = requests.Session()
    s.auth = (a.user, a.password)
    ok = True

    print("A. Study hợp lệ ...")
    study_id, digests = upload(s, a.url, make_study(40, 1.5))
    mods, secs = wait_for(s, a.url, study_id, ["SEG", "SR"], a.timeout)
    print("   Các series:", mods, f"({secs:.0f}s)" if secs else "(HẾT GIỜ)")
    ok &= secs is not None
    for inst_id, digest in digests.items():
        stored = hashlib.sha256(s.get(f"{a.url}/instances/{inst_id}/file").content).hexdigest()
        if stored != digest:
            print("   LỖI: ảnh gốc bị thay đổi:", inst_id)
            ok = False
    print("   Ảnh gốc không đổi:", ok)

    print("B. Lát cắt dày 5 mm (phải bị bỏ qua) ...")
    study_id, _ = upload(s, a.url, make_study(40, 5.0))
    time.sleep(45)   # chờ study ổn định (10s) + gateway + worker
    mods = modalities(s, a.url, study_id)
    print("   Các series:", mods)
    if "SEG" in mods or "SR" in mods:
        print("   LỖI: ca không đạt điều kiện nhưng vẫn có kết quả AI")
        ok = False

    print("KẾT QUẢ:", "ĐẠT" if ok else "KHÔNG ĐẠT")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
```

## 14. Bước 13: Chạy thật trên Docker và kiểm tra

Đây là phần **chưa được chạy thử**; làm từng mục và dừng lại khi có điểm không khớp.

**13.1 Dựng hệ thống**

```bash
docker compose up -d --build
docker compose ps
```

Kiểm tra: 5 dịch vụ `orthanc`, `redis`, `gateway`, `ai_worker`, `backend` đang chạy (`running`).

```bash
docker compose logs gateway --tail 20
docker compose logs ai_worker --tail 20
```

Kiểm tra: log gateway có dòng "Bắt đầu theo dõi từ thay đổi số ..."; log worker có chữ `ready`. Không có dòng lỗi kết nối Redis hoặc Orthanc.

**13.2 Chạy kịch bản tự động với Orthanc thật**

```bash
pip install -r ai_worker/requirements.txt -r tests/requirements.txt requests
python tests/e2e_orthanc.py
```

Kết quả mong đợi: kịch bản A in ra các series gồm `CT`, `SEG`, `SR` và "Ảnh gốc không đổi: True"; kịch bản B không có `SEG`/`SR`; dòng cuối "KẾT QUẢ: ĐẠT". Mất khoảng 1 đến 2 phút.

**13.3 Xem nhật ký truy vết**

```bash
cat shared_data/audit/audit.jsonl
```

Mỗi study một dòng JSON, có `status` (`COMPLETED` hoặc `SKIPPED` kèm `reason`), phiên bản mô hình, `is_dummy`, số nốt, thời gian xử lý.

**13.4 Thử công tắc tắt/bật**

```bash
docker compose exec redis redis-cli set lungassist:enabled 0   # tắt phân tích
# gửi thêm một ca vào Orthanc: ca đó bị bỏ qua, nhật ký ghi ANALYSIS_DISABLED, PACS vẫn bình thường
docker compose exec redis redis-cli set lungassist:enabled 1   # bật lại
```

**13.5 Xem kết quả trên viewer (rủi ro lớn nhất của dự án)**

Mở http://localhost:8042, đăng nhập `demo`/`demo`, mở study vừa gửi, kiểm tra:

1. Thấy 3 series: CT gốc, SEG, SR, mô tả có chữ "AI ... DUMMY - chi de tham khao".
2. Viewer Stone có sẵn chủ yếu xem ảnh CT. **Để xem SEG và SR cần viewer hỗ trợ**, ví dụ OHIF. Orthanc cho phép bật plugin OHIF; xem tài liệu image `orthancteam/orthanc` để biết biến môi trường đúng, hoặc dùng các mẫu cấu hình có OHIF trong kho `orthanc-setup-samples`.
3. Ghi lại: viewer nào hiện được mặt nạ SEG? hiện được số đo SR không? Kết quả này quyết định có cần làm thêm phương án ảnh chú thích dự phòng (FR-OUT-005).

**13.6 Chạy lại thủ công và theo dõi tiến độ (quản trị)**

```bash
curl http://localhost:8000/api/health
# Lấy ID study của Orthanc:
curl -u demo:demo http://localhost:8042/studies
# Chạy lại một study:
curl -X POST http://localhost:8000/api/studies/<ID-study-orthanc>/analyze
curl http://localhost:8000/api/tasks/<task_id>
```

Chạy lại thủ công tạo thêm series kết quả mới trong PACS; đây là chủ ý (FR-INT-005), nên chỉ dùng khi cần.

## 15. Bước 14: Đối chiếu với SRS

| Yêu cầu | Trạng thái | Ghi chú |
|---|---|---|
| FR-INT-001 nhận study từ PACS | Một phần | Đang dùng Orthanc REST để dev; DICOM C-STORE/DICOMweb cho PACS thật chưa làm |
| FR-INT-003 không xử lý trùng | Đạt (có test) | Khoá theo StudyInstanceUID; ngoài ra còn cửa chạy lại thủ công |
| FR-VAL-001, 002 | Đạt (có test) | Ngưỡng là giả định T=2,5 mm, S=30 lát |
| FR-VAL-003, 004 (chất lượng ảnh) | Một phần | Có phát hiện thiếu lát; chưa phát hiện nhiễu |
| FR-OUT-001, 002, 004 | Đạt (có test) | SEG, SR TID 1500, series mới, ảnh gốc không đổi |
| FR-OUT-005 ảnh chú thích dự phòng | **Chưa làm** | Phụ thuộc kết quả Bước 13.5 |
| FR-OUT-006 nhãn "chỉ tham khảo" | Đạt (có test) | `is_dummy`, mô tả series |
| FR-OUT-007 thử lại khi PACS lỗi | Đạt (có test) | Celery thử lại, không trùng kết quả |
| FR-OUT-009 ca không có nốt | Đạt (có test) | SR văn bản đơn giản |
| FR-PRI cờ ưu tiên | **Chưa làm** | Chưa chốt cách PACS/RIS nhận cờ |
| FR-ADM-005 công tắc tắt | Đạt (có test) | Qua Redis |
| FR-AUD-001 nhật ký mỗi study | Một phần | Có nhật ký; chưa có mã băm trọng số mô hình, chưa chống sửa (FR-AUD-002) |
| NFR-SEC-003 xoá ảnh tạm | Đạt (có test) | `CLEANUP_DICOM` |
| NFR-REL-002 không mất ca | Một phần | `acks_late`; cần thử thực tế khi worker chết |
| CON-01 chạy tại viện | Đạt | Mọi thứ chạy cục bộ trong compose |
| NFR-PERF-001 thời gian xử lý | **Chưa đo** | Mô hình giả; đo lại khi có mô hình thật và CT thật |

## 16. Xử lý sự cố

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `docker compose up` báo cổng 8042 hoặc 4242 đang dùng | Còn container Orthanc cũ ở bài trước | `docker ps`, rồi `docker stop <tên>` |
| Gateway log "Chưa kết nối được Orthanc" | Orthanc chưa khởi động xong, hoặc sai tài khoản | Đợi vài giây; kiểm tra `ORTHANC_USER`/`ORTHANC_PASSWORD` khớp `ORTHANC__REGISTERED_USERS` |
| Gửi ca vào nhưng không có kết quả | Study chưa "ổn định", hoặc đã xử lý trước đó (khoá chống trùng 7 ngày), hoặc bị bỏ qua | Xem `audit.jsonl`; để chạy lại một study cũ dùng API ở 13.6 |
| `audit.jsonl` ghi `SKIPPED` với `SLICE_THICKNESS_EXCEEDED` trên ca thật | Ngưỡng giả định 2,5 mm quá thấp cho ca của bạn | Đổi `MAX_SLICE_THICKNESS_MM` trong compose, ghi lại giá trị đã chốt với bác sĩ |
| Worker log lỗi 401 từ Orthanc | Sai mật khẩu | Sửa biến môi trường của `ai_worker` |
| `pytest` báo `ModuleNotFoundError: pipeline` | Chạy `pytest` sai thư mục | Chạy từ thư mục gốc `hospital-ct-app` (đã có `tests/conftest.py` thêm đường dẫn) |
| Kết quả có trong PACS nhưng viewer không hiện mặt nạ hoặc số đo | Viewer không hỗ trợ SEG/SR | Dùng OHIF, hoặc làm thêm ảnh chú thích dự phòng (FR-OUT-005) |

## 17. Việc còn lại (đừng bỏ qua)

1. **Chạy Bước 13 và báo lại kết quả**, đặc biệt 13.5 (viewer có hiện được kết quả không).
2. **Giao tiếp PACS thật:** thêm lớp DICOM (pynetdicom) hoặc DICOMweb thay cho Orthanc REST khi gặp PACS thật của bệnh viện.
3. **Bảo mật** trước khi chạy ngoài máy dev: xác thực cho backend, TLS, đổi `demo/demo`, quản lý bí mật, nhật ký chống sửa (FR-AUD-002), phân quyền (FR-ADM-003).
4. **GPU trong container** khi có mô hình thật (cần cấu hình riêng).
5. **Thử với CT thật** (ví dụ bộ công khai, đọc kỹ điều khoản) để kiểm tra hiệu năng và bộ nhớ: đường ống hiện đọc cả series vào bộ nhớ.
6. **Cờ ưu tiên, ảnh chú thích dự phòng, so sánh ca cũ, phản hồi của bác sĩ** theo thứ tự ưu tiên đã chốt.
7. **Xác nhận SR/SEG với DICOM Conformance Statement** của viewer đích; xác nhận mã thủ tục và mã đo với người hiểu DICOM SR.
8. Chốt các tham số giả định (T, S, ngưỡng nốt nhỏ nhất, ngưỡng tin cậy) với bác sĩ.

## 18. Bàn giao cho S và Q

Gửi S và Q:

1. File `ai_worker/pipeline/predict.py` và `schema.py`, kèm mục 7 của tài liệu này.
2. Yêu cầu: **đừng sửa** chữ ký `predict(series) -> Prediction`; dùng `series.load_hu()` và `series.voxel_to_patient(...)`; đặt `IS_DUMMY = False`, ghi `MODEL_NAME` và `MODEL_VERSION`.
3. Chạy `pytest tests/test_model_contract.py` trước khi bàn giao.
4. Báo rõ: cần GPU không, thời gian xử lý trên một ca CT thật là bao lâu, giấy phép của mô hình và bộ dữ liệu có cho dùng thương mại không, thư viện nào cần cài thêm (thêm vào `ai_worker/requirements.txt`).
5. Dùng **cùng chỉ số và cùng tập có nhãn** với phần Evaluation của hai bạn để số liệu của hai bên khớp nhau.
