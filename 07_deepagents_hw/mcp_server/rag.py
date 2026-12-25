"""RAG nad dokumenty správce: chunkování, ingest do pgvector a hybridní hledání.

Chunk = jedna sekce "##" dokumentu (dokumenty jsou krátké, sekce drží jedno téma).
Každý chunk má stabilní id "<doc_id>#<pořadí>", na které se odpověď odkazuje.

Hledání je hybridní v jednom SQL dotazu (vzor 04_RAG L12a):
- fulltext (tsvector, bez diakritiky) najde přesné výrazy: "F28", "308/2015", "1 000 Kč",
- vektor najde parafrázi: "nehřeje topení" -> "kotel nezapálí plamen",
- obě pořadí se sloučí přes reciprocal rank fusion (k = 60).
Když služba pro embeddingy neodpovídá, hledání spadne jen na fulltext a řekne to (mode).
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

import config
from embeddings import EmbeddingError, embed, to_pg

RRF_K = 60
DEPTH = 20  # kolik kandidátů bere každá polovina před sloučením


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    doc_title: str
    section: str
    ordinal: int
    text: str

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(f"{self.doc_title}|{self.section}|{self.text}".encode()).hexdigest()[:16]

    @property
    def embed_text(self) -> str:
        # titulek dokumentu a sekce jdou do embeddingu: "§ 5" sám o sobě nic neříká
        return f"[{self.doc_title} – {self.section}]\n{self.text}"


def split_document(path: Path) -> list[Chunk]:
    doc_id = path.stem
    text = path.read_text(encoding="utf-8")
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else doc_id
    parts = re.split(r"^## ", text, flags=re.M)
    chunks = []
    intro = re.sub(r"^# .+$", "", parts[0], flags=re.M).strip()
    if intro:
        chunks.append(Chunk(f"{doc_id}#00", doc_id, title, "Úvod", 0, intro))
    for ordinal, part in enumerate(parts[1:], start=1):
        section, _, body = part.partition("\n")
        chunks.append(Chunk(f"{doc_id}#{ordinal:02d}", doc_id, title, section.strip(), ordinal, body.strip()))
    return chunks


def load_corpus(docs_dir: Path = config.DOCS_DIR) -> list[Chunk]:
    return [chunk for path in sorted(docs_dir.glob("*.md")) for chunk in split_document(path)]


def ingest(conn: psycopg.Connection, docs_dir: Path = config.DOCS_DIR) -> dict:
    """Uloží chunky. Přepočítá embedding jen u chunku, který se změnil nebo má jiný model.

    Idempotentní: druhé spuštění nic nezmění a nevolá službu pro embeddingy."""
    chunks = load_corpus(docs_dir)
    cur = conn.cursor(row_factory=dict_row)  # stejné chování pro seed (tuple) i server (dict_row)
    existing = {r["chunk_id"]: (r["content_hash"], r["embedding_model"]) for r in cur.execute(
        "SELECT chunk_id, content_hash, embedding_model FROM doc_chunks WHERE embedding IS NOT NULL")}
    stale = [c for c in chunks if existing.get(c.chunk_id) != (c.content_hash, config.EMBEDDING_MODEL)]
    warning = None
    try:
        vectors: list = embed([c.embed_text for c in stale]) if stale else []
        model = config.EMBEDDING_MODEL
    except EmbeddingError as error:
        # bez embeddingů uložíme aspoň text: fulltext funguje, příští seed vektory doplní
        vectors, model, warning = [None] * len(stale), None, str(error)
    for chunk, vector in zip(stale, vectors):
        conn.execute(
            """INSERT INTO doc_chunks (chunk_id, doc_id, doc_title, section, ordinal, text, content_hash,
                                       embedding, embedding_model)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s)
               ON CONFLICT (chunk_id) DO UPDATE SET
                   doc_id = EXCLUDED.doc_id, doc_title = EXCLUDED.doc_title, section = EXCLUDED.section,
                   ordinal = EXCLUDED.ordinal, text = EXCLUDED.text, content_hash = EXCLUDED.content_hash,
                   embedding = EXCLUDED.embedding, embedding_model = EXCLUDED.embedding_model""",
            (chunk.chunk_id, chunk.doc_id, chunk.doc_title, chunk.section, chunk.ordinal, chunk.text,
             chunk.content_hash, to_pg(vector) if vector else None, model),
        )
    # chunk, který z dokumentů zmizel, nesmí zůstat ve výsledcích hledání
    ids = [c.chunk_id for c in chunks]
    removed = conn.execute("DELETE FROM doc_chunks WHERE NOT (chunk_id = ANY(%s))", (ids,)).rowcount
    result = {"documents": len({c.doc_id for c in chunks}), "chunks": len(chunks),
              "embedded": 0 if warning else len(stale), "removed": removed, "model": config.EMBEDDING_MODEL}
    if warning:
        result["warning"] = f"chunks stored WITHOUT embeddings (fulltext only): {warning}"
    return result


def or_query(query: str) -> str:
    """Slova dotazu spojená OR - websearch_to_tsquery by vyžadoval všechna slova najednou."""
    words = re.findall(r"[\wÀ-ž]+", query.lower())
    words = [w for w in words if len(w) > 2 or w.isdigit() or re.match(r"[a-z]\d+", w)]
    return " | ".join(dict.fromkeys(words)) or "x"


HYBRID_SQL = """
WITH lexical AS (
    SELECT chunk_id, row_number() OVER (ORDER BY ts_rank(tsv, q) DESC, chunk_id) AS rank
    FROM doc_chunks, to_tsquery('simple', unaccent_simple(%(terms)s)) AS q
    WHERE tsv @@ q AND (%(doc_ids)s::text[] IS NULL OR doc_id = ANY(%(doc_ids)s))
    ORDER BY rank LIMIT %(depth)s
),
semantic AS (
    SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(vector)s::vector, chunk_id) AS rank
    FROM doc_chunks
    WHERE %(vector)s::text IS NOT NULL AND embedding_model = %(model)s
      AND (%(doc_ids)s::text[] IS NULL OR doc_id = ANY(%(doc_ids)s))
    ORDER BY rank LIMIT %(depth)s
)
SELECT c.chunk_id, c.doc_id, c.doc_title, c.section, c.text,
       COALESCE(1.0 / (%(k)s + l.rank), 0) + COALESCE(1.0 / (%(k)s + s.rank), 0) AS score,
       l.rank AS lexical_rank, s.rank AS semantic_rank
FROM doc_chunks c
LEFT JOIN lexical l USING (chunk_id)
LEFT JOIN semantic s USING (chunk_id)
WHERE l.rank IS NOT NULL OR s.rank IS NOT NULL
ORDER BY score DESC, c.chunk_id
LIMIT %(top_k)s
"""


def search(conn: psycopg.Connection, query: str, top_k: int = 5, doc_ids: list[str] | None = None) -> dict:
    mode = "hybrid"
    try:
        vector = to_pg(embed([query], timeout=15.0)[0])
    except EmbeddingError:
        vector, mode = None, "fulltext (embedding service unavailable)"
    rows = conn.cursor(row_factory=dict_row).execute(HYBRID_SQL, {
        "terms": or_query(query), "vector": vector, "model": config.EMBEDDING_MODEL,
        "doc_ids": doc_ids or None, "depth": DEPTH, "k": RRF_K, "top_k": top_k,
    }).fetchall()
    return {"mode": mode, "results": [
        {"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "document": r["doc_title"], "section": r["section"],
         "text": r["text"], "score": round(float(r["score"]), 4)} for r in rows]}
