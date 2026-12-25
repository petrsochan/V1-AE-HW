import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_server import db  # noqa: E402


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    return db.seed(tmp_path / "repairs.db")


@pytest.fixture(autouse=True)
def cloud_models_by_default(monkeypatch):
    """Lokální model z .env vývojáře nesmí změnit chování ostatních testů."""
    monkeypatch.delenv("DOMOVNIK_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("DOMOVNIK_LOCAL_BASE_URL", raising=False)
