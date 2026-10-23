"""Nástroje pro práci s datem a časem."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from .base import ToolError

CZ_WEEKDAYS = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]

# Zdroj „teď“ – lze přepsat v testech.
now_provider: Callable[[ZoneInfo], datetime] = lambda tz: datetime.now(tz)  # noqa: E731


class CurrentDateTimeArgs(BaseModel):
    timezone: str = Field(
        "Europe/Prague",
        description="IANA časové pásmo, např. 'Europe/Prague', 'America/New_York', 'Asia/Tokyo'",
    )


class DateDifferenceArgs(BaseModel):
    start_date: date = Field(..., description="Počáteční datum ve formátu YYYY-MM-DD")
    end_date: date = Field(..., description="Koncové datum ve formátu YYYY-MM-DD")


class AddDaysArgs(BaseModel):
    start_date: date = Field(..., description="Výchozí datum ve formátu YYYY-MM-DD")
    days: int = Field(..., ge=-100_000, le=100_000, description="Počet dní k přičtení (záporné = odečtení)")


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolError(f"Neznámé časové pásmo '{name}'. Použij IANA název, např. 'Europe/Prague'.") from exc


def get_current_datetime(args: CurrentDateTimeArgs) -> dict:
    tz = _zone(args.timezone)
    now = now_provider(tz)
    return {
        "timezone": args.timezone,
        "date": now.date().isoformat(),
        "time": now.strftime("%H:%M:%S"),
        "weekday": CZ_WEEKDAYS[now.weekday()],
        "iso": now.isoformat(timespec="seconds"),
        "utc_offset": now.strftime("%z"),
    }


def date_difference(args: DateDifferenceArgs) -> dict:
    delta = (args.end_date - args.start_date).days
    weeks, rem = divmod(abs(delta), 7)
    return {
        "start_date": args.start_date.isoformat(),
        "end_date": args.end_date.isoformat(),
        "days": delta,
        "weeks_and_days": {"weeks": weeks, "days": rem},
        "note": "záporná hodnota = koncové datum je před počátečním" if delta < 0 else None,
    }


def add_days(args: AddDaysArgs) -> dict:
    try:
        result = args.start_date + timedelta(days=args.days)
    except OverflowError as exc:
        raise ToolError("Výsledné datum je mimo podporovaný rozsah") from exc
    return {
        "start_date": args.start_date.isoformat(),
        "days": args.days,
        "result_date": result.isoformat(),
        "weekday": CZ_WEEKDAYS[result.weekday()],
    }
