# LLM Tool Agent – tool calling v Pythonu

Konzolová aplikace, která komunikuje s LLM přes API (OpenAI, lokální FastFlowLM na NPU,
lokální Ollama, nebo Claude API od Anthropicu) a nechává model **samostatně rozhodnout**, zda odpoví přímo, nebo
zavolá jeden či více nástrojů. Aplikace nástroje skutečně spustí, výsledky (včetně chyb)
pošle zpět modelu a ten z nich sestaví finální odpověď.

## Workflow

```mermaid
flowchart TD
    U([Uživatel zadá dotaz]) --> L[LLM]
    L --> D{Požaduje<br/>tool_calls?}
    D -- ne --> A([Finální odpověď])
    D -- ano --> P[Parsování JSON argumentů]
    P --> V[Validace – Pydantic]
    V --> E["Spuštění nástroje / nástrojů<br/>(nezávislé paralelně)"]
    E --> R["Výsledek nebo chyba<br/>jako zpráva role=&quot;tool&quot;<br/>se stejným tool_call_id"]
    R --> L
```

Průběh jednoho dotazu s více nástroji (scénář 4):

```mermaid
sequenceDiagram
    actor U as Uživatel
    participant A as Agent
    participant L as LLM
    participant T as ToolRegistry

    U->>A: „Tři nejlidnatější města – průměr a medián?“
    A->>L: zprávy + schémata nástrojů
    L-->>A: tool_call search_cities(limit=3)
    A->>T: execute("search_cities", args)
    T-->>A: {"ok": true, "result": …}
    A->>L: výsledek (role="tool")
    L-->>A: tool_call compute_statistics([…])
    A->>T: execute("compute_statistics", args)
    T-->>A: {"ok": true, "result": …}
    A->>L: výsledek (role="tool")
    L-->>A: textová odpověď (bez tool_calls)
    A-->>U: finální odpověď
```

Smyčka běží, dokud model volá nástroje (max. `MAX_TOOL_ITERATIONS`, výchozí 8). Po dosažení
limitu se provede poslední volání **bez nástrojů**, aby model odpověděl z toho, co už ví.

## Spuštění

Požadavky: Python 3.10+

```bash
cd 01_llm_api

python -m venv .venv
# Windows:  .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

pip install -r requirements.txt

cp .env.example .env        # Windows: copy .env.example .env
# v .env zvol LLM_PROVIDER a doplň klíč (viz Konfigurace)
```

```bash
python -m tool_agent                          # interaktivní chat
python -m tool_agent "Kolik je 2^10 + 5?"     # jeden dotaz
python -m tool_agent --list-scenarios         # vypíše testovací scénáře
python -m tool_agent --scenarios              # spustí všechny scénáře + souhrn
python -m tool_agent --scenario 4             # jeden scénář
python -m tool_agent -v "…"                   # podrobné logy kroků i do konzole
python -m tool_agent --no-parallel …          # nástroje sekvenčně
python -m tool_agent --resume history/conversation_….json   # pokračovat v konverzaci
```

Příkazy v interaktivním režimu: `/tools`, `/reset`, `/save`, `/steps`, `/help`, `/exit`.

### Konfigurace (`.env`)

Poskytovatele vybírá `LLM_PROVIDER` (nebo přepínač `--provider`):

| `LLM_PROVIDER` | Klient | Povinné | Výchozí model |
|---|---|---|---|
| `anthropic` | nativní Anthropic SDK (Messages API) | `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` |
| `flm` | OpenAI SDK → lokální FastFlowLM server | nic (klíč se nekontroluje) | `qwen3:4b` |
| `openai` | OpenAI SDK | `OPENAI_API_KEY` | `gpt-4.1-mini` |
| `ollama` | OpenAI SDK → lokální Ollama (`/v1`) | nic (klíč se nekontroluje) | `qwen3:4b` |

| Proměnná | Výchozí | Popis |
|---|---|---|
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | – | API klíč – **nikdy není ve zdrojovém kódu** |
| `OPENAI_MODEL` / `FLM_MODEL` / `OLLAMA_MODEL` / `ANTHROPIC_MODEL` | viz tabulka výše | model daného poskytovatele |
| `LLM_MODEL` | – | přepíše model bez ohledu na poskytovatele (také `--model`) |
| `OPENAI_BASE_URL` | – | jiné OpenAI‑kompatibilní API (OpenRouter, Groq, LM Studio …) |
| `FLM_BASE_URL` | `http://127.0.0.1:52625/v1` | adresa FastFlowLM serveru |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | adresa Ollama serveru |
| `LLM_TEMPERATURE` | neposílá se | u Claude 5 nenastavuj – hodnota < 1 vrací chybu 400 |
| `LLM_MAX_TOKENS` | `4096` | max. délka odpovědi (povinný parametr u Anthropic API) |
| `MAX_TOOL_ITERATIONS` | `8` | ochrana proti nekonečné smyčce |
| `PARALLEL_TOOLS` | `true` | paralelní spouštění nezávislých nástrojů |
| `CURRENCY_API_URL` | `https://api.frankfurter.dev/v1` | API kurzů měn |

Soubor `.env` je v `.gitignore`; v repozitáři je jen šablona `.env.example`.

### Lokální LLM přes FastFlowLM (AMD Ryzen AI NPU)

[FastFlowLM](https://fastflowlm.com) spouští modely na NPU a poskytuje OpenAI‑kompatibilní API.

```bash
flm pull qwen3:4b          # stáhne model (jednorázově)
flm serve qwen3:4b         # server na http://127.0.0.1:52625/v1
```

`.env`:
```
LLM_PROVIDER=flm
FLM_MODEL=qwen3:4b
```

nebo bez úpravy `.env`: `python -m tool_agent --provider flm --scenarios`.

- Model **musí podporovat tool calling** – např. `qwen3:4b`, `qwen3:8b`, `qwen3.5:4b`, `qwen3.5:9b`
  (malé `qwen3:0.6b/1.7b` ani „flash“ modely ho nemají, nástroje se zahodí).
- `--model` musí odpovídat modelu, který běží v `flm serve`.
- Úvahy `<think>…</think>` z Qwen3 se z odpovědi automaticky odstraní.
- Malé lokální modely jsou v rozhodování o nástrojích méně spolehlivé než cloudové – očekávej, že
  některé scénáře (hlavně řetězení a paralelní volání) dopadnou hůř. Pomůže větší model nebo
  `PARALLEL_TOOLS=false`.

### Lokální LLM přes Ollama

[Ollama](https://ollama.com) poskytuje OpenAI‑kompatibilní endpoint `/v1`, takže používá stejného
klienta (`OpenAIClient`) jako OpenAI a FLM. Klíč není potřeba.

```bash
ollama pull qwen3:4b       # stáhne model (jednorázově)
ollama serve               # jen pokud server už neběží na pozadí (http://localhost:11434)
ollama list                # ověření stažených modelů
```

`.env`:
```
LLM_PROVIDER=ollama
OLLAMA_MODEL=qwen3:4b
# OLLAMA_BASE_URL=http://localhost:11434/v1   # Ollama na jiném stroji: http://<ip>:11434/v1
```

nebo bez úpravy `.env`: `python -m tool_agent --provider ollama --model llama3.1:8b --scenarios`.

- Model **musí podporovat tools** – seznam na [ollama.com/search?c=tools](https://ollama.com/search?c=tools)
  (např. `qwen3`, `qwen2.5`, `llama3.1`, `llama3.2`, `mistral-nemo`). Jinak Ollama vrátí chybu
  „does not support tools“.
- `--model` / `OLLAMA_MODEL` musí odpovídat názvu z `ollama list` (včetně tagu, např. `qwen3:4b`).
- Parametr `parallel_tool_calls` se Ollamě neposílá; paralelní volání nástrojů spustí aplikace,
  pokud je model vrátí v jedné odpovědi.
- Úvahy `<think>…</think>` z Qwen3 se z odpovědi automaticky odstraní.
- Stejně jako u FLM platí, že menší modely volají nástroje méně spolehlivě než cloudové.

### Claude API (Anthropic)

```
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
ANTHROPIC_MODEL=claude-sonnet-5-5      # nebo claude-haiku-5-5 (levnější), claude-opus-5-5
```

Použitý je nativní Anthropic SDK (`AnthropicClient`), ne OpenAI kompatibilní vrstva. Agent drží historii
ve formátu OpenAI a klient ji při každém volání převede:

| OpenAI formát | Anthropic Messages API |
|---|---|
| zpráva `system` | parametr `system` |
| `assistant.tool_calls` | bloky `tool_use` (`input` jako objekt) |
| zprávy `role="tool"` | bloky `tool_result` (s `is_error`), všechny v **jedné** user zprávě |
| `tools[].function.parameters` | `tools[].input_schema` |
| `parallel_tool_calls=false` | `tool_choice.disable_parallel_tool_use=true` |

Původní bloky odpovědi Claude (včetně `thinking`) se ukládají ke zprávě asistenta a posílají se zpět
beze změny, jak to API při tool use vyžaduje.

## Implementované nástroje

| Nástroj | Popis | Validace / chybové stavy |
|---|---|---|
| `calculate` | Bezpečné vyhodnocení matematického výrazu (vlastní průchod AST, **žádný `eval`**). Operátory `+ - * / // % **`, funkce `sqrt, log, sin, cos, round, factorial, …`, konstanty `pi, e`. | prázdný výraz, syntaktická chyba, dělení nulou, neznámá funkce/proměnná, příliš velký exponent, `sqrt(-1)` |
| `convert_units` | Převod jednotek: délka, hmotnost, objem, rychlost, plocha, teplota (C/F/K). Rozumí i synonymům (`miles`, `libry`, `°C` …). | neznámá jednotka, různé veličiny (kg → m), teplota pod absolutní nulou |
| `convert_currency` | Převod měn podle aktuálního kurzu ECB – **externí API** [frankfurter.dev](https://frankfurter.dev) (bez klíče). | částka > 0, ISO kód měny (3 písmena), neznámá měna (HTTP 404), nedostupná služba |
| `get_current_datetime` | Aktuální datum, čas a den v týdnu v zadaném časovém pásmu. | neznámé IANA pásmo |
| `date_difference` | Počet dní mezi dvěma daty. | neplatné datum (např. 2026‑02‑30) |
| `add_days` | Přičtení/odečtení dní k datu + den v týdnu. | rozsah dní, přetečení data |
| `search_cities` | Vyhledávání v **lokálních datech** (`tool_agent/data/cities.json` – 20 největších českých měst): filtr podle názvu (bez ohledu na diakritiku), kraje a počtu obyvatel, řazení, limit. | `limit` 1–50, min > max, prázdný výsledek vrací poznámku |
| `compute_statistics` | Průměr, medián, modus, min, max, rozpětí, součet, směrodatná odchylka, rozptyl. | prázdný seznam, nečíselné hodnoty, neznámá metrika, stdev pro < 2 hodnoty |

Každý nástroj má Pydantic model argumentů – z něj se automaticky generuje JSON Schema pro LLM
a zároveň se jím validují argumenty, které model vytvoří.

### Zpracování chyb

`ToolRegistry.execute()` nikdy nevyhodí výjimku. Výsledek se modelu vrací vždy jako JSON:

```json
{"ok": true,  "result": {...}}
{"ok": false, "error_type": "validation_error", "error": "Neplatné argumenty – to_unit: Field required"}
```

Typy chyb: `unknown_tool`, `invalid_json`, `validation_error`, `tool_error` (očekávaná doménová
chyba), `internal_error` (neočekávaná výjimka). Model tak může chybu opravit a zkusit nástroj
znovu, nebo uživateli vysvětlit, proč požadavek nejde splnit.

## Testovací scénáře

Definované v `tool_agent/scenarios.py`, spustitelné přes `python -m tool_agent --scenarios`
(na konci se vypíše souhrn, zda model použil očekávané nástroje).

| # | Kategorie | Dotaz | Očekávané chování |
|---|---|---|---|
| 1 | Bez nástroje | *Co je to function calling u velkých jazykových modelů? Odpověz jednou větou.* | Přímá odpověď, žádný tool call. |
| 2 | Jeden nástroj | *Kolik je (1234 * 5678) / 3 plus druhá odmocnina ze 2?* | `calculate` → ≈ 2 335 552,0809 |
| 3 | Jiný nástroj | *Maraton měří 26,2 míle. Kolik je to kilometrů?* | `convert_units(26.2, mi, km)` → ≈ 42,165 km |
| 4 | Více nástrojů (závislé) | *Najdi tři nejlidnatější česká města a spočítej průměr a medián jejich počtu obyvatel.* | `search_cities` → `compute_statistics` → průměr ≈ 689 495, medián 400 566 |
| 5 | Více nástrojů (datum) | *Kolik dní zbývá do letošního Štědrého dne a na jaký den v týdnu připadne?* | `get_current_datetime` → `date_difference` (+ případně `add_days`) |
| 6 | Paralelní volání | *Převeď 100 °F na stupně Celsia a zároveň 10 liber na kilogramy.* | 2× `convert_units` v jedné odpovědi modelu, spuštěno paralelně → 37,78 °C, 4,536 kg |
| 7 | Externí API | *Kolik českých korun dostanu za 250 eur a kolik je to amerických dolarů?* | 2× `convert_currency` s aktuálním kurzem ECB |
| 8 | Chyba nástroje | *Spočítej kalkulačkou 42 děleno (5 - 5).* | `calculate` vrátí `ok=false` (dělení nulou), model to vysvětlí |
| 9 | Neplatný vstup | *Převeď nástrojem pro převod jednotek 5 kilogramů na metry.* | `convert_units` vrátí chybu „různé veličiny“, model vysvětlí, že to nejde |

Ukázka výstupu (scénář 4):

```
═══ Scénář 4-multi-sequential: Více nástrojů (závislá volání) ═══
❓ Najdi tři nejlidnatější česká města a spočítej průměr a medián jejich počtu obyvatel.
   očekávání: Nejprve search_cities(limit=3, sort_by='population'), pak s počty obyvatel compute_statistics → průměr ≈ 689 495, medián 400 566.
  🤖 model požaduje 1 nástroj(e)
  🔧 search_cities({"limit": 3, "sort_by": "population", "descending": true})
     ✓ search_cities: {"total_matches": 20, "returned": 3, "cities": [{"name": "Praha", "region": "Hlavní město Praha", "population": 1384732, "area_km2": 496.2, "density": 2790.7},…  (1 ms)
  🤖 model požaduje 1 nástroj(e)
  🔧 compute_statistics({"numbers": [1384732, 400566, 283187], "metrics": ["mean", "median"]})
     ✓ compute_statistics: {"n": 3, "statistics": {"mean": 689495.0, "median": 400566.0}}  (0 ms)

💬 Odpověď:
   Tři nejlidnatější česká města jsou:

   1. Praha: 1 384 732 obyvatel
   2. Brno: 400 566 obyvatel
   3. Ostrava: 283 187 obyvatel

   - **Průměr:** 689 495 obyvatel
   - **Medián:** 400 566 obyvatel (počet obyvatel Brna, tedy prostřední hodnota)

   Průměr je mnohem vyšší než medián, protože ho zvedá Praha, která je výrazně větší než ostatní dvě města.
   (iterací: 3, volání nástrojů: 2, tokenů: 9978)
```

> Chování LLM není deterministické – konkrétní argumenty a formulace odpovědí se mohou lišit.

## Automatické testy

```bash
pytest
```

Testy (133) běží **bez API klíče a bez sítě**:

- `tests/test_tools.py` – každý nástroj, validace argumentů, chybové stavy, externí API přes `httpx.MockTransport`,
- `tests/test_agent.py` – tool calling smyčka s falešným LLM: přímá odpověď, jeden nástroj, řetězení
  nástrojů, návrat chyby modelu a jeho zotavení, nevalidní JSON, neznámý nástroj, paralelní běh
  (ověřeno měřením souběhu), limit iterací, historie konverzace; navíc test skutečného formátu
  požadavku/odpovědi OpenAI SDK proti mockovanému HTTP,
- `tests/test_llm_clients.py` – konfigurace poskytovatelů, převod zpráv do formátu Anthropic, celá smyčka
  s `AnthropicClient` proti mockovanému Messages API, OpenAI klient pro FLM/Ollama (bez `temperature`, odstranění `<think>`),
- `tests/test_cli.py` – CLI end‑to‑end s falešným klientem, chybějící API klíč, ukládání historie a logu.

## Struktura projektu

```mermaid
flowchart LR
    CLI["cli.py<br/>CLI, scénáře"] --> CFG["config.py<br/>.env / prostředí"]
    CLI --> AG["agent.py<br/>tool-calling smyčka"]
    CLI --> HI["history.py<br/>historie (JSON)"]
    CLI --> LOG["logging_setup.py<br/>logs/app.log"]
    CLI --> SC["scenarios.py<br/>testovací dotazy"]
    CLI --> LC
    AG --> LC
    AG --> REG

    subgraph LC["llm_client.py"]
        direction TB
        P{{"LLMClient (Protocol)"}}
        OA["OpenAIClient<br/>OpenAI, FastFlowLM, Ollama"]
        AN["AnthropicClient<br/>Claude API"]
        OA -.-> P
        AN -.-> P
    end

    subgraph TOOLS["tools/ – oddělené od hlavní logiky"]
        direction TB
        REG["base.py<br/>Tool, ToolRegistry, ToolResult"]
        REG --> C1[calculator.py]
        REG --> C2[units.py]
        REG --> C3["currency.py<br/>externí API"]
        REG --> C4[datetime_tools.py]
        REG --> C5[local_data.py]
        REG --> C6[statistics_tool.py]
    end

    C5 --> DATA[("data/cities.json")]
```

Testy jsou v adresáři `tests/`.

### Přidání nového nástroje

1. Vytvoř modul v `tool_agent/tools/` s Pydantic modelem argumentů a funkcí, která ho přijme
   (očekávané chyby vyhazuj jako `ToolError`).
2. Zaregistruj ho v `build_default_registry()` v `tool_agent/tools/__init__.py`.

Hlavní logiky aplikace se to nedotkne.

Reálně a úspěšně testováno s anthropic a flm.