"""Webová aplikace: jedno textové pole, tři tlačítka, odpověď agenta streamovaná jako NDJSON."""

import json
import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import runner
from app.schemas import STRUCTURED_OUTPUTS

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"

load_dotenv(ROOT / ".env")  # ANTHROPIC_API_KEY jen z .env (gitignored) nebo z prostředí
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# Kontrola dostupnosti MCP serveru posílá prostý GET a server na něj podle protokolu vrací 400;
# httpx by každý takový požadavek logoval a vypadalo by to jako chyba.
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(title="Domovník – tři agenti")


class RunRequest(BaseModel):
    prompt: str = Field(max_length=runner.MAX_PROMPT_CHARS)
    session_id: str | None = Field(default=None, description="Navázat na předchozí odpověď stejného agenta")
    structured: bool = Field(default=False, description="Strukturovaný výstup (tabulka), jen tlačítka se schématem")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/agents")
def agents() -> list[dict]:
    return [{"button": key, "agent": b.agent, "label": b.label, "hint": b.hint,
             "tools": runner.agent_tools(b.agent), "model": runner.agent_model(b.agent),
             "structured": key in STRUCTURED_OUTPUTS}
            for key, b in runner.BUTTONS.items()]


@app.get("/api/health")
async def health() -> dict:
    servers = {}
    for name in json.loads(runner.MCP_CONFIG.read_text(encoding="utf-8")).get("mcpServers", {}):
        url = runner.mcp_url(name)
        servers[name] = bool(url) and await runner.mcp_reachable(url)
    local = runner.local_model()
    return {"mcp": servers, "api_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "local_model": local and {"model": local.model, "url": local.base_url,
                                      "up": await runner.mcp_reachable(local.base_url)}}


@app.post("/api/run/{button}")
async def run(button: str, body: RunRequest) -> StreamingResponse:
    if button not in runner.BUTTONS:
        raise HTTPException(404, f"Neznámé tlačítko {button}")

    async def ndjson():
        async for event in runner.run_agent(button, body.prompt, body.session_id, body.structured):
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(ndjson(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def main() -> None:
    # bez reload: na Windows potřebuje SDK Proactor event loop (podprocesy), reload ho mění
    uvicorn.run(app, host=os.environ.get("APP_HOST", "127.0.0.1"), port=int(os.environ.get("APP_PORT", "8000")))


if __name__ == "__main__":
    main()
