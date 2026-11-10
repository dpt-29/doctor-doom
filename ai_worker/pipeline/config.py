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
