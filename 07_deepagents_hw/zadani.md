## Zadání

Vytvoř aplikaci, která pomocí AI agentů řeší **jeden reálný problém** z praxe.

Agenti nepracují samostatně, ale jako kroky uvnitř **workflow** (procesu nebo grafu). Workflow čte data z **databáze**, hledá v dokumentech pomocí **RAG** a agenti volají nástroje přes **vlastní MCP server**.

Úkol spojuje lekce 2 až 7:

| Lekce | Co z ní použiješ |
|:--|:--|
| 2 – Databáze | data, se kterými agenti pracují |
| 3 – MCP | vlastní MCP server s nástroji |
| 4 – RAG | hledání v dokumentech, citace zdrojů |
| 5 – LangChain | agent (`create_agent`) |
| 6 – LangGraph | workflow jako graf, tým agentů |
| 7 – Deep Agents | agent pro dlouhou práci (`create_deep_agent`) |

Nemusíš použít všechno. Úkol má **povinné jádro** a k tomu **bonusy** za další body.

---

## Vyber si jedno téma

| # | Téma | Kdo práci spouští |
|:--|:--|:--|
| 1 | Hlášení závad v nájemních bytech | nájemník v chatu |
| 2 | Návrh nabídky do veřejné zakázky | uživatel kliknutím |
| 3 | Týdenní objednávka surovin pro restauraci | automaticky, každou neděli |
| 4 | Alarmy strojů ve výrobě | stroje, v dávkách |
| 5 | Kontrola faktur od dodavatelů | účetní systém přes webhook |

Testovací data (databázi i dokumenty) si připrav sám. Můžeš je vygenerovat pomocí LLM, nebo použít veřejná data.

**Vlastní téma** je možné, ale nejdřív mi ho pošli ke schválení. Popiš v něm: problém, kdo práci spouští, jaká data jsou v databázi, jaké dokumenty jsou pro RAG a jaké nástroje bude mít MCP server.

### Téma 1 – Hlášení závad v nájemních bytech

**Problém:** Správcovská firma spravuje několik domů. Nájemníci hlásí závady (teče kohoutek, nejde kotel). Správce pak ručně zjišťuje, kdo opravu platí, kterého řemeslníka zavolat a kdy.

- **Spouštění:** nájemník píše do chatu ve webové aplikaci. Agent se může doptávat. Schválení od správce může přijít až za několik hodin.
- **Data v DB:** domy, byty, nájemníci, řemeslníci (obor, ceník, volné termíny), zakázky.
- **Dokumenty pro RAG:** nájemní smlouvy, domovní řád, manuály ke spotřebičům, pravidla pro drobné opravy (nařízení vlády č. 308/2015 Sb.).
- **Pravidla:** drobné opravy platí nájemník. Oprava nad 5 000 Kč potřebuje schválení správce.
- **Výsledek:** založená zakázka, rezervovaný termín a odpověď nájemníkovi.
- **Příklad nástrojů MCP:** `find_unit`, `list_craftsmen`, `get_free_slots`, `create_work_order`, `book_slot`.
- **Prostor pro bonusy:** tým agentů (dispečer a specialisté podle oboru), schválení člověkem, paměť (historie závad v bytě), strukturovaný výstup (zakázka).

---

## Povinné jádro

1. **Spouštění podle tématu.** Aplikace se spouští tak, jak to popisuje tvoje téma (chat, kliknutí, čas, dávka událostí, webhook).
2. **Databáze (lekce 2).** Data, se kterými agenti pracují, jsou v databázi (SQLite, PostgreSQL, MongoDB nebo jiná z lekce 2). Spouštěč nese jen ID nebo krátkou zprávu. Databáze má alespoň 3 tabulky (kolekce) s testovacími daty.
3. **MCP (lekce 3).** Vlastní MCP server s alespoň **3 nástroji**. Agent je volá přes MCP klienta. Alespoň jeden nástroj pracuje s databází nebo s externím API.
4. **RAG (lekce 4).** Alespoň jeden krok workflow hledá v dokumentech tvého tématu (alespoň 5 dokumentů). Odpověď uvádí, ze kterého dokumentu informace pochází.
5. **Agenti ve workflow (lekce 5 až 7).** Agenty postav pomocí LangChain (`create_agent`), LangGraph (vlastní graf nebo tým agentů z `06_langgraph/06_agents`) nebo Deep Agents (`create_deep_agent`). Volba je na tobě. V README napiš, proč jsi zvolil právě tento přístup.
6. **Nasazení do Kubernetes (k3d).** Každá část aplikace má `Dockerfile`. Složka `k8s/` obsahuje manifesty. Typ Kubernetes zdroje vyber podle toho, jak se práce spouští a jak dlouho trvá. Volbu zdůvodni v README.
7. **Ošetření chyb.** Když nástroj skončí chybou, agent na chybu zareaguje. Agent nesmí běžet donekonečna (nastav limit kroků nebo volání).
8. **Bezpečnost.** API klíče a hesla nejsou ve zdrojovém kódu ani v Git repozitáři. Aplikace je čte z proměnných prostředí, z `.env` souboru nebo z Kubernetes `Secret`.

Model si vyber sám: lokální model přes AI gateway z lekce 7, nebo libovolné cloudové API.

### Testovací scénáře

Součástí projektu musí být alespoň **4 testovací scénáře**, které demonstrují:

1. běžný případ od spuštění až po výsledek,
2. složitější případ, který potřebuje více nástrojů, databázi i RAG,
3. situaci, kdy nástroj skončí chybou nebo služba není dostupná,
4. situaci, kdy pravidlo z tvého tématu zastaví agenta nebo vyžaduje člověka.

---

## Bonus

Za rozšíření projektu lze získat bonusové body, například za:

- tým agentů z lekce 6 (spolupráce, agent jako nástroj, supervisor, swarm) nebo sub-agenty z lekce 7,
- schválení člověkem (human-in-the-loop) před rizikovou akcí,
- krátkodobou nebo dlouhodobou paměť agenta,
- skills (`SKILL.md`) z lekce 7,
- strukturovaný výstup pomocí `Pydantic`,
- databázi jako nástroj nebo jako MCP server (`02_db/3_db_as_tool`, `02_db/4_db_as_mcp`),
- druhý, už existující MCP server (například Playwright nebo GitHub),
- webové rozhraní,
- zobrazení průběhu práce agenta (streaming),
- automatické testy nebo evaluaci RAG (lekce 4),
- porovnání lokálního a cloudového modelu na stejných scénářích.

U každého tématu výše najdeš, které bonusy se k němu přirozeně hodí.

---

## Co budu hodnotit

- Aplikace funguje a řeší popsaný problém.
- Způsob spouštění a typ Kubernetes zdroje odpovídají povaze práce. Volba je zdůvodněná.
- Je jasné, co rozhoduje model a co kontroluje kód.
- Stav aplikace přežije restart podu.
- Opakované spuštění nebo opakovaná událost nezpůsobí škodu (například druhou objednávku nebo druhou platbu).
- RAG najde správné dokumenty a odpověď cituje zdroj.
- Nástroje MCP mají jasné názvy, popisy a vstupy.
- README je úplné a projekt podle něj jde spustit.

---

## Forma odevzdání

Vypracovaný úkol odevzdejte jako zdrojový kód.

Projekt nahrajte do **GitHub repozitáře** a link mi poslete jako DM (Direct Message) do MS Teams.

Repozitář musí obsahovat:

- zdrojový kód,
- `README.md` s návodem ke spuštění lokálně i v k3d,
- seznam potřebných závislostí (`requirements.txt`, `pyproject.toml` apod.),
- popis architektury (stačí jednoduchý diagram) a zdůvodnění zvoleného frameworku a Kubernetes zdroje,
- popis databáze a dokumentů pro RAG,
- popis nástrojů MCP serveru,
- testovací scénáře a jejich očekávané chování,
- testovací data, nebo skript, který je vytvoří.

Do repozitáře **neukládejte API klíče ani jiné přístupové údaje**.
