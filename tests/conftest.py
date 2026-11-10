import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "ai_worker", ROOT / "gateway", ROOT / "backend", ROOT / "tests"):
    sys.path.insert(0, str(p))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def shared_dir(tmp_path, monkeypatch):
    """Mỗi test dùng thư mục chung tạm riêng."""
    from pipeline import config
    monkeypatch.setattr(config, "SHARED_DIR", str(tmp_path / "shared"))
    return tmp_path / "shared"
