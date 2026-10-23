"""Testy konfigurace poskytovatelů a převodu zpráv pro OpenAI / FLM / Anthropic."""

import json

import httpx
import pytest

from tool_agent.agent import Agent
from tool_agent.config import ConfigError, load_settings
from tool_agent.llm_client import (
    PROVIDER_CONTENT_KEY,
    AnthropicClient,
    LLMResponse,
    OpenAIClient,
    ToolCall,
    create_llm_client,
    to_anthropic_messages,
    to_anthropic_tools,
)
from tool_agent.tools import build_default_registry

ENV_KEYS = ["LLM_PROVIDER", "LLM_MODEL", "LLM_TEMPERATURE", "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL",
            "FLM_BASE_URL", "FLM_MODEL", "FLM_API_KEY", "OLLAMA_BASE_URL", "OLLAMA_MODEL", "OLLAMA_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "ANTHROPIC_BASE_URL"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # aby se nenačetl žádný .env
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


# --- konfigurace ------------------------------------------------------------------

def test_flm_defaults_need_no_key():
    s = load_settings("flm")
    assert s.base_url == "http://127.0.0.1:52625/v1"
    assert s.model == "qwen3:4b" and s.api_key
    client = create_llm_client(s, parallel_tools=True)
    assert isinstance(client, OpenAIClient) and client.parallel_tool_calls is None


def test_flm_from_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "flm")
    monkeypatch.setenv("FLM_MODEL", "qwen3.5:9b")
    monkeypatch.setenv("FLM_BASE_URL", "http://127.0.0.1:8000/v1")
    s = load_settings()
    assert (s.provider, s.model, s.base_url) == ("flm", "qwen3.5:9b", "http://127.0.0.1:8000/v1")


def test_ollama_defaults_need_no_key():
    s = load_settings("ollama")
    assert (s.base_url, s.model) == ("http://localhost:11434/v1", "qwen3:4b") and s.api_key
    client = create_llm_client(s, parallel_tools=True)
    assert isinstance(client, OpenAIClient) and client.parallel_tool_calls is None


def test_ollama_from_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://192.168.1.10:11434/v1")
    s = load_settings()
    assert (s.provider, s.model, s.base_url) == ("ollama", "llama3.1:8b", "http://192.168.1.10:11434/v1")


def test_anthropic_requires_key():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_settings("anthropic")


def test_anthropic_settings(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    s = load_settings("anthropic")
    assert s.model == "claude-sonnet-5-5" and s.temperature is None
    assert isinstance(create_llm_client(s, True), AnthropicClient)


def test_model_override_and_temperature(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.3")
    s = load_settings("openai", model="gpt-x")
    assert s.model == "gpt-x" and s.temperature == 0.3


def test_unknown_provider():
    with pytest.raises(ConfigError, match="Neznámý"):
        load_settings("gemini")


# --- OpenAI kompatibilní klient (FLM) ---------------------------------------------

def _openai_handler(seen, content=None, tool_calls=None):
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content, "tool_calls": tool_calls}}],
        })
    return handler


def test_openai_client_strips_private_keys_think_and_optional_params():
    seen = []
    client = OpenAIClient("flm", "qwen3:4b", "http://fake/v1", temperature=None, parallel_tool_calls=None,
                          http_client=httpx.Client(transport=httpx.MockTransport(
                              _openai_handler(seen, content="<think>hmm…</think>\nVýsledek je 4."))))
    msgs = [{"role": "user", "content": "x"},
            {"role": "assistant", "content": "a", PROVIDER_CONTENT_KEY: [{"type": "text"}]},
            {"role": "user", "content": "y"}]
    resp = client.complete(msgs, build_default_registry().schemas())
    body = seen[0]
    assert resp.content == "Výsledek je 4."
    assert "temperature" not in body and "parallel_tool_calls" not in body
    assert all(PROVIDER_CONTENT_KEY not in m for m in body["messages"])


# --- Anthropic: převod zpráv ------------------------------------------------------

def test_to_anthropic_tools():
    t = to_anthropic_tools(build_default_registry().schemas())[0]
    assert set(t) == {"name", "description", "input_schema"} and t["input_schema"]["type"] == "object"


def test_to_anthropic_messages_full_tool_loop():
    history = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "Kolik je 6*7 a 2+2?"},
        {"role": "assistant", "content": "Spočítám.", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "calculate", "arguments": '{"expression": "6*7"}'}},
            {"id": "t2", "type": "function", "function": {"name": "calculate", "arguments": '{"expression": "2/0"}'}},
        ]},
        {"role": "tool", "tool_call_id": "t1", "content": '{"ok": true, "result": 42}'},
        {"role": "tool", "tool_call_id": "t2", "content": '{"ok": false, "error": "nula"}'},
        {"role": "system", "content": "Limit."},
    ]
    system, msgs = to_anthropic_messages(history)
    assert system == "SYS"
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "calculate",
                                     "input": {"expression": "6*7"}}
    results = msgs[2]["content"]
    assert [b["type"] for b in results] == ["tool_result", "tool_result", "text"]  # výsledky v jedné zprávě
    assert results[0]["is_error"] is False and results[1]["is_error"] is True


def test_to_anthropic_uses_original_blocks():
    blocks = [{"type": "thinking", "thinking": "…", "signature": "sig"},
              {"type": "tool_use", "id": "t1", "name": "calculate", "input": {"expression": "1"}}]
    _, msgs = to_anthropic_messages([
        {"role": "system", "content": "S"}, {"role": "user", "content": "x"},
        {"role": "assistant", "content": None, "tool_calls": [], PROVIDER_CONTENT_KEY: blocks},
    ])
    assert msgs[1]["content"] == blocks


# --- Anthropic: celá smyčka proti mockovanému Messages API -------------------------

def test_anthropic_client_end_to_end_with_agent():
    # Anthropic SDK 2.x používá místo httpx balíček httpx2 (stejné API)
    httpx2 = pytest.importorskip("httpx2")
    requests = []
    replies = [
        {"content": [{"type": "thinking", "thinking": "potřebuju kalkulačku", "signature": "s1"},
                     {"type": "tool_use", "id": "toolu_1", "name": "calculate", "input": {"expression": "6*7"}}],
         "stop_reason": "tool_use"},
        {"content": [{"type": "text", "text": "Je to 42."}], "stop_reason": "end_turn"},
    ]

    def handler(request):
        assert request.url.path.endswith("/v1/messages")
        requests.append(json.loads(request.content))
        r = replies.pop(0)
        return httpx2.Response(200, json={
            "id": "msg", "type": "message", "role": "assistant", "model": "claude-test",
            "content": r["content"], "stop_reason": r["stop_reason"], "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20},
        })

    client = AnthropicClient("sk-ant-test", "claude-test", base_url="http://fake",
                             http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    result = Agent(client, build_default_registry()).ask("Kolik je 6*7?")

    assert result.answer == "Je to 42." and result.tools_used == ["calculate"]
    assert result.usage["total_tokens"] == 240
    first, second = requests
    assert "temperature" not in first and first["system"].startswith("Jsi užitečný")
    assert first["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": False}
    # thinking blok musí být poslán zpět beze změny, výsledek nástroje jako tool_result
    assert second["messages"][1]["content"][0]["type"] == "thinking"
    assert second["messages"][2]["content"][0]["type"] == "tool_result"
    assert second["messages"][2]["content"][0]["tool_use_id"] == "toolu_1"


def test_llmresponse_message_keeps_provider_content():
    msg = LLMResponse("a", [ToolCall("1", "x", "{}")], provider_content=[{"type": "text", "text": "a"}]).to_message()
    assert msg[PROVIDER_CONTENT_KEY] == [{"type": "text", "text": "a"}]


# --- regrese z code review ------------------------------------------------------------

@pytest.mark.parametrize("name,value", [("MAX_TOOL_ITERATIONS", "osm"), ("LLM_MAX_TOKENS", "0"), ("MAX_TOOL_ITERATIONS", "-1")])
def test_invalid_int_config(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        load_settings("flm")


def test_empty_int_config_uses_default(monkeypatch):
    monkeypatch.setenv("LLM_MAX_TOKENS", "")
    assert load_settings("flm").max_tokens == 4096


@pytest.mark.parametrize("provider,var", [("flm", "FLM_BASE_URL"), ("ollama", "OLLAMA_BASE_URL")])
def test_empty_local_base_url_uses_default(monkeypatch, provider, var):
    monkeypatch.setenv(var, "")
    assert load_settings(provider).base_url



def test_empty_parallel_tools_uses_default(monkeypatch):
    monkeypatch.setenv("PARALLEL_TOOLS", "")
    assert load_settings("flm").parallel_tools is True


@pytest.mark.parametrize("bad", [
    {"content": "x"},
    {"role": "tool", "content": "x"},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
    {"role": "pirate", "content": "x"},
])
def test_load_history_rejects_malformed_messages(tmp_path, bad):
    from tool_agent.history import load_history
    path = tmp_path / "h.json"
    path.write_text(json.dumps({"messages": [{"role": "system", "content": "s"}, bad]}), encoding="utf-8")
    with pytest.raises(ValueError, match="zpráva 1"):
        load_history(path)


def test_history_roundtrip_with_tool_loop(tmp_path):
    from tool_agent.history import load_history, new_history_path, save_history
    msgs = [
        {"role": "system", "content": "s"}, {"role": "user", "content": "u"},
        LLMResponse(None, [ToolCall("1", "calculate", "{}")]).to_message(),
        {"role": "tool", "tool_call_id": "1", "content": "{}"}, {"role": "assistant", "content": "a"},
    ]
    path = new_history_path(tmp_path)
    save_history(path, msgs)
    assert load_history(path) == msgs
    assert new_history_path(tmp_path) != path
