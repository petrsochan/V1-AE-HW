# Domovník – hlášení závad v nájemních bytech

Domácí úkol k lekcím 2–7 (téma 1 ze [zadání](zadani.md)). Nájemník nahlásí závadu v chatu. Workflow s AI agenty pak:

1. zjistí, kdo píše a v jakém bytě bydlí,
2. doptá se na chybějící údaje,
3. v dokumentech (RAG) dohledá, kdo opravu platí, a cituje zdroj,
4. vybere řemeslníka a spočítá cenu,
5. u opravy nad 5 000 Kč připraví deep agent správci podklad a workflow počká na schválení, klidně celé hodiny,
6. založí zakázku, rezervuje termín a nájemníkovi odpoví.

| Část zadání | Kde je |
|:--|:--|
| Spouštění podle tématu (nájemník v chatu) | web chat `app/static/index.html` → `POST /api/reports/{id}/messages`; spouštěč nese jen `report_id`, `message_id` a text |
| Databáze (lekce 2) | PostgreSQL + pgvector, 9 doménových tabulek, [`mcp_server/schema.sql`](mcp_server/schema.sql) |
| Vlastní MCP server (lekce 3) | [`mcp_server/server.py`](mcp_server/server.py), FastMCP 4, 9 nástrojů, streamable HTTP `/mcp` |
| RAG s citacemi (lekce 4) | 7 dokumentů v [`docs/`](docs), hybridní hledání (pgvector + fulltext, RRF), citace `chunk_id` kontrolované kódem |
| Agenti (lekce 5–7) | LangGraph graf ([`app/graph.py`](app/graph.py)) + tým agentů `create_agent` ([`app/agents.py`](app/agents.py)) + deep agent `create_deep_agent` ([`app/briefing.py`](app/briefing.py)) |
| Seznam závislostí | [`app/pyproject.toml`](app/pyproject.toml) a [`mcp_server/pyproject.toml`](mcp_server/pyproject.toml), přesné verze v `uv.lock` (viz [Závislosti](#závislosti)) |
| Kubernetes (k3d) | [`k8s/`](k8s): StatefulSet, 2× Deployment, Job; [`k8s/deploy.sh`](k8s/deploy.sh), pro PowerShell [`k8s/deploy.ps1`](k8s/deploy.ps1) |
| Ošetření chyb a limity | `ToolError` → agent reaguje; výpadek → uzel `manual`; limity volání modelu, nástrojů i kroků grafu |
| Bezpečnost | klíče jen v `.env` (gitignored) nebo v k8s `Secret` vytvořeném z `.env`; heslo DB mimo URL (`PGPASSWORD`) |

**Bonusy:**
- tým agentů (dispečer, 4 specialisté podle oboru, plánovač),
- deep agent se třemi sub-agenty a skillem ([`SKILL.md`](app/skills/podklad-pro-spravce/SKILL.md)): podklad pro správce,
- schválení člověkem (`interrupt`),
- paměť: historie závad bytu a krátkodobá paměť konverzace v checkpointeru,
- strukturovaný výstup (Pydantic),
- databáze jako MCP server,
- webové rozhraní se streamingem průběhu,
- automatické testy včetně testů MCP nástrojů,
- 4 přepínatelní poskytovatelé modelu: OpenAI, Anthropic, lokální FLM a LiteLLM.

---

## Architektura

```mermaid
flowchart LR
    T([Nájemník<br/>web chat]) -->|POST zpráva, NDJSON stream| B
    M([Správce<br/>/manager]) -->|schválit / zamítnout| B
    subgraph k3d [k3d cluster · namespace tenant-repairs]
      B[backend · Deployment ×2<br/>FastAPI + LangGraph + agenti]
      S[mcp-server · Deployment ×2<br/>FastMCP, 9 nástrojů]
      P[(postgres · StatefulSet + PVC<br/>data · pgvector · checkpointy)]
      J[seed · Job<br/>schéma, data, ingest]
    end
    B -->|MCP streamable HTTP<br/>X-Tenant-Id| S
    B -->|checkpointy, reports| P
    S -->|SQL, hybridní hledání| P
    J --> P
    B -.->|LLM| L{{OpenAI / Anthropic /<br/>FLM / LiteLLM}}
    S -.->|embeddingy| L
```

### Workflow (LangGraph)

```mermaid
flowchart TD
    START --> E{stav hlášení}
    E -->|nové| identify[identify · kód<br/>find_unit]
    E -->|pokračuje| intake
    E -->|uzavřené| closed
    identify --> intake[intake · agent dispečer<br/>FaultReport]
    intake -->|chybí info| Q([doplňující otázka → END])
    intake -->|havárie| emergency[emergency · kód<br/>pokyny z domovního řádu]
    intake --> assess[assess · RAG + model<br/>Responsibility + citace]
    assess --> quote[quote · agent specialista<br/>řemeslník + položky ceníku]
    quote --> policy[policy · kód<br/>cena, plátce, limity]
    policy -->|> 5 000 Kč| ra[request_approval] --> br[briefing · deep agent<br/>podklad pro správce] --> wm[[wait_manager · interrupt]]
    wm -->|zamítnuto| rejected
    policy -->|platí nájemník| propose --> wt[[wait_tenant · interrupt]] --> consent[consent · model]
    consent -->|ne| cancelled
    policy --> book
    wm -->|schváleno| book
    consent -->|ano| book[book · kód + agent plánovač<br/>create_work_order, book_slot]
    book -->|v čase nájemníka není volno| ws[[wait_slot · interrupt]] --> book
    book --> reply[reply · model + souhrn z kódu] --> END
    X[kterýkoli krok selže] -.-> manual[manual · ruční zpracování]
```

Graf se dá vypsat i z kódu: `uv run python -c "import graph; print(graph.build_graph(None).get_graph().draw_mermaid())"`.

### Proč LangGraph + `create_agent` a deep agent jen na jednom místě

- **Proces má pevné kroky a pravidla s penězi.** Kdo platí, limit 5 000 Kč, souhlas nájemníka a idempotentní zakázka nesmí záviset na tom, jak se model rozhodne. Explicitní graf je vynutí kódem. Model pracuje jen v uzlech, kde je potřeba úsudek.
- **Čekání na člověka trvá hodiny.** `interrupt()` s Postgres checkpointerem uloží stav a běh skončí, takže na rozhodnutí nečeká žádný pod. Správce pokračuje přes `Command(resume=…)`, klidně z jiné repliky nebo po restartu.
- **Tým agentů podle zadání tématu.** Dispečer a specialisté podle oboru jsou malí agenti `create_agent`. Každý vidí jen svoje MCP nástroje a vrací Pydantic výsledek, který kód zkontroluje. Vzor router + specialisté vychází z `06_langgraph/50_practical/3_telecom_support_router`.
- **Deep agent (`create_deep_agent`) připravuje jen podklad pro správce u oprav nad 5 000 Kč.** Hodí se na otevřenou rešerši, kde kroky závisí na tom, co se najde. Celý proces by vést neměl: hlášení závady má pevné kroky a deep agent by do nich jen přidal neurčitost, tokeny a čas. U drahé opravy se ale stejně čeká na člověka, takže minuta či dvě navíc nevadí.

### Podklad pro správce (deep agent)

Uzel `briefing` běží až po `request_approval`: nájemník už ví, že se čeká na správce. Hlavní agent si přečte skill a zadá práci třem sub-agentům:

| Sub-agent | Nástroje (jen čtení) | Co zjišťuje |
|:--|:--|:--|
| `historik` | `get_unit_history` | zda se závada opakuje a co dřívější opravy stály |
| `pravnik` | `search_documents` | co říká smlouva, směrnice a NV 308/2015, s citacemi |
| `rozpoctar` | `list_craftsmen`, `get_price_list`, `get_free_slots` | varianty opravy, řemeslníky a termíny |

Výsledek (Pydantic `Briefing`) vidí správce na stránce `/manager`: doporučení, historie, varianty s cenou, co ověřit a zdroje.

- **Kontroluje kód:** ceny variant počítá `policy.price` z ceníku, varianta s neznámým kódem nebo řemeslníkem se zahodí a citace musí být z úryvků, které RAG opravdu vrátil. Číselné údaje v textu shrnutí kód nekontroluje.
- **Rozhoduje správce.** Podklad nic neschvaluje a nic neobjednává.
- **Výpadek neblokuje schvalování.** Chyba, vyčerpaný limit nebo překročený čas (`BRIEFING_TIMEOUT`, výchozí 300 s, u FLM 1200 s, `0` = vypnuto) znamená jen poznámku u hlášení. Hlášení se ve frontě správce objeví, až když je podklad hotový nebo selže.
- **Nájemník podklad nevidí.** V průběhu práce vidí jen názvy nástrojů, bez vstupů a výsledků, a `GET /api/reports/{id}` podklad nevrací.
- **Limity:** hlavní agent 10 volání modelu a 12 nástrojů, sub-agent 6 a 8 na jedno zadání. Zápis do souborů, `execute` ani výchozí sub-agent `general-purpose` nejsou k dispozici.

### Co rozhoduje model a co kontroluje kód

| Rozhoduje model | Kontroluje / rozhoduje kód |
|:--|:--|
| co je rozbité, kde a jak urgentní (`FaultReport`) | kdo píše: `X-Tenant-Id` z přihlášení, MCP nástroje nedovolí cizí byt ani zakázku |
| zda a na co se doptat (max. 2 otázky, pak kód pokračuje) | obor musí být jeden ze 4, jinak ruční zpracování |
| druh opravy podle dokumentů: smlouva / § 4 / není drobná (`Responsibility`) | citace musí být z nalezených úryvků (1 oprava, pak ořez; bez citace = „unclear“) |
| řemeslník a položky ceníku (`Quote`) | řemeslník musí být v `list_craftsmen` a kódy v ceníku (1 oprava, pak ruční zpracování) |
| — | **cena** = výjezd + položky + hodiny × sazba (`policy.price`) |
| — | **kdo platí**: smlouva > § 4 > limit 1 000 Kč (§ 5) > roční limit 100 Kč/m² (§ 6) (`policy.who_pays`) |
| — | **schválení správcem nad 5 000 Kč**, **souhlas nájemníka**, když platí on |
| výběr termínu podle přání nájemníka; když nic nesedí, nerezervuje a systém nabídne volné termíny (nejvýš 2×) | zakázku zakládá kód (idempotentně podle `report_id`); termín = `UPDATE … WHERE work_order_id IS NULL` |
| text odpovědi | souhrn zakázky (číslo, řemeslník, termín, rozpis ceny, zdroje) skládá kód |
| doporučení a varianty v podkladu pro správce (`Briefing`) | ceny variant, existence kódů a řemeslníků, citace; **rozhoduje správce** |
| — | havárie (plyn, voda): pevné pokyny, žádná objednávka |
| — | limity: 8 volání modelu a 10 volání nástrojů na agenta, 40 kroků grafu |

---

## Databáze

PostgreSQL 17 + pgvector (`pgvector/pgvector:pg17`). Jedna databáze, dva vlastníci:

**Doménová data:** vlastní MCP server, schéma v [`mcp_server/schema.sql`](mcp_server/schema.sql).

| Tabulka | Obsah | Testovací data |
|:--|:--|:--|
| `buildings` | domy, typ vytápění, `lease_doc` = která nájemní smlouva v RAG platí | 2 (A Praha – etážové kotle, B Brno – centrální topení) |
| `units` | byty: plocha (pro roční limit § 6), vybavení | 8 |
| `tenants` | nájemníci | 8 |
| `craftsmen` | řemeslníci: obor, výjezd, hodinová sazba, hodnocení, které domy obsluhují, `calendar_online` | 7 (elektrikář Proud má kalendář offline → scénář 3) |
| `price_list` | ceník úkonů po oborech | 22 |
| `slots` | termíny řemeslníků (14 dní dopředu, generuje seed) | ~190 |
| `work_orders` | zakázky, **`report_id UNIQUE`** | – |
| `fault_history` | dřívější opravy bytu, slouží jako paměť, pro roční limit a pro podklad správci | 8 |
| `doc_chunks` | RAG: chunk, embedding (`vector`), `tsvector` bez diakritiky | 51 |

**Stav aplikace:** vlastní backend.

| Tabulka | Obsah |
|:--|:--|
| `checkpoints*` | LangGraph `AsyncPostgresSaver`, celé hlášení včetně čekajících interruptů |
| `reports` | přehled hlášení pro správce: stav, odhad ceny, plátce, číslo zakázky, chyba |

Idempotence chatu nemá vlastní tabulku: `message_id` je id zprávy přímo v checkpointu. Co v něm už je, se podruhé nezpracuje; co graf kvůli pádu nepřijal, smí přijít znovu.

Testovací data jsou v [`data/*.json`](data). Vytvoří je [`mcp_server/seed.py`](mcp_server/seed.py), který je idempotentní: používá `CREATE … IF NOT EXISTS` a `ON CONFLICT DO NOTHING` a embedding přepočítá jen u změněného chunku. `seed.py --reset-demo` smaže zakázky a uvolní termíny.

## Dokumenty pro RAG

| Dokument (`doc_id`) | K čemu |
|:--|:--|
| `nv-308-2015-drobne-opravy` | zjednodušený výtah NV 308/2015 Sb.: věcný výčet (§ 4), limit 1 000 Kč (§ 5), roční limit (§ 6) |
| `najemni-smlouva-dum-a` | smlouva domu A: **opravy kotle hradí pronajímatel** (odchylka ve prospěch nájemce) |
| `najemni-smlouva-dum-b` | smlouva domu B: bez odchylek, centrální topení |
| `domovni-rad` | havárie (plyn 1239, dispečink), kdy chodí řemeslníci |
| `manual-kotel-thermolux-x24` | kódy poruch kotle (F28 = nezapálení plamene, co zkusit, kdy volat servis) |
| `manual-spotrebice-aquaclean` | chybové kódy myčky a pračky, údržba |
| `smernice-spravce-opravy` | pořadí pravidel o plátci, schvalování nad 5 000 Kč, souhlas nájemníka, obory řemeslníků |

**Ingest:** dokument se rozdělí podle nadpisů `##` a každá sekce je jeden chunk s id `doc_id#NN`. Embedding dostane i název dokumentu a sekce.

**Hledání:** jeden SQL dotaz spojí fulltext (`tsvector`, bez diakritiky; najde „F28“, „§ 5“) a vektor (najde parafrázi), výsledky sloučí přes reciprocal rank fusion (k = 60). Když služba pro embeddingy neodpovídá, hledání přejde na fulltext a ve výsledku to hlásí (`mode`).

**Citace:** uzel `assess` dá modelu úryvky ve tvaru `[chunk_id] dokument – sekce` a kód pak ověří, že každá citace patří k nalezenému úryvku. Odpověď nájemníkovi končí seznamem `Zdroje:` s `chunk_id`, názvem dokumentu a sekcí.

## Nástroje MCP serveru

MCP server běží na FastMCP 4.1 přes streamable HTTP na `http://…:8030/mcp`, readiness probe je `/health`. Identitu nájemníka posílá backend v hlavičce `X-Tenant-Id`, takže ji model nezná a nemůže změnit.

| Nástroj | Vstup | Výstup / chování |
|:--|:--|:--|
| `find_unit` | – (identita z hlavičky) | nájemník, byt (plocha, vybavení), dům (vytápění, `lease_doc`) |
| `get_unit_history` | `unit_id` | opravy za 24 měsíců (`fault_history` + nezrušené zakázky z aplikace), `tenant_paid_this_year`, `annual_limit_czk`, `remaining_czk`; cizí byt → `ToolError` |
| `search_documents` | `query`, `doc_ids?`, `top_k` | úryvky s `chunk_id`, dokumentem, sekcí, skóre; `mode` hybrid/fulltext |
| `list_craftsmen` | `trade` (enum), `building_id` | řemeslníci pro dům seřazení podle hodnocení |
| `get_price_list` | `trade` | kódy úkonů a ceny |
| `get_free_slots` | `craftsman_id`, `days` | volné termíny; **kalendář offline → `ToolError`** („vyber jiného řemeslníka“) |
| `create_work_order` | `report_id`, `trade`, `craftsman_id`, `description`, `price_codes`, `estimated_czk`, `payer`, `approved_by?` | **idempotentní**: stejné `report_id` vrátí existující zakázku (`created: false`); kontroluje obor, dům a kódy ceníku |
| `book_slot` | `work_order_id`, `slot_id` | **idempotentní**: rezervovaná zakázka vrátí svůj termín; obsazený termín → `ToolError` |
| `get_work_order` | `report_id` | stav zakázky a termín |

Všechny nástroje mají popis, `Annotated`/`Literal` vstupy (JSON Schema) a `readOnlyHint` u čtení. Neočekávané chyby se maskují (`mask_error_details`), takže detaily DB ven neuniknou. `ToolError` se dostane k agentovi jako zpráva a agent na ni zareaguje.

## Kubernetes – proč tyto zdroje

| Komponenta | Zdroj | Proč |
|:--|:--|:--|
| backend | **Deployment**, 2 repliky, Service | Práci spouští nájemník v chatu kdykoli, takže server musí běžet stále (Job nebo CronJob nedávají smysl). Jeden krok trvá sekundy až minuty. Čekání na správce (hodiny) nedrží žádný pod: je to `interrupt` v Postgresu. Pod je bezstavový, proto 2 repliky. Souběh na jednom hlášení hlídá `pg_try_advisory_lock`. |
| mcp-server | **Deployment**, 2 repliky, Service | Bezstavová služba s nástroji, stav je v Postgresu. |
| postgres | **StatefulSet** + PVC | Jediná stavová část. Disk přežije výměnu podu. |
| seed | **Job** | Jednorázová práce (schéma, data, ingest), která skončí. Je idempotentní, `deploy.sh` ji pouští při každém nasazení. |
| konfigurace | ConfigMap + **Secret** | Secret vzniká z `.env` v `deploy.sh`. V repozitáři je jen [`secrets.example.yaml`](k8s/secrets.example.yaml) bez hodnot. |

**Stav přežije restart podu:**
- checkpointy, zprávy a čekající interrupty jsou v Postgresu,
- běh přerušený uprostřed kroku (pod zabitý během `book`) dokončí `recover_forever`: každý pod po startu a pak každých 30 s hledá hlášení ve stavu `running`, jejichž zámek nikdo nedrží,
- zavřený prohlížeč běh nezruší: graf jede ve vlastním tasku a HTTP odpověď ho jen sleduje,
- opakovaný krok `book` nezaloží druhou zakázku ani druhý termín díky `report_id UNIQUE` a podmíněnému `UPDATE`.

---

## Závislosti

Projekt používá `uv`, takže místo `requirements.txt` má dva soubory `pyproject.toml`. Přesné verze všech balíčků drží `uv.lock` vedle nich. `uv run` i Dockerfile je nainstalují samy.

| Část | Seznam | Hlavní balíčky |
|:--|:--|:--|
| backend | [`app/pyproject.toml`](app/pyproject.toml) | `langgraph`, `langchain`, `deepagents`, `langchain-anthropic`, `langgraph-checkpoint-postgres`, `fastapi`, `uvicorn`, `psycopg`; pro testy `pytest`, `pytest-asyncio` |
| MCP server | [`mcp_server/pyproject.toml`](mcp_server/pyproject.toml) | `fastmcp`, `psycopg`, `httpx` |

Když složku projektu zkopíruješ jinam i s `.venv`, smaž `.venv` a spusť `uv sync`: spouštěče v něm mají pevnou cestu k původnímu umístění.

## Spuštění lokálně

Požadavky:
- Python 3.12, [uv](https://docs.astral.sh/uv/),
- Docker (Postgres),
- model podle volby.

```bash
cp .env.example .env            # vyber LLM_PROVIDER a doplň klíč (viz tabulka níže)
docker compose up -d            # Postgres + pgvector na localhost:5434

cd mcp_server
uv run seed.py                  # schéma + data + ingest dokumentů (opakovatelné)
uv run server.py                # MCP server na http://localhost:8030/mcp  (nech běžet)

cd ../app                       # v druhém terminálu
uv run server.py                # http://localhost:8000 (chat)  ·  http://localhost:8000/manager (správce)
# nebo terminál:  uv run main.py --tenant T-1002
```

| `LLM_PROVIDER` | Model (výchozí) | Co je potřeba | Embeddingy (RAG) |
|:--|:--|:--|:--|
| `openai` | `gpt-5.4-mini` | `OPENAI_API_KEY` | `text-embedding-3-small` |
| `anthropic` | `claude-opus-5-5` | `ANTHROPIC_API_KEY` | Anthropic embeddingy nemá → výchozí `flm`, nebo nastav `EMBEDDING_PROVIDER` |
| `flm` | `gemma4-it:12b` (FastFlowLM na NPU) | `flm serve gemma4-it:12b --embed 1` (port 13305) | `embed-gemma:300m` |
| `litellm` | `unsloth-gemma4-26b` | AI gateway z lekce 7 na `:24000` | `tei-nomic-embed` |

Poznámky k poskytovatelům:
- **Anthropic.** Claude Opus 5.5 nepřijímá vynucené volání nástroje. Strukturovaný výstup proto jde přes nativní structured outputs (`ProviderStrategy` / `method="json_schema"`), viz [`app/llm.py`](app/llm.py). Zapnutý je server-side fallback při odmítnutí (`ANTHROPIC_FALLBACKS=default`, vypneš prázdnou hodnotou).
- **FLM.** Je pomalejší (jedno volání modelu trvá 8–60 s) a server zpracuje jen jeden požadavek najednou. Timeout je proto 10 minut. Když volání timeout přesto překročí, workflow přejde do `manual`.
  - Šablona `gemma4` v FLM odmítá JSON Schema se seznamem typů (`"type": ["string", "null"]`). Pydantic `Optional` (`anyOf`), který aplikace používá, projde.
  - Běžícímu `flm serve` neukončuj proces během generování. Zaseknutý proces pak drží NPU až do restartu Windows.
- **`EMBEDDING_PROVIDER=none`.** Vypne embeddingy, RAG pak běží jen přes fulltext. Po změně embeddingového modelu spusť znovu `seed.py`, přepočítá vektory.

Demo nájemníci: `T-1001`–`T-1004` bydlí v domě A (Praha, kotle), `T-2001`–`T-2004` v domě B (Brno).

## Spuštění v k3d

Požadavky: Docker, [k3d](https://k3d.io), kubectl. Na Windows stačí PowerShell (`deploy.ps1`), nebo Git Bash (`deploy.sh`). Oba skripty dělají totéž.

```bash
cp .env.example .env            # LLM_PROVIDER + klíč; heslo DB (PGPASSWORD) jde do Secret
./k8s/deploy.sh                 # vytvoří cluster "repairs", sestaví image, seed Job, nasadí, port-forward
# http://localhost:8080  (chat)   http://localhost:8080/manager  (správce)
```

PowerShell:

```powershell
Copy-Item .env.example .env     # LLM_PROVIDER + klíč
.\k8s\deploy.ps1                # -NoForward = bez port-forwardu, -Port 8090 = jiný port
# když Windows spouštění skriptů blokuje:
powershell -ExecutionPolicy Bypass -File .\k8s\deploy.ps1
```

- **Lokální model (FLM nebo LiteLLM).** Běží na počítači, ne v clusteru. Pody ho volají přes `host.k3d.internal`.
  - S Docker Desktopem to funguje i se serverem na localhostu (`flm serve gemma4-it:12b --embed 1`).
  - Na Linuxu bez Docker Desktopu spusť FLM s `--host 0.0.0.0`.
- **Model jen pro cluster** se dá vybrat proměnnou místo `.env`: `LLM_PROVIDER=anthropic EMBEDDING_PROVIDER=none ./k8s/deploy.sh`. V PowerShellu: `$env:LLM_PROVIDER='anthropic'; $env:EMBEDDING_PROVIDER='none'; .\k8s\deploy.ps1` (platí do zavření okna).
- **API clusteru** je v `cluster.yaml` pevně na `127.0.0.1:6550`. Výchozí `host.docker.internal` může na Windows ukazovat na nedostupnou IP.
- **Užitečné příkazy:**
  ```bash
  kubectl -n tenant-repairs get pods,job,pvc
  kubectl -n tenant-repairs logs -l app=backend -f --prefix
  kubectl -n tenant-repairs delete pod -l app=backend        # restart podu - hlášení pokračují
  kubectl -n tenant-repairs scale deploy/mcp-server --replicas=0   # scénář 3b (MCP nedostupný)
  k3d cluster delete repairs                                 # úklid
  ```

---

## Testovací scénáře

Podrobně v [`tests/scenarios.md`](tests/scenarios.md). Automaticky v [`tests/test_scenarios.py`](tests/test_scenarios.py):

| # | Scénář | Vstup | Očekávané chování |
|:--|:--|:--|:--|
| 1 | běžný případ | T-2001: „v kuchyni mi kape kohoutek…“ → „Ano“ | RAG: § 4 NV 308 (výměna těsnění). Platí nájemník, ~550 Kč. Zeptá se na souhlas, po „Ano“ založí zakázku u instalatéra a rezervuje termín dopoledne. |
| 2 | složitější: DB + RAG + víc nástrojů | T-1002: „kotel nehřeje, F28, jen po 16:00“ | Historie bytu (servis před 2 měsíci), manuál (F28, tip: reset), smlouva domu A (kotel hradí pronajímatel). Topenář ~3 700 Kč, bez schválení, termín v 16:00. |
| 3a | nástroj skončí chybou | T-2003: „nefunguje zásuvka“ | `get_free_slots` u elektrikáře Prouda → `ToolError` (kalendář offline). Agent vybere Jiskru. Dál běžně. |
| 3b | služba není dostupná | MCP server vypnutý | Krok `identify` selže a workflow přejde do `manual`. Nájemník dostane omluvu a číslo dispečinku. Hlášení je ve stavu `needs_manual` u správce, nic nespadne. |
| 4 | pravidlo vyžaduje člověka | T-1004: „shnilé okenní křídlo, vyměnit celé“ | ~12 900 Kč > 5 000 Kč → deep agent připraví podklad → `interrupt`, stav `awaiting_approval`, žádná zakázka. Zpráva nájemníka mezitím graf nespustí. Po restartu podu správce schválí → zakázka + termín. Druhé schválení = 409. |
| 4b | pravidlo zastaví agenta | T-1001: „cítím plyn“ | Havárie: pevné pokyny (1239, uzávěr), žádný řemeslník, ruční řešení. |

```bash
cd app
uv run pytest                   # bez modelu: pravidla, nastavení, obnova po pádu, podklad deep agenta a MCP nástroje proti lokální DB (36 testů)
uv run pytest -m llm -v         # 7 scénářů se skutečným modelem z .env (potřebují MCP server)
```

**Ověřeno lokálně:**

| Model | RAG | `pytest -m llm` (7 scénářů) |
|:--|:--|:--|
| `anthropic:claude-opus-5-5` | jen fulltext (`EMBEDDING_PROVIDER=none`) | 7/7 prošlo, ~3 min |
| `flm:gemma4-it:12b` (lokálně na NPU) | hybrid, embeddingy `embed-gemma:300m` z FLM | 7/7 prošlo, ~20 min (scénáře 1–4 po 4–5 min) |

- Po přidání deep agenta a aktualizaci LangChainu a LangGraphu: 7/7 scénářů znovu prošlo s `claude-opus-5-5` (RAG jen fulltext). Scénář 4 včetně podkladu a schválení trval asi 1,5 minuty. **S FLM a v k3d podklad zatím ověřený není**, údaje pro FLM výše a k3d níže jsou z verze bez něj.
- `pytest` (bez modelu): 36 testů prošlo.
- **k3d** (k3d 5.9, k3s 1.36, 1 server + 2 agenti, FLM `gemma4-it:12b` z clusteru přes `host.k3d.internal`):
  - `deploy.sh` vytvoří cluster a seed Job naplní data a 51 vektorů.
  - Backend i MCP server běží ve 2 replikách na různých uzlech.
  - Scénář 4: čekání na správce → `kubectl delete pod -l app=backend` (obě repliky) → hlášení dál čeká. Schválení obslouží nový pod (200), druhé schválení → 409, v DB clusteru právě 1 zakázka.
  - Scénář 3b: `kubectl scale deploy/mcp-server --replicas=0` → hlášení `needs_manual`, backend běží dál.
  - Opakovaný `deploy.sh` data v Postgresu zachová a seed nic nezdvojí.
- Přes web API (Claude): scénář 4, pak kill a restart backendu. Schválení → 200, druhé schválení → 409, v DB právě 1 zakázka. Opakované `message_id` → `duplicate`.

## Struktura projektu

```
app/            backend: graph.py (workflow), agents.py (tým agentů), briefing.py (deep agent),
                skills/ (skill deep agenta), policy.py (pravidla), runner.py,
                server.py (FastAPI), main.py (terminál), persistence.py, mcp_client.py, llm.py, static/ (web UI)
mcp_server/     server.py (MCP nástroje), rag.py, embeddings.py, seed.py, schema.sql
data/           testovací data (JSON)          docs/   dokumenty pro RAG
tests/          test_policy.py, test_config.py, test_recovery.py, test_mcp_tools.py, test_briefing.py, test_scenarios.py, scenarios.md
k8s/            manifesty, cluster.yaml, deploy.sh, deploy.ps1
compose.yaml    Postgres pro lokální vývoj     .env.example   vzor konfigurace (bez klíčů)
```
