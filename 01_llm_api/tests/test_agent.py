"""Testy tool-calling smyčky s falešným LLM (bez sítě a API klíče)."""

import json
import threading
import time

import httpx

from tool_agent.agent import Agent
from tool_agent.llm_client import LLMResponse, OpenAIClient, ToolCall
from tool_agent.scenarios import SCENARIOS
from tool_agent.tools import Tool, ToolRegistry, build_default_registry
from pydantic import BaseModel


class FakeLLM:
    """Vrací předem připravené odpovědi a zaznamenává, co dostal."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages, tools, *, tool_choice="auto"):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools, "tool_choice": tool_choice})
        if not self.responses:
            raise AssertionError("FakeLLM: došly připravené odpovědi")
        return self.responses.pop(0)


def tc(id_, name, **args):
    return ToolCall(id=id_, name=name, arguments=json.dumps(args))


def tool_messages(llm_call):
    return [m for m in llm_call["messages"] if m["role"] == "tool"]


def test_direct_answer_without_tools():
    llm = FakeLLM([LLMResponse(content="Ahoj!")])
    result = Agent(llm, build_default_registry()).ask("Ahoj")
    assert result.answer == "Ahoj!"
    assert result.steps == [] and result.iterations == 1
    assert llm.calls[0]["tools"], "nástroje musí být modelu nabídnuty"


def test_single_tool_call_roundtrip():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("c1", "calculate", expression="6*7")]),
        LLMResponse(content="Výsledek je 42."),
    ])
    agent = Agent(llm, build_default_registry())
    result = agent.ask("Kolik je 6*7?")

    assert result.answer == "Výsledek je 42."
    assert result.tools_used == ["calculate"]
    # druhé volání LLM musí obsahovat assistant tool_calls + tool výsledek se stejným id
    second = llm.calls[1]["messages"]
    assert second[-2]["role"] == "assistant" and second[-2]["tool_calls"][0]["id"] == "c1"
    assert second[-1] == {
        "role": "tool", "tool_call_id": "c1",
        "content": json.dumps({"ok": True, "result": {"expression": "6*7", "result": 42}}),
    }


def test_multiple_sequential_tool_calls():
    """search_cities → compute_statistics → odpověď (3 iterace)."""
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("a", "search_cities", limit=3)]),
        LLMResponse(content=None, tool_calls=[
            tc("b", "compute_statistics", numbers=[1384732, 400566, 283187], metrics=["mean", "median"])
        ]),
        LLMResponse(content="Průměr je 689 495, medián 400 566."),
    ])
    result = Agent(llm, build_default_registry()).ask("Tři největší města – průměr a medián?")
    assert result.tools_used == ["search_cities", "compute_statistics"]
    assert result.iterations == 3
    stats = json.loads(tool_messages(llm.calls[2])[-1]["content"])
    assert stats["result"]["statistics"]["mean"] == 689495.0


def test_tool_error_is_sent_back_and_model_can_recover():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("e1", "convert_units", value=5, from_unit="kg", to_unit="m")]),
        LLMResponse(content="Hmotnost nelze převést na délku."),
    ])
    result = Agent(llm, build_default_registry()).ask("Převeď 5 kg na metry")
    assert not result.steps[0].result.ok
    payload = json.loads(tool_messages(llm.calls[1])[0]["content"])
    assert payload["ok"] is False and payload["error_type"] == "tool_error"
    assert result.answer == "Hmotnost nelze převést na délku."


def test_model_retries_after_validation_error():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[ToolCall("r1", "calculate", '{"expr": "2+2"}')]),  # špatný klíč
        LLMResponse(content=None, tool_calls=[tc("r2", "calculate", expression="2+2")]),
        LLMResponse(content="4"),
    ])
    result = Agent(llm, build_default_registry()).ask("2+2")
    assert [s.result.ok for s in result.steps] == [False, True]
    assert result.steps[0].result.error_type == "validation_error"


def test_malformed_json_from_model_does_not_crash():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[ToolCall("m1", "calculate", '{"expression": "1+')]),
        LLMResponse(content="Omlouvám se."),
    ])
    result = Agent(llm, build_default_registry()).ask("x")
    assert result.steps[0].result.error_type == "invalid_json"


def test_unknown_tool_from_model():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("u1", "send_email", to="x")]),
        LLMResponse(content="Takový nástroj nemám."),
    ])
    result = Agent(llm, build_default_registry()).ask("x")
    assert result.steps[0].result.error_type == "unknown_tool"


def test_parallel_tool_calls_run_concurrently_and_keep_order():
    class Args(BaseModel):
        n: int

    active, peak, lock = [0], [0], threading.Lock()

    def slow(args):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.2)
        with lock:
            active[0] -= 1
        return args.n

    reg = ToolRegistry()
    reg.register(Tool("slow", "pomalý nástroj", Args, slow))
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc(f"p{i}", "slow", n=i) for i in range(3)]),
        LLMResponse(content="hotovo"),
    ])
    start = time.perf_counter()
    result = Agent(llm, reg, parallel_tools=True).ask("x")
    elapsed = time.perf_counter() - start

    assert peak[0] == 3, "nástroje měly běžet současně"
    assert elapsed < 0.5
    assert [m["tool_call_id"] for m in tool_messages(llm.calls[1])] == ["p0", "p1", "p2"]
    assert [s.result.data for s in result.steps] == [0, 1, 2]


def test_sequential_mode_when_parallel_disabled():
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[
            tc("a", "convert_units", value=100, from_unit="F", to_unit="C"),
            tc("b", "convert_units", value=10, from_unit="lb", to_unit="kg"),
        ]),
        LLMResponse(content="ok"),
    ])
    result = Agent(llm, build_default_registry(), parallel_tools=False).ask("x")
    assert [s.call.id for s in result.steps] == ["a", "b"]
    assert all(s.result.ok for s in result.steps)


def test_iteration_limit_forces_final_answer():
    looping = [LLMResponse(content=None, tool_calls=[tc(f"l{i}", "calculate", expression="1+1")]) for i in range(3)]
    llm = FakeLLM(looping + [LLMResponse(content="Konečná odpověď.")])
    result = Agent(llm, build_default_registry(), max_iterations=3).ask("x")
    assert result.hit_iteration_limit
    assert result.answer == "Konečná odpověď."
    # poslední volání: nástroje se pošlou (historie je obsahuje), ale model je volat nesmí
    assert llm.calls[-1]["tools"] and llm.calls[-1]["tool_choice"] == "none"


def test_conversation_history_is_kept_between_questions():
    llm = FakeLLM([LLMResponse(content="Jsem Petr."), LLMResponse(content="Jmenuješ se Petr.")])
    agent = Agent(llm, build_default_registry())
    agent.ask("Jmenuji se Petr")
    agent.ask("Jak se jmenuji?")
    roles = [m["role"] for m in llm.calls[1]["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    agent.reset()
    assert len(agent.messages) == 1


def test_events_are_emitted():
    events = []
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("c1", "calculate", expression="1+1")]),
        LLMResponse(content="2"),
    ])
    Agent(llm, build_default_registry(), on_event=lambda e, p: events.append(e)).ask("x")
    assert events == ["llm", "tool_call", "tool_result", "llm"]


def test_scenarios_definition():
    assert len(SCENARIOS) >= 5
    cats = " ".join(s.category for s in SCENARIOS)
    assert "bez nástroje" in cats and "Více nástrojů" in cats and any(s.expect_error for s in SCENARIOS)
    assert SCENARIOS[0].evaluate([], False)[0]
    assert not SCENARIOS[3].evaluate(["search_cities"], False)[0]


# --- OpenAIClient proti mockovanému HTTP API (ověřuje skutečný formát zpráv) --------

def test_openai_client_wire_format():
    seen = {}

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        seen.update(body)
        return httpx.Response(200, json={
            "id": "chatcmpl-1", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{
                "index": 0, "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{"id": "call_1", "type": "function",
                                    "function": {"name": "calculate", "arguments": "{\"expression\": \"2+2\"}"}}],
                },
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })

    client = OpenAIClient("test-key", "test-model", base_url="http://fake/v1",
                          http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    reg = build_default_registry()
    resp = client.complete([{"role": "user", "content": "2+2"}], reg.schemas())

    assert seen["tool_choice"] == "auto" and len(seen["tools"]) == len(reg.names)
    assert resp.tool_calls == [ToolCall("call_1", "calculate", '{"expression": "2+2"}')]
    assert resp.usage["total_tokens"] == 15
    assert resp.to_message()["tool_calls"][0]["function"]["name"] == "calculate"


def test_iteration_limit_note_is_not_kept_in_history():
    looping = [LLMResponse(content=None, tool_calls=[tc(f"l{i}", "calculate", expression="1+1")]) for i in range(2)]
    llm = FakeLLM(looping + [LLMResponse(content="Konec.")])
    agent = Agent(llm, build_default_registry(), max_iterations=2)
    agent.ask("x")
    assert llm.calls[-1]["messages"][-1]["role"] == "system"  # pokyn model dostal…
    assert [m["role"] for m in agent.messages].count("system") == 1  # …ale v historii nezůstal


def test_tool_calls_in_forced_final_answer_are_dropped():
    looping = [LLMResponse(content=None, tool_calls=[tc("l0", "calculate", expression="1+1")])]
    stubborn = LLMResponse(content="Hotovo.", tool_calls=[tc("x", "calculate", expression="2+2")])
    agent = Agent(FakeLLM(looping + [stubborn]), build_default_registry(), max_iterations=1)
    agent.ask("x")
    assert "tool_calls" not in agent.messages[-1]


def test_usage_with_null_fields():
    llm = FakeLLM([LLMResponse(content="ok", usage={"prompt_tokens": None, "completion_tokens": 3})])
    result = Agent(llm, build_default_registry()).ask("x")
    assert result.usage == {"completion_tokens": 3}


def test_tool_result_events_come_from_main_thread():
    threads = []
    llm = FakeLLM([
        LLMResponse(content=None, tool_calls=[tc("a", "calculate", expression="1+1"), tc("b", "calculate", expression="2+2")]),
        LLMResponse(content="ok"),
    ])
    on_event = lambda e, p: threads.append(threading.current_thread()) if e == "tool_result" else None
    Agent(llm, build_default_registry(), on_event=on_event).ask("x")
    assert threads == [threading.main_thread()] * 2


def test_forced_final_answer_with_only_tool_calls_keeps_valid_history():
    looping = [LLMResponse(content=None, tool_calls=[tc("l0", "calculate", expression="1+1")])]
    only_tools = LLMResponse(content=None, tool_calls=[tc("x", "calculate", expression="2+2")])
    agent = Agent(FakeLLM(looping + [only_tools]), build_default_registry(), max_iterations=1)
    result = agent.ask("x")
    assert agent.messages[-1]["content"] == result.answer and result.answer


def test_empty_model_reply_is_stored_as_empty_string():
    agent = Agent(FakeLLM([LLMResponse(content=None)]), build_default_registry())
    agent.ask("x")
    assert agent.messages[-1] == {"role": "assistant", "content": ""}
