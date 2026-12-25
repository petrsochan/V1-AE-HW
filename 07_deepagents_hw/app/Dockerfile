# Backend (FastAPI + LangGraph workflow + web UI).
#   docker build -t localhost/repairs-app:1.0 app
FROM ghcr.io/astral-sh/uv:0.11.15-python3.12-trixie-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY *.py ./
COPY static/ ./static/
COPY skills/ ./skills/

RUN useradd --uid 10001 --no-create-home app
USER 10001

# webový server běží stále a čeká na zprávy (Deployment, ne Job). Stav je v Postgresu.
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
CMD ["/app/.venv/bin/python", "server.py"]
