"""Kontrola nastavení: agenti jen v .claude/, minimální oprávnění, žádná tajemství ani bypass."""

import json
import re
from pathlib import Path

from app import runner

ROOT = Path(__file__).resolve().parent.parent
WRITE_OR_EXEC = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "BashOutput", "KillShell", "Agent", "Task"}


def frontmatter(agent: str) -> dict:
    text = (ROOT / ".claude" / "agents" / f"{agent}.md").read_text(encoding="utf-8")
    block = re.match(r"^---\n(.*?)\n---", text, re.S).group(1)
    return dict(line.split(":", 1) for line in block.splitlines() if ":" in line)


def test_buttons_map_to_agent_files():
    agents = [b.agent for b in runner.BUTTONS.values()]
    assert agents == ["doc-advisor", "repair-desk", "notice-writer", "dispatcher"]
    for agent in agents:
        fm = frontmatter(agent)
        assert fm["name"].strip() == agent
        assert fm["model"].strip() == "haiku"


def test_agent1_is_read_only():
    assert set(runner.agent_tools("doc-advisor")) == {"Read", "Grep", "Glob"}
    assert not set(runner.agent_tools("doc-advisor")) & WRITE_OR_EXEC


def test_agent2_only_mcp_tools():
    tools = runner.agent_tools("repair-desk")
    assert tools and all(t.startswith("mcp__repair-desk__") for t in tools)
    assert runner.required_mcp_servers("repair-desk") == {"repair-desk"}


def test_agent3_uses_skill_and_skill_exists():
    tools = set(runner.agent_tools("notice-writer"))
    assert tools == {"Skill", "Read", "Write", "Bash"}  # Bash jen na kontrolní skript skillu, v sandboxu
    skill = (ROOT / ".claude" / "skills" / "house-notice" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: house-notice\n")


def test_dispatcher_can_only_delegate_to_the_three_agents():
    assert runner.agent_tools("dispatcher") == ["Agent(doc-advisor, repair-desk, notice-writer)"]
    assert runner.agent_subagents("dispatcher") == ["doc-advisor", "repair-desk", "notice-writer"]
    assert runner.agent_subagents("doc-advisor") == []


def test_prompt_hook_checks_notices_before_write():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    prompt_hooks = [h for entry in settings["hooks"]["PreToolUse"] for h in entry["hooks"] if h["type"] == "prompt"]
    assert len(prompt_hooks) == 1
    assert "$ARGUMENTS" in prompt_hooks[0]["prompt"] and '"ok": false' in prompt_hooks[0]["prompt"]
    assert prompt_hooks[0]["continueOnBlock"] is True


def test_settings_permissions_and_hooks():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    perms = settings["permissions"]
    assert {"WebFetch", "WebSearch", "Read(./.env)"} <= set(perms["deny"])
    assert not any(rule in ("Edit", "Write", "Bash", "Read") for rule in perms["allow"])
    assert [rule for rule in perms["allow"] if rule.startswith("Bash")] == ["Bash(python3 *check_notice.py*)"]
    assert "Edit(./out/**)" in perms["allow"]
    assert "defaultMode" not in perms or perms["defaultMode"] != "bypassPermissions"
    assert "guard_out_dir.py" in json.dumps(settings["hooks"]["PreToolUse"])
    assert "log_tool_call.py" in json.dumps(settings["hooks"]["PostToolUse"])


def test_mcp_json_has_no_secrets():
    raw = (ROOT / ".mcp.json").read_text(encoding="utf-8")
    config = json.loads(raw)
    assert set(config["mcpServers"]) == {"repair-desk"}
    assert not re.search(r"(?i)key|token|secret|password|authorization|sk-ant", raw)


def test_code_does_not_define_agents_or_bypass_permissions():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "app").glob("*.py"))
    assert "bypassPermissions" not in code
    assert not re.search(r"\bagents\s*=", code)
    assert not re.search(r"\bsystem_prompt\s*=", code)


def test_no_api_key_in_repository_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and not {".venv", ".git", "__pycache__", "data"} & set(path.parts) and path.name != ".env":
            if path.suffix in {".py", ".md", ".json", ".toml", ".html", ".example", ".txt"}:
                assert "sk-ant-" not in path.read_text(encoding="utf-8", errors="ignore") or path.name.startswith("test_"), path


def test_sandbox_for_the_only_command():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["allowUnsandboxedCommands"] is False      # žádný únik přes dangerouslyDisableSandbox
    assert sandbox["autoAllowBashIfSandboxed"] is False      # Bash jen podle allow pravidla výše
    assert sandbox["network"] == {"allowedDomains": [], "strictAllowlist": True}
    assert {"./.env", "./data"} <= set(sandbox["filesystem"]["denyRead"])
    assert {"./.claude", "./docs"} <= set(sandbox["filesystem"]["denyWrite"])
    assert {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"} <= {v["name"] for v in sandbox["credentials"]["envVars"]}
    # failIfUnavailable je false kvůli agentům bez příkazů na Windows; Bash proto hlídá hook
    bash_hooks = [h["command"] for e in settings["hooks"]["PreToolUse"] if e["matcher"] == "Bash" for h in e["hooks"]]
    assert sandbox["failIfUnavailable"] is False and len(bash_hooks) == 1 and "guard_bash.py" in bash_hooks[0]
