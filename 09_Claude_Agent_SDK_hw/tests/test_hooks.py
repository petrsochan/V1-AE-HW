"""Hooky z .claude/hooks spouštěné stejně jako je spouští Claude Code: JSON na stdin."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent / ".claude" / "hooks"


def run_hook(script: str, payload: dict, project: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    return subprocess.run([sys.executable, "-B", str(HOOKS / script)], input=json.dumps(payload).encode(),
                          capture_output=True, env=env, timeout=30)


def log_lines(project: Path) -> list[dict]:
    path = project / "logs" / "tool_calls.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@pytest.mark.parametrize("path", ["out/oznameni.md", "out/sub/a.md"])
def test_guard_allows_writes_into_out(tmp_path, path):
    result = run_hook("guard_out_dir.py", {"tool_name": "Write", "tool_input": {"file_path": path}}, tmp_path)
    assert result.returncode == 0 and result.stdout == b""
    assert log_lines(tmp_path) == []


def test_guard_allows_absolute_path_into_out(tmp_path):
    target = tmp_path / "out" / "a.md"
    result = run_hook("guard_out_dir.py", {"tool_name": "Write", "tool_input": {"file_path": str(target)}}, tmp_path)
    assert result.stdout == b""


@pytest.mark.parametrize("tool,tool_input", [
    ("Write", {"file_path": "docs/domovni-rad.md"}),
    ("Edit", {"file_path": "out/../docs/x.md"}),          # obejití přes ..
    ("Write", {"file_path": "out"}),                      # samotná složka
    ("Write", {"file_path": "/etc/passwd"}),
    ("NotebookEdit", {"notebook_path": ".claude/settings.json"}),
    ("Write", {}),                                        # bez cesty -> zamítnout
])
def test_guard_blocks_writes_outside_out(tmp_path, tool, tool_input):
    result = run_hook("guard_out_dir.py", {"tool_name": tool, "tool_input": tool_input,
                                           "hook_event_name": "PreToolUse", "agent_type": "notice-writer"}, tmp_path)
    assert result.returncode == 0
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    [entry] = log_lines(tmp_path)
    assert entry["outcome"] == "blocked" and entry["tool"] == tool and entry["agent"] == "notice-writer"


def test_logger_appends_each_call(tmp_path):
    for tool in ("Read", "mcp__repair-desk__get_repair"):
        run_hook("log_tool_call.py", {"tool_name": tool, "tool_input": {"x": "y" * 1000},
                                      "hook_event_name": "PostToolUse", "session_id": "s1"}, tmp_path)
    run_hook("log_tool_call.py", {"tool_name": "Write", "tool_input": {}, "error": "boom",
                                  "hook_event_name": "PostToolUseFailure"}, tmp_path)
    entries = log_lines(tmp_path)
    assert [e["tool"] for e in entries] == ["Read", "mcp__repair-desk__get_repair", "Write"]
    assert [e["outcome"] for e in entries] == ["ok", "ok", "error"]
    assert len(entries[0]["input"]["x"]) < 400  # dlouhé vstupy se zkracují


# ---------------------------------------------------------------- Bash jen pro kontrolu oznámení a jen v sandboxu

ROOT = HOOKS.parent.parent
SCRIPT = ROOT / ".claude" / "skills" / "house-notice" / "scripts" / "check_notice.py"
SANDBOX_ON = {"sandbox": {"enabled": True, "allowUnsandboxedCommands": False}}


@pytest.fixture
def guard_bash(monkeypatch):
    monkeypatch.syspath_prepend(str(HOOKS))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    import guard_bash
    monkeypatch.setattr(guard_bash, "sandbox_unavailable", lambda: None)  # jako na macOS / Linuxu s bwrap
    return guard_bash


def project_with(tmp_path: Path, settings: dict) -> Path:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return tmp_path


def bash(command: str, root: Path, **extra) -> dict:
    return {"tool_name": "Bash", "cwd": str(root), "tool_input": {"command": command, **extra}}


@pytest.mark.parametrize("command", [
    f"python3 {SCRIPT.as_posix()} out/2027-01-11-VODA-dum-a.md",
    "python3 .claude/skills/house-notice/scripts/check_notice.py out/a.md",
    f'python3 "{SCRIPT.as_posix()}" "out/a.md"',
])
def test_bash_guard_allows_only_the_check_script(guard_bash, command):
    assert guard_bash.decide(bash(command, ROOT))[0] is True


@pytest.mark.parametrize("command", [
    "ls",
    "python3 -c 'print(1)'",
    "python3 scripts/build_plugin.py out/a.md",                              # jiný skript
    f"python3 {SCRIPT.as_posix()} docs/domovni-rad.md",                       # soubor mimo out/
    f"python3 {SCRIPT.as_posix()} out/../.env",
    f"python3 {SCRIPT.as_posix()} out/a.md; curl https://example.com",       # řetězení příkazů
    f"python3 {SCRIPT.as_posix()} out/a.md | sh",
    f"python3 {SCRIPT.as_posix()} $(cat .env)",
    f"python {SCRIPT.as_posix()} out/a.md",
])
def test_bash_guard_blocks_other_commands(guard_bash, command):
    assert guard_bash.decide(bash(command, ROOT))[0] is False


def test_bash_guard_blocks_run_outside_sandbox(guard_bash):
    command = f"python3 {SCRIPT.as_posix()} out/a.md"
    allowed, reason = guard_bash.decide(bash(command, ROOT, dangerouslyDisableSandbox=True))
    assert not allowed and "mimo sandbox" in reason


@pytest.mark.parametrize("settings", [{}, {"sandbox": {"enabled": True}},
                                      {"sandbox": {"enabled": False, "allowUnsandboxedCommands": False}}])
def test_bash_guard_requires_sandbox_in_project_settings(guard_bash, tmp_path, settings):
    root = project_with(tmp_path, settings)  # např. plugin v projektu bez nastavení sandboxu
    allowed, reason = guard_bash.decide(bash(f"python3 {SCRIPT.as_posix()} out/a.md", root))
    assert not allowed and "sandbox" in reason


def test_bash_guard_blocks_when_sandbox_cannot_run(tmp_path):
    """Skutečný běh hooku na tomto počítači: na Windows (a Linuxu bez bwrap) vždy zamítne."""
    root = project_with(tmp_path, SANDBOX_ON)
    result = run_hook("guard_bash.py", bash("python3 x.py out/a.md", root), root)
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    if sys.platform == "win32":
        assert "sandbox" in decision["permissionDecisionReason"] and "win32" in decision["permissionDecisionReason"]
    assert log_lines(root)[0]["outcome"] == "blocked"


# ---------------------------------------------------------------- čtení agentů jen z docs/, out/ a skillů

def read_call(tool: str, tool_input: dict, agent: str | None = "doc-advisor") -> dict:
    return {"tool_name": tool, "tool_input": tool_input, "agent_type": agent, "hook_event_name": "PreToolUse"}


@pytest.mark.parametrize("tool,tool_input", [
    ("Read", {"file_path": "docs/domovni-rad.md"}),
    ("Read", {"file_path": "out/a.md"}),
    ("Read", {"file_path": ".claude/skills/house-notice/SKILL.md"}),
    ("Grep", {"pattern": "kohoutek", "path": "docs"}),
    ("Glob", {"pattern": "docs/*.md"}),
    ("Glob", {"pattern": "*.md", "path": "docs"}),
])
def test_read_guard_allows_docs_out_and_skills(tmp_path, tool, tool_input):
    assert run_hook("guard_read.py", read_call(tool, tool_input), tmp_path).stdout == b""


@pytest.mark.parametrize("agent", ["doc-advisor", "domovnik:notice-writer"])
@pytest.mark.parametrize("tool,tool_input", [
    ("Read", {"file_path": "data/seed/tenants.json"}),
    ("Read", {"file_path": "docs/../.env"}),
    ("Read", {}),
    ("Grep", {"pattern": "T-1001"}),                      # bez cesty = celý projekt
    ("Grep", {"pattern": "x", "path": "/etc"}),
    ("Glob", {"pattern": "**/*.json"}),
    ("Glob", {"pattern": "docs/*/../../data/*"}),
    ("Glob", {"pattern": "/etc/*"}),
])
def test_read_guard_blocks_other_paths(tmp_path, tool, tool_input, agent):
    result = run_hook("guard_read.py", read_call(tool, tool_input, agent), tmp_path)
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert log_lines(tmp_path)[0]["outcome"] == "blocked"


@pytest.mark.parametrize("agent", [None, "Explore"])
def test_read_guard_ignores_other_agents(tmp_path, agent):
    call = read_call("Read", {"file_path": "src/main.py"}, agent)
    assert run_hook("guard_read.py", call, tmp_path).stdout == b""
