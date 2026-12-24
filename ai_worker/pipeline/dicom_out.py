"""Tạo kết quả DICOM (SEG + SR) từ dự đoán của mô hình. KHÔNG sửa ảnh gốc."""
from __future__ import annotations

from pathlib import Path

from highdicom import AlgorithmIdentificationSequence
from highdicom.color import CIELabColor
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

from .schema import Prediction
from .series import Series

MANUFACTURER = "LungAssist"
SEG_COLORS = [(239, 85, 96), (35, 202, 187), (252, 192, 53), (113, 153, 255)]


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
            display_color=CIELabColor.from_rgb(*SEG_COLORS[(f.id - 1) % len(SEG_COLORS)]),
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
