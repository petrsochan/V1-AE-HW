"""Ukládání a načítání historie konverzace do JSON souboru."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

HISTORY_DIR = Path("history")


def new_history_path(directory: Path = HISTORY_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    # mikrosekundy – dva běhy spuštěné ve stejné sekundě si nepřepíšou historii
    return directory / f"conversation_{datetime.now():%Y%m%d_%H%M%S_%f}.json"


def save_history(path: Path, messages: list[dict[str, Any]], model: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "model": model,
        "messages": messages,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def load_history(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))  # JSONDecodeError je ValueError
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
        raise ValueError("Neplatný soubor historie – chybí seznam zpráv 'messages'")
    if not messages or messages[0].get("role") != "system":
        raise ValueError("Neplatný soubor historie – první zpráva musí být systémová")
    for i, m in enumerate(messages):
        problem = _message_problem(m)
        if problem:
            raise ValueError(f"Neplatný soubor historie – zpráva {i}: {problem}")
    return messages


def _message_problem(m: dict[str, Any]) -> str | None:
    role = m.get("role")
    if role in ("system", "user"):
        return None if isinstance(m.get("content"), str) else "chybí textový 'content'"
    if role == "assistant":
        if not isinstance(m.get("content"), (str, type(None))):
            return "'content' musí být text"
        calls = m.get("tool_calls", [])
        if not isinstance(calls, list) or not all(
            isinstance(c, dict) and c.get("id") and isinstance(c.get("function"), dict) and c["function"].get("name")
            for c in calls
        ):
            return "neplatné 'tool_calls'"
        return None
    if role == "tool":
        if not m.get("tool_call_id") or not isinstance(m.get("content"), str):
            return "zpráva nástroje potřebuje 'tool_call_id' a textový 'content'"
        return None
    return f"neznámá role {role!r}"
