"""Spouštění agentů z `.claude/agents/` přes Claude Agent SDK a převod zpráv na události pro UI.

Agenta vybírá kód: tlačítko -> pevné jméno agenta -> `--agent <jméno>` (stejně jako
`claude --agent <jméno>` v terminálu). Kód nedefinuje agenty, prompty ani nástroje; všechno
je v `.claude/` a `.mcp.json`.
"""

import asyncio
import json
import logging
import os
import re
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    CLINotFoundError,
    ProcessError,
    ResultMessage,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)
from claude_agent_sdk.types import StreamEvent

from app.schemas import STRUCTURED_OUTPUTS

log = logging.getLogger("runner")

ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT / ".claude" / "agents"
MCP_CONFIG = ROOT / ".mcp.json"

# Limity každého spuštění (zadání bod 11)
MAX_TURNS = 12
MAX_BUDGET_USD = 0.20
RUN_TIMEOUT_S = 240
LOCAL_RUN_TIMEOUT_S = 1800  # lokální model na CPU je řádově pomalejší
MAX_PROMPT_CHARS = 2000
MAX_SESSIONS = 500

SESSION_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# session_id -> agent: navázat smí jen stejný agent, a jen na session z této aplikace
_sessions: OrderedDict[str, str] = OrderedDict()


def remember_session(session_id: str, agent: str) -> None:
    _sessions[session_id] = agent
    _sessions.move_to_end(session_id)
    while len(_sessions) > MAX_SESSIONS:
        _sessions.popitem(last=False)


@dataclass(frozen=True)
class AgentButton:
    agent: str  # jméno souboru v .claude/agents/ (bez .md)
    label: str
    hint: str


# Jediné místo, kde kód "vybírá agenta": číslo tlačítka -> jméno agenta.
BUTTONS: dict[str, AgentButton] = {
    "1": AgentButton("doc-advisor", "Poradce", "pravidla z dokumentů · jen čtení"),
    "2": AgentButton("repair-desk", "Evidence závad", "stav opravy · MCP databáze"),
    "3": AgentButton("notice-writer", "Oznámení", "text na nástěnku · skill + zápis do out/"),
    # bonus: agenta vybírá model (dispečer deleguje na jednoho ze tří agentů výše jako sub-agenta)
    "4": AgentButton("dispatcher", "Vyber sám", "dispečer vybere agenta · sub-agent"),
}


class RunError(Exception):
    """Chyba, kterou UI ukáže uživateli (místo pádu aplikace)."""


# ---------------------------------------------------------------- bonus: lokální model pro agenta 1

LOCAL_AGENT = "doc-advisor"  # jen čte dokumenty a má 3 jednoduché nástroje; dokumenty neopustí počítač
DEFAULT_LOCAL_BASE_URL = "http://127.0.0.1:11434"  # Ollama, která umí Anthropic Messages API


@dataclass(frozen=True)
class LocalModel:
    base_url: str
    model: str


def local_model(agent: str | None = LOCAL_AGENT) -> LocalModel | None:
    """Lokální model pro agenta, když je v .env DOMOVNIK_LOCAL_MODEL (jinak agent běží v cloudu)."""
    model = os.environ.get("DOMOVNIK_LOCAL_MODEL", "").strip()
    if agent != LOCAL_AGENT or not model:
        return None
    return LocalModel(os.environ.get("DOMOVNIK_LOCAL_BASE_URL", DEFAULT_LOCAL_BASE_URL).strip().rstrip("/"), model)


def local_env(local: LocalModel) -> dict[str, str]:
    """Proměnné prostředí, kterými se Claude Code přesměruje na lokální server (lekce 8, 10_custom_models).

    Agent má v souboru `model: haiku`; alias haiku (i sonnet a opus) tu ukazuje na lokální model,
    takže definice agenta zůstává jen v .claude/agents/. Platí jen pro tento jeden proces CLI.
    """
    return {
        "ANTHROPIC_BASE_URL": local.base_url,
        "ANTHROPIC_AUTH_TOKEN": "ollama",  # Ollama token nekontroluje; nejde o tajemství
        "ANTHROPIC_API_KEY": "",           # klíč z .env se lokálnímu serveru neposílá
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": local.model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": local.model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": local.model,
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
        "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
    }


def local_down_message(local: LocalModel) -> str:
    return (f"Lokální model {local.model} na {local.base_url} neodpovídá. Spusťte `ollama serve` "
            f"(model stáhne `ollama pull {local.model}`), nebo v .env smažte DOMOVNIK_LOCAL_MODEL "
            "a agent poběží v cloudu.")


# ---------------------------------------------------------------- konfigurace z .claude/ a .mcp.json

def agent_tools(agent: str) -> list[str]:
    """Seznam `tools:` z frontmatteru agenta (jen pro kontrolu MCP a testy, nic se nepřepisuje)."""
    text = (AGENTS_DIR / f"{agent}.md").read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not match:
        return []
    for line in match.group(1).splitlines():
        if line.startswith("tools:"):
            # čárky uvnitř závorek (Agent(a, b)) nerozdělují
            return [t.strip() for t in re.split(r",(?![^(]*\))", line.removeprefix("tools:")) if t.strip()]
    return []


def agent_model(agent: str) -> str:
    """Model, na kterém agent poběží: `model:` z frontmatteru, nebo lokální model."""
    local = local_model(agent)
    if local:
        return f"{local.model} (lokálně)"
    text = (AGENTS_DIR / f"{agent}.md").read_text(encoding="utf-8")
    match = re.search(r"^model:\s*(\S+)", text, re.M)
    return match.group(1) if match else "výchozí"


def agent_subagents(agent: str) -> list[str]:
    """Sub-agenti, které agent smí spustit (`Agent(a, b)` v `tools:`)."""
    for tool in agent_tools(agent):
        match = re.fullmatch(r"(?:Agent|Task)\((.*)\)", tool)
        if match:
            return [name.strip() for name in match.group(1).split(",") if name.strip()]
    return []


def required_mcp_servers(agent: str) -> set[str]:
    """MCP servery, jejichž nástroje agent používá (`mcp__<server>__<nástroj>`)."""
    return {t.split("__")[1] for t in agent_tools(agent) if t.startswith("mcp__")}


def mcp_url(server: str) -> str | None:
    config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
    return config.get("mcpServers", {}).get(server, {}).get("url")


async def mcp_reachable(url: str, timeout: float = 2.0) -> bool:
    """Server běží, pokud na adrese vůbec něco odpoví (MCP endpoint na prostý GET vrací 4xx)."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            await client.get(url)
        return True
    except httpx.HTTPError:
        return False


def mcp_down_message(server: str, url: str | None) -> str:
    return (
        f"MCP server „{server}“ neběží{f' ({url})' if url else ''}, agent proto nemá přístup k evidenci závad "
        f"a odpověď by nebyla podložená daty. Spusťte server příkazem `uv run python -m mcp_server` "
        f"a zkuste to znovu."
    )


# ---------------------------------------------------------------- SDK

cli_log = logging.getLogger("claude-cli")

# Známá upozornění CLI, která v této aplikaci nejsou chybou: (poznávací text, vysvětlení nebo None = vynechat).
CLI_NOTICES = (
    ("Sandbox disabled",
     "sandbox Claude Code tu není k dispozici; Bash agenta 3 proto zamítá hook guard_bash.py "
     "(README › Sandbox pro kontrolní příkaz agenta 3)"),
    ("Commands will run WITHOUT sandboxing", None),       # pokračování předchozí věty
    ("Network and filesystem restrictions will NOT", None),
    ("claude.ai connectors are disabled",
     "konektory claude.ai se nenačítají – aplikace záměrně používá jen nastavení projektu"),
    ("Unset it to load your organization", None),
)
_cli_notices_seen: set[str] = set()


def _cli_stderr(line: str) -> None:
    """Výstup CLI na stderr do logu: známá upozornění jednou a s vysvětlením, ostatní jako varování."""
    text = line.strip().lstrip("⚠").strip()
    if not text:
        return
    for marker, note in CLI_NOTICES:
        if marker in text:
            if note and marker not in _cli_notices_seen:
                _cli_notices_seen.add(marker)
                cli_log.info("%s (%s)", note, text)
            return
    cli_log.warning(text)


def build_options(agent: str, resume: str | None = None, schema: dict | None = None) -> ClaudeAgentOptions:
    local = local_model(agent)
    return ClaudeAgentOptions(
        env=local_env(local) if local else {},  # bonus: agent 1 na lokálním modelu
        output_format={"type": "json_schema", "schema": schema} if schema else None,  # bonus: tabulka
        resume=resume,                    # pokračování konverzace (bonus): stejná session, stejný agent
        cwd=str(ROOT),
        setting_sources=["project"],      # jen .claude/settings.json projektu, nic z ~/.claude
        extra_args={"agent": agent},      # = claude --agent <jméno>; agenta vybírá kód
        mcp_servers=MCP_CONFIG,           # = --mcp-config .mcp.json
        strict_mcp_config=True,           # žádné MCP servery uživatele mimo .mcp.json
        permission_mode="dontAsk",        # co není v permissions.allow, se zamítne bez ptaní
        max_turns=MAX_TURNS,
        # Lokální model je zdarma, CLI mu ale počítá cenu jako neznámému modelu Anthropicu a limit by
        # běh zastavil. Tam hlídá max_turns a LOCAL_RUN_TIMEOUT_S.
        max_budget_usd=None if local else MAX_BUDGET_USD,
        include_partial_messages=True,    # průběžné textové delty pro streaming do UI
        wait_for_background_agents=True,  # dispečer: odpověď až po doběhnutí sub-agentů
        stderr=_cli_stderr,               # upozornění CLI do logu aplikace, ne přímo do konzole
    )


def _tool_label(name: str, data: dict | None = None) -> str:
    if name in ("Agent", "Task"):
        return f"Agent → {(data or {}).get('subagent_type', '?')}"
    if name.startswith("mcp__"):
        _, server, tool = name.split("__", 2)
        return f"{server} · {tool}"
    return name


def _tool_summary(block: ToolUseBlock) -> str:
    data = block.input or {}
    if block.name == "Bash" and data.get("command"):  # celý příkaz, popis by ho schoval
        return str(data["command"]).replace(str(ROOT) + os.sep, "").replace(ROOT.as_posix() + "/", "")[:160]
    for key in ("description", "file_path", "pattern", "skill", "ticket_id", "query", "unit_id", "path"):
        if data.get(key):
            return str(data[key])[:120]
    return ""


def _result_text(block: ToolResultBlock) -> str:
    content = block.content
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    text = str(content or "").strip()
    # Hook typu prompt: Claude Code vrací "<Událost>:<nástroj> hook error: [<celý prompt hooku>]: <důvod>"
    if " hook error: [" in text and "]: " in text:
        hook = text.split(" hook error: [", 1)[0]
        text = f"{hook} (kontrola hookem): {text.rsplit(']: ', 1)[1]}"
    return text[:400]


RESULT_ERRORS = {
    "error_max_turns": f"Agent vyčerpal limit {MAX_TURNS} kroků (max_turns), odpověď může být neúplná.",
    "error_max_budget_usd": f"Agent narazil na cenový limit {MAX_BUDGET_USD:.2f} USD (max_budget_usd), odpověď může být neúplná.",
    "error_during_execution": "Během běhu agenta nastala chyba.",
}


def _result_error(msg: ResultMessage) -> str | None:
    if msg.subtype in RESULT_ERRORS:
        return RESULT_ERRORS[msg.subtype]
    if msg.is_error:
        if msg.api_error_status == 401:
            return "Neplatný nebo chybějící ANTHROPIC_API_KEY (viz README, soubor .env)."
        detail = msg.result or "; ".join(msg.errors or []) or "neznámá chyba"
        return f"Agent skončil chybou: {detail}"
    return None


async def run_agent(button: str, prompt: str, session_id: str | None = None,
                    structured: bool = False) -> AsyncIterator[dict]:
    """Spustí agenta podle tlačítka a průběžně vrací události pro UI. Nikdy nevyhazuje výjimku.

    S `session_id` naváže na předchozí konverzaci (resume), ale jen u stejného agenta.
    `structured=True` u tlačítka se schématem vrátí navíc událost `table` (strukturovaný výstup).
    """
    spec = BUTTONS.get(button)
    prompt = (prompt or "").strip()
    if spec is None:
        yield {"type": "error", "message": f"Neznámé tlačítko {button!r}."}
        return
    if not prompt:
        yield {"type": "error", "message": "Napište dotaz."}
        return
    if len(prompt) > MAX_PROMPT_CHARS:
        yield {"type": "error", "message": f"Dotaz je delší než {MAX_PROMPT_CHARS} znaků."}
        return

    if session_id is not None and (not SESSION_ID_RE.match(session_id) or _sessions.get(session_id) != spec.agent):
        yield {"type": "error", "message": "Navázat lze jen na předchozí odpověď stejného agenta z této aplikace. "
                                           "Pošlete dotaz bez navázání."}
        return

    schema = STRUCTURED_OUTPUTS.get(button) if structured else None
    yield {"type": "start", "agent": spec.agent, "label": spec.label, "resumed": session_id is not None,
           "structured": schema is not None}

    # 1) MCP server musí běžet ještě před spuštěním agenta, jinak by agent jen hádal
    required = required_mcp_servers(spec.agent)
    for server in sorted(required):
        url = mcp_url(server)
        if url is None or not await mcp_reachable(url):
            yield {"type": "error", "kind": "mcp_down", "message": mcp_down_message(server, url)}
            return

    # Dispečer: sub-agent může MCP potřebovat, ale nemusí -> jen upozornění, běh nezastavujeme
    sub_required = {srv for sub in agent_subagents(spec.agent) for srv in required_mcp_servers(sub)} - required
    for server in sorted(sub_required):
        url = mcp_url(server)
        if url is None or not await mcp_reachable(url):
            yield {"type": "warning", "message": f"MCP server „{server}“ neběží: dotazy na evidenci závad teď nepůjdou vyřídit."}

    # Bonus: agent na lokálním modelu – server musí běžet, jinak by CLI jen opakovalo pokusy o spojení
    local = local_model(spec.agent)
    if local:
        if not await mcp_reachable(local.base_url):
            yield {"type": "error", "kind": "local_down", "message": local_down_message(local)}
            return
        yield {"type": "info", "message": f"Agent běží na lokálním modelu {local.model} ({local.base_url}), "
                                          "odpověď může trvat několik minut."}

    timeout_s = LOCAL_RUN_TIMEOUT_S if local else RUN_TIMEOUT_S
    finished = False
    try:
        async with asyncio.timeout(timeout_s):
            async for event in _stream(spec.agent, prompt, required, session_id, schema):
                if event["type"] == "done" and local:
                    event = {**event, "cost_usd": 0.0, "local": True}  # cena z CLI je u lokálního modelu smyšlená
                if event["type"] == "done":
                    finished = True
                    if event.get("session_id"):
                        remember_session(event["session_id"], spec.agent)
                yield event
    except ClaudeSDKError as error:
        if finished:
            # Po chybovém ResultMessage SDK ještě vyhodí výjimku; chybu už UI zobrazilo.
            log.info("SDK ukončilo běh chybou po výsledku (už zobrazeno v UI): %s", error)
        elif isinstance(error, CLINotFoundError):
            yield {"type": "error", "message": "Claude Code CLI nebylo nalezeno (má být součástí balíčku claude-agent-sdk)."}
        elif isinstance(error, ProcessError):
            log.exception("Claude Code proces skončil chybou")
            yield {"type": "error", "message": f"Claude Code skončil chybou (exit {error.exit_code}). Podrobnosti jsou v logu serveru."}
        else:
            log.exception("SDK chyba")
            yield {"type": "error", "message": f"Běh agenta selhal: {error}"}
    except TimeoutError:
        yield {"type": "error", "message": f"Agent neodpověděl do {timeout_s} s, běh byl ukončen."}
    except Exception as error:  # aplikace nesmí spadnout
        log.exception("Běh agenta selhal")
        yield {"type": "error", "message": f"Běh agenta selhal: {type(error).__name__}: {error}"}


async def _stream(agent: str, prompt: str, required_mcp: set[str], resume: str | None,
                  schema: dict | None = None) -> AsyncIterator[dict]:
    tool_names: dict[str, str] = {}
    text_pending = False  # byl od posledního nástroje napsán nějaký text?
    messages = query(prompt=prompt, options=build_options(agent, resume, schema))
    try:
        async for msg in messages:
            if isinstance(msg, SystemMessage) and msg.subtype == "init":
                # 2) druhá pojistka: Claude Code se k MCP serveru opravdu připojil
                status = {s.get("name"): s.get("status") for s in msg.data.get("mcp_servers", [])}
                failed = [s for s in sorted(required_mcp) if status.get(s) != "connected"]
                if failed:
                    yield {"type": "error", "kind": "mcp_down", "message": mcp_down_message(failed[0], mcp_url(failed[0]))}
                    return
                yield {"type": "init", "model": msg.data.get("model"), "tools": msg.data.get("tools", [])}

            elif isinstance(msg, StreamEvent):
                ev = msg.event
                if msg.parent_tool_use_id is None and ev.get("type") == "content_block_delta" \
                        and ev.get("delta", {}).get("type") == "text_delta":
                    text_pending = True
                    yield {"type": "text", "text": ev["delta"]["text"]}

            elif isinstance(msg, AssistantMessage):
                if msg.error:  # stejnou chybu nese i ResultMessage, UI ji ukáže jednou
                    log.warning("Chyba modelu: %s", msg.error)
                for block in msg.content:
                    if isinstance(block, ToolUseBlock):
                        tool_names[block.id] = _tool_label(block.name, block.input)
                        yield {"type": "tool", "id": block.id, "name": tool_names[block.id],
                               "summary": _tool_summary(block), "sub": msg.parent_tool_use_id is not None}
                # text před voláním nástroje oddělíme od textu po něm
                if msg.parent_tool_use_id is None and text_pending and any(isinstance(b, ToolUseBlock) for b in msg.content):
                    text_pending = False
                    yield {"type": "text", "text": "\n\n"}

            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for block in msg.content:
                    if isinstance(block, ToolResultBlock):
                        yield {"type": "tool_result", "id": block.tool_use_id,
                               "name": tool_names.get(block.tool_use_id, "?"),
                               "ok": not block.is_error,
                               "message": _result_text(block) if block.is_error else ""}

            elif isinstance(msg, ResultMessage):
                error = _result_error(msg)
                if error:
                    yield {"type": "error", "kind": msg.subtype, "message": error}
                elif schema is not None:
                    if isinstance(msg.structured_output, dict):
                        yield {"type": "table", "data": msg.structured_output}
                    else:
                        yield {"type": "error", "message": "Agent nevrátil strukturovaný výstup podle schématu."}
                yield {"type": "done", "subtype": msg.subtype, "cost_usd": msg.total_cost_usd,
                       "duration_ms": msg.duration_ms, "turns": msg.num_turns, "session_id": msg.session_id,
                       "denied": [d.get("tool_name") for d in (msg.permission_denials or []) if isinstance(d, dict)]}
    finally:
        await messages.aclose()
