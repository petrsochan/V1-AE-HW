"""MCP server proti lokální databázi: identita, idempotence, chyby nástrojů. Bez modelu.

Potřebuje běžící MCP server (cd mcp_server && uv run server.py) a naseedovanou DB.
Bez serveru se testy přeskočí.
"""

import uuid

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from mcp_client import MCP_URL, MCPToolFailed, MCPUnavailable, RepairsMCP

try:
    httpx.get(MCP_URL.removesuffix("/mcp") + "/health", timeout=2).raise_for_status()
except Exception:
    pytest.skip(f"MCP server {MCP_URL} neběží", allow_module_level=True)


def client(tenant: str | None) -> Client:
    headers = {"X-Tenant-Id": tenant} if tenant else {}
    return Client(StreamableHttpTransport(MCP_URL, headers=headers))


async def test_tools_have_names_descriptions_and_schemas():
    async with client("T-1002") as c:
        tools = {t.name: t for t in await c.list_tools()}
    assert {"find_unit", "get_unit_history", "search_documents", "list_craftsmen", "get_price_list",
            "get_free_slots", "create_work_order", "book_slot", "get_work_order"} <= set(tools)
    for tool in tools.values():
        assert tool.description and len(tool.description) > 40, tool.name
        assert tool.inputSchema["type"] == "object"


async def test_identity_comes_from_header_not_from_model():
    unit = await RepairsMCP("T-1002").call("find_unit")
    assert unit["unit_id"] == "A-2" and unit["lease_doc"] == "najemni-smlouva-dum-a"
    with pytest.raises(MCPToolFailed, match="nepatří"):  # cizí byt
        await RepairsMCP("T-1002").call("get_unit_history", {"unit_id": "B-2"})
    async with client(None) as c:
        result = await c.call_tool("find_unit", {}, raise_on_error=False)
    assert result.is_error


async def test_annual_limit_in_history():
    history = await RepairsMCP("T-2002").call("get_unit_history", {"unit_id": "B-2"})
    assert history["annual_limit_czk"] == 5800
    assert history["remaining_czk"] == max(5800 - history["tenant_paid_this_year"], 0)


async def test_work_orders_count_into_annual_limit():
    """Zakázka, kterou platí nájemník, čerpá roční limit a je v historii; tu pronajímatele limit nečerpá."""
    mcp = RepairsMCP("T-1003")
    before = await mcp.call("get_unit_history", {"unit_id": "A-3"})
    order = {"trade": "instalater", "craftsman_id": 1, "price_codes": ["INST-TESNENI"], "estimated_czk": 550}
    for payer in ("tenant", "landlord"):
        report_id = f"TEST-{uuid.uuid4().hex[:8]}"
        await mcp.call("create_work_order", {**order, "report_id": report_id, "description": report_id, "payer": payer})
    after = await mcp.call("get_unit_history", {"unit_id": "A-3"})
    assert after["tenant_paid_this_year"] == before["tenant_paid_this_year"] + 550
    assert len(after["repairs"]) == len(before["repairs"]) + 2


async def test_rag_finds_the_right_documents():
    mcp = RepairsMCP("T-1002")
    hits = (await mcp.call("search_documents", {"query": "kotel kód F28"}))["results"]
    assert hits[0]["doc_id"] == "manual-kotel-thermolux-x24"
    hits = (await mcp.call("search_documents", {"query": "drobné opravy limit 1000 Kč",
                                                "doc_ids": ["nv-308-2015-drobne-opravy"]}))["results"]
    assert any(h["chunk_id"] == "nv-308-2015-drobne-opravy#05" for h in hits)


async def test_offline_calendar_is_a_tool_error():
    with pytest.raises(MCPToolFailed, match="neodpovídá"):
        await RepairsMCP("T-1002").call("get_free_slots", {"craftsman_id": 3})


async def test_work_order_and_booking_are_idempotent():
    mcp = RepairsMCP("T-1003")
    report_id = f"TEST-{uuid.uuid4().hex[:8]}"
    order = {"report_id": report_id, "trade": "instalater", "craftsman_id": 1, "description": "test",
             "price_codes": ["INST-TESNENI"], "estimated_czk": 550, "payer": "tenant"}
    first = await mcp.call("create_work_order", order)
    second = await mcp.call("create_work_order", order)
    assert first["created"] and not second["created"]
    assert first["work_order_id"] == second["work_order_id"]  # druhá zakázka nevznikla
    slots = (await mcp.call("get_free_slots", {"craftsman_id": 1, "days": 14}))["slots"]
    booked = await mcp.call("book_slot", {"work_order_id": first["work_order_id"], "slot_id": slots[0]["slot_id"]})
    again = await mcp.call("book_slot", {"work_order_id": first["work_order_id"], "slot_id": slots[1]["slot_id"]})
    assert not booked["already_booked"] and again["already_booked"]
    assert again["slot_id"] == slots[0]["slot_id"]  # druhá rezervace termín nezměnila
    with pytest.raises(MCPToolFailed, match="obsazený"):  # obsazený termín jiné zakázky
        other = await mcp.call("create_work_order", {**order, "report_id": report_id + "-B"})
        await mcp.call("book_slot", {"work_order_id": other["work_order_id"], "slot_id": slots[0]["slot_id"]})


async def test_unknown_price_code_is_rejected():
    with pytest.raises(MCPToolFailed, match="Neznámé kódy"):
        await RepairsMCP("T-1003").call("create_work_order", {
            "report_id": f"TEST-{uuid.uuid4().hex[:8]}", "trade": "instalater", "craftsman_id": 1,
            "description": "x", "price_codes": ["XXX"], "estimated_czk": 1, "payer": "tenant"})


async def test_unreachable_server_is_reported_as_unavailable():
    with pytest.raises(MCPUnavailable):
        await RepairsMCP("T-1002", url="http://127.0.0.1:1/mcp").call("find_unit")
