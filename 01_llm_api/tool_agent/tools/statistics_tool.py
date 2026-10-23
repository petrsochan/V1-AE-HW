"""Nástroj: základní statistika nad seznamem čísel."""

from __future__ import annotations

import math
import statistics
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .base import ToolError

Metric = Literal["count", "sum", "mean", "median", "mode", "min", "max", "range", "stdev", "variance"]
ALL_METRICS: list[str] = list(Metric.__args__)  # type: ignore[attr-defined]


class StatisticsArgs(BaseModel):
    numbers: list[Annotated[float, Field(allow_inf_nan=False)]] = Field(..., min_length=1, max_length=10_000, description="Seznam čísel")
    metrics: list[Metric] | None = Field(
        None,
        description="Které statistiky spočítat. Když chybí, spočítají se všechny.",
    )


def compute_statistics(args: StatisticsArgs) -> dict:
    nums = args.numbers
    if args.metrics:
        wanted = args.metrics
    else:
        # Výchozí „vše“ – u jediné hodnoty vynecháme metriky, které ji nedovolují.
        wanted = [m for m in ALL_METRICS if len(nums) >= 2 or m not in ("stdev", "variance")]
    if any(m in ("stdev", "variance") for m in wanted) and len(nums) < 2:
        raise ToolError("Směrodatná odchylka a rozptyl vyžadují alespoň 2 hodnoty")

    calc = {
        "count": lambda: len(nums),
        "sum": lambda: sum(nums),
        "mean": lambda: statistics.fmean(nums),
        "median": lambda: statistics.median(nums),
        "mode": lambda: statistics.multimode(nums),
        "min": lambda: min(nums),
        "max": lambda: max(nums),
        "range": lambda: max(nums) - min(nums),
        "stdev": lambda: statistics.stdev(nums),       # výběrová
        "variance": lambda: statistics.variance(nums),  # výběrový
    }
    result = {}
    for m in wanted:
        try:
            v = calc[m]()
        except OverflowError:
            v = math.inf
        if isinstance(v, float) and not math.isfinite(v):
            raise ToolError(f"Výpočet '{m}' přetekl – čísla jsou příliš velká")
        result[m] = round(v, 6) if isinstance(v, float) else v
    return {"n": len(nums), "statistics": result}
