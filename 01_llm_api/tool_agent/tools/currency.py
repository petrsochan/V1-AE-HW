"""Nástroj: převod měn podle aktuálních kurzů ECB přes veřejné API Frankfurter.

Externí API nevyžaduje klíč: https://frankfurter.dev
Adresu lze přepsat proměnnou prostředí CURRENCY_API_URL.
"""

from __future__ import annotations

import os

import httpx
from pydantic import BaseModel, Field, field_validator

from .base import ToolError

DEFAULT_API_URL = "https://api.frankfurter.dev/v1"
TIMEOUT_S = 10.0


class ConvertCurrencyArgs(BaseModel):
    amount: float = Field(..., gt=0, allow_inf_nan=False, description="Částka k převodu (kladné číslo)")
    from_currency: str = Field(..., description="Zdrojová měna jako ISO 4217 kód, např. 'EUR'")
    to_currency: str = Field(..., description="Cílová měna jako ISO 4217 kód, např. 'CZK'")

    @field_validator("from_currency", "to_currency")
    @classmethod
    def _iso_code(cls, v: str) -> str:
        v = v.strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise ValueError("musí být třípísmenný ISO 4217 kód měny (např. EUR, USD, CZK)")
        return v


def fetch_rate(base: str, target: str) -> tuple[float, str]:
    """Vrátí (kurz, datum kurzu). Odděleno kvůli snadnému mockování v testech."""
    url = f"{os.getenv('CURRENCY_API_URL', DEFAULT_API_URL).rstrip('/')}/latest"
    try:
        resp = httpx.get(url, params={"base": base, "symbols": target}, timeout=TIMEOUT_S)
    except httpx.HTTPError as exc:
        raise ToolError(f"Služba kurzů je nedostupná: {exc}") from exc
    if resp.status_code == 404:
        raise ToolError(f"Neznámá nebo nepodporovaná měna (base={base}, symbols={target})")
    if resp.status_code != 200:
        raise ToolError(f"Služba kurzů vrátila HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise ToolError("Služba kurzů vrátila neplatnou odpověď (není to JSON)") from exc
    rates = data.get("rates") if isinstance(data, dict) else None
    if not isinstance(rates, dict):
        raise ToolError("Služba kurzů vrátila neplatnou odpověď (chybí kurzy)")
    rate = rates.get(target)
    if rate is None:
        raise ToolError(f"Kurz pro měnu '{target}' není k dispozici")
    try:
        return float(rate), str(data.get("date", "?"))
    except (TypeError, ValueError) as exc:
        raise ToolError(f"Služba kurzů vrátila neplatný kurz: {rate!r}") from exc


def convert_currency(args: ConvertCurrencyArgs) -> dict:
    if args.from_currency == args.to_currency:
        rate, date = 1.0, "n/a"
    else:
        rate, date = fetch_rate(args.from_currency, args.to_currency)
    return {
        "amount": args.amount,
        "from_currency": args.from_currency,
        "to_currency": args.to_currency,
        "rate": rate,
        "rate_date": date,
        "result": round(args.amount * rate, 2),
        "source": "ECB přes frankfurter.dev",
    }
