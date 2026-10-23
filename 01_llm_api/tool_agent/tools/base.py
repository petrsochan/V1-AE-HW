"""Základní infrastruktura nástrojů: definice nástroje, registr a bezpečné spouštění.

Každý nástroj má:
  * jméno a popis (to vidí LLM),
  * Pydantic model argumentů (z něj se generuje JSON schema a provádí validace),
  * Python funkci, která dostane už zvalidovaný model.

Registr se stará o celý řetězec: JSON z LLM -> parsování -> validace -> spuštění
-> jednotný výsledek (ToolResult). Žádná výjimka z nástroje neprobublá do agenta,
vždy se vrátí strukturovaná chyba, na kterou může LLM reagovat.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """Očekávaná (doménová) chyba nástroje – např. dělení nulou, neznámá jednotka."""


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    func: Callable[[Any], Any]

    def openai_schema(self) -> dict[str, Any]:
        """Definice nástroje ve formátu OpenAI Chat Completions `tools`."""
        params = _clean_schema(self.args_model.model_json_schema())
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": params,
            },
        }


@dataclass
class ToolResult:
    tool_name: str
    ok: bool
    data: Any = None
    error: str | None = None
    error_type: str | None = None
    duration_ms: float = 0.0
    arguments: dict[str, Any] | str | None = field(default=None, repr=False)

    def to_message_content(self) -> str:
        """Text, který se pošle zpět LLM v roli `tool`."""
        if self.ok:
            payload = {"ok": True, "result": self.data}
        else:
            payload = {"ok": False, "error_type": self.error_type, "error": self.error}
        return json.dumps(payload, ensure_ascii=False, default=str)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    # --- registrace ---------------------------------------------------------
    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Nástroj '{tool.name}' už je registrován")
        self._tools[tool.name] = tool

    def tool(self, name: str, description: str, args_model: type[BaseModel]):
        """Dekorátor pro registraci funkce jako nástroje."""

        def decorator(func: Callable[[Any], Any]) -> Callable[[Any], Any]:
            self.register(Tool(name, description, args_model, func))
            return func

        return decorator

    # --- dotazy -------------------------------------------------------------
    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.openai_schema() for t in self._tools.values()]

    # --- spouštění ----------------------------------------------------------
    def execute(self, name: str, raw_arguments: str | dict[str, Any] | None) -> ToolResult:
        """Bezpečně spustí nástroj. Nikdy nevyhazuje výjimku."""
        start = time.perf_counter()

        def done(**kwargs: Any) -> ToolResult:
            res = ToolResult(tool_name=name, duration_ms=(time.perf_counter() - start) * 1000, **kwargs)
            if res.ok:
                logger.info("Nástroj %s OK (%.1f ms)", name, res.duration_ms)
            else:
                logger.warning("Nástroj %s CHYBA [%s]: %s", name, res.error_type, res.error)
            return res

        tool = self._tools.get(name)
        if tool is None:
            return done(
                ok=False,
                error_type="unknown_tool",
                error=f"Neznámý nástroj '{name}'. Dostupné nástroje: {', '.join(self.names)}",
                arguments=raw_arguments,
            )

        # 1) parsování JSON argumentů vytvořených LLM
        try:
            args = _parse_arguments(raw_arguments)
        except ValueError as exc:
            return done(ok=False, error_type="invalid_json", error=str(exc), arguments=raw_arguments)

        # 2) validace přes Pydantic
        try:
            validated = tool.args_model.model_validate(args)
        except ValidationError as exc:
            return done(
                ok=False,
                error_type="validation_error",
                error=_format_validation_error(exc),
                arguments=args,
            )

        logger.info("Spouštím nástroj %s s argumenty %s", name, validated.model_dump())

        # 3) samotné spuštění
        try:
            data = tool.func(validated)
        except ToolError as exc:
            return done(ok=False, error_type="tool_error", error=str(exc), arguments=args)
        except Exception as exc:  # noqa: BLE001 – chceme zachytit cokoli
            logger.exception("Neočekávaná chyba v nástroji %s", name)
            return done(
                ok=False,
                error_type="internal_error",
                error=f"{type(exc).__name__}: {exc}",
                arguments=args,
            )

        # 4) výsledek se posílá modelu jako JSON – ověříme, že jde serializovat
        try:
            json.dumps(data, ensure_ascii=False, default=str, allow_nan=False)
        except (TypeError, ValueError) as exc:
            return done(
                ok=False,
                error_type="internal_error",
                error=f"Výsledek nástroje nelze převést do JSON: {exc}",
                arguments=args,
            )
        return done(ok=True, data=data, arguments=args)


# --- pomocné funkce -----------------------------------------------------------

def _parse_arguments(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Argumenty nejsou validní JSON: {exc.msg} (pozice {exc.pos})") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Argumenty musí být JSON objekt")
    return parsed


def _format_validation_error(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(root)"
        parts.append(f"{loc}: {err['msg']}")
    return "Neplatné argumenty – " + "; ".join(parts)


def _clean_schema(schema: Any) -> Any:
    """Odstraní z Pydantic schématu nadbytečné klíče `title` (šetří tokeny)."""
    if isinstance(schema, dict):
        return {
            k: _clean_schema(v)
            for k, v in schema.items()
            if not (k == "title" and isinstance(v, str))
        }
    if isinstance(schema, list):
        return [_clean_schema(v) for v in schema]
    return schema
