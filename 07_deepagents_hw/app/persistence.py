"""Stav aplikace v Postgresu - přežije restart podu i běh ve více replikách.

- checkpointy LangGraph (AsyncPostgresSaver): celé hlášení včetně čekání na správce,
- reports: přehled hlášení pro správce (stav, cena, plátce),
- report_lock: advisory lock - jedno hlášení zpracovává v jednu chvíli jen jeden pod.

Heslo není v DATABASE_URL: libpq ho čte z PGPASSWORD (lokálně .env, v k8s Secret).
"""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
if sys.platform == "win32":  # async psycopg neumí Windows ProactorEventLoop (v kontejneru je Linux)
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://repairs@localhost:5434/repairs")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    report_id     TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'new',
    summary       TEXT,
    estimated_czk INT,
    payer         TEXT,
    work_order_id INT,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class Store:
    def __init__(self, pool: AsyncConnectionPool, saver: AsyncPostgresSaver):
        self.pool = pool
        self.saver = saver

    async def create_report(self, report_id: str, tenant_id: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("INSERT INTO reports (report_id, tenant_id) VALUES (%s, %s) "
                               "ON CONFLICT (report_id) DO NOTHING", (report_id, tenant_id))

    async def get_report(self, report_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT * FROM reports WHERE report_id = %s", (report_id,))
            return await cur.fetchone()

    async def list_reports(self, tenant_id: str | None = None, status: str | None = None) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """SELECT * FROM reports WHERE (%(t)s::text IS NULL OR tenant_id = %(t)s)
                   AND (%(s)s::text IS NULL OR status = %(s)s) ORDER BY created_at DESC LIMIT 100""",
                {"t": tenant_id, "s": status})
            return await cur.fetchall()

    async def update_report(self, report_id: str, **fields) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = %({k})s" for k in fields)
        async with self.pool.connection() as conn:
            await conn.execute(f"UPDATE reports SET {sets}, updated_at = now() WHERE report_id = %(report_id)s",
                               {**fields, "report_id": report_id})

    @asynccontextmanager
    async def report_lock(self, report_id: str):
        """Session advisory lock na vlastním spojení. Druhý pod / druhý request dostane False."""
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS got", (report_id,))
            got = (await cur.fetchone())["got"]
            try:
                yield got
            finally:
                if got:
                    await conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (report_id,))

    async def tenants(self) -> list[dict]:
        """Seznam nájemníků pro demo "přihlášení" ve webu (čte doménovou tabulku jen pro UI)."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT t.id, t.name, t.unit_id, b.name AS building FROM tenants t "
                "JOIN units u ON u.id = t.unit_id JOIN buildings b ON b.id = u.building_id ORDER BY t.id")
            return await cur.fetchall()


@asynccontextmanager
async def open_store():
    for attempt in range(30):  # v k8s může backend nastartovat dřív než Postgres
        pool = AsyncConnectionPool(DATABASE_URL, min_size=2, max_size=10, open=False,
                                   kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        try:
            await pool.open(wait=True, timeout=5)
            break
        except Exception:
            await pool.close()  # zavřený pool nejde znovu otevřít - příště nový
            if attempt == 29:
                raise
            await asyncio.sleep(2)
    try:
        saver = AsyncPostgresSaver(pool)
        async with pool.connection() as conn:
            # dvě repliky startují naráz - tabulky zakládá vždy jen jedna
            await conn.execute("SELECT pg_advisory_lock(42424242)")
            try:
                await saver.setup()
                await conn.execute(SCHEMA, prepare=False)
            finally:
                await conn.execute("SELECT pg_advisory_unlock(42424242)")
        yield Store(pool, saver)
    finally:
        await pool.close()
