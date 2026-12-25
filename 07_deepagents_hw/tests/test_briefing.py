"""Podklad pro správce (deep agent) bez skutečného modelu: předepsaný model, náhradní MCP.

Kontroluje to, co hlídá kód: ceny a citace, nástroje jen pro čtení, chybu podkladu a že ho nevidí nájemník.
"""

import asyncio
from typing import Any

import pytest
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

import briefing
import graph as graph_module
import runner
from models import Briefing, RepairOption

CRAFTSMEN = [{"id": 7, "name": "Okna Novák", "call_out_czk": 400, "hourly_czk": 650}]
PRICES = [{"code": "KRIDLO", "title": "Výměna křídla", "price_czk": 12500},
          {"code": "SERIZENI", "title": "Seřízení", "price_czk": 600}]
CHUNK = {"chunk_id": "s#02", "document": "Směrnice", "section": "Schvalování", "text": "nad 5 000 Kč"}
STATE = {
    "report_id": "R-TEST-BRIEF",
    "unit": {"unit_id": "A-4", "building_id": "A", "lease_doc": "smlouva-a"},
    "report": {"summary": "shnilé křídlo", "location": "ložnice", "trade": "udrzbar", "urgency": "normal"},
    "quote": {"craftsman_id": 7, "price_codes": ["KRIDLO"], "extra_hours": 0, "work_description": "výměna"},
    "craftsman": CRAFTSMEN[0], "price_list": PRICES, "retrieved": [],
    "assessment": {"explanation": "není drobná", "citations": []},
    "decision": {"estimated_czk": 12900, "payer": "landlord", "payer_reason": "není drobná"},
}


def option(**changes) -> RepairOption:
    return RepairOption(**{"title": "Výměna", "craftsman_id": 7, "price_codes": ["KRIDLO"], "note": "x", **changes})


def result(**changes) -> Briefing:
    return Briefing(**{"recommendation": "approve", "summary": "s", "history": "h", "options": [option()],
                       "questions": [], "citations": ["s#02"], **changes})


def call(name: str, **args) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"c-{name}", "type": "tool_call"}])


class ScriptedModel(GenericFakeChatModel):
    """Vrací předepsané zprávy a zapisuje, jaké nástroje každé volání dostalo."""

    offered: list = []

    def bind_tools(self, tools: list, **kwargs: Any):
        self.offered.append({getattr(t, "name", None) or getattr(t, "__name__", str(t)) for t in tools})
        return self


class FakeMCP:
    async def call(self, name, args=None):
        return {"list_craftsmen": CRAFTSMEN, "search_documents": {"results": [CHUNK]}}[name]

    async def tools(self, *names):
        def make(tool_name):
            @tool(tool_name)
            def fake(unit_id: str = "") -> str:
                """Náhradní nástroj."""
                return "dvě dřívější seřízení"
            return fake
        return [make(n) for n in names]


def test_code_prices_options_and_drops_invented_ones():
    out = briefing.finalize(
        result(options=[option(), option(title="Seřízení", price_codes=["SERIZENI"], extra_hours=2),
                        option(title="Vymyšlený kód", price_codes=["NIC"]), option(title="Cizí", craftsman_id=99)],
               citations=["s#02", "vymyslena#01", "s#02"]),
        craftsmen=CRAFTSMEN, price_list=PRICES, known={"s#02": CHUNK})
    assert [(o["title"], o["estimated_czk"]) for o in out["options"]] == [("Výměna", 12900), ("Seřízení", 2300)]
    assert out["sources"] == ["[s#02] Směrnice – Schvalování"]


async def test_deep_agent_delegates_with_read_only_tools(monkeypatch):
    model = ScriptedModel(messages=iter([
        call("read_file", file_path="/skills/podklad-pro-spravce/SKILL.md"),
        call("task", subagent_type="pravnik", description="shnilé křídlo, smlouva-a"),
        call("search_documents", query="výměna křídla"),
        AIMessage("schvaluje správce [s#02]"),
        call("Briefing", **result().model_dump()),
    ]))
    monkeypatch.setattr(briefing, "get_llm", lambda: model)
    monkeypatch.setattr(briefing, "response_format", ToolStrategy)
    out = await briefing.prepare(STATE, FakeMCP(), {})
    assert out["recommendation"] == "approve" and out["options"][0]["estimated_czk"] == 12900
    assert out["sources"], "citace nalezená sub-agentem musí projít kontrolou"
    main, lawyer = model.offered[0], model.offered[2]
    assert main == {"read_file", "task", "Briefing"}
    assert lawyer == {"read_file", "search_documents"}


@pytest.mark.parametrize("failure", [RuntimeError("model neběží"), TimeoutError()])
async def test_failed_briefing_does_not_stop_approval(monkeypatch, failure):
    async def prepare(*args):
        raise failure

    monkeypatch.setattr(briefing, "prepare", prepare)
    monkeypatch.setattr(briefing, "TIMEOUT", 5)

    class Rt:
        context = graph_module.Ctx(mcp=None)

    out = await graph_module.briefing(STATE, {}, Rt)
    assert type(failure).__name__ in out["briefing"]["error"] and "error" not in out


async def test_slow_briefing_is_cut_off(monkeypatch):
    class SlowMCP(FakeMCP):
        async def call(self, name, args=None):
            await asyncio.sleep(30)

    monkeypatch.setattr(briefing, "TIMEOUT", 0.05)
    with pytest.raises(TimeoutError):
        await briefing.prepare(STATE, SlowMCP(), {})


async def test_tenant_sees_tool_names_but_not_briefing_content():
    class Store:
        async def update_report(self, *args, **kwargs):
            pass

    class Graph:
        async def astream(self, *args, **kwargs):
            yield ("briefing:1", "tools:2"), {"model": {"messages": [call("get_unit_history", unit_id="TAJNE")]}}
            yield (), {"briefing": {"briefing": {"summary": "TAJNE"}}}

        async def aget_state(self, config):
            class State:
                values = {"stage": "awaiting_approval", "briefing": {"summary": "TAJNE"}}
                interrupts = ()
            return State

    events = [e async for e in runner.stream_run(Graph(), Store(), "R", "T", None)]
    assert any(e.get("name") == "get_unit_history" for e in events)
    assert "TAJNE" not in str(events) + str(await runner.report_view(Graph(), "R"))
    assert (await runner.approval_view(Graph(), "R"))["briefing"]["summary"] == "TAJNE"
