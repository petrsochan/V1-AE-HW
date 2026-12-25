"""Přerušené běhy a ztracené zprávy. Bez modelu a MCP serveru (náhražky), potřebuje jen Postgres.

Pád podu = zrušení běhu uprostřed kroku: checkpoint zůstane, zbytek běhu zmizí.
"""

import asyncio
import uuid

import psycopg
import pytest

import briefing
import graph as graph_module
import runner
from models import Booking, FaultReport, Quote, Responsibility
from persistence import DATABASE_URL, open_store

try:
    psycopg.connect(DATABASE_URL, connect_timeout=3).close()
except psycopg.OperationalError:
    pytest.skip("Postgres neběží", allow_module_level=True)

ORDER = {"work_order_id": 1, "craftsman_id": 7, "craftsman": "Okna Novák", "craftsman_phone": "1", "slot_id": 5,
         "slot_local": "2030-01-01T08:00:00", "approved_by": "správce"}
MCP_ANSWERS = {
    "find_unit": {"unit_id": "A-4", "building_id": "A", "tenant_name": "Test", "area_m2": 85.0, "lease_doc": "s"},
    "search_documents": {"results": [{"chunk_id": "s#01", "document": "Směrnice", "section": "1", "text": "x"}]},
    "list_craftsmen": [{"id": 7, "name": "Okna Novák", "call_out_czk": 400, "hourly_czk": 650}],
    "get_price_list": [{"code": "KRIDLO", "title": "Výměna křídla", "price_czk": 12500}],
    "get_unit_history": {"tenant_paid_this_year": 0},
    "create_work_order": ORDER,
}


class World:
    """Náhražka modelu a MCP serveru. hang_at = krok, ve kterém se běh zasekne (a test ho 'zabije')."""

    def __init__(self):
        self.hang_at = None
        self.reached = asyncio.Event()

    async def hang(self, name: str):
        if name == self.hang_at:
            self.reached.set()
            await asyncio.sleep(60)

    async def run_structured(self, agent, messages, config):
        await self.hang(agent)
        if agent == "intake":
            return FaultReport(complete=True, summary="okno", trade="udrzbar", urgency="normal"), []
        return Quote(craftsman_id=7, price_codes=["KRIDLO"], work_description="výměna"), []

    async def ainvoke(self, *args):  # structured(Responsibility) i get_llm()
        return Responsibility(basis="not_minor", explanation="hotovo", citations=["s#01"])

    async def kill(self, run):
        self.reached.clear()
        task = asyncio.create_task(run)
        await asyncio.wait_for(self.reached.wait(), 10)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.hang_at = None


@pytest.fixture
async def world(monkeypatch):
    w = World()

    class FakeMCP:
        def __init__(self, tenant_id):
            pass

        async def call(self, name, args=None):
            await w.hang(name)
            return MCP_ANSWERS[name]

        async def tools(self, *names):
            return []

    async def reply(state, config, runtime):
        return {"stage": "done"}

    monkeypatch.setattr(runner, "RepairsMCP", FakeMCP)
    monkeypatch.setattr(graph_module.agents, "run_structured", w.run_structured)
    monkeypatch.setattr(graph_module.agents, "intake_agent", lambda tools: "intake")
    monkeypatch.setattr(graph_module.agents, "intake_prompt", lambda unit: "")
    monkeypatch.setattr(graph_module.agents, "specialist_agent", lambda trade, tools: "specialist")
    monkeypatch.setattr(graph_module, "structured", lambda schema: w)
    monkeypatch.setattr(graph_module, "reply", reply)
    monkeypatch.setattr(briefing, "TIMEOUT", 0)  # deep agenta zkouší test_briefing.py
    async with open_store() as store:
        w.store, w.graph = store, graph_module.build_graph(store.saver)
        w.report_id = f"R-TEST-{uuid.uuid4().hex[:6].upper()}"
        await store.create_report(w.report_id, "T-1004")
        yield w
        await store.saver.adelete_thread(w.report_id)  # jinak by zkušební hlášení zůstalo ve frontě správce
        async with store.pool.connection() as conn:
            await conn.execute("DELETE FROM reports WHERE report_id = %s", (w.report_id,))


async def send(w, message_id: str, text: str) -> list[dict]:
    return [e async for e in runner.handle_message(w.graph, w.store, w.report_id, "T-1004", message_id, text)]


async def status(w) -> str:
    return (await w.store.get_report(w.report_id))["status"]


async def recover(w) -> None:  # jen toto hlášení: recover_all by sáhl i na skutečná hlášení ve vývojové DB
    await runner.recover_report(w.graph, w.store, w.report_id, "T-1004")


async def test_interrupted_run_is_finished_once_the_lock_is_free(world):
    world.hang_at = "intake"
    await world.kill(send(world, "m1", "okno"))
    assert await status(world) == "running"
    async with world.store.report_lock(world.report_id):  # končící pod ještě drží zámek
        await recover(world)
        assert await status(world) == "running"
    await recover(world)
    assert await status(world) == "awaiting_approval"


async def test_crash_after_approval_is_recovered(world):
    await send(world, "m1", "okno")
    world.hang_at = "create_work_order"
    await world.kill(runner.handle_approval(world.graph, world.store, world.report_id, True, "", "správce"))
    assert await status(world) == "running"
    await recover(world)
    assert await status(world) == "done"


async def test_crash_before_status_write_returns_report_to_manager_queue(world):
    await send(world, "m1", "okno")
    await world.store.update_report(world.report_id, status="running")  # graf čeká, přehled to neví
    await recover(world)
    assert await status(world) == "awaiting_approval"


async def test_message_not_accepted_before_crash_can_be_sent_again(world):
    world.hang_at = "intake"
    await world.kill(send(world, "m1", "okno"))
    world.hang_at = "intake"
    await world.kill(send(world, "m2", "druhá"))  # pád ještě při dokončování běhu m1
    assert "duplicate" not in [e["type"] for e in await send(world, "m2", "druhá")]
    assert [e["type"] for e in await send(world, "m1", "okno")] == ["duplicate"]


async def test_closed_browser_does_not_cancel_the_run(world):
    import server

    finished = asyncio.Event()

    async def events():
        yield {"type": "step"}
        await asyncio.sleep(0.05)
        finished.set()

    body = server.ndjson(events()).body_iterator
    await anext(body)
    await body.aclose()  # klient se odpojil
    await asyncio.wait_for(finished.wait(), 2)


FREE = {"slots": [{"slot_id": 5, "starts_at_local": "2030-01-07T10:00:00", "weekday": "po"}]}


@pytest.fixture
def busy_craftsman(world, monkeypatch):
    """Řemeslník nemá volno, kdy nájemník může. Plánovač rezervuje, až když nájemník řekne 'pondělí'."""
    order = {**ORDER, "slot_id": None}
    monkeypatch.setitem(MCP_ANSWERS, "create_work_order", order)
    monkeypatch.setitem(MCP_ANSWERS, "get_work_order", order)
    monkeypatch.setitem(MCP_ANSWERS, "get_free_slots", FREE)
    monkeypatch.setattr(graph_module.agents, "scheduler_agent", lambda tools: "scheduler")
    original = world.run_structured

    async def run_structured(agent, messages, config):
        if agent != "scheduler":
            return await original(agent, messages, config)
        booked = "pondělí" in messages[0].text
        if booked:
            monkeypatch.setitem(MCP_ANSWERS, "get_work_order", ORDER)
        return Booking(booked=booked, note=""), []

    monkeypatch.setattr(graph_module.agents, "run_structured", run_structured)
    return world


async def test_tenant_is_asked_for_another_slot(busy_craftsman):
    w = busy_craftsman
    await send(w, "m1", "okno")
    await runner.handle_approval(w.graph, w.store, w.report_id, True, "", "správce")
    assert await status(w) == "awaiting_tenant"
    assert "po 7. 1. v 10:00" in (await runner.report_view(w.graph, w.report_id))["messages"][-1]["text"]
    await send(w, "m2", "v pondělí v 10")
    assert await status(w) == "done"


async def test_asking_for_slots_is_limited(busy_craftsman):
    w = busy_craftsman
    await send(w, "m1", "okno")
    await runner.handle_approval(w.graph, w.store, w.report_id, True, "", "správce")
    await send(w, "m2", "jen dnes")
    assert await status(w) == "awaiting_tenant"
    await send(w, "m3", "jen dnes")
    assert await status(w) == "needs_manual"
