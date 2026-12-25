"""Plugin a marketplace (bonus): plugin je aktuální kopie .claude/ a marketplace na něj ukazuje."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_plugin  # noqa: E402

PLUGIN = ROOT / "plugins" / "domovnik"


def files(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


def test_committed_plugin_is_up_to_date(tmp_path):
    fresh = build_plugin.build(tmp_path / "domovnik")
    assert files(fresh) == files(PLUGIN), "Plugin je zastaralý: spusťte `uv run python scripts/build_plugin.py`"


def test_plugin_contains_all_agents_skill_and_hooks():
    names = files(PLUGIN).keys()
    for agent in ("doc-advisor", "repair-desk", "notice-writer", "dispatcher"):
        assert f"agents/{agent}.md" in names
    assert "skills/house-notice/SKILL.md" in names
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert set(hooks) == {"PreToolUse", "PostToolUse", "PostToolUseFailure"}
    commands = json.dumps(hooks)
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/guard_out_dir.py" in commands and "CLAUDE_PROJECT_DIR" not in commands


def test_dispatcher_uses_namespaced_subagents_in_plugin():
    text = (PLUGIN / "agents" / "dispatcher.md").read_text(encoding="utf-8")
    assert "tools: Agent(domovnik:doc-advisor, domovnik:repair-desk, domovnik:notice-writer)" in text
    assert "`domovnik:repair-desk`" in text


def test_marketplace_points_to_plugin():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    [entry] = market["plugins"]
    assert entry["name"] == manifest["name"] == "domovnik"
    assert entry["version"] == manifest["version"]
    assert (ROOT / entry["source"]).resolve() == PLUGIN.resolve()
