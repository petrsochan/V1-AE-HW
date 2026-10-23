"""Balíček nástrojů. `build_default_registry()` vrací registr se všemi nástroji.

Hlavní logika aplikace (agent) zná jen `ToolRegistry` – konkrétní implementace
nástrojů jsou odděleny v jednotlivých modulech.
"""

from __future__ import annotations

from .base import Tool, ToolError, ToolRegistry, ToolResult
from .calculator import CalculateArgs, calculate
from .currency import ConvertCurrencyArgs, convert_currency
from .datetime_tools import (
    AddDaysArgs,
    CurrentDateTimeArgs,
    DateDifferenceArgs,
    add_days,
    date_difference,
    get_current_datetime,
)
from .local_data import SearchCitiesArgs, search_cities
from .statistics_tool import StatisticsArgs, compute_statistics
from .units import ConvertUnitsArgs, convert_units

__all__ = ["Tool", "ToolError", "ToolRegistry", "ToolResult", "build_default_registry"]


def build_default_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(Tool(
        "calculate",
        "Přesně vyhodnotí matematický výraz. Používej pro jakékoli netriviální počítání místo počítání z hlavy.",
        CalculateArgs, calculate,
    ))
    reg.register(Tool(
        "convert_units",
        "Převede hodnotu mezi fyzikálními jednotkami stejné veličiny "
        "(délka, hmotnost, objem, rychlost, plocha, teplota C/F/K).",
        ConvertUnitsArgs, convert_units,
    ))
    reg.register(Tool(
        "convert_currency",
        "Převede částku mezi měnami podle aktuálního kurzu ECB (externí API). Měny jako ISO kódy (EUR, USD, CZK…).",
        ConvertCurrencyArgs, convert_currency,
    ))
    reg.register(Tool(
        "get_current_datetime",
        "Vrátí aktuální datum, čas a den v týdnu v zadaném časovém pásmu. "
        "Použij vždy, když odpověď závisí na dnešním datu nebo aktuálním čase.",
        CurrentDateTimeArgs, get_current_datetime,
    ))
    reg.register(Tool(
        "date_difference",
        "Spočítá počet dní mezi dvěma daty (end_date - start_date).",
        DateDifferenceArgs, date_difference,
    ))
    reg.register(Tool(
        "add_days",
        "Přičte (nebo odečte) počet dní k datu a vrátí výsledné datum a den v týdnu.",
        AddDaysArgs, add_days,
    ))
    reg.register(Tool(
        "search_cities",
        "Vyhledá v lokální databázi 20 největších českých měst (počet obyvatel, kraj, rozloha, hustota). "
        "Umí filtrovat podle názvu, kraje a počtu obyvatel a řadit výsledky.",
        SearchCitiesArgs, search_cities,
    ))
    reg.register(Tool(
        "compute_statistics",
        "Spočítá statistiky (průměr, medián, modus, min, max, rozpětí, směrodatnou odchylku, rozptyl, součet) "
        "pro seznam čísel.",
        StatisticsArgs, compute_statistics,
    ))
    return reg
