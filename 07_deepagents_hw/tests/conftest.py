"""Testy běží v prostředí aplikace:  cd app && uv run pytest

    uv run pytest                 # rychlé testy bez modelu (pravidla, MCP nástroje proti lokální DB)
    uv run pytest -m llm          # scénáře se skutečným modelem (potřebují běžící MCP server a model)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))


def pytest_collection_modifyitems(config, items):
    # scénáře s modelem jen na vyžádání (-m llm) - stojí čas a tokeny
    if "llm" in (config.getoption("-m") or ""):
        return
    import pytest

    skip = pytest.mark.skip(reason="scénář s modelem: spusť s -m llm")
    for item in items:
        if "llm" in item.keywords:
            item.add_marker(skip)
