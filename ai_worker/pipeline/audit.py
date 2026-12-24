"""Nhật ký truy vết (FR-AUD-001): mỗi study một dòng JSON, chỉ ghi thêm."""
import datetime
from pathlib import Path

from lung_storage import append_event

from . import config


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def log(event: dict) -> None:
    append_event(Path(config.SHARED_DIR), {"ts": now_iso(), **event})
