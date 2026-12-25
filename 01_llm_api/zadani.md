## Zadání

Vytvoř Python aplikaci, která komunikuje s LLM přes API a umožní modelu samostatně rozhodnout, zda pro zodpovězení uživatelského dotazu potřebuje použít některý z dostupných nástrojů.

Aplikace musí implementovat kompletní **tool calling / function calling workflow**:

1. Uživatel zadá dotaz.
2. Dotaz je odeslán LLM.
3. LLM rozhodne, zda:
   - odpoví přímo, nebo
   - zavolá jeden či více dostupných nástrojů.
4. Python aplikace požadovaný nástroj skutečně spustí.
5. Výsledek nástroje odešle zpět LLM.
6. LLM na základě původního dotazu a výsledku nástroje vytvoří finální odpověď pro uživatele.

### Povinné nástroje

Implementuj alespoň **3 různé nástroje**, například:

- matematický výpočet,
- převod jednotek nebo měn,
- práce s datem a časem,
- vyhledání informace v lokálních datech,
- jednoduchá statistická funkce,
- jiný vlastní nástroj.

Alespoň jeden dotaz musí vyžadovat použití **více než jednoho nástroje**.

### Další požadavky

Program musí:

- správně zpracovávat argumenty vytvořené LLM,
- validovat vstupy před spuštěním nástroje,
- ošetřit situaci, kdy nástroj skončí chybou,
- umožnit LLM reagovat i na chybu nástroje,
- podporovat více po sobě jdoucích tool callů,
- oddělit implementaci nástrojů od hlavní logiky aplikace,
- nepoužívat API klíč přímo ve zdrojovém kódu.

API klíč načítej například z environmentální proměnné nebo `.env` souboru. Soubor obsahující skutečný API klíč nesmí být součástí Git repozitáře.

### Testovací scénáře

Součástí projektu musí být alespoň **5 testovacích dotazů**, které demonstrují:

1. odpověď bez použití nástroje,
2. použití jednoho nástroje,
3. použití jiného nástroje,
4. použití více nástrojů pro jeden dotaz,
5. situaci, kdy nástroj dostane neplatný vstup nebo skončí chybou.

### Bonus

Za rozšíření projektu lze získat bonusové body například za:

- automatické testy,
- použití `Pydantic` nebo jiné validace dat,
- logování jednotlivých kroků aplikace,
- vlastní CLI rozhraní,
- jednoduché webové rozhraní,
- ukládání historie konverzace,
- paralelní volání nezávislých nástrojů,
- přidání nástroje využívajícího externí API.

## Forma odevzdání

Vypracovaný úkol odevzdejte jako zdrojový kód.

Projekt nahrajte do **GitHub repozitáře** a link mi poslete jako DM (Direct Message) do MS Teams.

Repozitář musí obsahovat:

- zdrojový kód,
- `README.md` s návodem ke spuštění,
- seznam potřebných závislostí (`requirements.txt`, `pyproject.toml` apod.),
- popis implementovaných nástrojů,
- ukázkové testovací dotazy a jejich očekávané chování.

Do repozitáře **neukládejte API klíče ani jiné přístupové údaje**.
