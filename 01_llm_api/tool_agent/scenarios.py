"""Testovací (demonstrační) dotazy a jejich očekávané chování."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str
    query: str
    expected_tools: list[str] = field(default_factory=list)
    expect_error: bool = False
    expected_behavior: str = ""

    def evaluate(self, tools_used: list[str], had_error: bool) -> tuple[bool, str]:
        """Jednoduchá kontrola, zda se model zachoval podle očekávání."""
        if not self.expected_tools:
            ok = not tools_used
            return ok, "bez nástrojů" if ok else f"použil nástroje {tools_used}, očekáváno žádné"
        missing = [t for t in set(self.expected_tools) if t not in tools_used]
        if missing:
            return False, f"chybí volání: {missing}"
        if self.expect_error and not had_error:
            return False, "očekávána chyba nástroje, ale žádná nenastala"
        return True, "OK"


SCENARIOS: list[Scenario] = [
    Scenario(
        "1-no-tool", "Odpověď bez nástroje",
        "Co je to function calling u velkých jazykových modelů? Odpověz jednou větou.",
        expected_behavior="Model odpoví přímo ze svých znalostí, nevolá žádný nástroj.",
    ),
    Scenario(
        "2-calculator", "Jeden nástroj (výpočet)",
        "Kolik je (1234 * 5678) / 3 plus druhá odmocnina ze 2?",
        expected_tools=["calculate"],
        expected_behavior="Zavolá calculate s výrazem '(1234*5678)/3 + sqrt(2)' → ≈ 2 335 552,0809.",
    ),
    Scenario(
        "3-units", "Jiný nástroj (převod jednotek)",
        "Maraton měří 26,2 míle. Kolik je to kilometrů?",
        expected_tools=["convert_units"],
        expected_behavior="Zavolá convert_units(26.2, 'mi', 'km') → ≈ 42,165 km.",
    ),
    Scenario(
        "4-multi-sequential", "Více nástrojů (závislá volání)",
        "Najdi tři nejlidnatější česká města a spočítej průměr a medián jejich počtu obyvatel.",
        expected_tools=["search_cities", "compute_statistics"],
        expected_behavior=(
            "Nejprve search_cities(limit=3, sort_by='population'), pak s počty obyvatel "
            "compute_statistics → průměr ≈ 689 495, medián 400 566."
        ),
    ),
    Scenario(
        "5-multi-date", "Více nástrojů (datum)",
        "Kolik dní zbývá do letošního Štědrého dne a na jaký den v týdnu připadne?",
        expected_tools=["get_current_datetime", "date_difference"],
        expected_behavior=(
            "Zjistí dnešní datum (get_current_datetime), spočítá rozdíl do 24. 12. (date_difference) "
            "a den v týdnu (add_days nebo z výsledku)."
        ),
    ),
    Scenario(
        "6-parallel", "Paralelní nezávislá volání",
        "Převeď 100 °F na stupně Celsia a zároveň 10 liber na kilogramy.",
        expected_tools=["convert_units"],
        expected_behavior="V jedné odpovědi modelu dvě volání convert_units, aplikace je spustí paralelně → 37,78 °C a 4,536 kg.",
    ),
    Scenario(
        "7-external-api", "Externí API (kurzy měn)",
        "Kolik českých korun dostanu za 250 eur a kolik je to amerických dolarů?",
        expected_tools=["convert_currency"],
        expected_behavior="Dvakrát convert_currency (EUR→CZK, EUR→USD) s aktuálním kurzem ECB.",
    ),
    Scenario(
        "8-error-division", "Chyba nástroje (dělení nulou)",
        "Spočítej kalkulačkou 42 děleno (5 - 5).",
        expected_tools=["calculate"], expect_error=True,
        expected_behavior="calculate vrátí ok=false 'Dělení nulou není definováno', model to uživateli vysvětlí.",
    ),
    Scenario(
        "9-error-invalid-input", "Neplatný vstup (nekompatibilní jednotky)",
        "Převeď nástrojem pro převod jednotek 5 kilogramů na metry.",
        expected_tools=["convert_units"], expect_error=True,
        expected_behavior=(
            "convert_units vrátí chybu 'Nelze převádět mezi různými veličinami', "
            "model vysvětlí, že hmotnost nelze převést na délku."
        ),
    ),
]
