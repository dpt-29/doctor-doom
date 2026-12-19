"""Đẩy 3 ca CT tổng hợp vào Orthanc để kiểm thử đủ trạng thái Dashboard/OHIF không cần ảnh bệnh nhân thật.

Cách chạy (khi docker compose đang bật):
    python tests/seed_synthetic.py --orthanc http://localhost:8042 --backend http://localhost:8000
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Optional

import requests

# Cho phép chạy trực tiếp `python tests/seed_synthetic.py` lẫn import từ pytest
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from synth_ct import make_study, to_bytes  # noqa: E402


def build_seed_cases(n_slices: int = 40) -> list[dict]:
    """Tạo 3 ca DICOM CT tổng hợp đại diện cho 3 kịch bản kiểm thử chính."""
    return [
        {
            "patient_id": "SEED-CT-OK",
            "thickness": 1.5,
            "pause_ai": False,
            "expected": "COMPLETED",
            "datasets": make_study(n_slices=n_slices, thickness=1.5, patient_id="SEED-CT-OK"),
        },
        {
            "patient_id": "SEED-CT-THICK",
            "thickness": 5.0,
            "pause_ai": False,
            "expected": "SKIPPED (SLICE_THICKNESS_EXCEEDED)",
            "datasets": make_study(n_slices=n_slices, thickness=5.0, patient_id="SEED-CT-THICK"),
        },
        {
            "patient_id": "SEED-CT-PAUSED",
            "thickness": 1.5,
            "pause_ai": True,
            "expected": "SKIPPED (ANALYSIS_DISABLED)",
            "datasets": make_study(n_slices=n_slices, thickness=1.5, patient_id="SEED-CT-PAUSED"),
        },
    ]


def _set_ai_enabled(session: requests.Session, backend_url: str, enabled: bool) -> None:
    r = session.post(
        f"{backend_url.rstrip('/')}/api/system/toggle",
        json={"enabled": enabled},
        timeout=5,
    )
    r.raise_for_status()


def _upload_case(session: requests.Session, orthanc_url: str, auth, datasets: list) -> int:
    url = f"{orthanc_url.rstrip('/')}/instances"
    for ds in datasets:
        r = session.post(
            url,
            data=to_bytes(ds),
            headers={"Content-Type": "application/dicom"},
            auth=auth,
            timeout=15,
        )
        r.raise_for_status()
    return len(datasets)


def seed_all(
    orthanc_url: str = "http://localhost:8042",
    auth: Optional[tuple[str, str]] = ("demo", "demo"),
    backend_url: Optional[str] = "http://localhost:8000",
    n_slices: int = 40,
    pause_wait_seconds: float = 0.0,
    session: Optional[requests.Session] = None,
) -> list[dict]:
    """Đẩy toàn bộ 3 ca tổng hợp vào Orthanc; tự động khôi phục Kill Switch nếu tạm tắt."""
    cases = build_seed_cases(n_slices=n_slices)
    owned = session is None
    sess = session or requests.Session()
    results = []
    try:
        for case in cases:
            uid = str(case["datasets"][0].StudyInstanceUID)
            if case["pause_ai"] and backend_url:
                _set_ai_enabled(sess, backend_url, False)
                try:
                    uploaded = _upload_case(sess, orthanc_url, auth, case["datasets"])
                    if pause_wait_seconds > 0:
                        time.sleep(pause_wait_seconds)
                finally:
                    _set_ai_enabled(sess, backend_url, True)
            else:
                uploaded = _upload_case(sess, orthanc_url, auth, case["datasets"])

            results.append({
                "patient_id": case["patient_id"],
                "study_uid": uid,
                "slices_uploaded": uploaded,
                "expected": case["expected"],
            })
    finally:
        if owned:
            sess.close()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Đẩy 3 ca CT tổng hợp vào Orthanc để kiểm thử LungAssist.")
    parser.add_argument("--orthanc", default="http://localhost:8042", help="URL Orthanc (mặc định http://localhost:8042)")
    parser.add_argument("--user", default="demo", help="Tài khoản Orthanc")
    parser.add_argument("--password", default="demo", help="Mật khẩu Orthanc")
    parser.add_argument("--backend", default="http://localhost:8000", help="URL Backend API để tạm tắt/bật Kill Switch")
    parser.add_argument("--slices", type=int, default=40, help="Số lát cắt mỗi ca (mặc định 40)")
    parser.add_argument(
        "--pause-wait",
        type=float,
        default=12.0,
        help="Số giây chờ Orthanc ổn định ca SEED-CT-PAUSED trước khi bật lại AI (mặc định 12s)",
    )
    args = parser.parse_args()
    auth = (args.user, args.password) if args.user else None
    seeded = seed_all(
        orthanc_url=args.orthanc,
        auth=auth,
        backend_url=args.backend or None,
        n_slices=args.slices,
        pause_wait_seconds=args.pause_wait,
    )
    for item in seeded:
        print(f"[OK] {item['patient_id']} | {item['slices_uploaded']} lát | UID={item['study_uid']} | Kỳ vọng: {item['expected']}")


if __name__ == "__main__":
    main()
