"""Hợp đồng kết quả (schema) giữa đường ống, mô hình AI và các lớp phía sau."""
from dataclasses import dataclass
from typing import Any, Literal, Optional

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


@dataclass
class Prediction:
    """Đầu ra hợp đồng của hàm predict(series) -> Prediction."""
    findings: list[Finding]
    label_volume: Any
    model_name: str = "unknown-model"
    model_version: str = "0.0.0"
    is_dummy: bool = False


class AnalysisResult(BaseModel):
    run_id: str = ""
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
    step_seconds: dict[str, float] = Field(default_factory=dict)
