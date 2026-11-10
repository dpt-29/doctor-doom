"""Kiểm thử đầu-cuối với Orthanc THẬT (chạy sau `docker compose up -d --build`).

Kịch bản A: study hợp lệ  -> phải xuất hiện thêm series SEG và SR, ảnh gốc không đổi.
Kịch bản B: lát dày 5 mm  -> KHÔNG được có series AI nào.
"""
import argparse
import hashlib
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from synth_ct import make_study, to_bytes  # noqa: E402


def upload(session, base, datasets):
    digests, study_id = {}, None
    for ds in datasets:
        raw = to_bytes(ds)
        r = session.post(f"{base}/instances", data=raw, headers={"Content-Type": "application/dicom"})
        r.raise_for_status()
        info = r.json()
        digests[info["ID"]] = hashlib.sha256(raw).hexdigest()
        study_id = info["ParentStudy"]
    return study_id, digests


def modalities(session, base, study_id):
    r = session.get(f"{base}/studies/{study_id}/series", params={"expand": 1})
    r.raise_for_status()
    return sorted(s["MainDicomTags"].get("Modality", "?") for s in r.json())


def wait_for(session, base, study_id, wanted, timeout):
    start = time.time()
    while time.time() - start < timeout:
        mods = modalities(session, base, study_id)
        if all(w in mods for w in wanted):
            return mods, time.time() - start
        time.sleep(3)
    return modalities(session, base, study_id), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8042")
    ap.add_argument("--user", default="demo")
    ap.add_argument("--password", default="demo")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    s = requests.Session()
    s.auth = (a.user, a.password)
    ok = True

    print("A. Study hợp lệ ...")
    study_id, digests = upload(s, a.url, make_study(40, 1.5))
    mods, secs = wait_for(s, a.url, study_id, ["SEG", "SR"], a.timeout)
    print("   Các series:", mods, f"({secs:.0f}s)" if secs else "(HẾT GIỜ)")
    ok &= secs is not None
    for inst_id, digest in digests.items():
        stored = hashlib.sha256(s.get(f"{a.url}/instances/{inst_id}/file").content).hexdigest()
        if stored != digest:
            print("   LỖI: ảnh gốc bị thay đổi:", inst_id)
            ok = False
    print("   Ảnh gốc không đổi:", ok)

    print("B. Lát cắt dày 5 mm (phải bị bỏ qua) ...")
    study_id, _ = upload(s, a.url, make_study(40, 5.0))
    time.sleep(45)   # chờ study ổn định (10s) + gateway + worker
    mods = modalities(s, a.url, study_id)
    print("   Các series:", mods)
    if "SEG" in mods or "SR" in mods:
        print("   LỖI: ca không đạt điều kiện nhưng vẫn có kết quả AI")
        ok = False

    print("KẾT QUẢ:", "ĐẠT" if ok else "KHÔNG ĐẠT")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
