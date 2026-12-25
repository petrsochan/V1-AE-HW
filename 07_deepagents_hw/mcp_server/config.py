"""Nastavení MCP serveru - vše z proměnných prostředí (.env lokálně, ConfigMap + Secret v k8s).

Žádný klíč ani heslo tu není. Heslo k databázi nečteme z URL, ale z PGPASSWORD,
kterou psycopg (libpq) použije sám.

Embeddingy pro RAG (EMBEDDING_PROVIDER, výchozí podle LLM_PROVIDER):
    openai   text-embedding-3-small   OPENAI_API_KEY
    litellm  tei-nomic-embed          LITELLM_BASE_URL, LITELLM_API_KEY
    flm      embed-gemma:300m         FLM_BASE_URL (flm serve <model> --embed 1)
    none     bez embeddingů - jen fulltext
Anthropic embeddingy nenabízí, proto LLM_PROVIDER=anthropic bere výchozí embeddingy z FLM.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env")  # lokálně .env v kořeni projektu; v kontejneru žádný není

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://repairs@localhost:5434/repairs")
DATA_DIR = Path(os.environ.get("DATA_DIR", HERE.parent / "data"))
DOCS_DIR = Path(os.environ.get("DOCS_DIR", HERE.parent / "docs"))

_llm_provider = os.environ.get("LLM_PROVIDER", "openai").lower()
# "or", ne výchozí hodnota get(): ConfigMap v k8s posílá nevyplněné nastavení jako prázdný řetězec
EMBEDDING_PROVIDER = (os.environ.get("EMBEDDING_PROVIDER")
                      or ("flm" if _llm_provider == "anthropic" else _llm_provider)).lower()

_ENDPOINTS = {  # provider -> (base url, api key, výchozí model)
    "openai": (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1",
               os.environ.get("OPENAI_API_KEY", ""), "text-embedding-3-small"),
    "litellm": (os.environ.get("LITELLM_BASE_URL", "http://localhost:24000/v1"),
                os.environ.get("LITELLM_API_KEY", "sk-litellm-master"), "tei-nomic-embed"),
    "flm": (os.environ.get("FLM_BASE_URL", "http://localhost:13305/v1"),
            os.environ.get("FLM_API_KEY", "flm"), "embed-gemma:300m"),
    "none": ("", "", "none"),
}
if EMBEDDING_PROVIDER not in _ENDPOINTS:
    raise ValueError(f"EMBEDDING_PROVIDER={EMBEDDING_PROVIDER!r} - use one of {sorted(_ENDPOINTS)}")
EMBEDDING_BASE_URL, EMBEDDING_API_KEY, _default_model = _ENDPOINTS[EMBEDDING_PROVIDER]
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL") or _default_model
