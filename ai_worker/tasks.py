import os
import time
import json
from celery import Celery

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
SHARED_DIR = os.getenv("SHARED_DIR", "/shared_data")

celery_app = Celery("ai_tasks", broker=REDIS_URL, backend=REDIS_URL)

@celery_app.task(bind=True, name="run_ct_inference")
def run_ct_inference(self, study_id: str):
    """
    BUILD HARNESS: Khung chạy chuẩn hóa cho bài toán CT Lung Pre-screening.
    Đầu vào: study_id (tên thư mục chứa chuỗi file .dcm trong /shared_data)
    Đầu ra: File JSON chứa tọa độ nốt phổi + đường dẫn file Mask.
    """
    study_path = os.path.join(SHARED_DIR, study_id)
    
    # Cập nhật trạng thái đang xử lý để Bác sĩ thấy trên màn hình
    self.update_state(state="PROCESSING", meta={"step": "Reading DICOM series..."})
    time.sleep(2)  # Giả lập thời gian đọc DICOM & tiền xử lý cửa sổ phổi

    # =========================================================================
    # [CHỖ NÀY ĐỂ S VÀ Q NHÚNG (EMBED) MODEL THẬT VÀO SAU NÀY]
    # Khi S & Q xong bước "Package model", chỉ cần thay khối giả lập dưới đây
    # bằng lệnh gọi hàm inference của họ.
    # =========================================================================
    self.update_state(state="PROCESSING", meta={"step": "Running 3D AI Segmentation..."})
    time.sleep(3)  # Giả lập thời gian GPU chạy model
    
    # Kết quả giả lập (Dummy Output) chuẩn y tế để Dũng & Tùng làm Frontend
    dummy_result = {
        "study_id": study_id,
        "status": "COMPLETED",
        "risk_level": "HIGH",
        "num_nodules_detected": 2,
        "mask_file": f"/shared_data/{study_id}/pred_mask.nii.gz",
        "findings": [
            {"id": 1, "slice_index": 48, "coord_xyz": [120, 215, 48], "diameter_mm": 8.4, "confidence": 0.92},
            {"id": 2, "slice_index": 82, "coord_xyz": [195, 180, 82], "diameter_mm": 5.1, "confidence": 0.78}
        ]
    }
    
    # Lưu kết quả ra ổ chung để Backend/Frontend đọc cực nhanh
    os.makedirs(study_path, exist_ok=True)
    result_file = os.path.join(study_path, "ai_result.json")
    with open(result_file, "w") as f:
        json.dump(dummy_result, f, indent=2)

    return dummy_result
