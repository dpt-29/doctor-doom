"""Nhật ký truy vết (FR-AUD-001): mỗi study một dòng JSON, chỉ ghi thêm."""
import datetime
import json
from pathlib import Path

from . import config


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def log(event: dict) -> None:
    directory = Path(config.SHARED_DIR) / "audit"
    directory.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": now_iso(), **event}, ensure_ascii=False)
    with open(directory / "audit.jsonl", "a", encoding="utf-8") as f:
        f.write(line + "\n")
