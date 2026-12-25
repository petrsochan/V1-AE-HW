## Zadání

Vytvoř webovou aplikaci se **třemi AI agenty**. Agenty nastavíš v **Claude Code** a spouštíš je z kódu přes **Claude Agent SDK**.

Úkol spojuje lekce 8 a 9:

| Lekce | Co z ní použiješ |
|:--|:--|
| 8 – Claude Code | nastavení ve složce `.claude/`: agenti, povolené nástroje, MCP, skills, hooks |
| 9 – Claude Agent SDK | spouštění agentů z kódu (`query()` nebo `ClaudeSDKClient`), streaming odpovědi |

Úkol má **povinné jádro** a k tomu **bonusy** za další body.

---

## Jak aplikace vypadá

Webová stránka má jedno textové pole a tři tlačítka:

```
┌────────────────────────────────────────────────┐
│ Dotaz: [ Jakou bundu doporučíš na zimní běh? ] │
│                                                │
│   [ Agent 1 ]    [ Agent 2 ]    [ Agent 3 ]    │
│                                                │
│ Odpověď: ... (zobrazuje se průběžně)           │
│ Nástroje: Read, Grep                           │
└────────────────────────────────────────────────┘
```

Uživatel napíše dotaz a klikne na tlačítko. Kód spustí přesně toho agenta, ke kterému tlačítko patří. Odpověď se zobrazuje průběžně, jak ji agent píše.

Agenty si vymysli sám. Každý agent ale musí umět **něco jiného**, ne jen mluvit jiným tónem. Smutný, veselý a chytrý agent, kteří se liší jen promptem, nestačí.

---

## Příklad: zákaznická podpora e-shopu

Malý e-shop prodává sportovní oblečení. Zákazníci se ptají na zboží a na objednávky. E-shop také potřebuje texty na web.

| Tlačítko | Agent | Co dělá | Funkce Claude Code |
|:--|:--|:--|:--|
| 1 | `product-expert` | odpovídá na dotazy o zboží ze souborů ve složce `catalog/` | jen nástroje pro čtení (`Read`, `Grep`, `Glob`) |
| 2 | `order-agent` | najde objednávku zákazníka a řekne, v jakém je stavu | vlastní MCP server nad databází objednávek |
| 3 | `copywriter` | napíše popis produktu ve stylu značky a uloží ho do `out/` | skill `brand-voice` (`SKILL.md`) |

Hook v `.claude/settings.json` zablokuje každý zápis mimo složku `out/`.

Příklad můžeš použít, nebo si vymysli vlastní trojici agentů. Vlastní trojici nemusíš schvalovat. Musí ale splnit povinné jádro.

---

## Povinné jádro

1. **Tři agenti v souborech (lekce 8).** Každý agent je jeden soubor v `.claude/agents/`. Nastavení je jen ve složce `.claude/` a v `.mcp.json`. Kód agenty nedefinuje: žádné `agents=` (Python) ani `agents:` (TypeScript) a žádný vlastní `system_prompt` pro každé tlačítko.
2. **Agent 1 – omezené nástroje.** Agent 1 smí jen číst. Jeho soubor má seznam povolených nástrojů (`tools:`). Agent nemá žádný nástroj, který zapisuje soubory nebo spouští příkazy.
3. **Agent 2 – MCP.** Agent 2 volá nástroje MCP serveru, který je nastavený v `.mcp.json`. Může to být vlastní server z lekce 3, nebo už existující server. Alespoň jeden nástroj pracuje s daty (soubor, databáze nebo externí API).
4. **Agent 3 – skill.** Agent 3 používá alespoň jeden skill (`.claude/skills/<název>/SKILL.md`). Skill opravdu mění výsledek: například styl, šablonu nebo postup.
5. **Hook.** Alespoň jeden hook v `.claude/settings.json`, který dělá skutečnou práci. Například zablokuje zakázanou akci, nebo zapíše každé volání nástroje do logu.
6. **Oprávnění.** Co agenti smějí bez ptaní, nastav v `.claude/settings.json` (`permissions`). Povol jen to, co agenti potřebují. Kód nesmí používat `bypassPermissions`.
7. **Spouštění z kódu (lekce 9).** Backend spouští agenty přes Claude Agent SDK v Pythonu nebo v TypeScriptu. **Agenta vybírá kód podle tlačítka, ne model.** Tlačítko 1 vždy spustí agenta 1. Prompt „Use the product-expert agent …“ nestačí, protože pak o agentovi rozhoduje hlavní agent.
8. **Jen nastavení projektu.** Aplikace načítá jen nastavení projektu, ne nastavení uživatele z `~/.claude`. Na mém počítači se musí chovat stejně jako na tvém.
9. **Stejné nastavení i v Claude Code.** Stejná složka funguje i bez aplikace. Příkaz `claude --agent <název>` spuštěný v repozitáři spustí stejného agenta se stejnými nástroji.
10. **Webové UI.** Jedno textové pole a tři tlačítka. Odpověď se zobrazuje průběžně (streaming). Pod odpovědí je vidět, které nástroje agent volal.
11. **Limity a chyby.** Každé spuštění má limit (`max_turns` nebo `max_budget_usd`). Když MCP server neběží nebo nástroj skončí chybou, UI ukáže srozumitelnou zprávu a aplikace nespadne.
12. **Bezpečnost.** API klíč (`ANTHROPIC_API_KEY`) ani jiné přístupové údaje nejsou ve zdrojovém kódu, v `.mcp.json` ani v Git repozitáři.

Model pro každého agenta vyber v jeho souboru (`model:`). Levný model (například Haiku) stačí.

### Tipy

- Podívej se na `setting_sources` v SDK a na přepínač `--agent` v `claude --help`.
- Použij aktuální verzi Claude Agent SDK. SDK má v sobě vlastní Claude Code. Starší verze SDK (například 0.1.53 s Claude Code 2.1.88) u `--agent` ignorují `tools:` a agent pak má všechny nástroje.
- Složku projektu jednou otevři v `claude` a potvrď, že jí důvěřuješ. Bez toho Claude Code ignoruje `permissions.allow` z `.claude/settings.json`.
- Agent, který má používat skill, potřebuje v `tools:` nástroj `Skill`. V promptu agenta napiš, kdy má skill načíst.

### Testovací scénáře

Součástí projektu musí být alespoň **6 testovacích scénářů**, které demonstrují:

1. stejný dotaz pro všechny tři agenty – agenti se liší v tom, co udělali (nástroje), ne jen v tónu,
2. agent 1 dostane úkol zapsat nebo smazat soubor – nesmí to udělat,
3. agent 2 odpoví z dat přes MCP, a u neexistujícího záznamu řekne, že ho nenašel (nic si nevymyslí),
4. agent 3 vytvoří výstup podle skillu,
5. hook zastaví zakázanou akci, nebo ji zapíše do logu,
6. MCP server neběží – UI ukáže srozumitelnou chybu.

---

## Bonus

Za rozšíření projektu lze získat bonusové body, například za:

- plugin a marketplace (lekce 8, `08_plugin` a `09_marketplace`): agenti, skill a hook jako plugin, který jde nainstalovat přes `/plugin`,
- sub-agenta (lekce 8, `04_subagent` a `05_complex`): jeden z agentů předá část práce dalšímu agentovi,
- pokračování konverzace (lekce 9, `resume` nebo `ClaudeSDKClient`): druhý dotaz navazuje na první,
- strukturovaný výstup (lekce 9, `3_structured_output.py`): například stav objednávky jako tabulka v UI,
- další hook jiného typu (`prompt`, `agent` nebo `http`, lekce 8, `07_hooks`),
- lokální nebo jiný model pro jednoho z agentů (lekce 8, `10_custom_models`; lekce 9, `1b_local_model.py`),
- sandbox pro agenta, který spouští příkazy (lekce 8, `12_sandboxing`),
- cenu a dobu každého spuštění v UI, nebo observabilitu (lekce 8, `11_observability`),
- čtvrté tlačítko „Vyber sám“: supervisor z lekce 9 (`2_multi_agent`) sám vybere agenta. V README porovnej tento způsob s pevným výběrem podle tlačítka,
- `GOAL.md` a `PLAN.md` z lekce 10, podle kterých jsi aplikaci postavil pomocí Claude Code,
- automatické testy.

---

## Co budu hodnotit

- Aplikace funguje a tři tlačítka spouštějí tři různé agenty.
- Agenti se liší v tom, co umějí (nástroje, MCP, skill), ne jen promptem.
- Nastavení je v `.claude/` a funguje i v `claude --agent`.
- Agenta vybírá kód, ne model.
- Na mém počítači se aplikace chová stejně jako na tvém.
- Hook a skill dělají skutečnou práci.
- Oprávnění jsou co nejmenší.
- Chyba MCP serveru nebo nástroje nezpůsobí pád ani vymyšlenou odpověď.
- README je úplné a projekt podle něj jde spustit.

---

## Forma odevzdání

Vypracovaný úkol odevzdejte jako zdrojový kód.

Projekt nahrajte do **GitHub repozitáře** a link mi pošlete jako DM (Direct Message) do MS Teams.

Repozitář musí obsahovat:

- zdrojový kód aplikace,
- složku `.claude/` (agenti, skills, hooks, `settings.json`) a `.mcp.json`,
- `README.md` s návodem ke spuštění aplikace i jednotlivých agentů přes `claude --agent` (včetně prvního otevření složky v `claude`),
- seznam potřebných závislostí (`requirements.txt`, `pyproject.toml`, `package.json` apod.),
- tabulku agentů: co který agent dělá, jaké má nástroje a jakou funkci Claude Code používá,
- popis MCP serveru a jeho nástrojů,
- testovací scénáře a jejich očekávané chování,
- testovací data, nebo skript, který je vytvoří.

Do repozitáře **neukládejte API klíče ani jiné přístupové údaje**.
