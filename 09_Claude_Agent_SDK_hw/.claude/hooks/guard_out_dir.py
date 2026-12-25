"""PreToolUse hook: povolí zápis souborů jen do složky out/ v projektu.

Platí pro Write, Edit, MultiEdit a NotebookEdit. Cestu převede na absolutní (vyřeší i `..`
a symbolické odkazy) a když neleží uvnitř `<projekt>/out/`, volání zamítne a zapíše to do logu.
Bez cesty ve vstupu volání také zamítne (fail closed).
"""

import json
import sys
from pathlib import Path

from _common import log_event, project_dir, read_input

PATH_KEYS = ("file_path", "notebook_path", "path")


def decide(data: dict) -> tuple[bool, str]:
    tool_input = data.get("tool_input") or {}
    raw = next((tool_input[k] for k in PATH_KEYS if tool_input.get(k)), None)
    if not raw:
        return False, "Volání nemá cestu k souboru, zápis zamítnut."
    root = project_dir(data)
    out_dir = (root / "out").resolve()
    target = Path(raw)
    target = (target if target.is_absolute() else root / target).resolve()
    if target != out_dir and out_dir in target.parents:
        return True, f"Zápis do {target.relative_to(root).as_posix()} povolen."
    shown = target.relative_to(root).as_posix() if root in target.parents else str(target)
    return False, f"Zápis mimo složku out/ je zakázaný ({shown}). Ulož soubor do out/."


def main() -> None:
    data = read_input()
    allowed, reason = decide(data)
    if allowed:
        sys.exit(0)  # nic nerozhodujeme, dál platí permissions ze settings.json
    log_event(data, "blocked", reason)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))  # ASCII escapy: stdout na Windows nemusí být UTF-8


if __name__ == "__main__":
    main()
