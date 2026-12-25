"""MCP server `repair-desk`: evidence závad v nájemních bytech (SQLite, jen čtení).

Spuštění: `uv run python -m mcp_server` -> streamable HTTP na http://127.0.0.1:8765/mcp
(adresu čte Claude Code z `.mcp.json`). Chybějící databázi server při startu vytvoří
z `data/seed/`.
"""

import logging
import os
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from mcp_server import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("repair-desk")

load_dotenv(db.ROOT / ".env")  # MCP_PORT, MCP_HOST, REPAIRS_DB; proměnné z prostředí mají přednost

DB_PATH = Path(os.environ.get("REPAIRS_DB", db.DEFAULT_DB))
HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8765"))

Status = Literal["nahlášeno", "čeká na schválení", "objednáno", "v řešení", "vyřešeno", "zamítnuto"]

mcp = FastMCP(
    name="repair-desk",
    instructions=(
        "Evidence závad v nájemních bytech správcovské firmy Domovník s.r.o. (domy A – Korunní, "
        "B – Táborská). Nástroje jen čtou. Když nástroj vrátí found=false, záznam neexistuje: "
        "řekni to uživateli a nic si nedomýšlej."
    ),
    mask_error_details=True,  # neočekávaná výjimka nevynese detaily; ToolError projde vždy
)


def _call(fn, *args):
    try:
        return fn(DB_PATH, *args)
    except db.DatabaseUnavailable as error:
        log.error("DB nedostupná: %s", error)
        raise ToolError(f"Evidence závad je nedostupná: {error}") from error


@mcp.tool(annotations={"readOnlyHint": True})
def find_tenant(
    query: Annotated[str, Field(description="Část jména nájemníka, ID nájemníka (T-1001) nebo byt (A-2, 102)")],
) -> dict:
    """Najde nájemníka a jeho byt. Vrací nejvýše 5 shod; found=false = nikdo takový v evidenci není."""
    return _call(db.find_tenant, query)


@mcp.tool(annotations={"readOnlyHint": True})
def get_repair(
    ticket_id: Annotated[str, Field(description="Číslo závady ve tvaru Z-101")],
) -> dict:
    """Vrátí stav jedné závady: popis, stav, řemeslník, termín, kdo platí, cena, poznámka."""
    return _call(db.get_repair, ticket_id)


@mcp.tool(annotations={"readOnlyHint": True})
def list_repairs(
    unit_id: Annotated[str, Field(description="ID bytu ve tvaru A-2 nebo B-3 (zjistíš přes find_tenant); společné prostory domu: A-SPOL nebo B-SPOL")],
    status: Annotated[Status | None, Field(description="Volitelně jen závady v tomto stavu")] = None,
) -> dict:
    """Seznam závad bytu od nejnovější. found=false = byt neexistuje; prázdný seznam = byt existuje, ale nemá závady."""
    return _call(db.list_repairs, unit_id, status)


def main() -> None:
    if not DB_PATH.is_file():
        log.info("Databáze %s chybí, vytvářím ji z testovacích dat.", DB_PATH)
        db.seed(DB_PATH)
    log.info("repair-desk běží na http://%s:%d/mcp (DB %s)", HOST, PORT, DB_PATH)
    mcp.run(transport="http", host=HOST, port=PORT, path="/mcp")


if __name__ == "__main__":
    main()
