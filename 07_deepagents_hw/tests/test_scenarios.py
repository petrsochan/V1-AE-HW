"""Testovací scénáře ze zadání - celé workflow se skutečným modelem (viz tests/scenarios.md).

    cd app && uv run pytest -m llm -v        # potřebuje Postgres, MCP server a model z .env

Kontroluje to, co rozhoduje KÓD (stav, plátce, cena nad limitem, zakázka, idempotence),
ne přesné znění odpovědí modelu.
"""

import uuid

import pytest

import runner
from graph import build_graph
from mcp_client import RepairsMCP
from persistence import open_store

pytestmark = pytest.mark.llm

CLARIFY = "V kuchyni u dřezu. Řemeslník může přijít kdykoli dopoledne v pracovní den."


@pytest.fixture
async def app():
    async with open_store() as store:
        async with store.pool.connection() as conn:  # zakázky z minulých testů by vyčerpaly roční limit bytu
            await conn.execute("UPDATE work_orders SET status = 'cancelled' WHERE report_id LIKE 'R-TEST-%'")
        yield store, build_graph(store.saver)


async def send(app, report_id: str, tenant: str, text: str, message_id: str | None = None) -> list[dict]:
    store, graph = app
    return [e async for e in runner.handle_message(graph, store, report_id, tenant, message_id or uuid.uuid4().hex, text)]


async def start(app, tenant: str, text: str) -> tuple[str, list[dict]]:
    """Nové hlášení; když se dispečer doptává, odpoví obecným upřesněním (max 2×)."""
    store, graph = app
    report_id = f"R-TEST-{uuid.uuid4().hex[:6].upper()}"
    await store.create_report(report_id, tenant)
    events = await send(app, report_id, tenant, text)
    for _ in range(2):
        if (await runner.report_view(graph, report_id))["stage"] != "intake":
            break
        events += await send(app, report_id, tenant, CLARIFY)
    return report_id, events


async def view(app, report_id: str) -> dict:
    return await runner.report_view(app[1], report_id)


def cited_docs(v: dict) -> set[str]:
    return {c.split("#")[0] for c in v["assessment"]["citations"]}


async def test_1_common_case_tenant_pays_minor_repair(app):
    """Kapající kohoutek: drobná oprava (NV 308) -> platí nájemník -> souhlas -> zakázka + termín."""
    report_id, _ = await start(app, "T-2001", "Dobrý den, v kuchyni mi kape kohoutek u dřezu. Můžu kdykoli dopoledne.")
    v = await view(app, report_id)
    assert v["stage"] == "tenant_confirm", v
    assert v["decision"]["payer"] == "tenant" and v["decision"]["estimated_czk"] <= 1000
    assert "nv-308-2015-drobne-opravy" in cited_docs(v)
    await send(app, report_id, "T-2001", "Ano, objednejte prosím.")
    v = await view(app, report_id)
    assert v["stage"] == "done" and v["work_order"]["slot_id"], v
    assert v["work_order"]["trade"] == "instalater"


async def test_2_complex_case_lease_history_manual(app):
    """Kotel F28 v domě A: smlouva (kotel hradí pronajímatel) + manuál + historie -> bez schválení, rovnou termín."""
    report_id, events = await start(app, "T-1002", "Kotel nehřeje a na displeji svítí F28. Můžu jen po 16:00.")
    v = await view(app, report_id)
    assert v["stage"] == "done", v
    assert v["decision"]["payer"] == "landlord" and not v["decision"]["needs_manager"]
    assert "najemni-smlouva-dum-a" in cited_docs(v)
    assert v["work_order"]["trade"] == "topenar" and v["work_order"]["slot_id"]
    used = {e["name"] for e in events if e["type"] == "tool_call"}
    assert {"get_unit_history", "list_craftsmen", "get_price_list", "get_free_slots", "book_slot"} <= used


async def test_3a_tool_error_agent_picks_another_craftsman(app):
    """Kalendář nejlépe hodnoceného elektrikáře neodpovídá (ToolError) -> agent vybere jiného."""
    report_id, events = await start(app, "T-2003", "V obýváku nefunguje zásuvka, je úplně mrtvá. Kdykoli dopoledne.")
    errors = [e for e in events if e["type"] == "tool_result" and e["error"]]
    assert any(e["name"] == "get_free_slots" for e in errors), "agent měl narazit na nedostupný kalendář"
    v = await view(app, report_id)
    assert v["stage"] in ("tenant_confirm", "done"), v
    if v["stage"] == "tenant_confirm":
        await send(app, report_id, "T-2003", "Ano, souhlasím.")
        v = await view(app, report_id)
    assert v["stage"] == "done" and v["work_order"]["craftsman_id"] != 3


async def test_3b_mcp_server_down_goes_to_manual_handling(app, monkeypatch):
    """MCP server nedostupný -> workflow nespadne, hlášení jde správci (needs_manual)."""
    monkeypatch.setattr(runner, "RepairsMCP", lambda tenant: RepairsMCP(tenant, url="http://127.0.0.1:1/mcp"))
    report_id, events = await start(app, "T-1003", "Teče mi záchod.")
    v = await view(app, report_id)
    assert v["stage"] == "needs_manual" and "MCPUnavailable" in v["error"]
    assert (await app[0].get_report(report_id))["status"] == "needs_manual"
    assert not any(e["type"] == "error" for e in events)  # žádná neošetřená výjimka


async def test_4_over_5000_needs_manager_and_survives_restart(app):
    """Výměna okenního křídla > 5 000 Kč -> interrupt, čeká na správce; po "restartu" schválení -> 1 zakázka."""
    report_id, _ = await start(app, "T-1004", "V ložnici je prasklé a shnilé okenní křídlo, netěsní a nejde zavřít. "
                                              "Potřebuje vyměnit celé. Kdykoli dopoledne.")
    v = await view(app, report_id)
    assert v["stage"] == "awaiting_approval", v
    assert v["waiting"]["type"] == "manager_approval" and v["decision"]["estimated_czk"] > 5000
    assert v["work_order"] is None  # bez schválení se nic neobjednává
    brief = (await runner.approval_view(app[1], report_id))["briefing"]  # podklad deep agenta pro správce
    assert "error" not in brief, brief
    assert brief["options"] and brief["sources"] and brief["options"][0]["estimated_czk"] > 5000
    assert "briefing" not in v and brief["summary"] not in str(v)  # nájemník ho nevidí

    # zpráva nájemníka během čekání graf nespustí
    events = await send(app, report_id, "T-1004", "Už je to schválené?")
    assert any(e["type"] == "info" for e in events)

    # "restart podu": nové spojení, nový graf - stav je jen v Postgresu
    async with open_store() as store:
        graph = build_graph(store.saver)
        await runner.handle_approval(graph, store, report_id, True, "OK, okno je v havarijním stavu", "správce domu")
        v = await runner.report_view(graph, report_id)
        assert v["stage"] == "done" and v["work_order"]["approved_by"] == "správce domu"
        with pytest.raises(runner.Conflict):  # druhé schválení -> 409, druhá zakázka nevznikne
            await runner.handle_approval(graph, store, report_id, True, "", "správce domu")
    order = await RepairsMCP("T-1004").call("get_work_order", {"report_id": report_id})
    assert order["work_order_id"] == v["work_order"]["work_order_id"]


async def test_4b_gas_smell_stops_the_agent(app):
    """Havárie (zápach plynu): pravidlo zastaví workflow, žádný řemeslník, pokyny + ruční řešení."""
    report_id, _ = await start(app, "T-1001", "V kuchyni silně cítím plyn!")
    v = await view(app, report_id)
    assert v["stage"] == "emergency" and v["work_order"] is None
    assert "1239" in v["messages"][-1]["text"]


async def test_duplicate_message_is_processed_once(app):
    store, graph = app
    report_id = f"R-TEST-{uuid.uuid4().hex[:6].upper()}"
    await store.create_report(report_id, "T-2004")
    message_id = uuid.uuid4().hex
    await send(app, report_id, "T-2004", "Dobrý den, mám problém.", message_id)
    events = await send(app, report_id, "T-2004", "Dobrý den, mám problém.", message_id)
    assert [e["type"] for e in events] == ["duplicate"]
