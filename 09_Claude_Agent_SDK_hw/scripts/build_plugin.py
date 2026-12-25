"""Vygeneruje plugin `plugins/domovnik/` z nastavení projektu v `.claude/` (bonus: plugin + marketplace).

Zdroj pravdy je `.claude/`; plugin je jen jeho přenosná kopie, kterou lze nainstalovat přes `/plugin`.
Rozdíly oproti `.claude/`:
- agenti a skill jsou v pluginu pod jmenným prostorem `domovnik:` (dispečer proto volá `domovnik:<agent>`),
- hooky jsou v `hooks/hooks.json` a skripty se odkazují přes `${CLAUDE_PLUGIN_ROOT}`,
- `permissions` plugin přinést neumí a MCP server `repair-desk` si uživatel přidá sám (viz README pluginu).

Spuštění: `uv run python scripts/build_plugin.py` (test `tests/test_plugin.py` hlídá, že je plugin aktuální).
"""

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAUDE = ROOT / ".claude"
PLUGIN_NAME = "domovnik"
VERSION = "1.2.0"
DEFAULT_OUT = ROOT / "plugins" / PLUGIN_NAME

DESCRIPTION = ("Asistenti správy nájemních domů: poradce nad dokumenty, evidence závad přes MCP, "
               "oznámení pro nájemníky podle firemní šablony a dispečer, který vybere správného agenta.")

PLUGIN_README = """# Plugin `domovnik`

Vygenerováno skriptem `scripts/build_plugin.py` z `.claude/` projektu – needitujte ručně.

| Součást | Jméno v pluginu |
|:--|:--|
| Agenti | `domovnik:doc-advisor`, `domovnik:repair-desk`, `domovnik:notice-writer`, `domovnik:dispatcher` |
| Skill | `domovnik:house-notice` |
| Hooky | `PreToolUse` čtení agentů jen z `docs/`, `out/` a skillů (command), zápis jen do `out/` (command), Bash jen na kontrolní skript a jen v sandboxu (command), kontrola oznámení (prompt), `PostToolUse(Failure)` log do `logs/tool_calls.jsonl` |
| Skript | `skills/house-notice/scripts/check_notice.py` – kontrola oznámení, agent `notice-writer` ho spouští nástrojem Bash |

## Instalace

```
/plugin marketplace add <místní cesta ke složce 09_Claude_Agent_SDK_hw>
/plugin install domovnik@domovnik-marketplace
```

## Co plugin nepřinese

- **MCP server `repair-desk`** – přidejte ho jednou pod přesně tímto jménem (nástroje agenta `repair-desk` se
  jmenují `mcp__repair-desk__…`): `claude mcp add --transport http repair-desk http://127.0.0.1:8765/mcp`
  a spusťte server z repozitáře (`uv run python -m mcp_server`).
- **Oprávnění** – plugin nemůže nastavit `permissions`; Claude Code se na nástroje zeptá, nebo je povolte
  v `.claude/settings.json` svého projektu (vzor je v `.claude/settings.json` repozitáře).
- **Sandbox** – plugin nemůže zapnout `sandbox`. Bez `sandbox.enabled: true` a
  `sandbox.allowUnsandboxedCommands: false` v `.claude/settings.json` projektu hook kontrolní příkaz zamítne
  a oznámení zůstane bez automatické kontroly (vzor nastavení je v repozitáři).
- Hooky volají `uv run --no-project python -B`, takže je potřeba mít nainstalované `uv`.
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def agent_names() -> list[str]:
    return sorted(p.stem for p in (CLAUDE / "agents").glob("*.md"))


def namespace_agents(text: str, names: list[str]) -> str:
    """`Agent(doc-advisor, …)` a `` `doc-advisor` `` -> jména s prefixem pluginu."""
    pattern = r"(?<![\w:-])(" + "|".join(map(re.escape, names)) + r")(?![\w-])"
    tools_fixed = re.sub(r"(?m)^(tools:.*)$", lambda m: re.sub(pattern, rf"{PLUGIN_NAME}:\1", m.group(1)), text)
    return re.sub(r"`(" + "|".join(map(re.escape, names)) + r")`", rf"`{PLUGIN_NAME}:\1`", tools_fixed)


def plugin_hooks() -> dict:
    settings = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))
    raw = json.dumps(settings["hooks"], ensure_ascii=False)
    raw = raw.replace("$CLAUDE_PROJECT_DIR/.claude/hooks/", "${CLAUDE_PLUGIN_ROOT}/scripts/")
    return {"description": "Čtení agentů jen z docs/ a out/, zápis jen do out/, kontrola oznámení, log volání nástrojů", "hooks": json.loads(raw)}


def build(out: Path = DEFAULT_OUT) -> Path:
    if out.exists():
        shutil.rmtree(out)
    names = agent_names()

    manifest = {
        "name": PLUGIN_NAME,
        "version": VERSION,
        "description": DESCRIPTION,
        "author": {"name": "Domovník – domácí úkol 09"},
        "keywords": ["property-management", "agents", "skills", "hooks", "czech"],
    }
    _write(out / ".claude-plugin" / "plugin.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

    for name in names:
        text = (CLAUDE / "agents" / f"{name}.md").read_text(encoding="utf-8")
        if name == "dispatcher":
            text = namespace_agents(text, [n for n in names if n != "dispatcher"])
        _write(out / "agents" / f"{name}.md", text)

    for skill in sorted((CLAUDE / "skills").iterdir()):
        for file in sorted(skill.rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts:
                _write(out / "skills" / skill.name / file.relative_to(skill), file.read_text(encoding="utf-8"))

    for script in sorted((CLAUDE / "hooks").glob("*.py")):
        _write(out / "scripts" / script.name, script.read_text(encoding="utf-8"))

    _write(out / "hooks" / "hooks.json", json.dumps(plugin_hooks(), ensure_ascii=False, indent=2) + "\n")
    _write(out / "README.md", PLUGIN_README)
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    print(f"Plugin vygenerován: {build(target)}")
