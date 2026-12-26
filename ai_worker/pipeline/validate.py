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
    if effective <= 0:
        reasons.append("INVALID_SLICE_SPACING")
    elif effective > config.MAX_SLICE_THICKNESS_MM:
        reasons.append("SLICE_THICKNESS_EXCEEDED")
    if series.n_slices >= 3 and spacing > 0:
        if float(series.slice_gaps().max()) > 1.5 * spacing:
            reasons.append("MISSING_SLICES")

    return ValidationResult(not reasons, reasons, stats)
