"""Příkazová řádka.

Použití:
    python -m tool_agent                     # interaktivní chat
    python -m tool_agent "Kolik je 2^10?"    # jeden dotaz
    python -m tool_agent --scenarios         # spustí všechny testovací scénáře
    python -m tool_agent --scenario 4        # spustí jeden scénář
    python -m tool_agent -v                  # podrobné logování kroků do konzole
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

from .agent import Agent, AgentResult, ToolStep
from .config import PROVIDERS, ConfigError, load_settings
from .history import load_history, new_history_path, save_history
from .llm_client import LLMResponse, ToolCall, create_llm_client
from .logging_setup import setup_logging
from .scenarios import SCENARIOS, Scenario
from .tools import build_default_registry

# --- barvy ----------------------------------------------------------------------
_USE_COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")
if _USE_COLOR and os.name == "nt":
    os.system("")  # zapne ANSI sekvence ve Windows konzoli


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _USE_COLOR else text


DIM, BOLD, CYAN, GREEN, RED, YELLOW = "2", "1", "36", "32", "31", "33"


def _short(value: Any, limit: int = 160) -> str:
    try:
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = f"<{type(value).__name__}>"
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --- průběžný výpis kroků -----------------------------------------------------------
class ConsolePrinter:
    def __init__(self, show_steps: bool = True) -> None:
        self.show_steps = show_steps

    def __call__(self, event: str, payload: Any) -> None:
        if not self.show_steps:
            return
        if event == "llm" and isinstance(payload, LLMResponse) and payload.tool_calls:
            n = len(payload.tool_calls)
            print(_c(DIM, f"  🤖 model požaduje {n} nástroj(e){' – paralelně' if n > 1 else ''}"))
        elif event == "tool_call" and isinstance(payload, ToolCall):
            print(_c(CYAN, f"  🔧 {payload.name}({_short(payload.arguments, 200)})"))
        elif event == "tool_result" and isinstance(payload, ToolStep):
            r = payload.result
            if r.ok:
                print(_c(GREEN, f"     ✓ {payload.call.name}: {_short(r.data)}") + _c(DIM, f"  ({r.duration_ms:.0f} ms)"))
            else:
                print(_c(RED, f"     ✗ {payload.call.name} [{r.error_type}]: {_short(r.error, 240)}"))


def print_answer(result: AgentResult) -> None:
    print(_c(BOLD, "\n💬 Odpověď:"))
    print(textwrap.indent(result.answer.strip(), "   "))
    meta = f"iterací: {result.iterations}, volání nástrojů: {len(result.steps)}"
    if result.usage.get("total_tokens"):
        meta += f", tokenů: {result.usage['total_tokens']}"
    if result.hit_iteration_limit:
        meta += ", ⚠ dosažen limit iterací"
    print(_c(DIM, f"   ({meta})"))


# --- režimy -----------------------------------------------------------------------
def run_scenarios(agent: Agent, scenarios: list[Scenario]) -> int:
    summary: list[tuple[Scenario, bool, str]] = []
    for sc in scenarios:
        agent.reset()  # každý scénář s čistou historií
        print("\n" + _c(BOLD, f"═══ Scénář {sc.id}: {sc.category} ═══"))
        print(_c(YELLOW, f"❓ {sc.query}"))
        print(_c(DIM, f"   očekávání: {sc.expected_behavior}"))
        try:
            result = agent.ask(sc.query)
        except Exception as exc:  # noqa: BLE001
            print(_c(RED, f"   Chyba volání LLM: {exc}"))
            summary.append((sc, False, f"výjimka: {exc}"))
            continue
        print_answer(result)
        had_error = any(not s.result.ok for s in result.steps)
        ok, note = sc.evaluate(result.tools_used, had_error)
        summary.append((sc, ok, note))

    print("\n" + _c(BOLD, "═══ Souhrn ═══"))
    for sc, ok, note in summary:
        mark = _c(GREEN, "✓") if ok else _c(YELLOW, "?")
        print(f" {mark} {sc.id:<24} {note}")
    passed = sum(ok for _, ok, _ in summary)
    print(f"\n {passed}/{len(summary)} scénářů se chovalo podle očekávání.")
    return 0 if passed == len(summary) else 1


HELP = """Příkazy:
  /tools      seznam nástrojů
  /reset      smaže historii konverzace
  /save       uloží historii do souboru
  /steps      zapne/vypne výpis kroků
  /help       tato nápověda
  /exit       konec (také Ctrl+C / Ctrl+D)"""


def interactive(agent: Agent, printer: ConsolePrinter, history_path: Path, model: str) -> int:
    print(_c(BOLD, "LLM Tool Agent") + _c(DIM, f"  (model: {model}, nástroje: {len(agent.registry.names)})"))
    print(_c(DIM, "Napiš dotaz, nebo /help pro příkazy.\n"))
    while True:
        try:
            line = input(_c(YELLOW, "Ty> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.startswith("/"):
            cmd = line.lower()
            if cmd in ("/exit", "/quit", "/q"):
                break
            if cmd == "/help":
                print(HELP)
            elif cmd == "/tools":
                for s in agent.registry.schemas():
                    print(f"  • {s['function']['name']}: {s['function']['description']}")
            elif cmd == "/reset":
                agent.reset()
                print("Historie smazána.")
            elif cmd == "/save":
                save_history(history_path, agent.messages, model)
                print(f"Uloženo do {history_path}")
            elif cmd == "/steps":
                printer.show_steps = not printer.show_steps
                print(f"Výpis kroků: {'zapnut' if printer.show_steps else 'vypnut'}")
            else:
                print("Neznámý příkaz. /help")
            continue
        checkpoint = len(agent.messages)
        try:
            result = agent.ask(line)
        except KeyboardInterrupt:
            print(_c(YELLOW, "\nDotaz přerušen."))
            del agent.messages[checkpoint:]
            continue
        except Exception as exc:  # noqa: BLE001 – chyba API nesmí shodit chat
            print(_c(RED, f"Chyba při komunikaci s LLM: {exc}"))
            del agent.messages[checkpoint:]  # zahodí rozpracovaný dotaz z historie
            continue
        print_answer(result)
        save_history(history_path, agent.messages, model)  # průběžné ukládání
        print()
    print(_c(DIM, f"Historie uložena v {history_path}"))
    return 0


# --- vstupní bod --------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tool_agent", description="LLM agent s tool callingem")
    p.add_argument("query", nargs="*", help="dotaz (bez něj se spustí interaktivní režim)")
    p.add_argument("--scenarios", action="store_true", help="spustí všechny testovací scénáře")
    p.add_argument("--scenario", metavar="ID", help="spustí scénář podle ID nebo jeho začátku (např. 4)")
    p.add_argument("--list-scenarios", action="store_true", help="vypíše scénáře bez spuštění")
    p.add_argument("--provider", choices=PROVIDERS, help="přepíše LLM_PROVIDER (openai / flm / ollama / anthropic)")
    p.add_argument("--model", help="přepíše model z konfigurace")
    p.add_argument("--no-parallel", action="store_true", help="vypne paralelní spouštění nástrojů")
    p.add_argument("--quiet", action="store_true", help="nevypisuje jednotlivé kroky")
    p.add_argument("-v", "--verbose", action="store_true", help="podrobné logování do konzole")
    p.add_argument("--history", type=Path, help="soubor pro uložení historie (výchozí history/…json)")
    p.add_argument("--resume", type=Path, help="pokračuje v konverzaci z uloženého souboru historie")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)

    if args.list_scenarios:
        for sc in SCENARIOS:
            print(f"{sc.id:<24} {sc.category}\n    {sc.query}\n    → {sc.expected_behavior}")
        return 0

    try:
        settings = load_settings(args.provider, args.model)
    except ConfigError as exc:
        print(_c(RED, str(exc)), file=sys.stderr)
        return 2

    model = f"{settings.provider}:{settings.model}"
    parallel = settings.parallel_tools and not args.no_parallel
    printer = ConsolePrinter(show_steps=not args.quiet)
    llm = create_llm_client(settings, parallel)
    agent = Agent(
        llm, build_default_registry(),
        max_iterations=settings.max_iterations, parallel_tools=parallel, on_event=printer,
    )
    history_path = args.history or args.resume or new_history_path()
    if args.resume:
        try:
            agent.messages = load_history(args.resume)
        except (OSError, ValueError) as exc:
            print(_c(RED, f"Nelze načíst historii z {args.resume}: {exc}"), file=sys.stderr)
            return 2
        print(_c(DIM, f"Načteno {len(agent.messages) - 1} zpráv z {args.resume}"))

    if args.scenarios or args.scenario:
        selected = SCENARIOS if args.scenarios else [s for s in SCENARIOS if s.id.startswith(args.scenario)]
        if not selected:
            print(f"Scénář '{args.scenario}' neexistuje. Použij --list-scenarios.", file=sys.stderr)
            return 2
        code = run_scenarios(agent, selected)
        return code

    if args.query:
        try:
            result = agent.ask(" ".join(args.query))
        except KeyboardInterrupt:
            print(_c(YELLOW, "Přerušeno."), file=sys.stderr)
            return 130
        except Exception as exc:  # noqa: BLE001
            print(_c(RED, f"Chyba při komunikaci s LLM: {exc}"), file=sys.stderr)
            return 1
        print_answer(result)
        save_history(history_path, agent.messages, model)
        return 0

    return interactive(agent, printer, history_path, model)


if __name__ == "__main__":
    raise SystemExit(main())
