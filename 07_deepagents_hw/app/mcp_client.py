"""Spojení na náš MCP server - pro agenty (LangChain nástroje) i pro kód (přímé volání).

Identitu nájemníka posílá KÓD v hlavičce X-Tenant-Id. Model ji nevidí a nemůže změnit,
takže agent se nedostane k cizímu bytu ani zakázce.
"""

import os
import warnings
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # langchain.mcp je beta a při importu varuje
    from langchain.mcp import MCPAdapter

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
MCP_URL = os.environ.get("MCP_URL", "http://localhost:8030/mcp")


class MCPUnavailable(RuntimeError):
    """MCP server (nebo jeho databáze) neodpovídá - workflow přejde na ruční zpracování."""


class MCPToolFailed(RuntimeError):
    """Nástroj vrátil chybu (ToolError) při volání z kódu."""


class RepairsMCP:
    def __init__(self, tenant_id: str, url: str = MCP_URL):
        self.tenant_id = tenant_id
        self.url = url
        self._tools: list | None = None

    def _client(self) -> Client:
        transport = StreamableHttpTransport(self.url, headers={"X-Tenant-Id": self.tenant_id})
        return Client(transport, timeout=30)

    async def call(self, name: str, args: dict | None = None) -> Any:
        """Volání nástroje z kódu (deterministické kroky workflow)."""
        try:
            async with self._client() as client:
                result = await client.call_tool(name, args or {}, raise_on_error=False)
        except Exception as error:  # spojení, timeout, 5xx ...
            raise MCPUnavailable(f"MCP server {self.url} is unavailable: {type(error).__name__}: {error}") from error
        if result.is_error:
            text = result.content[0].text if result.content else "unknown error"
            raise MCPToolFailed(f"{name}: {text}")
        data = result.structured_content
        if isinstance(data, dict) and set(data) == {"result"}:  # seznam se v MCP balí do {"result": [...]}
            return data["result"]
        return data

    async def tools(self, *names: str) -> list:
        """MCP nástroje jako LangChain nástroje pro create_agent - jen ty vyjmenované."""
        if self._tools is None:
            try:
                self._tools = await MCPAdapter(self._client()).list_tools()
            except Exception as error:
                raise MCPUnavailable(f"MCP server {self.url} is unavailable: {type(error).__name__}: {error}") from error
        chosen = [t for t in self._tools if t.name in names]
        missing = set(names) - {t.name for t in chosen}
        if missing:
            raise MCPUnavailable(f"MCP server does not offer tools {sorted(missing)}")
        return chosen
