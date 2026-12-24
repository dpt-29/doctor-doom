"""Máy khách PACS. Bản này nói chuyện với Orthanc qua REST (chỉ để dev/thử).

PACS thật sẽ dùng DICOM (C-STORE/C-FIND) hoặc DICOMweb. Giữ mọi lời gọi PACS
trong lớp này để sau chỉ cần viết một lớp mới có cùng các hàm.
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import requests


class OrthancClient:
    def __init__(self, base_url: str, user: str = "", password: str = "", timeout: int = 60):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        if user:
            self.session.auth = (user, password)

    def close(self) -> None:
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _get(self, path: str, **kwargs):
        r = self.session.get(self.base + path, timeout=self.timeout, **kwargs)
        r.raise_for_status()
        return r

    def study_uid(self, orthanc_id: str) -> str:
        return self._get(f"/studies/{orthanc_id}").json()["MainDicomTags"]["StudyInstanceUID"]

    def download_study(self, orthanc_id: str, dest: Path) -> None:
        """Tải cả study (zip) và giải nén vào dest."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        zip_path = dest / "_study.zip"
        with self._get(f"/studies/{orthanc_id}/archive", stream=True) as r:
            with open(zip_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    if chunk:
                        f.write(chunk)
        with zipfile.ZipFile(zip_path) as z:
            # Orthanc đặt tên thư mục theo bệnh nhân và mô tả series, dễ vượt
            # MAX_PATH trên Windows. Pipeline sắp xếp theo thẻ DICOM trong file.
            for index, entry in enumerate(z.infolist()):
                if entry.is_dir():
                    continue
                with z.open(entry) as src, (dest / f"{index:07d}.dcm").open("wb") as target:
                    shutil.copyfileobj(src, target, length=1 << 20)
        zip_path.unlink()

    def upload_instance(self, path: Path) -> dict:
        """Gửi một file DICOM vào PACS (Orthanc: POST /instances)."""
        with open(path, "rb") as f:
            r = self.session.post(
                self.base + "/instances",
                data=f,
                headers={"Content-Type": "application/dicom"},
                timeout=self.timeout,
            )
        r.raise_for_status()
        return r.json()
