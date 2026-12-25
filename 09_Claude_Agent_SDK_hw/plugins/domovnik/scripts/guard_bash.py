"""PreToolUse hook pro Bash: pustí jen kontrolu oznámení, a to jen v sandboxu.

Agent notice-writer smí nástrojem Bash spustit jediný příkaz:

    python3 <složka skillu house-notice>/scripts/check_notice.py out/<soubor>.md

Hook zamítne volání (fail closed), když:
- projekt nemá v `.claude/settings.json` (nebo `settings.local.json`) zapnutý sandbox se zakázaným
  během mimo něj – plugin nastavení sandboxu přinést neumí,
- sandbox Claude Code na tomto počítači nepoběží: na Windows je zatím vypnutý a na Linuxu
  chybí bubblewrap nebo socat. `sandbox.failIfUnavailable` v settings.json je `false`, aby
  ostatní agenti bez příkazů na Windows fungovali; tenhle hook proto hlídá dostupnost sám,
- volání žádá běh mimo sandbox (`dangerouslyDisableSandbox`),
- příkaz je cokoli jiného než skript ze skillu a soubor ve složce out/ (žádné `;`, `|`, `$()`…).
"""

import json
import shlex
import shutil
import sys
from pathlib import Path

from _common import log_event, project_dir, read_input

SCRIPT = Path("skills") / "house-notice" / "scripts" / "check_notice.py"
SHELL_META = set(";&|<>`$(){}\n\\*?!")


def sandbox_unavailable() -> str | None:
    """Důvod, proč sandbox Claude Code neběží, nebo None."""
    if sys.platform == "darwin":
        return None if shutil.which("sandbox-exec") else "na macOS chybí sandbox-exec"
    if sys.platform.startswith("linux"):
        missing = [tool for tool in ("bwrap", "socat") if not shutil.which(tool)]
        return f"na Linuxu chybí {' a '.join(missing)} (apt-get install bubblewrap socat)" if missing else None
    return f"na platformě {sys.platform} sandbox Claude Code nepodporuje"


def sandbox_not_configured(root: Path) -> str | None:
    """Důvod, proč sandbox v nastavení projektu není zapnutý, nebo None."""
    sandbox: dict = {}
    for name in ("settings.json", "settings.local.json"):  # local přepisuje projektové nastavení
        try:
            sandbox.update(json.loads((root / ".claude" / name).read_text(encoding="utf-8")).get("sandbox") or {})
        except (OSError, ValueError):
            continue
    if sandbox.get("enabled") is not True:
        return "v .claude/settings.json projektu není sandbox.enabled: true"
    if sandbox.get("allowUnsandboxedCommands") is not False:
        return "v .claude/settings.json projektu chybí sandbox.allowUnsandboxedCommands: false"
    return None


def allowed_scripts(root: Path) -> set[Path]:
    """Skript skillu v projektu (.claude/skills/…) a v pluginu (<plugin>/skills/…)."""
    here = Path(__file__).resolve().parent.parent  # .claude/ v projektu, kořen pluginu v pluginu
    return {(root / ".claude" / SCRIPT).resolve(), (here / SCRIPT).resolve()}


def decide(data: dict) -> tuple[bool, str]:
    tool_input = data.get("tool_input") or {}
    if tool_input.get("dangerouslyDisableSandbox"):
        return False, "Příkazy smí běžet jen v sandboxu, běh mimo sandbox je zakázaný."
    root = project_dir(data)
    reason = sandbox_not_configured(root) or sandbox_unavailable()
    if reason:
        return False, (f"Příkaz zamítnut: smí běžet jen v sandboxu a ten tady není ({reason}). "
                       "Kontrolu skriptem přeskoč a v odpovědi uveď, že neproběhla.")
    command = str(tool_input.get("command") or "").strip()
    if not command or SHELL_META & set(command):
        return False, "Povolený je jen příkaz: python3 <skill>/scripts/check_notice.py out/<soubor>.md"
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = []
    if len(argv) != 3 or argv[0] != "python3":
        return False, "Povolený je jen příkaz: python3 <skill>/scripts/check_notice.py out/<soubor>.md"
    script = Path(argv[1])
    script = (script if script.is_absolute() else root / script).resolve()
    if script not in allowed_scripts(root):
        return False, f"Skript {argv[1]} není kontrolní skript skillu house-notice."
    target = Path(argv[2])
    target = (target if target.is_absolute() else root / target).resolve()
    out_dir = (root / "out").resolve()
    if out_dir not in target.parents or target.suffix != ".md":
        return False, f"Kontrolovat lze jen oznámení ve složce out/ ({argv[2]})."
    return True, "Kontrola oznámení povolena."


def main() -> None:
    data = read_input()
    allowed, reason = decide(data)
    if allowed:
        sys.exit(0)  # dál rozhodují permissions a sandbox ze settings.json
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
