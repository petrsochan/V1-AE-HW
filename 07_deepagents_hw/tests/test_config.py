"""Nastavení MCP serveru: k8s posílá nevyplněné hodnoty jako prázdný řetězec."""

import importlib.util
from pathlib import Path

import pytest

CONFIG = Path(__file__).resolve().parent.parent / "mcp_server" / "config.py"


@pytest.mark.parametrize("llm, embedding, expected", [
    ("flm", "", "flm"), ("openai", "", "openai"), ("anthropic", "", "flm"), ("openai", "none", "none")])
def test_empty_embedding_provider_means_default(monkeypatch, llm, embedding, expected):
    monkeypatch.setenv("LLM_PROVIDER", llm)
    monkeypatch.setenv("EMBEDDING_PROVIDER", embedding)
    spec = importlib.util.spec_from_file_location("mcp_config_under_test", CONFIG)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.EMBEDDING_PROVIDER == expected
