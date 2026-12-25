"""Data a nástroje MCP serveru repair-desk (bez sítě, FastMCP klient v paměti)."""

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from mcp_server import db, server


def test_find_tenant_ignores_case_and_diacritics(seeded_db):
    result = db.find_tenant(seeded_db, "dvorakova")
    assert result["found"] is True
    assert result["tenants"][0]["unit_id"] == "A-1"


def test_find_tenant_by_unit(seeded_db):
    assert db.find_tenant(seeded_db, "b-3")["tenants"][0]["name"] == "Petra Veselá"


def test_unknown_records_are_reported_not_invented(seeded_db):
    assert db.find_tenant(seeded_db, "Novák")["found"] is False
    assert db.get_repair(seeded_db, "Z-999") == {
        "found": False, "ticket_id": "Z-999", "message": "Závada Z-999 v evidenci není."}
    assert db.list_repairs(seeded_db, "C-9")["found"] is False


def test_list_repairs_filters_by_status(seeded_db):
    all_a1 = db.list_repairs(seeded_db, "a-1")
    assert [r["ticket_id"] for r in all_a1["repairs"]] == ["Z-108", "Z-102"]
    assert [r["ticket_id"] for r in db.list_repairs(seeded_db, "A-1", "objednáno")["repairs"]] == ["Z-102"]
    assert db.list_repairs(seeded_db, "A-1", "hotovo")["found"] is False


def test_missing_database_raises(tmp_path):
    with pytest.raises(db.DatabaseUnavailable):
        db.get_repair(tmp_path / "missing.db", "Z-101")


async def test_mcp_tools_over_protocol(seeded_db, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", seeded_db)
    async with Client(server.mcp) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"find_tenant", "get_repair", "list_repairs"}
        result = await client.call_tool("get_repair", {"ticket_id": "Z-103"})
        assert result.data["repair"]["status"] == "čeká na schválení"


async def test_mcp_tool_error_when_db_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "missing.db")
    async with Client(server.mcp) as client:
        with pytest.raises(ToolError, match="Evidence závad je nedostupná"):
            await client.call_tool("get_repair", {"ticket_id": "Z-101"})


def test_server_reads_settings_from_dotenv(monkeypatch):
    """MCP_PORT v .env musí platit i pro samostatně spuštěný server."""
    import importlib

    import dotenv
    loaded = []
    with monkeypatch.context() as patch:
        patch.setattr(dotenv, "load_dotenv", lambda path: loaded.append(path) or patch.setenv("MCP_PORT", "9999"))
        assert importlib.reload(server).PORT == 9999
    importlib.reload(server)
    assert loaded == [db.ROOT / ".env"]


def test_unit_without_repairs_is_found_with_empty_list(seeded_db):
    result = db.list_repairs(seeded_db, "B-1")
    assert result["found"] is True and result["repairs"] == [] and "nemá žádné závady" in result["message"]
    in_status = db.list_repairs(seeded_db, "A-1", "zamítnuto")
    assert in_status["found"] is True and "zamítnuto" in in_status["message"]


def test_common_area_repair_has_no_tenant(seeded_db):
    [repair] = db.list_repairs(seeded_db, "b-spol")["repairs"]
    assert repair["ticket_id"] == "Z-109" and repair["payer"] == "pronajímatel"
    assert db.get_repair(seeded_db, "Z-109")["repair"]["tenant_name"] is None
    assert db.list_repairs(seeded_db, "A-SPOL")["repairs"] == []
