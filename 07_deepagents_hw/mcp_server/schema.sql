-- Doménová data správcovské firmy + RAG chunky. Idempotentní: seed.py to pouští při každém startu.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- fulltext bez diakritiky ("kotel" najde i "kotél"); unaccent() sám není IMMUTABLE,
-- generovaný sloupec ale IMMUTABLE funkci potřebuje
CREATE OR REPLACE FUNCTION unaccent_simple(text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
    AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, lower($1)) $$;

CREATE TABLE IF NOT EXISTS buildings (
    id          TEXT PRIMARY KEY,               -- "A", "B"
    name        TEXT NOT NULL,
    address     TEXT NOT NULL,
    heating     TEXT NOT NULL,                  -- "etazovy plynovy kotel" | "centralni"
    lease_doc   TEXT NOT NULL                   -- doc_id nájemní smlouvy v doc_chunks
);

CREATE TABLE IF NOT EXISTS units (
    id          TEXT PRIMARY KEY,               -- "A-2"
    building_id TEXT NOT NULL REFERENCES buildings(id),
    number      TEXT NOT NULL,
    floor       INT  NOT NULL,
    area_m2     NUMERIC(6,1) NOT NULL,
    appliances  TEXT[] NOT NULL DEFAULT '{}'    -- vybavení od pronajímatele
);

CREATE TABLE IF NOT EXISTS tenants (
    id          TEXT PRIMARY KEY,               -- "T-1002"
    unit_id     TEXT NOT NULL REFERENCES units(id),
    name        TEXT NOT NULL,
    phone       TEXT NOT NULL,
    email       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS craftsmen (
    id              INT PRIMARY KEY,
    name            TEXT NOT NULL,
    trade           TEXT NOT NULL CHECK (trade IN ('instalater', 'elektrikar', 'topenar', 'udrzbar')),
    phone           TEXT NOT NULL,
    call_out_czk    INT  NOT NULL,              -- výjezd
    hourly_czk      INT  NOT NULL,              -- hodinová sazba
    rating          NUMERIC(2,1) NOT NULL,
    buildings       TEXT[] NOT NULL,            -- které domy obsluhuje
    calendar_online BOOLEAN NOT NULL DEFAULT TRUE  -- FALSE = jeho kalendář (externí API) neodpovídá
);

CREATE TABLE IF NOT EXISTS price_list (
    code        TEXT PRIMARY KEY,               -- "INST-TESNENI"
    trade       TEXT NOT NULL,
    title       TEXT NOT NULL,
    price_czk   INT  NOT NULL                   -- materiál + úkon, bez výjezdu a hodin navíc
);

CREATE TABLE IF NOT EXISTS work_orders (
    id              SERIAL PRIMARY KEY,
    report_id       TEXT NOT NULL UNIQUE,       -- jedno hlášení = nejvýš jedna zakázka (idempotence)
    unit_id         TEXT NOT NULL REFERENCES units(id),
    tenant_id       TEXT NOT NULL REFERENCES tenants(id),
    trade           TEXT NOT NULL,
    craftsman_id    INT  NOT NULL REFERENCES craftsmen(id),
    description     TEXT NOT NULL,
    price_codes     TEXT[] NOT NULL,
    estimated_czk   INT  NOT NULL,
    payer           TEXT NOT NULL CHECK (payer IN ('tenant', 'landlord')),
    approved_by     TEXT,                       -- správce, pokud byla nutné schválení
    status          TEXT NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'scheduled', 'done', 'cancelled')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS slots (
    id              SERIAL PRIMARY KEY,
    craftsman_id    INT NOT NULL REFERENCES craftsmen(id),
    starts_at       TIMESTAMPTZ NOT NULL,
    work_order_id   INT UNIQUE REFERENCES work_orders(id),  -- NULL = volno; jedna zakázka = jeden termín
    UNIQUE (craftsman_id, starts_at)
);

CREATE TABLE IF NOT EXISTS fault_history (
    id              SERIAL PRIMARY KEY,
    unit_id         TEXT NOT NULL REFERENCES units(id),
    happened_on     DATE NOT NULL,
    trade           TEXT NOT NULL,
    description     TEXT NOT NULL,
    cost_czk        INT  NOT NULL,
    payer           TEXT NOT NULL CHECK (payer IN ('tenant', 'landlord'))
);
-- klíč seedu: datum je relativní k dnešku (seed.py), proto v klíči není - jinak by
-- seed spuštěný jiný den založil historii znovu
CREATE UNIQUE INDEX IF NOT EXISTS fault_history_seed_key ON fault_history (unit_id, description);

-- RAG: dokumenty rozdělené podle nadpisů "##". Bez HNSW indexu: při ~50 chunkách
-- je sekvenční průchod rychlejší a sloupec tak nemusí mít pevnou dimenzi
-- (OpenAI 1536 i nomic 768). embedding_model hlídá, že dotaz a chunky mají stejný model.
CREATE TABLE IF NOT EXISTS doc_chunks (
    chunk_id        TEXT PRIMARY KEY,           -- "nv-308-2015#03"
    doc_id          TEXT NOT NULL,
    doc_title       TEXT NOT NULL,
    section         TEXT NOT NULL,
    ordinal         INT  NOT NULL,
    text            TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    embedding       vector,
    embedding_model TEXT,
    tsv             TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', unaccent_simple(doc_title || ' ' || section || ' ' || text))) STORED
);
