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
