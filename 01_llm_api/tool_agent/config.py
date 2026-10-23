"""Konfigurace aplikace – vše se načítá z proměnných prostředí / souboru .env.

API klíč NIKDY není ve zdrojovém kódu.

Podporovaní poskytovatelé (LLM_PROVIDER):
  * openai    – OpenAI API nebo jiné OpenAI‑kompatibilní API (OPENAI_BASE_URL)
  * flm       – lokální FastFlowLM server na AMD Ryzen AI NPU (OpenAI‑kompatibilní, bez klíče)
  * ollama    – lokální Ollama server (OpenAI‑kompatibilní endpoint /v1, bez klíče)
  * anthropic – nativní Claude API (Anthropic SDK)
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

PROVIDERS = ("openai", "flm", "ollama", "anthropic")

DEFAULT_MODELS = {
    "openai": "gpt-4.1-mini",
    "flm": "qwen3:4b",
    "ollama": "qwen3:4b",
    "anthropic": "claude-sonnet-5-5",
}
DEFAULT_FLM_URL = "http://127.0.0.1:52625/v1"
DEFAULT_OLLAMA_URL = "http://localhost:11434/v1"


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    provider: str
    api_key: str
    model: str
    base_url: str | None
    temperature: float | None  # None = neposílat (u Claude 5 je jiná hodnota než 1 chyba)
    max_tokens: int
    max_iterations: int
    parallel_tools: bool


def _bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "ano"}


def _opt_float(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise ConfigError(f"LLM_TEMPERATURE musí být číslo, ne '{value}'") from exc


def _pos_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} musí být celé číslo, ne '{raw}'") from None
    if value < 1:
        raise ConfigError(f"{name} musí být alespoň 1, ne {value}")
    return value


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(
            f"Chybí {name}. Zkopíruj .env.example do .env a doplň svůj klíč, nebo nastav proměnnou prostředí."
        )
    return value


def load_settings(provider: str | None = None, model: str | None = None) -> Settings:
    load_dotenv()  # načte .env z aktuálního adresáře (pokud existuje)
    provider = (provider or os.getenv("LLM_PROVIDER", "openai")).strip().lower()
    if provider not in PROVIDERS:
        raise ConfigError(f"Neznámý LLM_PROVIDER '{provider}'. Povolené: {', '.join(PROVIDERS)}")

    if provider == "openai":
        api_key = _require("OPENAI_API_KEY")
        base_url = os.getenv("OPENAI_BASE_URL") or None
        provider_model = os.getenv("OPENAI_MODEL")
    elif provider == "flm":
        api_key = os.getenv("FLM_API_KEY", "flm")  # FLM klíč nekontroluje, SDK ale nějaký vyžaduje
        base_url = os.getenv("FLM_BASE_URL") or DEFAULT_FLM_URL
        provider_model = os.getenv("FLM_MODEL")
    elif provider == "ollama":
        api_key = os.getenv("OLLAMA_API_KEY", "ollama")  # lokální Ollama klíč nekontroluje
        base_url = os.getenv("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_URL
        provider_model = os.getenv("OLLAMA_MODEL")
    else:  # anthropic
        api_key = _require("ANTHROPIC_API_KEY")
        base_url = os.getenv("ANTHROPIC_BASE_URL") or None
        provider_model = os.getenv("ANTHROPIC_MODEL")

    return Settings(
        provider=provider,
        api_key=api_key,
        model=model or os.getenv("LLM_MODEL") or provider_model or DEFAULT_MODELS[provider],
        base_url=base_url,
        temperature=_opt_float(os.getenv("LLM_TEMPERATURE")),
        max_tokens=_pos_int("LLM_MAX_TOKENS", 4096),
        max_iterations=_pos_int("MAX_TOOL_ITERATIONS", 8),
        parallel_tools=_bool(os.getenv("PARALLEL_TOOLS"), True),
    )
