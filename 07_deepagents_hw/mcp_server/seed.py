"""Vytvoří schéma, nahraje testovací data a dokumenty pro RAG. Idempotentní.

    uv run seed.py               # schéma + data + ingest dokumentů (opakovatelné bez škody)
    uv run seed.py --reset-demo  # navíc smaže zakázky a uvolní termíny (čisté demo / testy)

V Kubernetes ho spouští Job (k8s/seed-job.yaml) - jednorázová práce, která skončí.
Druhé spuštění nic nezdvojí: CREATE ... IF NOT EXISTS, INSERT ... ON CONFLICT DO NOTHING,
ingest přepočítá embedding jen u změněného chunku. Advisory lock brání dvěma seedům naráz.
"""

import json
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

import config
import rag

TZ = ZoneInfo("Europe/Prague")
SLOT_HOURS = (8, 10, 13, 16)  # domovní řád: řemeslníci v pracovní dny 8-18
SLOT_DAYS = 14
LOCK_ID = 308_2015


def load(name: str) -> list[dict]:
    return json.loads((config.DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def connect(retries: int = 30) -> psycopg.Connection:
    for attempt in range(retries):  # v k8s může Job startovat dřív než Postgres
        try:
            return psycopg.connect(config.DATABASE_URL, autocommit=True)
        except psycopg.OperationalError as error:
            if attempt == retries - 1:
                raise
            print(f"waiting for database ({error.__class__.__name__}) ...", flush=True)
            time.sleep(2)
    raise RuntimeError("unreachable")


def seed_data(conn: psycopg.Connection) -> dict:
    counts = {}
    with conn.transaction():
        for b in load("buildings"):
            conn.execute("INSERT INTO buildings VALUES (%(id)s, %(name)s, %(address)s, %(heating)s, %(lease_doc)s) "
                         "ON CONFLICT (id) DO NOTHING", b)
        for u in load("units"):
            conn.execute("INSERT INTO units VALUES (%(id)s, %(building_id)s, %(number)s, %(floor)s, %(area_m2)s, "
                         "%(appliances)s) ON CONFLICT (id) DO NOTHING", u)
        for t in load("tenants"):
            conn.execute("INSERT INTO tenants VALUES (%(id)s, %(unit_id)s, %(name)s, %(phone)s, %(email)s) "
                         "ON CONFLICT (id) DO NOTHING", t)
        for c in load("craftsmen"):
            conn.execute("INSERT INTO craftsmen VALUES (%(id)s, %(name)s, %(trade)s, %(phone)s, %(call_out_czk)s, "
                         "%(hourly_czk)s, %(rating)s, %(buildings)s, %(calendar_online)s) "
                         "ON CONFLICT (id) DO NOTHING", c)
        for p in load("price_list"):
            conn.execute("INSERT INTO price_list VALUES (%(code)s, %(trade)s, %(title)s, %(price_czk)s) "
                         "ON CONFLICT (code) DO NOTHING", p)
        today = date.today()
        for h in load("fault_history"):
            # datum je relativní (days_ago): opakovaný seed jiný den jen posune datum, nezaloží řádek znovu
            conn.execute("INSERT INTO fault_history (unit_id, happened_on, trade, description, cost_czk, payer) "
                         "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (unit_id, description) "
                         "DO UPDATE SET happened_on = EXCLUDED.happened_on",
                         (h["unit_id"], today - timedelta(days=h["days_ago"]), h["trade"], h["description"],
                          h["cost_czk"], h["payer"]))
        counts["slots_added"] = seed_slots(conn, [c["id"] for c in load("craftsmen")])
    for table in ("buildings", "units", "tenants", "craftsmen", "price_list", "fault_history", "slots", "work_orders"):
        counts[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return counts


def seed_slots(conn: psycopg.Connection, craftsman_ids: list[int]) -> int:
    """Volné termíny na příštích 14 dní (pracovní dny). Část termínů "chybí" = už obsazené jinou prací."""
    added = 0
    start = date.today() + timedelta(days=1)
    for offset in range(SLOT_DAYS):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        for craftsman_id in craftsman_ids:
            for hour in SLOT_HOURS:
                if (day.toordinal() + craftsman_id + hour) % 3 == 0:
                    continue  # deterministicky obsazeno
                starts_at = datetime(day.year, day.month, day.day, hour, tzinfo=TZ)
                added += conn.execute("INSERT INTO slots (craftsman_id, starts_at) VALUES (%s, %s) "
                                      "ON CONFLICT DO NOTHING", (craftsman_id, starts_at)).rowcount
    return added


def migrate(conn: psycopg.Connection) -> None:
    """Databáze ze starší verze schématu: historie měla klíč i s datem a seed jiný den ji zdvojil."""
    with conn.transaction():
        if conn.execute("SELECT to_regclass('fault_history')").fetchone()[0] is None:
            return
        conn.execute("DELETE FROM fault_history a USING fault_history b "
                     "WHERE a.unit_id = b.unit_id AND a.description = b.description AND a.id < b.id")
        conn.execute("ALTER TABLE fault_history DROP CONSTRAINT IF EXISTS "
                     "fault_history_unit_id_happened_on_description_key")


def reset_demo(conn: psycopg.Connection) -> None:
    with conn.transaction():
        conn.execute("UPDATE slots SET work_order_id = NULL WHERE work_order_id IS NOT NULL")
        conn.execute("DELETE FROM work_orders")


def main() -> None:
    conn = connect()
    conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
    try:
        migrate(conn)
        conn.execute((config.HERE / "schema.sql").read_text(encoding="utf-8"))
        if "--reset-demo" in sys.argv:
            reset_demo(conn)
            print("demo reset: work orders deleted, slots freed")
        print("data:", json.dumps(seed_data(conn), ensure_ascii=False))
        with conn.transaction():
            print("rag:", json.dumps(rag.ingest(conn), ensure_ascii=False))
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
        conn.close()


if __name__ == "__main__":
    main()
