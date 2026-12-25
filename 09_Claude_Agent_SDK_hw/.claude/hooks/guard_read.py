"""PreToolUse hook pro Read, Grep a Glob: agenti Domovníku čtou jen docs/, out/ a složku skillů.

Pravidlo `Read(./docs/**)` v permissions.allow čtení neomezuje: uvnitř projektu Claude Code povolí
čtení vždy a `Grep` a `Glob` bez cesty by prošly i mimo projekt. Rozsah proto hlídá tento hook.

Platí pro agenty ze sousední složky `agents/` (v projektu `.claude/agents/`, v pluginu `<plugin>/agents/`).
Běžnou práci v Claude Code bez `--agent` neomezuje, aby plugin neblokoval čtení v cizím projektu.
"""

import json
import sys
from pathlib import Path

from _common import log_event, project_dir, read_input

HERE = Path(__file__).resolve().parent.parent  # .claude/ v projektu, kořen pluginu v pluginu
GLOB_META = set("*?[]{}")


def is_our_agent(agent_type: str | None) -> bool:
    name = (agent_type or "").rsplit(":", 1)[-1]  # v pluginu "domovnik:<agent>"
    return bool(name) and name in {p.stem for p in (HERE / "agents").glob("*.md")}


def split_pattern(pattern: str) -> tuple[str, list[str]]:
    """Vzor pro Glob -> (pevný začátek cesty, zbytek od první části se zástupným znakem)."""
    parts = pattern.replace("\\", "/").split("/")
    for i, part in enumerate(parts):
        if GLOB_META & set(part):
            return "/".join(parts[:i]) + ("/" if i else ""), parts[i:]
    return pattern, []


def decide(data: dict) -> tuple[bool, str]:
    if not is_our_agent(data.get("agent_type")):
        return True, "Hook platí jen pro agenty Domovníku."
    tool_input = data.get("tool_input") or {}
    root = project_dir(data)
    target = root / str(tool_input.get("file_path") or tool_input.get("path") or "")
    if data.get("tool_name") == "Glob":
        prefix, rest = split_pattern(str(tool_input.get("pattern") or ""))
        if any(".." in part for part in rest):
            return False, "Vzor pro Glob nesmí obsahovat „..“."
        target = target / prefix
    target = target.resolve()
    allowed = [(root / "docs").resolve(), (root / "out").resolve(),
               (root / ".claude" / "skills").resolve(), (HERE / "skills").resolve()]
    if any(target == folder or folder in target.parents for folder in allowed):
        return True, "Čtení povoleno."
    shown = target.relative_to(root).as_posix() if root in target.parents else str(target)
    return False, f"Čtení mimo složky docs/ a out/ je zakázané ({shown}). U Grep a Glob uveď path: docs."


def main() -> None:
    data = read_input()
    allowed, reason = decide(data)
    if allowed:
        sys.exit(0)  # dál platí permissions ze settings.json
    log_event(data, "blocked", reason)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


if __name__ == "__main__":
    main()
