# Plugin `domovnik`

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
