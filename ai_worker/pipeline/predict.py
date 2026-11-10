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
