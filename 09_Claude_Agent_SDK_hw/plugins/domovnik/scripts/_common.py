"""Společné funkce hooků: načtení vstupu a zápis do logs/tool_calls.jsonl (jen standardní knihovna)."""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_VALUE_LEN = 300


def read_input() -> dict:
    """Claude Code posílá hooku JSON na stdin."""
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def project_dir(data: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()).resolve()


def _short(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= MAX_VALUE_LEN else text[:MAX_VALUE_LEN] + "…"


def log_event(data: dict, outcome: str, reason: str | None = None) -> None:
    """Přidá jeden řádek do logs/tool_calls.jsonl. Chyba logu nesmí shodit volání nástroje."""
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "session_id": data.get("session_id"),
        "agent": data.get("agent_type"),
        "event": data.get("hook_event_name"),
        "tool": data.get("tool_name"),
        "input": {k: _short(v) for k, v in (data.get("tool_input") or {}).items()},
        "outcome": outcome,
    }
    if reason:
        record["reason"] = reason
    try:
        log_dir = project_dir(data) / "logs"
        log_dir.mkdir(exist_ok=True)
        with (log_dir / "tool_calls.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as error:
        print(f"tool log failed: {error}", file=sys.stderr)
