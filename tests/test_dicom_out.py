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
    assert all(len(item.RecommendedDisplayCIELabValue) == 3 for item in seg.SegmentSequence)
    uids = [d.SOPInstanceUID for d in series.datasets]
    for f in pred.findings:
        got = seg.get_pixels_by_source_instance(source_sop_instance_uids=uids, segment_numbers=[f.id]).sum()
        assert int(got) == int((pred.label_volume == f.id).sum())

    sr = pydicom.dcmread(sr_path)
    assert sr.ContentTemplateSequence[0].TemplateIdentifier == "1500"
    hd.sr.srread(str(sr_path))           # đọc lại được, không lỗi cấu trúc
