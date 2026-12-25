"""Embeddingy přes OpenAI-kompatibilní /v1/embeddings (OpenAI, LiteLLM gateway nebo FastFlowLM).

Prostý httpx místo SDK: jedno volání, jasný timeout, žádné skryté opakování.
"""

import math

import httpx

import config


class EmbeddingError(RuntimeError):
    """Služba pro embeddingy není dostupná nebo odpověděla chybou."""


def embed(texts: list[str], timeout: float = 30.0) -> list[list[float]]:
    if not texts:
        return []
    if config.EMBEDDING_PROVIDER == "none":
        raise EmbeddingError("embeddings disabled (EMBEDDING_PROVIDER=none)")
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 64):  # dávky po 64, ať request není obří
        batch = texts[start:start + 64]
        try:
            response = httpx.post(
                f"{config.EMBEDDING_BASE_URL.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {config.EMBEDDING_API_KEY}"},
                json={"model": config.EMBEDDING_MODEL, "input": batch},
                timeout=timeout,
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise EmbeddingError(f"embedding service failed: {type(error).__name__}: {error}") from error
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors.extend(normalize(item["embedding"]) for item in data)
    return vectors


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def to_pg(vector: list[float]) -> str:
    """pgvector přijme text '[0.1,0.2,...]' a ::vector ho převede."""
    return "[" + ",".join(f"{x:.7f}" for x in vector) + "]"
