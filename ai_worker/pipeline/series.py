"""Đọc một thư mục DICOM, chọn series CT chính và cung cấp hàm đổi toạ độ."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pydicom
from pydicom.errors import InvalidDicomError


def read_dicom_dir(directory: Path) -> list:
    """Đọc header mọi file DICOM hợp lệ trong thư mục (không nạp PixelData vào RAM sớm)."""
    datasets = []
    for p in sorted(Path(directory).rglob("*")):
        if not p.is_file():
            continue
        try:
            ds = pydicom.dcmread(str(p), stop_before_pixels=True)
        except (InvalidDicomError, OSError, ValueError):
            continue
        if "SOPInstanceUID" in ds and "SeriesInstanceUID" in ds:
            ds._source_path = str(p)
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
        """Khối ảnh (n, hàng, cột) đã đổi sang đơn vị HU. Nạp PixelData theo từng lát khi cần."""
        vol = np.empty((self.n_slices, self.rows, self.cols), dtype=np.float32)
        for i, ds in enumerate(self.datasets):
            src = ds
            if "PixelData" not in ds:
                source_path = getattr(ds, "_source_path", None)
                if not source_path:
                    raise ValueError(f"Thiếu PixelData cho lát {getattr(ds, 'SOPInstanceUID', '?')}")
                src = pydicom.dcmread(source_path)
            vol[i] = src.pixel_array
            slope = float(getattr(src, "RescaleSlope", 1))
            intercept = float(getattr(src, "RescaleIntercept", 0))
            if slope != 1.0:
                vol[i] *= slope
            if intercept != 0.0:
                vol[i] += intercept
        return vol


def select_ct_series(datasets: list):
    """Chọn series CT có nhiều lát nhất. Trả về None nếu không có."""
    groups = defaultdict(list)
    for ds in datasets:
        if getattr(ds, "Modality", None) != "CT":
            continue
        if (
            "ImagePositionPatient" not in ds
            or "ImageOrientationPatient" not in ds
            or "PixelSpacing" not in ds
            or "FrameOfReferenceUID" not in ds
            or "StudyInstanceUID" not in ds
        ):
            continue
        try:
            if (
                len(ds.PixelSpacing) < 2
                or len(ds.ImagePositionPatient) != 3
                or len(ds.ImageOrientationPatient) != 6
            ):
                continue
        except TypeError:
            continue
        has_image_meta = "PixelData" in ds or ("Rows" in ds and "Columns" in ds and "BitsAllocated" in ds)
        if not has_image_meta:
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
