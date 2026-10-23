"""Nástroj: převod fyzikálních jednotek (délka, hmotnost, objem, rychlost, plocha, teplota)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from .base import ToolError

# Lineární jednotky: faktor převodu na základní jednotku dané veličiny.
_LINEAR: dict[str, dict[str, float]] = {
    "length": {  # základ: metr
        "mm": 0.001, "cm": 0.01, "dm": 0.1, "m": 1.0, "km": 1000.0,
        "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344, "nmi": 1852.0,
    },
    "mass": {  # základ: kilogram
        "mg": 1e-6, "g": 0.001, "dkg": 0.01, "kg": 1.0, "t": 1000.0,
        "oz": 0.028349523125, "lb": 0.45359237, "st": 6.35029318,
    },
    "volume": {  # základ: litr
        "ml": 0.001, "cl": 0.01, "dl": 0.1, "l": 1.0, "hl": 100.0, "m3": 1000.0,
        "tsp": 0.00492892, "tbsp": 0.0147868, "cup": 0.24, "pt": 0.473176, "gal": 3.785411784,
    },
    "speed": {  # základ: m/s
        "m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 0.514444,
    },
    "area": {  # základ: m2
        "mm2": 1e-6, "cm2": 1e-4, "m2": 1.0, "a": 100.0, "ha": 10_000.0, "km2": 1e6,
        "ft2": 0.09290304, "acre": 4046.8564224,
    },
}
_TEMPERATURE = {"c", "f", "k"}

# Synonyma, která může LLM poslat (vše malými písmeny).
_ALIASES = {
    # délka
    "meter": "m", "meters": "m", "metr": "m", "metry": "m", "metrů": "m",
    "kilometer": "km", "kilometers": "km", "kilometr": "km", "kilometry": "km",
    "centimeter": "cm", "centimeters": "cm", "millimeter": "mm",
    "inch": "in", "inches": "in", "palec": "in", "palce": "in",
    "foot": "ft", "feet": "ft", "stopa": "ft", "stopy": "ft",
    "yard": "yd", "yards": "yd",
    "mile": "mi", "miles": "mi", "míle": "mi", "mil": "mi",
    # hmotnost
    "gram": "g", "grams": "g", "gramy": "g", "kilogram": "kg", "kilograms": "kg", "kilogramy": "kg",
    "tonne": "t", "tuna": "t", "tuny": "t",  # „ton“ záměrně ne – v USA je to 907 kg
    "ounce": "oz", "ounces": "oz", "unce": "oz",
    "pound": "lb", "pounds": "lb", "lbs": "lb", "libra": "lb", "libry": "lb",
    "stone": "st",
    # objem
    "liter": "l", "liters": "l", "litre": "l", "litr": "l", "litry": "l",
    "milliliter": "ml", "milliliters": "ml", "gallon": "gal", "gallons": "gal", "galon": "gal",
    "pint": "pt", "pints": "pt", "m³": "m3",
    # rychlost
    "kmh": "km/h", "kph": "km/h", "knot": "kn", "knots": "kn", "uzel": "kn", "uzly": "kn",
    # plocha
    "m²": "m2", "km²": "km2", "cm²": "cm2", "hektar": "ha", "hectare": "ha", "acres": "acre",
    # teplota
    "°c": "c", "celsius": "c", "°f": "f", "fahrenheit": "f", "kelvin": "k", "°k": "k",
}


class ConvertUnitsArgs(BaseModel):
    value: float = Field(..., allow_inf_nan=False, description="Číselná hodnota k převodu")
    from_unit: str = Field(..., min_length=1, description="Zdrojová jednotka, např. 'km', 'mi', 'lb', 'C', 'km/h'")
    to_unit: str = Field(..., min_length=1, description="Cílová jednotka, např. 'm', 'kg', 'F', 'mph'")


# Zkratky s předponou mili-, které se od mega- liší jen velikostí písmene (Mm = megametr, Mg = megagram).
_MILLI_UNITS = {"mm", "mg", "ml", "mm2"}


def _normalize(unit: str) -> str:
    u = unit.strip()
    if u[:1] == "M" and u.lower() in _MILLI_UNITS:
        return u  # nepodporovaná mega-jednotka → chyba „neznámá jednotka“, ne tichý převod na mili-
    u = u.lower()
    return _ALIASES.get(u, u)


def _category(unit: str) -> str | None:
    if unit in _TEMPERATURE:
        return "temperature"
    for cat, units in _LINEAR.items():
        if unit in units:
            return cat
    return None


def _convert_temperature(value: float, src: str, dst: str) -> float:
    kelvin = {"c": value + 273.15, "f": (value - 32) * 5 / 9 + 273.15, "k": value}[src]
    if kelvin < 0:
        raise ToolError("Teplota nemůže být nižší než absolutní nula (0 K)")
    return {"c": kelvin - 273.15, "f": (kelvin - 273.15) * 9 / 5 + 32, "k": kelvin}[dst]


def supported_units() -> dict[str, list[str]]:
    data = {cat: sorted(units) for cat, units in _LINEAR.items()}
    data["temperature"] = ["C", "F", "K"]
    return data


def convert_units(args: ConvertUnitsArgs) -> dict:
    src, dst = _normalize(args.from_unit), _normalize(args.to_unit)
    src_cat, dst_cat = _category(src), _category(dst)

    for original, cat in ((args.from_unit, src_cat), (args.to_unit, dst_cat)):
        if cat is None:
            raise ToolError(f"Neznámá jednotka '{original}'. Podporované jednotky: {supported_units()}")
    if src_cat != dst_cat:
        raise ToolError(
            f"Nelze převádět mezi různými veličinami: '{args.from_unit}' ({src_cat}) → '{args.to_unit}' ({dst_cat})"
        )

    if src_cat == "temperature":
        result = _convert_temperature(args.value, src, dst)
    else:
        units = _LINEAR[src_cat]
        result = args.value * units[src] / units[dst]

    return {
        "value": args.value,
        "from_unit": args.from_unit,
        "to_unit": args.to_unit,
        "quantity": src_cat,
        "result": float(f"{result:.10g}"),  # 10 platných číslic – 5 mg v tunách nesmí být 0
    }
