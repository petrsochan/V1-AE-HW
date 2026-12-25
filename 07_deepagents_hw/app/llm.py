"""Model pro agenty - přepínatelný přes LLM_PROVIDER.

    LLM_PROVIDER   model (LLM_MODEL)            připojení
    openai         gpt-5.4-mini                 OPENAI_API_KEY
    anthropic      claude-opus-5-5              ANTHROPIC_API_KEY (oficiální SDK přes langchain-anthropic)
    litellm        unsloth-gemma4-26b           LITELLM_BASE_URL (:24000), LITELLM_API_KEY - AI gateway z lekce 7
    flm            gemma4-it:12b                FLM_BASE_URL (:13305) - FastFlowLM, lokální model na NPU

openai/litellm/flm mají OpenAI-kompatibilní API (jeden ChatOpenAI s jinou adresou),
anthropic má vlastního klienta. Rozdíl, na kterém záleží:
- Claude Opus 5.5 nepřijímá vynucené volání nástroje (tool_choice "any"/"tool" = HTTP 400).
  Strukturovaný výstup proto u Anthropicu jde přes nativní structured outputs
  (ProviderStrategy / method="json_schema"), u ostatních přes nástroj (ToolStrategy).
Timeout + max_retries: výpadek modelu má skončit chybou (a ruční frontou), ne viset.
"""

import os
from functools import cache
from pathlib import Path

from dotenv import load_dotenv
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

PROVIDER = os.environ.get("LLM_PROVIDER", "openai").lower()
DEFAULT_MODELS = {
    "openai": "gpt-5.4-mini",
    "anthropic": "claude-opus-5-5",
    "litellm": "unsloth-gemma4-26b",
    "flm": "gemma4-it:12b",
}
if PROVIDER not in DEFAULT_MODELS:
    raise ValueError(f"LLM_PROVIDER={PROVIDER!r} - use one of {sorted(DEFAULT_MODELS)}")


def model_name() -> str:
    return os.environ.get("LLM_MODEL") or DEFAULT_MODELS[PROVIDER]


@cache
def get_llm():
    if PROVIDER == "anthropic":
        from langchain_anthropic import ChatAnthropic

        fallbacks = os.environ.get("ANTHROPIC_FALLBACKS", "default")
        return ChatAnthropic(
            model=model_name(),
            api_key=os.environ.get("ANTHROPIC_API_KEY"),
            max_tokens=16000,
            timeout=120,
            max_retries=2,
            # odmítnutí bezpečnostním klasifikátorem -> server zkusí náhradní model ve stejném volání
            **({"betas": ["server-side-fallback-2026-07-01"], "model_kwargs": {"fallbacks": fallbacks}}
               if fallbacks else {}),
        )

    from langchain_openai import ChatOpenAI

    if PROVIDER == "litellm":
        return ChatOpenAI(model=model_name(), temperature=0, max_tokens=8192, timeout=180, max_retries=1,
                          base_url=os.environ.get("LITELLM_BASE_URL", "http://localhost:24000/v1"),
                          api_key=os.environ.get("LITELLM_API_KEY", "sk-litellm-master"))
    if PROVIDER == "flm":
        # NPU model je pomalejší (desítky sekund na volání) - delší timeout
        return ChatOpenAI(model=model_name(), temperature=0, max_tokens=2048, timeout=600, max_retries=0,
                          base_url=os.environ.get("FLM_BASE_URL", "http://localhost:13305/v1"),
                          api_key=os.environ.get("FLM_API_KEY", "flm"))
    return ChatOpenAI(model=model_name(), timeout=90, max_retries=1,
                      api_key=os.environ.get("OPENAI_API_KEY"),
                      base_url=os.environ.get("OPENAI_BASE_URL") or None)


def structured(schema: type):
    """Model, který vrací instanci Pydantic schématu (jedno volání, bez nástrojů)."""
    method = "json_schema" if PROVIDER == "anthropic" else "function_calling"
    return get_llm().with_structured_output(schema, method=method)


def response_format(schema: type):
    """response_format pro create_agent: agent volá nástroje a na konci vrátí schéma."""
    return ProviderStrategy(schema) if PROVIDER == "anthropic" else ToolStrategy(schema)


def describe() -> str:
    return f"{PROVIDER}:{model_name()}"
