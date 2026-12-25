"""SQLite databáze závad: vytvoření z testovacích dat a dotazy pro MCP nástroje.

Funkce jsou čisté (dostanou cestu k DB), takže je testy volají bez MCP serveru.
Spuštění `python -m mcp_server.db` databázi znovu vytvoří z `data/seed/*.json`.
"""

import json
from contextlib import closing
import sqlite3
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = ROOT / "data" / "seed"
DEFAULT_DB = ROOT / "data" / "repairs.db"

SCHEMA = """
CREATE TABLE buildings (id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL);
CREATE TABLE units (
    id TEXT PRIMARY KEY, building_id TEXT NOT NULL REFERENCES buildings(id),
    number TEXT NOT NULL, floor INTEGER, area_m2 REAL
);
CREATE TABLE tenants (
    id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES units(id),
    name TEXT NOT NULL, phone TEXT, email TEXT
);
CREATE TABLE repairs (
    ticket_id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES units(id),
    reported_at TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL,
    status TEXT NOT NULL, technician TEXT, scheduled_for TEXT, payer TEXT,
    cost_czk INTEGER, note TEXT
);
"""

STATUSES = ("nahlášeno", "čeká na schválení", "objednáno", "v řešení", "vyřešeno", "zamítnuto")


class DatabaseUnavailable(RuntimeError):
    """Soubor databáze chybí nebo je poškozený."""


def seed(db_path: Path = DEFAULT_DB, seed_dir: Path = SEED_DIR) -> Path:
    """Smaže a znovu vytvoří databázi z JSON souborů v `seed_dir`."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)

    def load(name: str) -> list[dict]:
        return json.loads((seed_dir / f"{name}.json").read_text(encoding="utf-8"))

    with closing(sqlite3.connect(db_path)) as con, con:
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO buildings VALUES (:id, :name, :address)", load("buildings"))
        con.executemany("INSERT INTO units VALUES (:id, :building_id, :number, :floor, :area_m2)", load("units"))
        con.executemany("INSERT INTO tenants VALUES (:id, :unit_id, :name, :phone, :email)", load("tenants"))
        con.executemany(
            "INSERT INTO repairs VALUES (:ticket_id, :unit_id, :reported_at, :category, :description,"
            " :status, :technician, :scheduled_for, :payer, :cost_czk, :note)",
            load("repairs"),
        )
    return db_path


def connect(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise DatabaseUnavailable(f"Databáze {db_path.name} neexistuje. Spusťte `uv run python -m mcp_server.db`.")
    try:
        # mode=ro: MCP nástroje jen čtou, zápis by selhal i při chybě v kódu
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        con.execute("SELECT 1 FROM repairs LIMIT 1")
        return con
    except sqlite3.Error as error:
        raise DatabaseUnavailable(f"Databáze {db_path.name} je nečitelná ({error}).") from error


def _fold(text: str) -> str:
    """Malá písmena bez diakritiky: 'Dvořáková' -> 'dvorakova'."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip()


_TENANT_SQL = """
SELECT t.id AS tenant_id, t.name, t.phone, t.email, u.id AS unit_id, u.number AS unit_number,
       u.floor, u.area_m2, b.name AS building, b.address
FROM tenants t JOIN units u ON u.id = t.unit_id JOIN buildings b ON b.id = u.building_id
"""


def find_tenant(db_path: Path, query: str) -> dict:
    """Najde nájemníka podle části jména, ID nájemníka (T-1001) nebo bytu (A-2, 102)."""
    needle = _fold(query)
    if not needle:
        return {"found": False, "query": query, "tenants": [], "message": "Prázdný dotaz."}
    with closing(connect(db_path)) as con:
        rows = [dict(r) for r in con.execute(_TENANT_SQL + " ORDER BY t.id")]
    hits = [
        r for r in rows
        if needle in _fold(r["name"]) or needle in (_fold(r["tenant_id"]), _fold(r["unit_id"]), _fold(r["unit_number"]))
    ]
    if not hits:
        return {"found": False, "query": query, "tenants": [], "message": f"Nájemník ani byt '{query}' v evidenci není."}
    return {"found": True, "query": query, "tenants": hits[:5]}


def get_repair(db_path: Path, ticket_id: str) -> dict:
    """Vrátí jednu závadu podle čísla (Z-101)."""
    ticket = ticket_id.strip().upper()
    with closing(connect(db_path)) as con:
        row = con.execute(
            "SELECT r.*, t.name AS tenant_name FROM repairs r"
            " LEFT JOIN tenants t ON t.unit_id = r.unit_id WHERE r.ticket_id = ?",
            (ticket,),
        ).fetchone()
    if row is None:
        return {"found": False, "ticket_id": ticket, "message": f"Závada {ticket} v evidenci není."}
    return {"found": True, "repair": dict(row)}


def list_repairs(db_path: Path, unit_id: str, status: str | None = None) -> dict:
    """Seznam závad bytu (A-2), volitelně jen v jednom stavu. Byt bez závad: found=True a prázdný seznam."""
    unit = unit_id.strip().upper()
    if status is not None and status not in STATUSES:
        return {"found": False, "unit_id": unit, "repairs": [],
                "message": f"Neznámý stav '{status}'. Povolené stavy: {', '.join(STATUSES)}."}
    with closing(connect(db_path)) as con:
        if con.execute("SELECT 1 FROM units WHERE id = ?", (unit,)).fetchone() is None:
            return {"found": False, "unit_id": unit, "repairs": [], "message": f"Byt {unit} v evidenci není."}
        sql = "SELECT * FROM repairs WHERE unit_id = ?"
        params: list = [unit]
        if status:
            sql += " AND status = ?"
            params.append(status)
        repairs = [dict(r) for r in con.execute(sql + " ORDER BY reported_at DESC", params)]
    return {"found": True, "unit_id": unit, "repairs": repairs,
            **({} if repairs else {"message": f"Byt {unit} nemá žádné závady" + (f" ve stavu '{status}'." if status else ".")})}


if __name__ == "__main__":
    print(f"Databáze vytvořena: {seed()}")
