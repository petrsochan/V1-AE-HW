"""Webová aplikace: chat nájemníka a fronta schválení pro správce.

    uv run server.py      # http://localhost:8000  (chat)  ·  /manager  (správce)

API (průběh se streamuje jako NDJSON - jedna JSON událost na řádek):
    GET  /api/tenants                               demo "přihlášení"
    POST /api/reports              X-Tenant-Id      nové hlášení -> report_id
    GET  /api/reports?tenant_id=                    hlášení nájemníka / všechna (správce)
    GET  /api/reports/{id}                          zprávy, stav, rozhodnutí, zakázka
    POST /api/reports/{id}/messages X-Tenant-Id     {message_id, text} -> NDJSON průběh
    GET  /api/approvals                             hlášení čekající na správce + podklad deep agenta
    POST /api/approvals/{id}                        {approved, note, manager} -> 409, když nic nečeká
    GET  /api/health

Pod nedrží žádný stav: vše je v Postgresu (checkpointy + tabulky), proto běží 2 repliky.
"""

import asyncio
import json
import logging
import os
import socket
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

import runner
from graph import build_graph
from persistence import open_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
for noisy in ("httpx", "httpcore", "mcp", "fastmcp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("repairs.server")

STATIC = Path(__file__).resolve().parent / "static"
POD = socket.gethostname()
store = None
graph = None
SHUTDOWN_WAIT = 40  # s na doběhnutí běhů při vypnutí (k8s dává 60 s); zbytek dokončí recover_forever
runs: set[asyncio.Task] = set()  # reference, aby běžící task nesebral garbage collector


@asynccontextmanager
async def lifespan(app: FastAPI):
    global store, graph
    async with open_store() as opened:
        store, graph = opened, build_graph(opened.saver)
        recovery = asyncio.create_task(runner.recover_forever(graph, store))  # běhy přerušené restartem
        yield
        recovery.cancel()
        if runs:
            log.info("waiting for %d running reports", len(runs))
            _, unfinished = await asyncio.wait(runs, timeout=SHUTDOWN_WAIT)
            for task in unfinished:
                task.cancel()
            await asyncio.gather(recovery, *unfinished, return_exceptions=True)  # než se zavře pool


app = FastAPI(title="Domovník – hlášení závad", lifespan=lifespan)


class NewMessage(BaseModel):
    message_id: str = Field(min_length=8, max_length=64, description="Id zprávy z klienta - klíč idempotence")
    text: str = Field(min_length=1, max_length=2000)


class Decision(BaseModel):
    approved: bool
    note: str = ""
    manager: str = "správce domu"


async def own_report(report_id: str, tenant_id: str) -> dict:
    report = await store.get_report(report_id)
    if not report or report["tenant_id"] != tenant_id:
        raise HTTPException(404, "hlášení neexistuje")
    return report


def ndjson(events) -> StreamingResponse:
    """Běh jede ve vlastním tasku, odpověď ho jen sleduje: zavřený prohlížeč běh nezruší."""
    queue: asyncio.Queue = asyncio.Queue()

    async def run():
        try:
            async for event in events:
                log.info("event %s", json.dumps(event, ensure_ascii=False)[:300])
                queue.put_nowait(event)
        except Exception as error:
            log.exception("run failed")
            queue.put_nowait({"type": "error", "text": type(error).__name__})
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(run())
    runs.add(task)
    task.add_done_callback(runs.discard)

    async def lines():
        while (event := await queue.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"X-Served-By": POD, "X-Accel-Buffering": "no"})


@app.get("/")
async def chat_page():
    return FileResponse(STATIC / "index.html")


@app.get("/manager")
async def manager_page():
    return FileResponse(STATIC / "manager.html")


@app.get("/api/tenants")
async def tenants():
    return await store.tenants()


@app.post("/api/reports")
async def new_report(x_tenant_id: str = Header()):
    if not any(t["id"] == x_tenant_id for t in await store.tenants()):
        raise HTTPException(403, "neznámý nájemník")
    report_id = f"R-{uuid.uuid4().hex[:8].upper()}"
    await store.create_report(report_id, x_tenant_id)
    return {"report_id": report_id}


@app.get("/api/reports")
async def reports(tenant_id: str | None = None):
    return await store.list_reports(tenant_id=tenant_id)


@app.get("/api/reports/{report_id}")
async def report(report_id: str):
    row = await store.get_report(report_id)
    if not row:
        raise HTTPException(404, "hlášení neexistuje")
    return {**await runner.report_view(graph, report_id), "row": row, "served_by": POD}


@app.post("/api/reports/{report_id}/messages")
async def message(report_id: str, body: NewMessage, x_tenant_id: str = Header()):
    await own_report(report_id, x_tenant_id)  # identita z "přihlášení", ne z textu zprávy
    return ndjson(runner.handle_message(graph, store, report_id, x_tenant_id, body.message_id, body.text))


@app.get("/api/approvals")
async def approvals():
    rows = await store.list_reports(status="awaiting_approval")
    return [{**row, **await runner.approval_view(graph, row["report_id"])} for row in rows]


@app.post("/api/approvals/{report_id}")
async def approve(report_id: str, body: Decision):
    if not await store.get_report(report_id):
        raise HTTPException(404, "hlášení neexistuje")
    try:
        events = await runner.handle_approval(graph, store, report_id, body.approved, body.note, body.manager)
    except runner.Conflict as error:
        raise HTTPException(409, str(error)) from error
    return {"report_id": report_id, "events": events, "served_by": POD}


@app.get("/api/health")
async def health():
    await store.list_reports(status="__health__")  # selže, když není databáze
    return {"status": "ok", "served_by": POD}


if __name__ == "__main__":
    import uvicorn

    # loop="none": uvicorn použije smyčku nastavenou v persistence.py (Windows: selector kvůli psycopg)
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000)), loop="none")
