"""Terminálová verze: stejný graf, stejný Postgres, stejný MCP server jako web.

    uv run main.py --tenant T-1002                         # interaktivní chat nájemníka
    uv run main.py --tenant T-2001 "Kape kohoutek" "ano"   # zprávy z příkazové řádky (scénáře)
    uv run main.py --approve R-1234ABCD [--reject] [--note "..."]   # rozhodnutí správce

Když hlášení čeká na správce, interaktivní režim se zeptá v roli správce.
"""

import argparse
import asyncio
import json
import uuid
import warnings

warnings.filterwarnings("ignore")

import runner  # noqa: E402
from graph import build_graph  # noqa: E402
from llm import describe  # noqa: E402
from persistence import open_store  # noqa: E402

COLORS = {"tenant": "\033[36m", "assistant": "\033[32m", "tool": "\033[90m", "warn": "\033[33m", "end": "\033[0m"}


def show_briefing(b: dict | None) -> None:
    if not b:
        return
    if b.get("error"):
        print(f"{COLORS['warn']}  ! podklad pro správce chybí: {b['error']}{COLORS['end']}")
        return
    print(f"\n=== Podklad pro správce: {b['recommendation']} ===\n{b['summary']}\nHistorie: {b['history']}")
    for o in b["options"]:
        print(f"- {o['title']}: {o['estimated_czk']} Kč ({o['craftsman']}) – {o['note']}")
    for q in b["questions"]:
        print(f"? {q}")
    print("\n".join(b["sources"]) + "\n")


def show(event: dict) -> None:
    kind = event["type"]
    if kind == "message" and event["role"] == "assistant":
        print(f"\n{COLORS['assistant']}[{event['who']}] {event['text']}{COLORS['end']}\n")
    elif kind == "step":
        print(f"{COLORS['tool']}  ▸ {event['node']} {event.get('text', '')}{COLORS['end']}")
    elif kind == "tool_call":
        print(f"{COLORS['tool']}      {event['agent']} → {event['name']}({json.dumps(event['args'], ensure_ascii=False)[:120]})"
              f"{COLORS['end']}")
    elif kind == "tool_result":
        mark = "✗" if event["error"] else "✓"
        print(f"{COLORS['tool']}      {mark} {event['name']}: {event['text'][:120]}{COLORS['end']}")
    elif kind in ("waiting", "info", "busy", "duplicate", "error", "step_error"):
        print(f"{COLORS['warn']}  ! {kind}: {event.get('text') or event.get('for') or ''}{COLORS['end']}")


async def chat(store, graph, tenant: str, report_id: str | None, messages: list[str]) -> str:
    if not report_id:
        report_id = f"R-{uuid.uuid4().hex[:8].upper()}"
        await store.create_report(report_id, tenant)
    print(f"hlášení {report_id} · nájemník {tenant} · model {describe()}")
    scripted = list(messages)
    while True:
        view = await runner.report_view(graph, report_id)
        waiting = view["waiting"]
        if waiting and waiting["type"] == "manager_approval":
            show_briefing((await runner.approval_view(graph, report_id))["briefing"])
            if messages:  # skriptovaný režim: správce rozhodne zvlášť (--approve)
                print(f"čeká na správce: uv run main.py --approve {report_id}")
                return report_id
            answer = input(f"[správce] schválit {waiting['decision']['estimated_czk']} Kč? (a/n): ").strip().lower()
            for event in await runner.handle_approval(graph, store, report_id, answer.startswith("a"), "", "správce (CLI)"):
                show(event)
            continue
        if view["stage"] in runner.CLOSED_STAGES:
            return report_id
        if scripted:
            text = scripted.pop(0)
        elif messages:
            return report_id  # skript došel
        else:
            try:
                text = input("[nájemník] > ").strip()
            except EOFError:
                return report_id
            if not text:
                return report_id
        print(f"{COLORS['tenant']}[nájemník] {text}{COLORS['end']}")
        async for event in runner.handle_message(graph, store, report_id, tenant, uuid.uuid4().hex, text):
            show(event)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("messages", nargs="*")
    parser.add_argument("--tenant", default="T-1002")
    parser.add_argument("--report")
    parser.add_argument("--approve", metavar="REPORT_ID")
    parser.add_argument("--reject", action="store_true")
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    async with open_store() as store:
        graph = build_graph(store.saver)
        if args.approve:
            try:
                for event in await runner.handle_approval(graph, store, args.approve, not args.reject, args.note,
                                                          "správce (CLI)"):
                    show(event)
            except runner.Conflict as error:
                print(f"409: {error}")
            return
        report_id = await chat(store, graph, args.tenant, args.report, args.messages)
        view = await runner.report_view(graph, report_id)
        print(f"\nstav: {view['stage']}  ·  zakázka: {(view['work_order'] or {}).get('work_order_id')}")


if __name__ == "__main__":
    asyncio.run(main())
