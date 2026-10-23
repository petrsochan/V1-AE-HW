import json

from tool_agent import cli
from tool_agent.llm_client import LLMResponse, ToolCall


def test_list_scenarios(capsys):
    assert cli.main(["--list-scenarios"]) == 0
    assert "1-no-tool" in capsys.readouterr().out


def test_missing_api_key(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)  # žádný .env
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    assert cli.main(["ahoj"]) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_single_query_end_to_end(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    script = [
        LLMResponse(None, [ToolCall("1", "calculate", json.dumps({"expression": "6*7"}))]),
        LLMResponse("Výsledek je 42."),
    ]

    class Fake:
        def complete(self, messages, tools, *, tool_choice="auto"):
            return script.pop(0)

    monkeypatch.setattr(cli, "create_llm_client", lambda settings, parallel: Fake())
    hist = tmp_path / "h.json"
    assert cli.main(["Kolik", "je", "6*7?", "--history", str(hist)]) == 0
    out = capsys.readouterr().out
    assert "calculate" in out and "Výsledek je 42." in out
    saved = json.loads(hist.read_text(encoding="utf-8"))
    assert [m["role"] for m in saved["messages"]] == ["system", "user", "assistant", "tool", "assistant"]
    assert (tmp_path / "logs" / "app.log").exists()


def test_resume_missing_file(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    assert cli.main(["--resume", str(tmp_path / "neni.json"), "ahoj"]) == 2
    assert "Nelze načíst historii" in capsys.readouterr().err


def test_resume_invalid_file(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    assert cli.main(["--resume", str(bad), "ahoj"]) == 2


def test_interactive_ctrl_c_during_query_rolls_back(monkeypatch, tmp_path, capsys):
    from tool_agent.agent import Agent
    from tool_agent.tools import build_default_registry

    class Interrupting:
        def complete(self, messages, tools, *, tool_choice="auto"):
            raise KeyboardInterrupt

    agent = Agent(Interrupting(), build_default_registry())
    inputs = iter(["ahoj", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    assert cli.interactive(agent, cli.ConsolePrinter(), tmp_path / "h.json", "m") == 0
    assert len(agent.messages) == 1
    assert "přerušen" in capsys.readouterr().out
