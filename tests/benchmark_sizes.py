"""Benchmark đẩy và đo tốc độ xử lý các ca CT mẫu bé / vừa / to (50 – 500 lát cắt) ở độ phân giải chuẩn bệnh viện (512x512).

Chạy cục bộ (không cần Docker, dùng FakeOrthanc + toàn bộ đường ống thật):
    python tests/benchmark_sizes.py --mode local --sizes 50 150 300 500 --resolution 512

Đẩy lên Orthanc thật đang chạy Docker:
    python tests/benchmark_sizes.py --mode orthanc --orthanc http://localhost:8042 --sizes 50 150 300 500 --resolution 512
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterable, Optional

import requests

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT / "tests", _ROOT / "ai_worker"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fake_orthanc import FakeOrthanc  # noqa: E402
from pipeline import config as pipeline_config  # noqa: E402
from pipeline.pacs import OrthancClient  # noqa: E402
from pipeline.runner import run_pipeline  # noqa: E402
from synth_ct import make_study, to_bytes  # noqa: E402

STEP_COLUMNS = ("Tải ảnh", "Kiểm tra đầu vào", "Suy luận", "Tạo SEG/SR", "Trả kết quả")


def run_local_benchmark(
    sizes: Iterable[int] = (50, 150, 300, 500),
    resolution: int = 512,
    shared_dir: Optional[Path] = None,
) -> list[dict]:
    """Chạy benchmark toàn bộ đường ống với FakeOrthanc cho từng kích thước ca (lát cắt)."""
    rows: list[dict] = []
    temp_ctx = tempfile.TemporaryDirectory(prefix="lungassist-bench-") if shared_dir is None else None
    work_dir = Path(temp_ctx.name) if temp_ctx is not None else Path(shared_dir)
    prev_shared = pipeline_config.SHARED_DIR
    pipeline_config.SHARED_DIR = str(work_dir)
    res = int(resolution)

    fake = FakeOrthanc()
    url = fake.start()
    try:
        with OrthancClient(url, "demo", "demo", timeout=120) as client:
            for n_slices in sizes:
                pid = f"BENCH-{int(n_slices):03d}"
                datasets = make_study(n_slices=int(n_slices), thickness=1.5, rows=res, cols=res, patient_id=pid)
                oid = fake.add_study(datasets, to_bytes)
                result = run_pipeline(oid, client, is_enabled_fn=lambda: True)
                total = float(result.processing_seconds or 0.0)
                rows.append({
                    "patient_id": pid,
                    "slices": int(n_slices),
                    "resolution": f"{res}x{res}",
                    "status": result.status,
                    "total_seconds": total,
                    "step_seconds": dict(result.step_seconds),
                    "slices_per_second": round(n_slices / total, 1) if total > 0 else None,
                })
    finally:
        fake.stop()
        pipeline_config.SHARED_DIR = prev_shared
        if temp_ctx is not None:
            temp_ctx.cleanup()
    return rows


def run_remote_benchmark(
    orthanc_url: str = "http://localhost:8042",
    auth: Optional[tuple[str, str]] = ("demo", "demo"),
    sizes: Iterable[int] = (50, 150, 300, 500),
    resolution: int = 512,
) -> list[dict]:
    """Đẩy các ca mẫu bé/vừa/to lên Orthanc thật và đo thời gian upload từng ca."""
    rows: list[dict] = []
    endpoint = f"{orthanc_url.rstrip('/')}/instances"
    res = int(resolution)
    with requests.Session() as sess:
        for n_slices in sizes:
            pid = f"BENCH-{int(n_slices):03d}"
            datasets = make_study(n_slices=int(n_slices), thickness=1.5, rows=res, cols=res, patient_id=pid)
            t0 = time.perf_counter()
            for ds in datasets:
                r = sess.post(
                    endpoint,
                    data=to_bytes(ds),
                    headers={"Content-Type": "application/dicom"},
                    auth=auth,
                    timeout=60,
                )
                r.raise_for_status()
            elapsed = round(time.perf_counter() - t0, 2)
            rows.append({
                "patient_id": pid,
                "study_uid": str(datasets[0].StudyInstanceUID),
                "slices": int(n_slices),
                "resolution": f"{res}x{res}",
                "status": "UPLOADED",
                "total_seconds": elapsed,
                "step_seconds": {"Upload Orthanc": elapsed},
                "slices_per_second": round(n_slices / elapsed, 1) if elapsed > 0 else None,
            })
    return rows


def format_report(rows: list[dict]) -> str:
    """Định dạng bảng thống kê thời gian xử lý theo từng kích thước ca."""
    headers = ["Ca mẫu", "Lát", "Độ phân giải", "Trạng thái", *STEP_COLUMNS, "Tổng (s)", "Lát/s"]
    lines = [" | ".join(headers), " | ".join(["---"] * len(headers))]
    for r in rows:
        steps = r.get("step_seconds") or {}
        vals = [
            str(r.get("patient_id", "")),
            str(r.get("slices", "")),
            str(r.get("resolution", "—")),
            str(r.get("status", "")),
            *[f"{steps[col]:.3f}" if col in steps else "—" for col in STEP_COLUMNS],
            f"{r.get('total_seconds', 0):.2f}",
            str(r.get("slices_per_second") or "—"),
        ]
        lines.append(" | ".join(vals))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark đường ống LungAssist với ca CT 50 – 500 lát (mặc định 512x512).")
    parser.add_argument("--mode", choices=("local", "orthanc"), default="local")
    parser.add_argument("--sizes", type=int, nargs="+", default=[50, 150, 300, 500])
    parser.add_argument("--resolution", type=int, default=512, help="Kích thước mỗi lát CT (mặc định 512 cho 512x512)")
    parser.add_argument("--orthanc", default="http://localhost:8042")
    parser.add_argument("--user", default="demo")
    parser.add_argument("--password", default="demo")
    args = parser.parse_args()

    if args.mode == "local":
        rows = run_local_benchmark(sizes=args.sizes, resolution=args.resolution)
    else:
        auth = (args.user, args.password) if args.user else None
        rows = run_remote_benchmark(
            orthanc_url=args.orthanc, auth=auth, sizes=args.sizes, resolution=args.resolution
        )
    print(format_report(rows))


if __name__ == "__main__":
    main()
