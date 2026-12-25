"""MCP server správcovské firmy Domovník s.r.o. - data z Postgresu a hledání v dokumentech.

Nástroje pro agenty, kteří vyřizují hlášení závad v nájemních bytech:

    find_unit            kdo píše a v jakém bytě bydlí (podle hlavičky X-Tenant-Id)
    get_unit_history     dřívější závady bytu + kolik už nájemník letos zaplatil za drobné opravy
    search_documents     RAG: smlouvy, nařízení 308/2015 Sb., domovní řád, manuály, směrnice správce
    list_craftsmen       řemeslníci daného oboru, kteří obsluhují dům
    get_price_list       ceník úkonů daného oboru
    get_free_slots       volné termíny řemeslníka (jeho kalendář = "externí API", může selhat)
    create_work_order    založí zakázku - idempotentně podle report_id
    book_slot            rezervuje termín pro zakázku - idempotentně
    get_work_order       stav zakázky k hlášení

Identita nájemníka NEPŘICHÁZÍ od modelu: backend ji posílá v hlavičce X-Tenant-Id
a nástroje podle ní omezují, s jakým bytem a zakázkami smí pracovat.

    uv run server.py          # HTTP na http://127.0.0.1:8030/mcp (+ /health)
"""

import logging
import os
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

import psycopg
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

import config
import rag

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("repairs-mcp")

Trade = Literal["instalater", "elektrikar", "topenar", "udrzbar"]
MAX_SLOTS = 12

pool = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=5, open=False,
                      kwargs={"autocommit": True, "row_factory": dict_row})

mcp = FastMCP(
    name="domovnik-repairs",
    instructions=(
        "Data a dokumenty správcovské firmy Domovník s.r.o. pro vyřizování závad v nájemních bytech. "
        "Nájemník je určen hlavičkou spojení; jeho byt zjistíš přes find_unit. Ceny a termíny nikdy "
        "nevymýšlej - vždy je zjisti nástrojem. Fakta o pravidlech hledej přes search_documents."
    ),
    mask_error_details=True,  # neočekávaná výjimka nevynese detaily DB; ToolError projde vždy
)


# ---------------------------------------------------------------- pomocné funkce


def jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def db():
    if pool.closed:
        pool.open(wait=True, timeout=10)
    try:
        return pool.connection(timeout=10)
    except psycopg.OperationalError as error:
        raise ToolError(f"Databáze správce teď neodpovídá ({type(error).__name__}). Zkus to později.") from error


def tenant_id() -> str:
    tid = get_http_headers().get("x-tenant-id")
    if not tid:
        raise ToolError("Spojení nemá identitu nájemníka (hlavička X-Tenant-Id). Nástroj nelze použít.")
    return tid


def tenant_unit(conn) -> dict:
    row = conn.execute(
        """SELECT t.id AS tenant_id, t.name AS tenant_name, t.phone, t.email,
                  u.id AS unit_id, u.number AS unit_number, u.floor, u.area_m2, u.appliances,
                  b.id AS building_id, b.name AS building_name, b.address, b.heating, b.lease_doc
           FROM tenants t JOIN units u ON u.id = t.unit_id JOIN buildings b ON b.id = u.building_id
           WHERE t.id = %s""", (tenant_id(),)).fetchone()
    if not row:
        raise ToolError(f"Nájemník {tenant_id()} v evidenci není. Předej hlášení správci.")
    return row


# Opravy bytu = evidence z dřívějška + zakázky z této aplikace. Bez zakázek by se roční limit (§ 6)
# nikdy nevyčerpal a nájemník by platil i nad něj.
UNIT_REPAIRS = """
    SELECT happened_on, trade, description, cost_czk, payer FROM fault_history WHERE unit_id = %(unit)s
    UNION ALL
    SELECT (created_at AT TIME ZONE 'Europe/Prague')::date, trade, description, estimated_czk, payer
    FROM work_orders WHERE unit_id = %(unit)s AND status <> 'cancelled'
"""


def logged(name: str, **args) -> None:
    log.info("tool %s tenant=%s args=%s", name, get_http_headers().get("x-tenant-id"), args)


# ---------------------------------------------------------------- nástroje


@mcp.tool(annotations={"readOnlyHint": True})
def find_unit() -> dict:
    """Zjistí, kdo píše: nájemníka, jeho byt (plocha, vybavení) a dům (adresa, vytápění, doc_id nájemní smlouvy).

    Nájemník je určen spojením - nástroj nemá žádný vstup a nelze se jím dívat na cizí byty.
    """
    logged("find_unit")
    with db() as conn:
        return jsonable(tenant_unit(conn))


@mcp.tool(annotations={"readOnlyHint": True})
def get_unit_history(unit_id: Annotated[str, Field(description="Id bytu z find_unit, např. 'A-2'")]) -> dict:
    """Historie závad a oprav bytu (posledních 24 měsíců) a čerpání ročního limitu drobných oprav nájemce.

    Zahrnuje dřívější opravy i nezrušené zakázky založené přes create_work_order.
    Vrací repairs (datum, obor, popis, cena, kdo platil), tenant_paid_this_year (Kč za drobné opravy
    v aktuálním kalendářním roce), annual_limit_czk (100 Kč × m² podle § 6 NV 308/2015) a remaining_czk.
    """
    logged("get_unit_history", unit_id=unit_id)
    with db() as conn:
        me = tenant_unit(conn)
        if unit_id != me["unit_id"]:
            raise ToolError(f"Byt {unit_id} nepatří nájemníkovi tohoto hlášení. Použij unit_id z find_unit.")
        repairs = conn.execute(
            f"""SELECT happened_on, trade, description, cost_czk, payer FROM ({UNIT_REPAIRS}) r
                WHERE happened_on > current_date - interval '24 months'
                ORDER BY happened_on DESC""", {"unit": unit_id}).fetchall()
        paid = conn.execute(
            f"""SELECT COALESCE(sum(cost_czk), 0) AS paid FROM ({UNIT_REPAIRS}) r
                WHERE payer = 'tenant' AND date_trunc('year', happened_on) = date_trunc('year', current_date)""",
            {"unit": unit_id}).fetchone()["paid"]
        limit = int(float(me["area_m2"]) * 100)
        return jsonable({"unit_id": unit_id, "repairs": repairs, "tenant_paid_this_year": int(paid),
                         "annual_limit_czk": limit, "remaining_czk": max(limit - int(paid), 0)})


@mcp.tool(annotations={"readOnlyHint": True})
def search_documents(
    query: Annotated[str, Field(description="Česky formulovaný dotaz, např. 'kdo hradí opravu kotle' nebo 'kód F28'")],
    doc_ids: Annotated[list[str] | None, Field(
        description="Volitelně omez hledání na dokumenty, např. ['najemni-smlouva-dum-a', 'nv-308-2015-drobne-opravy']")] = None,
    top_k: Annotated[int, Field(ge=1, le=10, description="Kolik úryvků vrátit")] = 5,
) -> dict:
    """Hledá v dokumentech správce (nájemní smlouvy domů A a B, NV 308/2015 Sb. o drobných opravách, domovní řád,
    manuály kotle ThermoLux X24 a spotřebičů AquaClean, směrnice správce pro opravy a schvalování).

    Vrací úryvky s chunk_id (např. 'nv-308-2015-drobne-opravy#05'), názvem dokumentu a sekcí.
    Na chunk_id se odkazuj v odpovědi jako na zdroj. Dokumenty: nv-308-2015-drobne-opravy,
    najemni-smlouva-dum-a, najemni-smlouva-dum-b, domovni-rad, manual-kotel-thermolux-x24,
    manual-spotrebice-aquaclean, smernice-spravce-opravy.
    """
    logged("search_documents", query=query, doc_ids=doc_ids, top_k=top_k)
    with db() as conn:
        try:
            return rag.search(conn, query, top_k=top_k, doc_ids=doc_ids)
        except psycopg.Error as error:
            raise ToolError(f"Hledání v dokumentech selhalo: {type(error).__name__}") from error


@mcp.tool(annotations={"readOnlyHint": True})
def list_craftsmen(
    trade: Annotated[Trade, Field(description="Obor: instalater (voda, odpady), elektrikar, topenar (kotle, topení), "
                                              "udrzbar (okna, dveře, zámky, spotřebiče)")],
    building_id: Annotated[str, Field(description="Id domu z find_unit, např. 'A'")],
) -> list[dict]:
    """Řemeslníci daného oboru, kteří obsluhují dům, seřazení od nejlépe hodnoceného.

    Vrací id, jméno, cenu výjezdu (call_out_czk), hodinovou sazbu (hourly_czk) a hodnocení.
    """
    logged("list_craftsmen", trade=trade, building_id=building_id)
    with db() as conn:
        rows = conn.execute(
            """SELECT id, name, trade, phone, call_out_czk, hourly_czk, rating FROM craftsmen
               WHERE trade = %s AND %s = ANY(buildings) ORDER BY rating DESC, id""", (trade, building_id)).fetchall()
    if not rows:
        raise ToolError(f"Dům {building_id} nemá smluvního řemeslníka oboru {trade}. Předej hlášení správci.")
    return jsonable(rows)


@mcp.tool(annotations={"readOnlyHint": True})
def get_price_list(trade: Annotated[Trade, Field(description="Obor řemeslníka")]) -> list[dict]:
    """Ceník úkonů oboru: code, popis a cena v Kč (materiál + úkon). Výjezd a hodiny navíc se účtují zvlášť
    podle řemeslníka. Do zakázky se zapisují kódy (code) z tohoto ceníku."""
    logged("get_price_list", trade=trade)
    with db() as conn:
        return jsonable(conn.execute(
            "SELECT code, title, price_czk FROM price_list WHERE trade = %s ORDER BY price_czk", (trade,)).fetchall())


@mcp.tool(annotations={"readOnlyHint": True})
def get_free_slots(
    craftsman_id: Annotated[int, Field(description="Id řemeslníka z list_craftsmen")],
    days: Annotated[int, Field(ge=1, le=14, description="Na kolik dní dopředu hledat")] = 7,
) -> dict:
    """Volné termíny řemeslníka (pracovní dny, začátky v 8, 10, 13 a 16 h, čas Europe/Prague).

    Kalendář je externí služba řemeslníka - když neodpovídá, nástroj skončí chybou a je třeba
    zvolit jiného řemeslníka stejného oboru.
    """
    logged("get_free_slots", craftsman_id=craftsman_id, days=days)
    with db() as conn:
        craftsman = conn.execute("SELECT id, name, calendar_online FROM craftsmen WHERE id = %s",
                                 (craftsman_id,)).fetchone()
        if not craftsman:
            raise ToolError(f"Řemeslník {craftsman_id} neexistuje. Použij id z list_craftsmen.")
        if not craftsman["calendar_online"]:
            raise ToolError(f"Kalendář řemeslníka {craftsman['name']} (id {craftsman_id}) teď neodpovídá "
                            "(externí služba je nedostupná). Vyber jiného řemeslníka stejného oboru.")
        slots = conn.execute(
            """SELECT id AS slot_id, starts_at AT TIME ZONE 'Europe/Prague' AS starts_at_local FROM slots
               WHERE craftsman_id = %s AND work_order_id IS NULL
                 AND starts_at > now() AND starts_at < now() + make_interval(days => %s)
               ORDER BY starts_at LIMIT %s""", (craftsman_id, days, MAX_SLOTS)).fetchall()
    for slot in slots:
        slot["weekday"] = ["po", "út", "st", "čt", "pá", "so", "ne"][slot["starts_at_local"].weekday()]
    return jsonable({"craftsman_id": craftsman_id, "craftsman": craftsman["name"], "slots": slots})


@mcp.tool
def create_work_order(
    report_id: Annotated[str, Field(description="Id hlášení závady (dostaneš ho v zadání) - klíč idempotence")],
    trade: Trade,
    craftsman_id: Annotated[int, Field(description="Id vybraného řemeslníka")],
    description: Annotated[str, Field(description="Popis závady a požadované práce pro řemeslníka")],
    price_codes: Annotated[list[str], Field(description="Kódy položek z get_price_list")],
    estimated_czk: Annotated[int, Field(ge=0, description="Odhad ceny celkem v Kč")],
    payer: Literal["tenant", "landlord"],
    approved_by: Annotated[str | None, Field(description="Kdo schválil (u oprav nad 5 000 Kč)")] = None,
) -> dict:
    """Založí zakázku pro byt nájemníka. Idempotentní: pro stejné report_id vrátí už existující zakázku
    (created = false) a druhou nezaloží."""
    logged("create_work_order", report_id=report_id, craftsman_id=craftsman_id, estimated_czk=estimated_czk)
    with db() as conn:
        me = tenant_unit(conn)
        craftsman = conn.execute("SELECT trade, buildings FROM craftsmen WHERE id = %s", (craftsman_id,)).fetchone()
        if not craftsman or craftsman["trade"] != trade or me["building_id"] not in craftsman["buildings"]:
            raise ToolError(f"Řemeslník {craftsman_id} není obor {trade} pro dům {me['building_id']}.")
        known = {r["code"] for r in conn.execute("SELECT code FROM price_list WHERE trade = %s", (trade,))}
        unknown = [c for c in price_codes if c not in known]
        if unknown:
            raise ToolError(f"Neznámé kódy ceníku {unknown}. Použij kódy z get_price_list('{trade}').")
        inserted = conn.execute(
            """INSERT INTO work_orders (report_id, unit_id, tenant_id, trade, craftsman_id, description,
                                        price_codes, estimated_czk, payer, approved_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (report_id) DO NOTHING RETURNING id""",
            (report_id, me["unit_id"], me["tenant_id"], trade, craftsman_id, description, price_codes,
             estimated_czk, payer, approved_by)).fetchone()
        order = _work_order(conn, report_id)
    if order["tenant_id"] != me["tenant_id"]:
        raise ToolError(f"Hlášení {report_id} patří jinému nájemníkovi.")
    return {"created": inserted is not None, **order}


@mcp.tool
def book_slot(
    work_order_id: Annotated[int, Field(description="Id zakázky z create_work_order")],
    slot_id: Annotated[int, Field(description="Id volného termínu z get_free_slots")],
) -> dict:
    """Rezervuje termín řemeslníka pro zakázku. Idempotentní: zakázka s už rezervovaným termínem
    vrátí ten termín (already_booked = true). Obsazený termín skončí chybou - vyber jiný."""
    logged("book_slot", work_order_id=work_order_id, slot_id=slot_id)
    with db() as conn, conn.transaction():
        me = tenant_unit(conn)
        order = conn.execute("SELECT id, report_id, tenant_id, craftsman_id FROM work_orders WHERE id = %s FOR UPDATE",
                             (work_order_id,)).fetchone()
        if not order or order["tenant_id"] != me["tenant_id"]:
            raise ToolError(f"Zakázka {work_order_id} neexistuje nebo nepatří nájemníkovi.")
        booked = conn.execute("SELECT id FROM slots WHERE work_order_id = %s", (work_order_id,)).fetchone()
        if booked:
            return {"already_booked": True, **_work_order(conn, order["report_id"])}
        slot = conn.execute("SELECT craftsman_id FROM slots WHERE id = %s", (slot_id,)).fetchone()
        if not slot:
            raise ToolError(f"Termín {slot_id} neexistuje. Použij slot_id z get_free_slots.")
        if slot["craftsman_id"] != order["craftsman_id"]:
            raise ToolError(f"Termín {slot_id} patří jinému řemeslníkovi než zakázka {work_order_id}.")
        taken = conn.execute("UPDATE slots SET work_order_id = %s WHERE id = %s AND work_order_id IS NULL "
                             "AND starts_at > now()", (work_order_id, slot_id)).rowcount
        if not taken:
            raise ToolError(f"Termín {slot_id} je už obsazený nebo v minulosti. Vyber jiný z get_free_slots.")
        conn.execute("UPDATE work_orders SET status = 'scheduled' WHERE id = %s", (work_order_id,))
        return {"already_booked": False, **_work_order(conn, order["report_id"])}


@mcp.tool(annotations={"readOnlyHint": True})
def get_work_order(report_id: Annotated[str, Field(description="Id hlášení závady")]) -> dict:
    """Stav zakázky k hlášení: řemeslník, cena, plátce, rezervovaný termín. found = false, když zakázka není."""
    logged("get_work_order", report_id=report_id)
    with db() as conn:
        me = tenant_unit(conn)
        order = _work_order(conn, report_id)
    if not order:
        return {"found": False, "report_id": report_id}
    if order["tenant_id"] != me["tenant_id"]:
        raise ToolError(f"Hlášení {report_id} patří jinému nájemníkovi.")
    return {"found": True, **order}


def _work_order(conn, report_id: str) -> dict | None:
    row = conn.execute(
        """SELECT w.id AS work_order_id, w.report_id, w.unit_id, w.tenant_id, w.trade, w.description,
                  w.price_codes, w.estimated_czk, w.payer, w.approved_by, w.status, w.created_at,
                  c.id AS craftsman_id, c.name AS craftsman, c.phone AS craftsman_phone,
                  s.id AS slot_id, s.starts_at AT TIME ZONE 'Europe/Prague' AS slot_local
           FROM work_orders w JOIN craftsmen c ON c.id = w.craftsman_id
           LEFT JOIN slots s ON s.work_order_id = w.id
           WHERE w.report_id = %s""", (report_id,)).fetchone()
    return jsonable(row) if row else None


# ---------------------------------------------------------------- HTTP pro Kubernetes


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    try:
        with db() as conn:
            chunks = conn.execute("SELECT count(*) AS n FROM doc_chunks").fetchone()["n"]
        return JSONResponse({"status": "ok", "doc_chunks": chunks})
    except Exception as error:  # readiness probe: bez databáze žádný provoz
        return JSONResponse({"status": "error", "error": type(error).__name__}, status_code=503)


if __name__ == "__main__":
    mcp.run(transport="http", host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", 8030)), show_banner=False)
