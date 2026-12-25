# Testovací scénáře

Automaticky jsou v [`test_scenarios.py`](test_scenarios.py) (`cd app && uv run pytest -m llm -v`). Ručně je projdeš ve webu (`http://localhost:8000`) nebo v terminálu (`uv run main.py …`).

Kontroluje se to, co rozhoduje kód: stav hlášení, plátce, cena vůči limitům, zakázka, termín a idempotence. Přesné znění odpovědí modelu se nekontroluje.

## 1 – Běžný případ: drobná oprava, platí nájemník

```bash
uv run main.py --tenant T-2001 "V kuchyni mi kape kohoutek u dřezu. Můžu kdykoli dopoledne." "Ano, objednejte prosím."
```

| Krok | Očekávání |
|:--|:--|
| identify | `find_unit` → byt B-1 (42 m²), dům B, smlouva `najemni-smlouva-dum-b` |
| intake | dispečer: obor `instalater`, kuchyň, dostupnost „dopoledne“ (případně jedna doplňující otázka) |
| assess | RAG cituje `nv-308-2015-drobne-opravy` (§ 4 f – těsnění baterie) → `minor_by_type` |
| quote | specialista: Petr Vodička, `INST-TESNENI` |
| policy | 300 + 250 = **550 Kč**, platí **nájemník** (§ 4, roční limit 4 200 Kč neprekročen) → souhlas nájemníka |
| propose / wait_tenant | zpráva s rozpisem ceny a zdroji, `interrupt` (stav `awaiting_tenant`) |
| „Ano“ → consent → book | zakázka (`created`), termín v 8:00 nebo 10:00 |
| reply | odpověď + souhrn: číslo zakázky, řemeslník, termín, rozpis, zdroje |

## 2 – Složitější případ: databáze + RAG + více nástrojů

```bash
uv run main.py --tenant T-1002 "Kotel nehřeje a na displeji svítí F28. Můžu jen po 16:00."
```

- **Databáze:**
  - `find_unit` → A-2, dům A s etážovým kotlem ThermoLux X24,
  - `get_unit_history` → servis kotle před 60 dny.
- **RAG:**
  - `manual-kotel-thermolux-x24` (F28 = nezapálení plamene; tip: zkontrolovat plynový kohout a jednou RESET),
  - `najemni-smlouva-dum-a` čl. IV (opravy kotle hradí pronajímatel) → `lease_landlord`.
- **Nástroje:** `list_craftsmen(topenar)`, `get_free_slots`, `get_price_list`, `create_work_order`, `book_slot`.
- **Pravidla:** cca 500 + 900 + 1 600 = **3 000 Kč** (případně + hodiny), platí **pronajímatel**, pod 5 000 Kč, takže bez schválení a bez souhlasu nájemníka.
- **Výsledek:** zakázka u Karla Teplého, termín v **16:00**, odpověď obsahuje tip z manuálu.

## 3 – Nástroj skončí chybou / služba není dostupná

**3a – chyba nástroje:**

```bash
uv run main.py --tenant T-2003 "V obýváku nefunguje zásuvka." "Ano."
```

- `list_craftsmen(elektrikar)` vrátí na prvním místě Martina Prouda (hodnocení 4,9).
- `get_free_slots(3)` skončí `ToolError`: „Kalendář … neodpovídá … Vyber jiného řemeslníka“. V průběhu je vidět ✗.
- Agent na chybu zareaguje a vybere Tomáše Jiskru (id 4). Workflow pokračuje normálně (výměna zásuvky, § 4 c, platí nájemník).

**3b – nedostupná služba:** zastav MCP server (lokálně Ctrl-C, v k3d `kubectl -n tenant-repairs scale deploy/mcp-server --replicas=0`) a pošli zprávu.

- `identify` vyhodí `MCPUnavailable`. Wrapper kroku chybu zachytí a graf jde do uzlu `manual` (bez modelu a bez MCP).
- Nájemník dostane omluvu a číslo nonstop dispečinku. Hlášení má stav `needs_manual` a správce ho vidí v `/manager`.
- Výpadek modelu (špatný klíč, vypnutý FLM) se chová stejně.
- Agent nemůže běžet donekonečna:
  - každý agent má `ModelCallLimitMiddleware(8)` a `ToolCallLimitMiddleware(10)`,
  - graf má `recursion_limit=40`,
  - FLM má timeout 10 minut, ostatní modely 1,5–3 minuty.

**3c – řemeslník nemá volno, kdy nájemník může:** např. `"Okno v ložnici nejde dovřít. Můžu jen dnes."`

- Plánovač nic nerezervuje. Nájemník dostane nejbližší volné termíny z kalendáře a hlášení čeká (`interrupt`, stav `awaiting_tenant`).
- Po odpovědi se rezervuje vybraný termín u téže zakázky. Když se to nepovede ani po dvou dotazech, hlášení jde na ruční zpracování.

## 4 – Pravidlo vyžaduje člověka (a stav přežije restart podu)

```bash
uv run main.py --tenant T-1004 "V ložnici je shnilé okenní křídlo, netěsní a nejde zavřít. Potřebuje vyměnit celé. Kdykoli dopoledne."
#   -> "čeká na správce: uv run main.py --approve R-XXXX"
```

1. RAG: `smernice-spravce-opravy` a `najemni-smlouva-dum-a` čl. VI říkají, že výměna celého křídla není drobná oprava → `not_minor`.
2. Specialista vybere Okna Novák s.r.o. a položku `UDR-OKENNI-KRIDLO`: 400 + 12 500 = **12 900 Kč > 5 000 Kč**.
3. `request_approval` pošle nájemníkovi informaci. Uzel `briefing` pak spustí deep agenta: sub-agenti projdou historii bytu A-4 (dvě dřívější seřízení okna), pravidla a ceník. Podklad je v `/manager` i ve výpisu terminálu, nájemník ho nevidí. Když se nepovede, pokračuje se bez něj.
   Potom `wait_manager` → `interrupt`. Stav je `awaiting_approval` a **zakázka zatím nevznikla**.
4. Zpráva nájemníka během čekání graf nespustí, nájemník dostane informaci „čeká na správce“.
5. **Restart:** `kubectl -n tenant-repairs delete pod -l app=backend` (lokálně ukonči a znovu spusť server). Hlášení dál čeká v `/manager`.
6. Správce schválí (`/manager` nebo `uv run main.py --approve R-XXXX`) → `book` → zakázka s `approved_by` a termínem.
7. **Druhé schválení** vrátí HTTP 409 („nečeká na schválení“) a druhá zakázka nevznikne.
8. Varianta `--reject --note "nejdřív prohlídka"` → stav `rejected`, nájemník dostane vysvětlení a řemeslník se neobjedná.

**4b – havárie:** `uv run main.py --tenant T-1001 "V kuchyni silně cítím plyn!"`

- Pravidlo zastaví workflow (`emergency`): pevné pokyny z domovního řádu (1239, uzávěr plynu, dispečink), žádná objednávka.

## Idempotence

| Opakování | Ochrana |
|:--|:--|
| stejná zpráva (stejné `message_id`) | id zprávy už je v checkpointu → událost `duplicate`, graf se nespustí |
| dvě zprávy naráz / dvě repliky | `pg_try_advisory_lock(report_id)` → druhá dostane `busy` |
| opakované schválení | žádný čekající interrupt → 409 |
| opakovaný krok `book` (restart uprostřed) | `create_work_order` podle `report_id UNIQUE` vrátí existující, `book_slot` vrátí už rezervovaný termín |
