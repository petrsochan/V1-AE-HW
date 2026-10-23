"""Nástroj: vyhledávání v lokální datové sadě českých měst (JSON soubor)."""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .base import ToolError

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "cities.json"


class SearchCitiesArgs(BaseModel):
    name: str | None = Field(None, description="Část názvu města (nezáleží na velikosti písmen ani diakritice)")
    region: str | None = Field(None, description="Část názvu kraje, např. 'Moravskoslezský'")
    min_population: int | None = Field(None, ge=0, description="Minimální počet obyvatel")
    max_population: int | None = Field(None, ge=0, description="Maximální počet obyvatel")
    sort_by: Literal["population", "area_km2", "name", "density"] = Field(
        "population", description="Podle čeho řadit výsledky"
    )
    descending: bool | None = Field(
        None,
        description="Řadit sestupně (True) nebo vzestupně (False). Když chybí: název vzestupně (A–Z), čísla sestupně.",
    )
    limit: int = Field(10, ge=1, le=50, description="Maximální počet vrácených měst")


def _fold(text: str) -> str:
    """Malá písmena bez diakritiky – pro tolerantní vyhledávání."""
    norm = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in norm if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def load_cities(path: str = str(DATA_FILE)) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)["cities"]
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        raise ToolError(f"Nelze načíst lokální data ({path}): {exc}") from exc


def search_cities(args: SearchCitiesArgs) -> dict:
    if (
        args.min_population is not None
        and args.max_population is not None
        and args.min_population > args.max_population
    ):
        raise ToolError("min_population nesmí být větší než max_population")

    rows = []
    for c in load_cities():
        if args.name and _fold(args.name) not in _fold(c["name"]):
            continue
        if args.region and _fold(args.region) not in _fold(c["region"]):
            continue
        if args.min_population is not None and c["population"] < args.min_population:
            continue
        if args.max_population is not None and c["population"] > args.max_population:
            continue
        rows.append({**c, "density": round(c["population"] / c["area_km2"], 1)})

    key = (lambda r: _fold(r["name"])) if args.sort_by == "name" else (lambda r: r[args.sort_by])
    descending = args.descending if args.descending is not None else args.sort_by != "name"
    rows.sort(key=key, reverse=descending)

    return {
        "total_matches": len(rows),
        "returned": min(len(rows), args.limit),
        "cities": rows[: args.limit],
        "note": None if rows else "Žádné město neodpovídá zadaným filtrům.",
        "fields": "population = počet obyvatel, area_km2 = rozloha, density = obyvatel/km²",
    }
