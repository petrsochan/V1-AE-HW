"""Spouštění grafu pro jedno hlášení - společné pro web (server.py) i terminál (main.py).

Řeší to, co nemá dělat model ani graf:
- zámek hlášení (dva requesty / dva pody naráz nezpracují jedno hlášení),
- idempotenci chatu (message_id, které už je v checkpointu, podruhé nic nespustí),
- co znamená nová zpráva: nový vstup, nebo odpověď na čekající interrupt (souhlas nájemníka, výběr termínu),
- dokončení běhu, který přerušil restart podu (checkpoint má next, ale žádný interrupt); hledá je
  recover_forever v každém podu,
- převod průběhu grafu i vnořených agentů na události pro UI (streaming).
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import Command

from graph import CLOSED as CLOSED_STAGES
from graph import RECURSION_LIMIT, Ctx
from mcp_client import RepairsMCP

log = logging.getLogger("repairs.runner")

STATUS = {"intake": "waiting_for_tenant", "awaiting_approval": "awaiting_approval",
          "tenant_confirm": "awaiting_tenant", "tenant_slot": "awaiting_tenant"}
INTERNAL_NODES = {"briefing"}  # podklad je jen pro správce: nájemník v průběhu uvidí názvy nástrojů, ne obsah
RECOVERY_INTERVAL = 30  # s; jak často pod hledá přerušené běhy


class Conflict(Exception):
    """Akci teď nelze provést (nic nečeká na schválení, hlášení zpracovává jiný request)."""


def cfg(report_id: str) -> dict:
    return {"configurable": {"thread_id": report_id}, "recursion_limit": RECURSION_LIMIT}


def pending(state) -> dict | None:
    """Hodnota čekajícího interruptu, nebo None."""
    return state.interrupts[0].value if state.interrupts else None


def message_event(message) -> dict | None:
    if isinstance(message, HumanMessage):
        return {"type": "message", "role": "tenant", "text": message.text, "id": message.id}
    if isinstance(message, AIMessage) and message.text and not message.tool_calls:
        return {"type": "message", "role": "assistant", "who": message.name or "dispecer", "text": message.text,
                "id": message.id}
    return None


def agent_events(agent: str, update: dict) -> list[dict]:
    """Vnitřní kroky agenta (volání MCP nástrojů) - jen pro zobrazení průběhu, ne do chatu."""
    events = []
    for output in update.values():
        messages = output.get("messages") if isinstance(output, dict) else None
        for message in messages if isinstance(messages, list) else []:  # middleware může vrátit i Overwrite
            if isinstance(message, AIMessage):
                events += [{"type": "tool_call", "agent": agent, "name": c["name"], "args": c["args"]}
                           for c in message.tool_calls]
            elif isinstance(message, ToolMessage):
                events.append({"type": "tool_result", "agent": agent, "name": message.name,
                               "error": message.status == "error", "text": message.text[:300]})
    return events


async def stream_run(graph, store, report_id: str, tenant_id: str, run_input) -> AsyncIterator[dict]:
    config = cfg(report_id)
    await store.update_report(report_id, status="running")
    try:
        async for namespace, update in graph.astream(run_input, config, context=Ctx(mcp=RepairsMCP(tenant_id)),
                                                     stream_mode="updates", subgraphs=True):
            if namespace:  # vnořený agent: namespace = ("quote:<task id>", ...)
                node = namespace[0].split(":")[0]
                for event in agent_events(node, update):
                    if node in INTERNAL_NODES:
                        event.update({"args": {}} if event["type"] == "tool_call" else {"text": ""})
                    yield event
                continue
            for node, output in update.items():
                if node == "__interrupt__":
                    value = output[0].value
                    yield {"type": "waiting", "for": "manager" if value["type"] == "manager_approval" else "tenant"}
                    continue
                yield {"type": "step", "node": node}
                for message in (output or {}).get("messages", []):
                    if (event := message_event(message)) and event["role"] == "assistant":
                        yield event
                if output and output.get("error"):
                    yield {"type": "step_error", "node": node, "text": output["error"]}
    except Exception as error:  # chyba mimo kroky grafu (např. limit kroků grafu) - nesmí shodit server
        log.exception("run failed for %s", report_id)
        await store.update_report(report_id, status="needs_manual", error=f"{type(error).__name__}: {error}"[:500])
        yield {"type": "error", "text": f"{type(error).__name__}: {error}"}
        return
    yield {"type": "done", "stage": await sync_report(graph, store, report_id)}


async def sync_report(graph, store, report_id: str) -> str:
    """Přepíše přehled hlášení (tabulka reports) podle checkpointu. Vrací stage."""
    values = (await graph.aget_state(cfg(report_id))).values
    if not values:  # běh spadl dřív, než graf uložil vstup - nic se nestalo
        await store.update_report(report_id, status="new")
        return "new"
    stage = values.get("stage", "intake")
    decision = values.get("decision") or {}
    await store.update_report(
        report_id, status=STATUS.get(stage, stage), summary=(values.get("report") or {}).get("summary"),
        estimated_czk=decision.get("estimated_czk"), payer=decision.get("payer"),
        work_order_id=(values.get("work_order") or {}).get("work_order_id"), error=values.get("error"))
    return stage


async def finish_interrupted(graph, store, report_id: str, tenant_id: str) -> AsyncIterator[dict]:
    """Běh přerušený pádem/restartem podu: checkpoint má další krok, ale nic nečeká na člověka."""
    state = await graph.aget_state(cfg(report_id))
    if state.next and not state.interrupts:
        log.info("resuming interrupted run of %s at %s", report_id, state.next)
        yield {"type": "step", "node": "recovery", "text": f"dokončuji přerušený běh ({', '.join(state.next)})"}
        async for event in stream_run(graph, store, report_id, tenant_id, None):
            yield event


async def handle_message(graph, store, report_id: str, tenant_id: str, message_id: str, text: str):
    async with store.report_lock(report_id) as got:
        if not got:
            yield {"type": "busy", "text": "Předchozí zpráva se ještě zpracovává, zkuste to za chvíli."}
            return
        async for event in finish_interrupted(graph, store, report_id, tenant_id):
            yield event
        state = await graph.aget_state(cfg(report_id))
        # rozhoduje checkpoint, ne zvláštní tabulka: zpráva, kterou graf kvůli pádu nepřijal, smí přijít znovu
        if any(m.id == message_id for m in state.values.get("messages", [])):
            yield {"type": "duplicate", "text": "Tato zpráva už byla zpracována."}
            return
        waiting = pending(state)
        if waiting and waiting["type"] == "manager_approval":
            yield {"type": "info", "text": "Hlášení čeká na schválení správcem. Jakmile rozhodne, ozveme se vám zde."}
            return
        if waiting and waiting["type"] in ("tenant_confirm", "tenant_slot"):
            run_input = Command(resume={"text": text, "id": message_id})
            yield {"type": "message", "role": "tenant", "text": text, "id": message_id}
        else:
            run_input = {"messages": [HumanMessage(text, id=message_id)], "report_id": report_id,
                         "tenant_id": tenant_id}
            yield {"type": "message", "role": "tenant", "text": text, "id": message_id}
        async for event in stream_run(graph, store, report_id, tenant_id, run_input):
            yield event


async def handle_approval(graph, store, report_id: str, approved: bool, note: str, manager: str) -> list[dict]:
    async with store.report_lock(report_id) as got:
        if not got:
            raise Conflict("hlášení se právě zpracovává")
        state = await graph.aget_state(cfg(report_id))
        waiting = pending(state)
        if not waiting or waiting["type"] != "manager_approval":
            raise Conflict("hlášení nečeká na schválení (už bylo rozhodnuto?)")  # opakované schválení = 409
        resume = Command(resume={"approved": approved, "note": note, "manager": manager})
        return [e async for e in stream_run(graph, store, report_id, state.values["tenant_id"], resume)]


async def recover_all(graph, store) -> None:
    """Dokončí přerušené běhy (status 'running', ale zámek nikdo nedrží)."""
    for report in await store.list_reports(status="running"):
        await recover_report(graph, store, report["report_id"], report["tenant_id"])


async def recover_report(graph, store, report_id: str, tenant_id: str) -> None:
    async with store.report_lock(report_id) as got:
        if not got:  # běh žije (tady nebo v jiném podu); když ten pod skončí, zámek se uvolní a příště projde
            return
        async for event in finish_interrupted(graph, store, report_id, tenant_id):
            log.info("recovery %s: %s", report_id, json.dumps(event, ensure_ascii=False)[:200])
        # graf mohl doběhnout nebo čekat na člověka a pád přišel jen před zápisem stavu do přehledu
        if (await store.get_report(report_id))["status"] == "running":
            await sync_report(graph, store, report_id)


async def recover_forever(graph, store) -> None:
    """Opakovaně, ne jen po startu: nový pod startuje, když končící pod ještě drží zámky svých běhů."""
    while True:
        try:
            await recover_all(graph, store)
        except Exception:  # např. výpadek databáze - zkusí se to znovu
            log.exception("recovery failed")
        await asyncio.sleep(RECOVERY_INTERVAL)


async def approval_view(graph, report_id: str) -> dict:
    """Pro správce: čekající žádost a podklad deep agenta (v report_view, které čte i nájemník, podklad není)."""
    state = await graph.aget_state(cfg(report_id))
    return {"request": pending(state), "briefing": (state.values or {}).get("briefing")}


async def report_view(graph, report_id: str) -> dict:
    state = await graph.aget_state(cfg(report_id))
    values = state.values or {}
    return {
        "report_id": report_id,
        "stage": values.get("stage"),
        "waiting": pending(state),
        "messages": [e for m in values.get("messages", []) if (e := message_event(m))],
        "report": values.get("report"),
        "assessment": values.get("assessment"),
        "decision": values.get("decision"),
        "work_order": values.get("work_order"),
        "error": values.get("error"),
    }
