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
