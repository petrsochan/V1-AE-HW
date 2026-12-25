# MCP server + seed (stejný image, jiný příkaz). Build kontext je KOŘEN projektu (kvůli data/ a docs/):
#   docker build -f mcp_server/Dockerfile -t localhost/repairs-mcp:1.0 .
FROM ghcr.io/astral-sh/uv:0.11.15-python3.12-trixie-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# 1. závislosti - vrstva zůstane v cache, když se mění jen kód
COPY mcp_server/pyproject.toml mcp_server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2. kód, schéma, testovací data a dokumenty pro RAG
COPY mcp_server/*.py mcp_server/schema.sql ./
COPY data/ ./data/
COPY docs/ ./docs/

# 3. běží jako běžný uživatel, ne root
RUN useradd --uid 10001 --no-create-home mcp
USER 10001

ENV DATA_DIR=/app/data DOCS_DIR=/app/docs HOST=0.0.0.0 PORT=8030 FASTMCP_LOG_LEVEL=WARNING
EXPOSE 8030
# MCP server běží stále (Deployment). Seed Job spouští: python seed.py
CMD ["/app/.venv/bin/python", "server.py"]
