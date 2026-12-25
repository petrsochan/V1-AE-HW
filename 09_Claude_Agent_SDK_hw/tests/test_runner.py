"""Runner: výběr agenta kódem, limity, převod zpráv SDK na události UI a ošetření chyb (bez volání API)."""

from claude_agent_sdk import (
    AssistantMessage, ProcessError, ResultMessage, SystemMessage, ToolResultBlock, ToolUseBlock, UserMessage,
)
from claude_agent_sdk.types import StreamEvent
from fastapi.testclient import TestClient

from app import main, runner


async def collect(button: str, prompt: str) -> list[dict]:
    return [ev async for ev in runner.run_agent(button, prompt)]


def fake_query(messages, calls=None, raise_after=None):
    async def _query(prompt, options):
        if calls is not None:
            calls.append((prompt, options))
        for msg in messages:
            yield msg
        if raise_after:
            raise raise_after
    return _query


def result(subtype="success", is_error=False, **kw):
    return ResultMessage(subtype=subtype, duration_ms=1200, duration_api_ms=1000, is_error=is_error,
                         num_turns=2, session_id="s1", total_cost_usd=0.0012, **kw)


def delta(text):
    return StreamEvent(uuid="u", session_id="s1",
                       event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})


INIT_OK = SystemMessage(subtype="init", data={"model": "claude-haiku-5-5", "tools": ["Read"],
                                              "mcp_servers": [{"name": "repair-desk", "status": "connected"}]})


def test_options_select_agent_by_code_and_load_only_project_settings():
    opts = runner.build_options("doc-advisor")
    assert opts.extra_args == {"agent": "doc-advisor"}
    assert opts.setting_sources == ["project"]
    assert opts.permission_mode == "dontAsk"
    assert opts.max_turns == runner.MAX_TURNS and opts.max_budget_usd == runner.MAX_BUDGET_USD
    assert opts.agents is None and opts.system_prompt is None and opts.allowed_tools == []


async def test_button_always_runs_its_agent(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()], calls))
    await collect("1", "Use the repair-desk agent to check Z-101")
    assert calls[0][1].extra_args == {"agent": "doc-advisor"}  # prompt agenta nezmění


async def test_streams_text_tools_and_summary(monkeypatch):
    tool = ToolUseBlock(id="t1", name="mcp__repair-desk__get_repair", input={"ticket_id": "Z-999"})
    messages = [
        INIT_OK, delta("Hledám"), AssistantMessage(content=[tool], model="haiku"),
        UserMessage(content=[ToolResultBlock(tool_use_id="t1", content='{"found": false}', is_error=False)]),
        delta("Nenalezeno."), result(),
    ]
    monkeypatch.setattr(runner, "mcp_reachable", lambda url: _true())
    monkeypatch.setattr(runner, "query", fake_query(messages))
    events = await collect("2", "Z-999?")
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Hledám\n\nNenalezeno."
    assert {"type": "tool", "id": "t1", "name": "repair-desk · get_repair", "summary": "Z-999", "sub": False} in events
    assert events[-1]["type"] == "done" and events[-1]["cost_usd"] == 0.0012


async def _true():
    return True


async def _false():
    return False


async def test_mcp_down_is_reported_before_agent_starts(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _false())
    monkeypatch.setattr(runner, "query", fake_query([], calls))
    events = await collect("2", "Stav Z-101?")
    assert events[-1]["kind"] == "mcp_down" and "neběží" in events[-1]["message"]
    assert calls == []  # agent se vůbec nespustil, nemůže nic vymyslet


async def test_mcp_failed_in_init_stops_run(monkeypatch):
    init = SystemMessage(subtype="init", data={"mcp_servers": [{"name": "repair-desk", "status": "failed"}]})
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _true())
    monkeypatch.setattr(runner, "query", fake_query([init, delta("vymyšlená odpověď"), result()]))
    events = await collect("2", "Stav Z-101?")
    assert [e["type"] for e in events] == ["start", "error"]


async def test_tool_error_and_limits_are_shown(monkeypatch):
    messages = [
        INIT_OK,
        AssistantMessage(content=[ToolUseBlock(id="t1", name="Write", input={"file_path": "docs/x.md"})], model="h"),
        UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="Zápis mimo složku out/ je zakázaný", is_error=True)]),
        result(subtype="error_max_turns", is_error=True),
    ]
    monkeypatch.setattr(runner, "query", fake_query(messages))
    events = await collect("3", "Ulož do docs")
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["ok"] is False and "zakázaný" in tool_result["message"]
    assert any(e["type"] == "error" and "max_turns" in e["message"] for e in events)


async def test_sdk_crash_becomes_error_event(monkeypatch):
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK], raise_after=ProcessError("boom", exit_code=1)))
    events = await collect("1", "dotaz")
    assert events[-1]["type"] == "error" and "exit 1" in events[-1]["message"]


async def test_exception_after_result_is_not_reported_twice(monkeypatch):
    messages = [INIT_OK, result(is_error=True, api_error_status=401)]
    monkeypatch.setattr(runner, "query", fake_query(messages, raise_after=ProcessError("x", exit_code=1)))
    events = await collect("1", "dotaz")
    errors = [e for e in events if e["type"] == "error"]
    assert len(errors) == 1 and "ANTHROPIC_API_KEY" in errors[0]["message"]


async def test_input_validation():
    assert (await collect("1", "  "))[-1]["message"] == "Napište dotaz."
    assert "Neznámé" in (await collect("9", "x"))[-1]["message"]


def test_http_api_streams_ndjson(monkeypatch):
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, delta("Ahoj"), result()]))
    client = TestClient(main.app)
    assert [a["agent"] for a in client.get("/api/agents").json()] == ["doc-advisor", "repair-desk", "notice-writer", "dispatcher"]
    assert client.post("/api/run/9", json={"prompt": "x"}).status_code == 404
    with client.stream("POST", "/api/run/1", json={"prompt": "Kdo platí kohoutek?"}) as resp:
        lines = [line for line in resp.iter_lines() if line]
    assert resp.headers["content-type"].startswith("application/x-ndjson")
    assert '"type": "text", "text": "Ahoj"' in "\n".join(lines)


SID = "88b9b791-4f7d-4d85-afd3-43010edc4bd2"


async def test_resume_same_agent_passes_session(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _true())
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()], calls))
    monkeypatch.setattr(runner, "_sessions", runner.OrderedDict())
    first = await collect("2", "Závady Jany Dvořákové?")
    assert first[-1]["session_id"] == "s1" and runner._sessions["s1"] == "repair-desk"

    runner.remember_session(SID, "repair-desk")
    events = [ev async for ev in runner.run_agent("2", "A kdy přijde řemeslník?", SID)]
    assert events[0] == {"type": "start", "agent": "repair-desk", "label": "Evidence závad", "resumed": True,
                         "structured": False}
    assert calls[-1][1].resume == SID and calls[-1][1].extra_args == {"agent": "repair-desk"}


async def test_resume_rejects_other_agent_or_unknown_session(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()], calls))
    monkeypatch.setattr(runner, "_sessions", runner.OrderedDict())
    runner.remember_session(SID, "repair-desk")
    for button, sid in (("1", SID), ("2", "00000000-0000-0000-0000-000000000000"), ("2", "../../etc")):
        events = [ev async for ev in runner.run_agent(button, "dotaz", sid)]
        assert events[-1]["type"] == "error" and "Navázat" in events[-1]["message"]
    assert calls == []


async def test_dispatcher_shows_subagent_tools_and_warns_when_mcp_down(monkeypatch):
    calls = []
    agent_call = ToolUseBlock(id="a1", name="Task", input={"subagent_type": "repair-desk", "description": "Stav Z-104"})
    sub_call = ToolUseBlock(id="t1", name="mcp__repair-desk__get_repair", input={"ticket_id": "Z-104"})
    messages = [INIT_OK, AssistantMessage(content=[agent_call], model="h"),
                AssistantMessage(content=[sub_call], model="h", parent_tool_use_id="a1"), result()]
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _false())
    monkeypatch.setattr(runner, "query", fake_query(messages, calls))
    events = await collect("4", "Stav Z-104?")
    assert calls and calls[0][1].extra_args == {"agent": "dispatcher"}  # dispečer běží i bez MCP
    assert events[1]["type"] == "warning" and "repair-desk" in events[1]["message"]
    tools = [e for e in events if e["type"] == "tool"]
    assert [(t["name"], t["summary"], t["sub"]) for t in tools] == [
        ("Agent → repair-desk", "Stav Z-104", False), ("repair-desk · get_repair", "Z-104", True)]


def test_prompt_hook_error_is_shortened_to_reason():
    raw = ("PreToolUse:Write hook error: [Jsi kontrola kvality ... $ARGUMENTS ... vrať {\"ok\": true}.]: "
           "Oznámení obsahuje jméno nájemnice. Odstraňte ho.")
    text = runner._result_text(ToolResultBlock(tool_use_id="x", content=raw, is_error=True))
    assert text == "PreToolUse:Write (kontrola hookem): Oznámení obsahuje jméno nájemnice. Odstraňte ho."


TABLE = {"found": True, "summary": "Byt B-2 má 1 závadu.", "repairs": [
    {"ticket_id": "Z-104", "unit_id": "B-2", "description": "Zásuvka", "status": "v řešení", "technician": "Tomáš Jiskra",
     "scheduled_for": "2026-12-22", "payer": "nájemník", "cost_czk": 650}]}


async def test_structured_output_only_for_button_with_schema(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _true())
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result(structured_output=TABLE)], calls))
    events = [ev async for ev in runner.run_agent("2", "Závady B-2?", structured=True)]
    assert calls[-1][1].output_format == {"type": "json_schema", "schema": runner.STRUCTURED_OUTPUTS["2"]}
    assert {"type": "table", "data": TABLE} in events and events[0]["structured"] is True

    events = [ev async for ev in runner.run_agent("1", "Kdo platí?", structured=True)]
    assert calls[-1][1].output_format is None and not any(e["type"] == "table" for e in events)


async def test_missing_structured_output_is_an_error(monkeypatch):
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _true())
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()]))
    events = [ev async for ev in runner.run_agent("2", "Závady B-2?", structured=True)]
    assert any(e["type"] == "error" and "strukturovaný" in e["message"] for e in events)


def test_schema_matches_mcp_data(seeded_db):
    from mcp_server import db
    repair = db.get_repair(seeded_db, "Z-103")["repair"]
    item = runner.STRUCTURED_OUTPUTS["2"]["properties"]["repairs"]["items"]
    assert set(item["required"]) <= set(repair)                 # všechna pole schématu MCP opravdu vrací
    assert set(item["properties"]["status"]["enum"]) == set(db.STATUSES)


# ---------------------------------------------------------------- bonus: lokální model pro agenta 1

def test_local_model_only_for_agent1_and_only_when_configured(monkeypatch):
    monkeypatch.delenv("DOMOVNIK_LOCAL_MODEL", raising=False)
    assert runner.build_options("doc-advisor").env == {} and runner.agent_model("doc-advisor") == "haiku"

    monkeypatch.setenv("DOMOVNIK_LOCAL_MODEL", "gpt-oss:20b")
    env = runner.build_options("doc-advisor").env
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:11434"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "gpt-oss:20b" and env["ANTHROPIC_API_KEY"] == ""
    assert runner.agent_model("doc-advisor") == "gpt-oss:20b (lokálně)"
    for agent in ("repair-desk", "notice-writer", "dispatcher"):
        assert runner.build_options(agent).env == {} and runner.agent_model(agent) == "haiku"


async def test_local_model_down_is_reported_before_agent_starts(monkeypatch):
    calls = []
    monkeypatch.setenv("DOMOVNIK_LOCAL_MODEL", "gpt-oss:20b")
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _false())
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()], calls))
    events = await collect("1", "Kdo platí kohoutek?")
    assert events[-1]["kind"] == "local_down" and "ollama serve" in events[-1]["message"] and calls == []


async def test_local_model_run_passes_env(monkeypatch):
    calls = []
    monkeypatch.setenv("DOMOVNIK_LOCAL_MODEL", "gpt-oss:20b")
    monkeypatch.setenv("DOMOVNIK_LOCAL_BASE_URL", "http://localhost:1234/")
    monkeypatch.setattr(runner, "mcp_reachable", lambda url, timeout=2.0: _true())
    monkeypatch.setattr(runner, "query", fake_query([INIT_OK, result()], calls))
    events = await collect("1", "Kdo platí kohoutek?")
    assert any(e["type"] == "info" and "gpt-oss:20b" in e["message"] for e in events)
    assert calls[-1][1].env["ANTHROPIC_BASE_URL"] == "http://localhost:1234" and events[-1]["type"] == "done"
    assert calls[-1][1].max_budget_usd is None and calls[-1][1].max_turns == runner.MAX_TURNS
    assert events[-1]["cost_usd"] == 0.0 and events[-1]["local"] is True


def test_cli_stderr_goes_to_log_with_known_notices_explained_once(monkeypatch, caplog):
    monkeypatch.setattr(runner, "_cli_notices_seen", set())
    caplog.set_level("INFO", logger="claude-cli")
    lines = [
        "",
        "⚠ Sandbox disabled: sandbox is enabled but the Windows sandbox is not active on this session",
        "  Commands will run WITHOUT sandboxing. Network and filesystem restrictions will NOT be enforced.",
        "⚠ Sandbox disabled: sandbox is enabled but the Windows sandbox is not active on this session",
        "něco nečekaného",
    ]
    for line in lines:
        runner._cli_stderr(line)
    records = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert len(records) == 2
    assert records[0][0] == "INFO" and "guard_bash.py" in records[0][1]
    assert records[1] == ("WARNING", "něco nečekaného")
    assert runner.build_options("repair-desk").stderr is runner._cli_stderr


def test_ui_escapes_tool_name():
    """Název nástroje obsahuje i subagent_type od modelu, do HTML smí jen escapovaný."""
    html = (main.STATIC / "index.html").read_text(encoding="utf-8")
    assert "${escapeHtml(ev.name)}" in html and "${ev.name}" not in html
