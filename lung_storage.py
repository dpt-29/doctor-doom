"""Giao ước lưu trữ chung giữa worker và API. Không sao chép ảnh qua Gateway."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_json(path: Path, value: dict) -> None:
    """Thay thế nguyên tử trên cùng volume để bên đọc không thấy JSON viết dở."""
    path.parent.mkdir(exist_ok=True, parents=True)
    stream = NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def study_lock(directory: Path) -> FileLock:
    directory.mkdir(parents=True, exist_ok=True)
    return FileLock(directory / ".study.lock", timeout=5)


def append_event(base: Path, event: dict) -> None:
    folder = base / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False, allow_nan=False)
    with FileLock(folder / ".audit.lock", timeout=5):
        with (folder / "audit.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
