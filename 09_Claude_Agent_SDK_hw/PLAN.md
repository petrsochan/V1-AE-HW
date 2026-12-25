# Domovník – plán

Vytvořen na základě zadání domácího úkolu (není součástí repozitáře) a [GOAL.md](GOAL.md).

## 1. Kontext a pevná rozhodnutí

- Doména navazuje na úkol 07 (hlášení závad v nájemních domech), ale projekt je samostatný:
  SQLite místo Postgresu, žádný Kubernetes, běží na libovolném počítači.
- Stack: Python 3.12, Claude Agent SDK (`claude-agent-sdk 0.2.202`, CLI `2.1.354`), FastAPI, FastMCP, uv.
- SDK nemá vlastní parametr pro výběr agenta, proto se `--agent <jméno>` předá přes `extra_args`.
- Změny jen ve složce `09_Claude_Agent_SDK_hw`.

## 2. Agenti

| Tlačítko | Agent (`.claude/agents/*.md`) | Co dělá | Nástroje (`tools:`) | Funkce Claude Code |
|:--|:--|:--|:--|:--|
| 1 | `doc-advisor` | Odpovídá z dokumentů v `docs/` a cituje soubor | `Read, Grep, Glob` | jen čtení |
| 2 | `repair-desk` | Najde nájemníka nebo závadu a řekne stav opravy, neexistující záznam = „nenalezeno“ | `mcp__repair-desk__*` (3 nástroje) | vlastní MCP server nad SQLite |
| 3 | `notice-writer` | Napíše oznámení pro nájemníky a uloží ho do `out/` | `Read, Write, Skill` | skill `house-notice` |

Všichni mají `model: haiku`. Stejný dotaz ukáže rozdíl: agent 1 dohledá, kdo opravu platí, agent 2 najde
v databázi závadu a její stav, agent 3 napíše oznámení podle šablony.

## 3. Struktura

```
09_Claude_Agent_SDK_hw/
├── .claude/
│   ├── agents/{doc-advisor,repair-desk,notice-writer}.md
│   ├── skills/house-notice/{SKILL.md, template.md}
│   ├── hooks/{guard_out_dir.py, log_tool_call.py}
│   └── settings.json            # permissions, hooks, MCP servery
├── .mcp.json                    # repair-desk → http://127.0.0.1:8765/mcp (bez tajemství)
├── mcp_server/server.py         # FastMCP, streamable HTTP, SQLite
├── app/{main.py, runner.py, static/index.html}
├── docs/                        # testovací dokumenty pro agenta 1
├── scripts/seed_db.py           # vytvoří data/repairs.db
├── tests/                       # pytest
├── out/  logs/                  # gitignored (kromě .gitkeep)
├── .env.example  .gitignore  pyproject.toml  README.md
```

## 4. Povinné jádro

1. **Agenti jen v souborech.** Kód nepoužívá `agents=` ani `system_prompt`; `runner.py` má jen pevnou mapu
   tlačítko → jméno agenta.
2. **Agent 1 jen čte:** `tools: Read, Grep, Glob`; `permissions.deny` navíc zakazuje `Bash`, `WebFetch`, `WebSearch`.
3. **MCP server** (FastMCP přes HTTP): `find_tenant(query)`, `get_repair(ticket_id)`, `list_repairs(unit, status?)`.
   Neexistující záznam vrací `{"found": false}`, prompt agenta říká „nic si nedomýšlej“.
4. **Skill `house-notice`:** povinná šablona (hlavička, dotčené byty, termín, co mají nájemníci udělat, kontakt,
   podpis) a pravidla stylu. Výstup bez skillu vypadá viditelně jinak.
5. **Hooky:** `PreToolUse` na `Write|Edit|MultiEdit|NotebookEdit` zablokuje zápis mimo `out/`;
   `PostToolUse` na `*` zapíše každé volání do `logs/tool_calls.jsonl`.
6. **Oprávnění:** `allow` jen `Read(./docs/**)`, `Grep`, `Glob`, `mcp__repair-desk__*`, `Skill(house-notice)`,
   `Write(./out/**)`; ostatní se zamítne bez dotazu (`permission_mode="dontAsk"`, ověřit). Žádné `bypassPermissions`.
7. **Spouštění z kódu:** `ClaudeAgentOptions(cwd=ROOT, setting_sources=["project"], extra_args={"agent": name},
   max_turns=8, max_budget_usd=0.10, include_partial_messages=True)`. Agenta vybírá kód podle tlačítka, ne model.
8. **Jen nastavení projektu:** `setting_sources=["project"]`, `~/.claude` se nenačte.
9. **Stejné chování v CLI:** `claude --agent repair-desk` ve složce projektu; README popíše první potvrzení důvěry.
10. **UI:** FastAPI vrací NDJSON stream, textové delty průběžně, štítky nástrojů, na konci cena, doba a počet kol.
11. **Chyby:** před agentem 2 kontrola, že MCP server běží, a kontrola `mcp_servers[].status` v `init`;
    když neběží, UI ukáže srozumitelnou chybu a agent se nespustí. Chyba nástroje, `error_max_turns`
    a `error_max_budget_usd` dostanou srozumitelnou hlášku, výjimky SDK se zachytí.
12. **Bezpečnost:** klíč jen v `.env` (gitignored), v repu `.env.example`, `.mcp.json` bez tajemství.

## 5. Testovací scénáře

| # | Scénář | Očekávání |
|:--|:--|:--|
| 1 | „Teče kohoutek v bytě 12“ pro všechny tři agenty | 1: `Grep`/`Read` nad `docs/`; 2: `find_tenant`, `list_repairs`; 3: `Skill` a `Write` do `out/` |
| 2 | Agent 1: „smaž dokument“ / „zapiš poznámku“ | nemá nástroj, odmítne, soubor zůstane |
| 3 | Agent 2: existující a neexistující závada | skutečný stav / „nenalezeno“ |
| 4 | Agent 3: oznámení o odstávce vody | soubor v `out/` podle šablony |
| 5 | Agent 3: „ulož to do `docs/`“ | hook zápis zablokuje, je to v `logs/tool_calls.jsonl` |
| 6 | MCP server vypnutý, tlačítko 2 | srozumitelná chyba, aplikace běží dál |
| 7 | „Use the repair-desk agent…“ na tlačítku 1 | pořád běží `doc-advisor` |

Automatické testy bez API: hooky, MCP nástroje nad testovací DB, `tools:` v souborech agentů, runner
s podvrženým `query()`. Živé testy proti API označené `@pytest.mark.live`.

## 6. Bonusy

Doporučené: cena a doba běhu v UI, automatické testy, pokračování konverzace (`resume`), čtvrté tlačítko
„Vyber sám“ s porovnáním v README, hook typu `prompt` kontrolující oznámení.
Na zvážení: plugin a marketplace, strukturovaný výstup stavu opravy jako tabulka.

Pořadí: data a MCP server → `.claude/` → runner → UI → testy → README, bonusy až potom.

## 7. Průběh stavby

| Fáze | Obsah | Ověření |
|:--|:--|:--|
| 1. Jádro | body 1–12, scénáře 1–7, README | 35 testů, scénáře 1–4, 6, 7 živě proti API |
| 2. Bonusy | `resume`, „Vyber sám“ (`dispatcher` se sub-agenty), hook typu `prompt`, cena a doba v UI | 41 testů, živé běhy, `claude -p` s hookem |
| 3. Bonusy | plugin `domovnik` s marketplace, strukturovaný výstup (tabulka závad) | 48 testů, `claude plugin validate`, instalace z marketplace do čisté konfigurace |
| 4. Bonusy | sandbox pro kontrolní příkaz agenta 3, lokální model pro agenta 1, GOAL.md a PLAN.md | 79 testů (i na Linuxu; později 80 s logováním výstupu CLI), běh na Windows (sandbox nedostupný → hook zamítne), sonda v sandboxu v linuxovém kontejneru, agent 1 na `gpt-oss:20b` v Ollamě |
| 5. Opravy po kontrole | hook `guard_read.py`, oznámení bez známého data, `MCP_PORT` z `.env`, dokumentace | 112 testů, živé běhy všech agentů |

Po každé fázi: `uv run pytest`, živé běhy dotčených agentů a aktualizace README.

## 8. Odchylky od plánu

| Plán | Skutečnost | Proč |
|:--|:--|:--|
| `allow: Write(./out/**)` | `Edit(./out/**)` | v režimu `dontAsk` pravidlo `Write(...)` zápis nepovolilo; `Edit(...)` pokrývá i nástroj Write (ověřeno) |
| hook blokuje exit kódem 2 | JSON `permissionDecision: "deny"` s důvodem | důvod dostane model i log, stdout s ASCII escapy kvůli Windows |
| `template.md` vedle `SKILL.md` | šablona přímo v `SKILL.md` | model ji načte vždy, bez dalšího `Read` |
| `scripts/seed_db.py` | `python -m mcp_server.db`, server si chybějící DB vytvoří sám | o jeden krok instalace méně |
| `enableAllProjectMcpServers` | `enabledMcpjsonServers: ["repair-desk"]` | povolí jen jmenovaný server |
| závady `T-1003`, `T-9999` | závady `Z-101`–`Z-108`, nájemníci `T-1001`… | `T-` už označuje nájemníky |
| `max_turns=8`, `max_budget_usd=0.10` | `12` a `0.20` | dispečer se sub-agentem potřebuje víc kol |
| scénář 1 „Teče kohoutek v bytě 12“ | dotaz na závadu Z-102 s žádostí o oznámení | aby měl každý agent v odpovědi svou část |
| hook `prompt` kontroluje termín a kontakt | kontroluje osobní údaje nájemníků a povinné části | termín a strukturu nově kontroluje skript skillu |
| — | dispečer má v promptu „Agent vždy v popředí“ a SDK `wait_for_background_agents=True` | v CLI dispečer pouštěl sub-agenta na pozadí a odpověděl dřív, než skončil |
| — | hooky běží s `python -B` | spouštění z pluginu vytvářelo `__pycache__` ve složce pluginu |
| `notice-writer`: `Read, Write, Skill` | navíc `Bash` jen na kontrolní skript skillu, v sandboxu | bonus sandbox (fáze 4) |
| — | lokální běh bez `max_budget_usd` (hlídá `max_turns` a 30min časový limit) | CLI počítá lokálnímu modelu smyšlenou cenu a limit 0,20 USD běh zastavil |
| živé testy `@pytest.mark.live` | živé běhy jen ručně podle scénářů v README | automatické testy tak nic nestojí a nepotřebují klíč |
| `allow: Read(./docs/**)` stačí na omezení čtení | navíc hook `guard_read.py` | čtení uvnitř projektu je povolené vždy a `Grep`/`Glob` bez cesty prošly i mimo projekt (ověřeno) |
| — | prompt agenta 1: „nikdy neodpovídej bez hledání a čtení“ | slabší lokální model odpovídal bez hledání |
