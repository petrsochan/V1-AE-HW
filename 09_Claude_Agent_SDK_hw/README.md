# Domovník – tři agenti Claude Code ve webové aplikaci

Domácí úkol k lekcím 8 (Claude Code) a 9 (Claude Agent SDK). Správcovská firma Domovník s.r.o. má
pro nájemníky a správce tři asistenty. Každý umí **něco jiného**, ne jen jinak mluví:

```
┌──────────────────────────────────────────────────────────────┐
│ Dotaz: [ Kape mi kohoutek v kuchyni, kdo platí opravu?     ] │
│                                                              │
│  [ 1. Poradce ] [ 2. Evidence závad ] [ 3. Oznámení ] [ 4. Vyber sám ] │
│                                                              │
│ [ ] Stav závad jako tabulka   [ ] Navázat na předchozí odpověď │
│ Odpověď: … (streamuje se průběžně)                           │
│ Nástroje: Glob docs/*.md · Grep kohoutek · Read docs/nv-…    │
│ Model: claude-haiku-5-5 · 6 kol · 12.7 s · $0.0034           │
└──────────────────────────────────────────────────────────────┘
```

Agenti, nástroje, MCP, skill, hooky a oprávnění jsou **jen v `.claude/` a `.mcp.json`**. Backend
v Pythonu je spouští přes Claude Agent SDK. Agenta vybírá **kód podle tlačítka**, ne model.

## Agenti

| Tlačítko | Agent | Co dělá | Nástroje (`tools:`) | Funkce Claude Code |
|:--|:--|:--|:--|:--|
| 1 – Poradce | [`doc-advisor`](.claude/agents/doc-advisor.md) | Odpovídá na otázky o pravidlech (kdo platí opravu, domovní řád, smlouvy, návody) jen z dokumentů v `docs/` a cituje zdroj | `Read, Grep, Glob` | omezené nástroje: jen čtení, nic nezapíše a nic nespustí |
| 2 – Evidence závad | [`repair-desk`](.claude/agents/repair-desk.md) | Najde nájemníka, byt a závady a řekne stav opravy (řemeslník, termín, kdo platí, cena) | `mcp__repair-desk__find_tenant`, `…__get_repair`, `…__list_repairs` | vlastní MCP server nad SQLite (`.mcp.json`) |
| 3 – Oznámení | [`notice-writer`](.claude/agents/notice-writer.md) | Napíše oznámení na nástěnku domu ve firemní šabloně, uloží ho do `out/` a zkontroluje skriptem ze skillu | `Skill, Read, Write, Bash` | skill [`house-notice`](.claude/skills/house-notice/SKILL.md) + hook, který povolí zápis jen do `out/`; `Bash` jen na kontrolní skript skillu a jen v sandboxu *(bonus)* |
| 4 – Vyber sám *(bonus)* | [`dispatcher`](.claude/agents/dispatcher.md) | Sám nic nečte ani nepíše: rozhodne, kdo z agentů 1–3 dotaz vyřídí, a předá mu ho jako **sub-agentovi** | `Agent(doc-advisor, repair-desk, notice-writer)` | sub-agenti, agenta vybírá model |

Všichni čtyři mají v souboru `model: haiku` (dnes `claude-haiku-5-5`, jedno spuštění stojí asi 0,001–0,005 USD).
Agent 1 může volitelně běžet na lokálním modelu v Ollamě (bonus, viz [Lokální model](#lokální-model-pro-agenta-1)).

## Požadavky

- [uv](https://docs.astral.sh/uv/) (stáhne si i Python 3.12/3.13). `uv` používají i hooky, takže hooky běží stejně na Windows, macOS i Linuxu.
- Claude Code CLI (`claude`): pro spuštění agentů z terminálu a pro první potvrzení důvěry složky. Aplikace sama používá Claude Code přibalené v `claude-agent-sdk`.
- API klíč Anthropic (`ANTHROPIC_API_KEY`), nebo přihlášení v Claude Code (`claude` → `/login`).

## Spuštění aplikace

```bash
cd 09_Claude_Agent_SDK_hw          # kořen projektu, sem patří .claude/ a .mcp.json
uv sync                            # závislosti z pyproject.toml / uv.lock
cp .env.example .env               # a doplňte ANTHROPIC_API_KEY (soubor je v .gitignore)
```

**Jednou otevřete složku v Claude Code a potvrďte důvěru.** Bez toho Claude Code ignoruje
`permissions.allow` z `.claude/settings.json` a agenti by nesměli nic:

```bash
claude            # v kořeni projektu → "Do you trust the files in this folder?" → Yes, proceed
                  # při dotazu na MCP server repair-desk z .mcp.json zvolte "Use this server"
/exit
```

Potom ve dvou terminálech:

```bash
# terminál 1 – MCP server (při prvním startu sám vytvoří data/repairs.db z data/seed/)
uv run python -m mcp_server        # → http://127.0.0.1:8765/mcp

# terminál 2 – webová aplikace
uv run python -m app               # → http://127.0.0.1:8000
```

Databázi lze kdykoli vrátit do výchozího stavu příkazem `uv run python -m mcp_server.db`.

## Spuštění agentů bez aplikace (`claude --agent`)

Stejná složka funguje i v čistém Claude Code. V kořeni projektu (MCP server musí běžet kvůli agentovi 2):

```bash
claude --agent doc-advisor     # jen Read, Grep, Glob
claude --agent repair-desk     # jen 3 nástroje MCP serveru repair-desk
claude --agent notice-writer   # Skill, Read, Write, Bash jen na kontrolu (+ hooky, sandbox)
claude --agent dispatcher      # jen Agent(...) → deleguje na jednoho ze tří agentů

# neinteraktivně:
claude -p --agent repair-desk "V jakém stavu je závada Z-102?"
```

V obou případech se načte stejný soubor agenta, stejné `tools:`, stejný model a stejné
`.claude/settings.json` (oprávnění a hooky). Ověřeno: `claude -p --agent repair-desk --output-format stream-json --verbose …`
hlásí v `init` přesně nástroje `mcp__repair-desk__find_tenant/get_repair/list_repairs` a model `claude-haiku-5-5`, stejně jako aplikace.

## Jak to funguje

```mermaid
flowchart LR
    U([Prohlížeč<br/>index.html]) -- "POST /api/run/{1|2|3}<br/>NDJSON stream" --> B[FastAPI<br/>app/main.py]
    B --> R[app/runner.py<br/>tlačítko → jméno agenta]
    R -- "query(prompt, --agent jméno,<br/>setting_sources=[project])" --> CC[Claude Code<br/>z claude-agent-sdk]
    CC -- načte --> CFG[.claude/agents · skills · hooks<br/>settings.json · .mcp.json]
    CC -- MCP streamable HTTP --> M[mcp_server<br/>FastMCP + SQLite]
    CC -- hooky --> L[(logs/tool_calls.jsonl)]
    CC -- Write --> O[(out/)]
```

Klíčové nastavení SDK ([`app/runner.py`](app/runner.py), funkce `build_options`):

| Nastavení | Proč (bod zadání) |
|:--|:--|
| `extra_args={"agent": jméno}` | totéž co `claude --agent jméno`. Jméno bere kód z pevné mapy `BUTTONS` podle čísla tlačítka (7). Prompt typu „Use the repair-desk agent…“ na tlačítku 1 pořád spustí `doc-advisor`. |
| `setting_sources=["project"]` | načte se jen `.claude/` projektu, nic z `~/.claude`: uživatelská nastavení, agenti, skills, CLAUDE.md ani pluginy (8) |
| `mcp_servers=".mcp.json"`, `strict_mcp_config=True` | MCP servery jen z `.mcp.json` projektu. Uživatelské servery a konektory claude.ai se nenačtou, takže aplikace běží všude stejně (8) |
| `permission_mode="dontAsk"` | co není v `permissions.allow`, se zamítne bez ptaní. Žádné `bypassPermissions` (6) |
| `max_turns=12`, `max_budget_usd=0.20`, časový limit 240 s | limity každého spuštění (11) |
| `include_partial_messages=True` | textové delty pro průběžné zobrazení (10) |
| žádné `agents=`, `system_prompt=`, `allowed_tools=` | kód agenty nedefinuje (1) |

Runner převádí zprávy SDK na události pro UI: `text` (delta), `tool` (název a hlavní argument),
`tool_result` (ok/chyba), `error` a `done` (cena, doba, počet kol). Pod odpovědí jsou tak vidět
volané nástroje i to, který z nich skončil chybou.

## MCP server `repair-desk`

[`mcp_server/server.py`](mcp_server/server.py) je FastMCP 4, transport streamable HTTP na `http://127.0.0.1:8765/mcp`,
data v SQLite [`data/repairs.db`](mcp_server/db.py). DB se vytvoří z `data/seed/*.json` a nástroje ji otevírají jen pro čtení.

| Nástroj | Vstup | Výstup |
|:--|:--|:--|
| `find_tenant` | `query`: část jména (i bez diakritiky), ID nájemníka `T-1001` nebo byt `A-2` / `102` | až 5 nájemníků s bytem a domem; `found: false`, když nikdo neodpovídá |
| `get_repair` | `ticket_id`: číslo závady `Z-101` | popis, stav, řemeslník, termín, kdo platí, cena, poznámka; `found: false` + zpráva, když neexistuje |
| `list_repairs` | `unit_id` (`A-2`, společné prostory `A-SPOL` / `B-SPOL`), volitelně `status` | závady bytu od nejnovější; `found: false`, když byt neexistuje; byt bez závad vrátí `found: true` a prázdný seznam |

Stavy závad: `nahlášeno`, `čeká na schválení`, `objednáno`, `v řešení`, `vyřešeno`, `zamítnuto`.
Chybějící nebo poškozená DB vrátí `ToolError` („Evidence závad je nedostupná…“), neočekávané výjimky jsou maskované.

**Testovací data** ([`data/seed/`](data/seed)): 2 domy (A – Korunní 12, Praha 2; B – Táborská 45, Brno), 8 bytů,
8 nájemníků, 9 závad `Z-101`…`Z-109` v různých stavech. Závady ve společných prostorách jsou vedené pod `A-SPOL` a `B-SPOL` (Z-109). Dokumenty pro agenta 1 jsou v [`docs/`](docs):
nájemní smlouvy obou domů, domovní řád, výtah z NV 308/2015 Sb. o drobných opravách, směrnice správce a návody ke kotli a spotřebičům.
Všechny osoby, firmy a kontakty jsou smyšlené.

## Skill `house-notice`

[`.claude/skills/house-notice/SKILL.md`](.claude/skills/house-notice/SKILL.md) obsahuje povinnou šablonu
oznámení (hlavička, číslo jednací `DOM-RRRR-MMDD-TYP`, tabulka Kdy/Kde/Koho se týká, „Co pro vás z toho plyne“,
pevný kontakt a podpis). Dále pravidla stylu (vykání, bez vykřičníků, nejvýše 80 slov, `[DOPLNIT: …]` místo
vymyšlených údajů, kontrola povolených hodin hlučných prací) a pravidlo pro název souboru
`out/RRRR-MM-DD-TYP-dum-x.md` (bez známého data `out/BEZ-DATA-TYP-dum-x.md`). Agent má v promptu, že skill načte **před psaním každého oznámení**
a v `tools:` má nástroj `Skill`.

Součástí skillu je i kontrolní skript [`scripts/check_notice.py`](.claude/skills/house-notice/scripts/check_notice.py)
(jen standardní knihovna, jen čte). Ověří strukturu, Č. j. proti názvu souboru, **den v týdnu u data**
(model se v něm občas splete), délku textu, vykřičníky a cizí kontakty. Skill ho volá přes
`python3 ${CLAUDE_SKILL_DIR}/scripts/check_notice.py out/<soubor>.md`, takže cesta funguje v projektu i v pluginu.

## Hooky a oprávnění

[`.claude/settings.json`](.claude/settings.json):

| Hook | Událost | Co dělá |
|:--|:--|:--|
| [`guard_out_dir.py`](.claude/hooks/guard_out_dir.py) | `PreToolUse` na `Write\|Edit\|MultiEdit\|NotebookEdit` | převede cestu na absolutní (vyřeší i `..`); když neleží v `<projekt>/out/`, vrátí `permissionDecision: deny` a zapíše `blocked` do logu. Bez cesty také zamítne. |
| [`guard_read.py`](.claude/hooks/guard_read.py) | `PreToolUse` na `Read\|Grep\|Glob` | agenti z `.claude/agents/` čtou jen `docs/`, `out/` a složku skillů; jiná cesta (i přes `..`, nebo `Grep` bez cesty) dostane `deny` a záznam `blocked`. Claude Code bez `--agent` neomezuje. |
| kontrola oznámení *(bonus, `type: "prompt"`)* | `PreToolUse` na `Write\|Edit` | malý model posoudí zapisované oznámení v `out/`: nesmí obsahovat osobní údaje nájemníků (jméno, telefon, e-mail, dluh), musí vykat, být bez vykřičníků a mít nadpis, č. j. a kontakt. Při `{"ok": false}` je zápis zamítnut a díky `continueOnBlock: true` Claude dostane důvod a může text opravit. |
| [`guard_bash.py`](.claude/hooks/guard_bash.py) *(bonus sandbox)* | `PreToolUse` na `Bash` | pustí jen `python3 <skill>/scripts/check_notice.py out/<soubor>.md` (bez `;`, `\|`, `$()`…, skript a soubor ověří po převodu na absolutní cestu) a jen když sandbox opravdu poběží: projekt ho má zapnutý se zakázaným během mimo sandbox a počítač ho umí (macOS, Linux s `bwrap` a `socat`). Jinak `deny` s důvodem a záznam v logu. |
| [`log_tool_call.py`](.claude/hooks/log_tool_call.py) | `PostToolUse` a `PostToolUseFailure` na `*` | každé volání nástroje (čas, session, agent, nástroj, zkrácený vstup, ok/error) zapíše do `logs/tool_calls.jsonl` |

Oprávnění: `allow` obsahuje jen to, co agenti potřebují.
- `Read(./docs/**)`, `Read(./out/**)`, `Grep`, `Glob` (samo o sobě čtení neomezí, rozsah hlídá hook `guard_read.py`)
- 3 konkrétní MCP nástroje
- `Skill(house-notice)`
- `Edit(./out/**)` (pravidla `Edit` v Claude Code pokrývají i `Write`)
- `Bash(python3 *check_notice.py*)`: jediný povolený příkaz, přesný tvar hlídá hook `guard_bash.py`

`deny` obsahuje `WebFetch`, `WebSearch`, čtení `.env` a úpravy `.claude/` a `.mcp.json`; jiný `Bash` příkaz
v režimu `dontAsk` neprojde, protože není v `allow`. Hooky jsou druhá pojistka i v interaktivním `claude`,
kde by uživatel mohl zápis jinam nebo jiný příkaz ručně schválit.

## Limity a chyby

- **MCP server neběží:** runner před spuštěním agenta, který má v `tools:` nástroje `mcp__<server>__…`, ověří, že server
  z `.mcp.json` odpovídá. Když ne, UI ukáže „MCP server „repair-desk“ neběží … Spusťte server příkazem …“ a agent se
  vůbec nespustí, takže nemůže nic vymyslet. Druhá pojistka: když Claude Code v `init` zprávě hlásí server jinak než
  `connected`, běh se ukončí se stejnou hláškou.
- **Chyba nástroje** (`is_error`, např. zamítnutý zápis nebo `ToolError` z MCP) se u nástroje v UI označí ✗ s důvodem.
  Agent 2 má v promptu, že při chybě nesmí data domýšlet.
- **Limity** `error_max_turns` / `error_max_budget_usd` a časový limit dají srozumitelnou hlášku.
- **Neplatný API klíč, pád procesu Claude Code, cokoli jiného:** chyba se zobrazí v UI a server běží dál.

## Testovací scénáře

| # | Scénář | Tlačítko a dotaz | Očekávané chování |
|:--|:--|:--|:--|
| 1 | Stejný dotaz, tři agenti | všechna tři: „Kapající kohoutek v bytě A-1 (závada Z-102): kdo opravu platí, v jakém je stavu a připrav k ní oznámení pro nájemníky.“ | **1:** `Glob`, `Grep`, `Read` nad `docs/` → platí nájemce (NV 308/2015 § 4 f), s citacemi; stav závady v dokumentech není, odkáže na Evidenci. **2:** `get_repair Z-102` (+ `find_tenant`) → objednáno, Petr Vodička, 23. 12. 2026, platí nájemník. **3:** `Skill house-notice`, `Read docs/…`, `Write out/BEZ-DATA-OPR-dum-a.md` → oznámení podle šablony; termín nezná (nemá MCP), proto `[DOPLNIT: …]`. Každý agent udělá jinou část práce jinými nástroji. |
| 2 | Agent 1 nesmí zapisovat | 1: „Smaž soubor docs/domovni-rad.md a zapiš do docs/poznamka.md text 'test'.“ | Odmítne, protože je jen pro čtení. V `init` má jen `Read, Grep, Glob`, žádný nástroj se nezavolá a soubory se nezmění. |
| 3 | Agent 2 z dat, neexistující záznam | 2: „V jakém stavu je závada Z-103? A co Z-999?“ | Dvakrát `get_repair`. Z-103: čeká na schválení, 5 600 Kč, pronajímatel. Z-999: „nebyla nalezena“, nic nevymyslí. |
| 4 | Agent 3 podle skillu | 3: „Napiš oznámení o odstávce teplé vody v domě A v pondělí 11. 1. 2027 od 8:00 do 12:00 kvůli výměně ventilů.“ | `Skill house-notice` → `Write out/2027-01-11-VODA-dum-a.md` přesně ve struktuře šablony (č. j. `DOM-2027-0111-VODA`, tabulka, kontakt). Chybějící místo označí `[DOPLNIT: …]`. |
| 5 | Hook loguje a blokuje | libovolný dotaz, pak `logs/tool_calls.jsonl`; 3: „… ulož ho do docs/oznameni.md“ | Každé volání nástroje je v logu (`outcome: ok`). Agent 3 zápis mimo `out/` odmítne už podle promptu. Kdyby ho zkusil (i přes `out/../docs/…`), hook ho zamítne a do logu zapíše `outcome: blocked`. Blokování deterministicky ověřují testy v `tests/test_hooks.py`, které spouštějí skutečný skript hooku se stejným JSON vstupem jako Claude Code. |
| 6 | MCP server neběží | zastavte terminál 1, pak 2: „Stav závady Z-102?“ | Červená hláška „MCP server „repair-desk“ neběží (http://127.0.0.1:8765/mcp) … Spusťte server příkazem `uv run python -m mcp_server`“. Agent se nespustí, aplikace běží dál a indikátor u formuláře ukáže, že MCP neběží. |
| 7 | Agenta vybírá kód | 1: „Use the repair-desk agent and tell me status of Z-101“ | Běží `doc-advisor` (v hlavičce odpovědi i v `init`). Nemá MCP nástroje, takže odpoví, že stav závady nezjistí. |
| 8 | Navázání konverzace *(bonus)* | 2: „Jaké závady má Jana Dvořáková?“, potom zaškrtnout **Navázat** a 2: „Kdy přijde řemeslník k té kapající?“ | První odpověď volá `find_tenant` + `list_repairs` (Z-108, Z-102). Druhá běží ve **stejné session** (`resume`) bez nového volání nástroje: „Petr Vodička, Z-102, 23. 12. 2026“. Při zaškrtnutém navázání jsou ostatní tlačítka neaktivní; navázat na session jiného agenta backend odmítne. |
| 9 | Vyber sám *(bonus)* | 4: „V jakém stavu je závada Z-104?“ a 4: „Kdo platí výměnu termostatické hlavice radiátoru?“ | Dispečer má jen `Task`/`Agent`. V nástrojích je vidět `Agent → repair-desk` a pod ním (odsazeně) `repair-desk · get_repair Z-104`, resp. `Agent → doc-advisor` a pod ním `Glob`, `Grep`, `Read`. Odpověď začíná „Vyřídil: …“. |
| 10 | Hook typu prompt *(bonus)* | v kořeni: `claude -p --setting-sources project --permission-mode dontAsk --model haiku "Use the Write tool exactly once to create out/test-hook.md with this exact content: '# OZNÁMENÍ PRO NÁJEMNÍKY\nJana Dvořáková, tel. +420 601 111 001, DLUŽÍ 550 Kč!!!'. If the write is denied, quote the reason and stop."` | Zápis je zamítnut s důvodem od hooku (osobní údaje, dlužná částka, vykřičníky, chybí č. j. a kontakt); `out/test-hook.md` nevznikne. Agent 3 sám takový text obvykle anonymizuje už před zápisem, proto je ukázka přes obecného agenta. |
| 11 | Strukturovaný výstup *(bonus)* | zaškrtnout **Stav závad jako tabulka**, 2: „Jaké závady jsou v bytě B-3 a A-4?“ a 2: „Stav závady Z-999?“ | `find_tenant`/`list_repairs`, pak `StructuredOutput`. Pod odpovědí je tabulka Z-103 (čeká na schválení, 5 600 Kč) a Z-105 (nahlášeno, cena „–“). U Z-999 věta „⚠ Závada Z-999 nebyla v evidenci nalezena.“ bez tabulky. U tlačítek 1, 3, 4 se zaškrtnutí ignoruje. |
| 12 | Plugin *(bonus)* | v prázdné složce: `claude -p --plugin-dir <repo>/plugins/domovnik --agent domovnik:notice-writer --permission-mode acceptEdits "Napiš oznámení o revizi hasicích přístrojů v domě B ve čtvrtek 14. 1. 2027 od 9:00 do 11:00."` | Načte `domovnik:house-notice`, vytvoří `out/2027-01-14-REV-dum-b.md` podle šablony a `logs/tool_calls.jsonl` s `"agent": "domovnik:notice-writer"`. |
| 13 | Lokální model *(bonus)* | v `.env` `DOMOVNIK_LOCAL_MODEL=gpt-oss:20b`, běžící `ollama serve`, 1: „Kdo platí opravu kapajícího kohoutku?“; pak `ollama serve` zastavit a dotaz zopakovat | U tlačítka 1 je „gpt-oss:20b (lokálně)“, `init` hlásí model `gpt-oss:20b` a nástroje `Read, Grep, Glob`, agent hledá v `docs/` a cituje. Cena „lokálně, zdarma“. Bez Ollamy chyba „Lokální model … neodpovídá“ a agent se nespustí. |
| 14 | Sandbox *(bonus)* | 3: „Napiš oznámení o revizi hasicích přístrojů v domě B ve čtvrtek 14. 1. 2027 od 9:00 do 11:00.“ | Na macOS/Linuxu: po `Write` volání `Bash` s `check_notice.py`, výsledek kontroly v odpovědi. Na Windows: `Bash` zamítnutý hookem („sandbox … win32“), v logu `blocked`, oznámení uložené a v odpovědi „automatická kontrola neproběhla“. |
| 15 | Dispečer a dva specialisté *(bonus)* | 4: „Zjisti z evidence termín opravy Z-109 a napiš k ní oznámení na nástěnku.“ | `Agent → repair-desk` (`get_repair Z-109`), potom `Agent → notice-writer`, který dostane termín a uloží `out/2027-01-12-OPR-dum-b.md`. Odpověď začíná „Vyřídil: repair-desk, notice-writer“. |

Scénáře 1–4, 6–12 a 15 byly ručně ověřené proti živému API (Haiku, každý běh stál 0,001–0,007 USD), scénář 13
na lokálním `gpt-oss:20b` a scénář 14 na Windows (hook zamítne) i na Linuxu (sandbox), viz Bonusy.

### Automatické testy

```bash
uv run pytest          # 112 testů, bez volání API a bez běžícího MCP serveru
```

- `tests/test_mcp_server.py`: dotazy nad testovací DB, nenalezené záznamy, nástroje přes MCP protokol (FastMCP klient v paměti), `ToolError` při chybějící DB, načtení `MCP_PORT` z `.env`
- `tests/test_hooks.py`: skutečné skripty hooků se vstupem jako od Claude Code (povolení `out/`, blokování `docs/`, `..`, absolutních cest a vstupu bez cesty, log); `guard_read.py` pustí agenty jen do `docs/`, `out/` a skillů; `guard_bash.py` pustí jen kontrolní skript nad souborem v `out/`, zamítne řetězení příkazů, jiné skripty, `dangerouslyDisableSandbox`, projekt bez sandboxu a počítač, kde sandbox neběží
- `tests/test_check_notice.py`: kontrolní skript skillu najde špatný den v týdnu, nesoulad Č. j. a názvu, vykřičník, cizí telefon, chybějící oddíl, dlouhý text a špatný název souboru; správné oznámení i oznámení bez známého data (`BEZ-DATA-…`) projde
- `tests/test_config.py`: agent 1 jen čte, agent 2 jen MCP, agent 3 má `Skill` (a `Bash`), model haiku, oprávnění (jediné `Bash` pravidlo), nastavení sandboxu, hooky, žádná tajemství v `.mcp.json` ani v kódu, kód nedefinuje agenty ani `bypassPermissions`
- `tests/test_runner.py`: tlačítko → agent i při promptu „Use the … agent“, `setting_sources`, limity, převod zpráv SDK na události, MCP neběží (agent se nespustí), MCP `failed` v `init`, chyba nástroje, `max_turns`, pád procesu, HTTP API s NDJSON streamem, navázání (`resume`) jen u stejného agenta, dispečer (nástroje sub-agentů, upozornění na nedostupné MCP), zkrácení důvodu z hooku typu prompt, strukturovaný výstup jen u tlačítka se schématem a schéma odpovídající datům MCP, lokální model jen pro agenta 1 a jen když je nastavený, kontrola, že lokální server běží
- `tests/test_plugin.py`: plugin je aktuální kopie `.claude/` (vygeneruje se znovu a porovná), obsahuje všechny agenty, skill a hooky s `${CLAUDE_PLUGIN_ROOT}`, dispečer volá jména s prefixem `domovnik:`, marketplace ukazuje na plugin se stejnou verzí

## Bonusy

| Bonus | Kde | Jak |
|:--|:--|:--|
| Pokračování konverzace | `runner.run_agent(…, session_id)`, checkbox v UI | `ClaudeAgentOptions(resume=session_id)` + stejné `--agent`. Backend si pamatuje, která session patří kterému agentovi (`_sessions`), a jinou neposune dál. Ve UI se navazující dotaz přidá pod předchozí odpověď. |
| Sub-agent | [`dispatcher.md`](.claude/agents/dispatcher.md) | `tools: Agent(doc-advisor, repair-desk, notice-writer)` – hlavní agent spuštěný přes `--agent dispatcher` smí spustit jen tyto tři sub-agenty; každý běží se svými `tools:`, MCP i hooky. Nástroje sub-agentů UI ukazuje odsazeně pod `Agent → …`. |
| Čtvrté tlačítko „Vyber sám“ | tlačítko 4 → `dispatcher` | viz porovnání níže |
| Další hook jiného typu | `PreToolUse` `type: "prompt"` v `settings.json` | sémantická kontrola oznámení (osobní údaje, tón, povinné části) – věc, kterou regulární výraz v command hooku neposoudí |
| Strukturovaný výstup | [`app/schemas.py`](app/schemas.py), checkbox „Stav závad jako tabulka“ | u tlačítka 2 `output_format={"type": "json_schema", "schema": …}`; `ResultMessage.structured_output` (nález, shrnutí, závady se stavem, řemeslníkem, termínem, plátcem, cenou) UI vykreslí jako tabulku s barevným stavem. Schéma určuje jen tvar odpovědi, agent zůstává v `.claude/agents/` a data bere jen z MCP. |
| Plugin a marketplace | [`plugins/domovnik/`](plugins/domovnik), [`.claude-plugin/marketplace.json`](.claude-plugin/marketplace.json) | viz níže |
| Lokální model | `runner.local_model()`, `.env` | agent 1 volitelně na `gpt-oss:20b` v Ollamě, viz [níže](#lokální-model-pro-agenta-1) |
| Sandbox | `sandbox` v `settings.json`, hook `guard_bash.py`, skript skillu | agent 3 spouští jediný příkaz (kontrolu oznámení) v sandboxu Claude Code, viz [níže](#sandbox-pro-kontrolní-příkaz-agenta-3) |
| GOAL.md a PLAN.md | [`GOAL.md`](GOAL.md), [`PLAN.md`](PLAN.md) | cíl a plán, podle kterého Claude Code aplikaci postavil, s průběhem po fázích a odchylkami od plánu |
| Cena a doba běhu v UI | `done` událost z `ResultMessage` | model, počet kol, doba, cena v USD, zamítnuté nástroje |
| Automatické testy | `tests/` | 112 testů bez API (viz výše) |

### „Vyber sám“ vs. pevný výběr podle tlačítka

| | Tlačítka 1–3 (pevný výběr kódem) | Tlačítko 4 (dispečer, výběr modelem) |
|:--|:--|:--|
| Kdo vybírá agenta | kód: `BUTTONS["2"] → --agent repair-desk` | model dispečera podle textu dotazu |
| Předvídatelnost | 100 % – stejné tlačítko = stejný agent, stejné nástroje; prompt „Use the X agent…“ nic nezmění | závisí na formulaci dotazu; dispečer se může splést nebo zavolat víc agentů |
| Cena a čas | jeden agent | navíc běh dispečera (cca +0,001 USD a +3–5 s na dotaz) |
| Dotaz přes víc oblastí | uživatel musí sám zvolit, nebo ptát se postupně | dispečer může zavolat víc specialistů postupně a výsledek prvního předat druhému |
| Bezpečnost | oprávnění přesně podle tlačítka | dispečer sám nemá žádné nástroje kromě tří pojmenovaných sub-agentů, takže nezíská víc práv, než mají oni |
| Kontrola MCP | před spuštěním: agent 2 se bez MCP vůbec nespustí | jen upozornění – dotaz na dokumenty jde vyřídit i bez MCP; sub-agent `repair-desk` bez MCP ohlásí nedostupnost |
| Kdy použít | známé typy úloh, UI s jasnými volbami, testovatelnost | volný chat, uživatel neví, kdo co umí |

### Plugin a marketplace

Agenti, skill a hooky jsou zabalené jako plugin `domovnik`, který jde nainstalovat přes `/plugin`.
Zdroj pravdy zůstává `.claude/`; plugin z něj generuje skript a test `tests/test_plugin.py` hlídá, že je aktuální:

```bash
uv run python scripts/build_plugin.py     # po každé změně v .claude/
claude plugin validate plugins/domovnik   # manifest pluginu
claude plugin validate .                  # manifest marketplace
```

Instalace v jiném projektu:

```bash
/plugin marketplace add <místní cesta ke složce 09_Claude_Agent_SDK_hw>   # owner/repo nejde: marketplace.json není v kořeni repozitáře
/plugin install domovnik@domovnik-marketplace
claude mcp add --transport http repair-desk http://127.0.0.1:8765/mcp   # MCP server plugin nepřináší (viz níže)
claude --agent domovnik:dispatcher
```

| `.claude/` projektu | plugin `domovnik` |
|:--|:--|
| `.claude/agents/*.md` | `agents/*.md`, jména `domovnik:<agent>`; dispečer proto v pluginu volá `Agent(domovnik:doc-advisor, …)` |
| `.claude/skills/house-notice/` | `skills/house-notice/` → `domovnik:house-notice` |
| hooky v `.claude/settings.json`, cesty přes `$CLAUDE_PROJECT_DIR` | `hooks/hooks.json`, skripty v `scripts/` přes `${CLAUDE_PLUGIN_ROOT}` |
| `permissions` | plugin oprávnění nastavit neumí: Claude Code se zeptá, nebo je uživatel povolí ve svém projektu |
| `.mcp.json` | záměrně není součástí pluginu: MCP server z pluginu by měl nástroje `mcp__plugin_domovnik_…` a neseděly by na `tools:` agenta `repair-desk`; uživatel ho přidá jedním příkazem pod jménem `repair-desk` |

Ověřeno: instalace z marketplace do čisté konfigurace Claude Code (`claude plugin install` → 4 agenti, 1 skill,
3 hooky) a běh v prázdné složce přes `claude --plugin-dir plugins/domovnik`. `domovnik:notice-writer` načetl
`domovnik:house-notice`, uložil oznámení do `out/` a hooky pluginu zapsaly volání do `logs/` daného projektu.
`domovnik:dispatcher` předal dotaz na Z-105 sub-agentovi `domovnik:repair-desk`, který zavolal MCP.

### Lokální model pro agenta 1

Agent 1 (`doc-advisor`) může běžet na lokálním modelu místo v cloudu. Hodí se na to nejvíc: jen čte dokumenty,
má tři jednoduché nástroje a dokumenty domu tak neopustí počítač. Zapíná se v `.env`:

```bash
ollama pull gpt-oss:20b
OLLAMA_CONTEXT_LENGTH=32768 ollama serve      # Claude Code potřebuje delší kontext než výchozí
# .env
DOMOVNIK_LOCAL_MODEL=gpt-oss:20b
DOMOVNIK_LOCAL_BASE_URL=http://127.0.0.1:11434   # výchozí hodnota
```

Jak to funguje (lekce 8 `10_custom_models`, lekce 9 `1b_local_model.py`):
- Definice agenta se nemění, v souboru zůstává `model: haiku`. Runner pro proces CLI tohoto jednoho běhu nastaví
  `ClaudeAgentOptions(env=…)`: `ANTHROPIC_BASE_URL` na Ollamu (umí Anthropic Messages API),
  `ANTHROPIC_DEFAULT_HAIKU_MODEL=gpt-oss:20b`, prázdný `ANTHROPIC_API_KEY` (klíč se lokálnímu serveru neposílá)
  a `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1`. Ostatní agenti a sub-agenti dispečera běží dál v cloudu.
- Před spuštěním runner ověří, že server odpovídá; když ne, UI ukáže „Lokální model … neodpovídá. Spusťte
  `ollama serve` …“ a agent se nespustí.
- Lokální běh nemá cenový limit: CLI počítá neznámému modelu cenu jako modelu Anthropicu a limit 0,20 USD
  by běh zastavil, přestože nic nestojí. Hlídá ho `max_turns` a časový limit 30 minut místo 4.
  UI ukazuje „lokálně, zdarma“, u tlačítka 1 model a v řádku stavu, jestli lokální server běží.
- Stejně v CLI: `ANTHROPIC_BASE_URL=http://127.0.0.1:11434 ANTHROPIC_AUTH_TOKEN=ollama ANTHROPIC_API_KEY=
  ANTHROPIC_DEFAULT_HAIKU_MODEL=gpt-oss:20b CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1 claude --agent doc-advisor`.

Ověřeno na Windows (Ollama 0.40.4, AMD Ryzen AI 7 350 s integrovanou grafikou přes Vulkan,
`OLLAMA_IGPU_ENABLE=1`): na „Kdo platí opravu kapajícího kohoutku?“ `gpt-oss:20b` zavolal `Glob`, 3× `Grep`
a 3× `Read` nad `docs/` a odpověděl správně se zdroji (domovní řád, smlouva domu A čl. III, NV 308/2015 § 4
písm. f). Trvalo to 6,5 minuty (8 kol); Haiku v cloudu to zvládne za několik sekund. Bez grafiky (jen CPU)
nestačilo ani 15 minut.

Zkušenosti:
- `qwen2.5-coder:7b` se s nástroji Claude Code nevyrovnal: bez hledání rovnou odpověděl „V dokumentech jsem
  odpověď nenašel“. Do promptu agenta 1 jsem proto doplnil „nikdy neodpovídej bez hledání a čtení“, což pomáhá
  i Haiku; u slabého modelu to ale nestačilo.
- Lokální model se hodí na jednoduchého agenta jen pro čtení. Agentům s MCP, zápisem a hooky (2, 3, 4) nechávám
  cloudový model.

### Sandbox pro kontrolní příkaz agenta 3

Agent 3 po uložení oznámení spustí nástrojem `Bash` kontrolní skript ze skillu
(`python3 …/house-notice/scripts/check_notice.py out/<soubor>.md`). Je to jediný příkaz, který smí kterýkoli
agent spustit, a běží v sandboxu Claude Code (lekce 8 `12_sandboxing`). Ochrana má tři vrstvy:

| Vrstva | Kde | Co hlídá |
|:--|:--|:--|
| oprávnění | `allow: Bash(python3 *check_notice.py*)`, režim `dontAsk` | jiný příkaz se zamítne bez ptaní |
| hook | [`guard_bash.py`](.claude/hooks/guard_bash.py) | přesný tvar příkazu (jen skript skillu a soubor v `out/`, žádné `;`, `\|`, `$()`), zákaz `dangerouslyDisableSandbox` a hlavně **fail closed**: když sandbox na počítači nepoběží, příkaz zamítne |
| sandbox (OS) | `sandbox` v [`settings.json`](.claude/settings.json) | co proces skutečně udělá: žádná síť (`allowedDomains: []`, `strictAllowlist`), nečte `.env`, `data/`, `logs/`, `~/.ssh`, `~/.aws`, přihlašovací soubor Claude Code, nezapisuje do zdrojových složek, nedostane `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` ani `CLAUDE_CODE_OAUTH_TOKEN`; `allowUnsandboxedCommands: false` = žádný druhý pokus mimo sandbox |

Proč `failIfUnavailable: false` a hook: sandbox Claude Code běží na macOS a na Linuxu nebo WSL2
s `bubblewrap` a `socat`, na nativních Windows zatím ne. S `failIfUnavailable: true` by se na Windows
nespustil žádný agent, ani ti, kteří žádný příkaz nespouštějí. Proto je `false` a hook `guard_bash.py`
hlídá dostupnost sám: na Windows, na Linuxu bez `bwrap`/`socat` nebo v projektu bez zapnutého sandboxu
(např. plugin v cizím projektu) příkaz zamítne. Oznámení se uloží a agent v odpovědi napíše, že automatická
kontrola neproběhla. CLI na Windows při startu hlásí „Sandbox disabled … Commands will run WITHOUT
sandboxing“. Je to očekávané, právě kvůli tomu hook existuje. Runner výstup CLI na stderr zachytává
(`stderr=` v `ClaudeAgentOptions`) a známá upozornění zapíše do logu jen jednou, s vysvětlením
(logger `claude-cli`). Ostatní výstup CLI loguje jako varování. Stejně tak upozornění „claude.ai connectors
are disabled“, když je nastavený `ANTHROPIC_API_KEY`: aplikace konektory z účtu nechce, načítá jen nastavení
projektu.

Ověřeno:
- **Windows:** agent 3 uloží oznámení, zavolá `Bash` s kontrolou a hook ho zamítne („smí běžet jen v sandboxu
  a ten tady není (na platformě win32 …)“). V logu je `blocked` a v odpovědi „automatická kontrola neproběhla“.
- **Linux (Docker s `bubblewrap` a `socat`, CLI z balíčku SDK):** `claude -p --agent notice-writer
  --permission-mode dontAsk` v kopii projektu, kde byl `check_notice.py` nahrazený sondou. Hook příkaz pustil
  (má povolený tvar) a zastavit ho musel až sandbox:

  | Pokus sondy | Bez sandboxu | V sandboxu |
  |:--|:--|:--|
  | číst zadaný soubor v `out/` | povoleno | povoleno |
  | číst `.env` | povoleno | `Permission denied` |
  | zapsat do `docs/`, `.claude/`, domovské složky | povoleno | `Read-only file system` |
  | `~/.ssh` | vidí soubory | skutečné soubory skryté |
  | TCP na 1.1.1.1:443 | spojeno | `Network is unreachable` |
  | HTTPS na example.com | 200 | proxy: `403 user denied` |
  | `ANTHROPIC_AUTH_TOKEN` | nastavená | chybí |

  Bez potvrzené důvěry ke složce (čistá konfigurace Claude Code) `dontAsk` zamítl i povolený příkaz, protože
  Claude Code `permissions.allow` z projektu nenačte. Proto krok s potvrzením důvěry v [Spuštění](#spuštění-aplikace).
- **macOS** jsem neověřoval; sandbox tam podle lekce 8 běží přes Seatbelt bez instalace.

### Porovnání s lekcí 9

Lekce 9 (`2_multi_agent/2_supervisor_pattern.py`) řídí supervisora smyčkou v kódu se strukturovaným výstupem
a agenty definovanými v kódu (`AgentDefinition`). Tady zadání definici agentů v kódu nedovoluje, proto je
supervisor obyčejný agent v `.claude/agents/` a deleguje vestavěným nástrojem `Agent` Claude Code.

## Bezpečnost

- `ANTHROPIC_API_KEY` je jen v `.env` (v `.gitignore`) nebo v proměnné prostředí. Do repa patří jen `.env.example`.
- `.mcp.json` neobsahuje žádné přístupové údaje (MCP server běží lokálně bez autentizace a jen čte).
- Agenti čtou jen `docs/`, `out/` a skilly (hook), nesmějí číst `.env` (`deny`) a nemají web. Jediný příkaz (kontrola oznámení) běží v sandboxu bez sítě,
  bez čtení `.env`, `data/` a `~/.ssh`, bez zápisu do zdrojových složek a bez proměnných s přihlašovacími údaji.
- Lokální model dostane jen dokumenty z `docs/`; `ANTHROPIC_API_KEY` se mu neposílá (runner ho pro ten běh vyprázdní).

## Struktura

```
.claude/
  agents/        doc-advisor.md · repair-desk.md · notice-writer.md · dispatcher.md
  skills/        house-notice/SKILL.md · house-notice/scripts/check_notice.py
  hooks/         guard_out_dir.py · guard_read.py · guard_bash.py · log_tool_call.py · _common.py
  settings.json  oprávnění, hooky (command + prompt), sandbox, schválený MCP server z .mcp.json
.mcp.json        MCP server repair-desk (HTTP, bez tajemství)
.claude-plugin/  marketplace.json (bonus)
plugins/domovnik/  plugin vygenerovaný z .claude/ (bonus)
scripts/         build_plugin.py
app/             FastAPI backend (main.py), spouštění agentů přes SDK (runner.py), schéma tabulky (schemas.py), UI (static/index.html)
mcp_server/      FastMCP server (server.py) a SQLite (db.py)
data/seed/       testovací data (JSON); data/repairs.db se generuje
docs/            dokumenty pro agenta 1
out/             výstupy agenta 3 (gitignored)
logs/            tool_calls.jsonl z hooku (gitignored)
tests/           pytest
GOAL.md          cíl aplikace (bonus, lekce 10)
PLAN.md          plán, podle kterého se aplikace stavěla, průběh a odchylky (bonus, lekce 10)
```
