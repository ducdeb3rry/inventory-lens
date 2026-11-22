"""The README tells the Analyst what the engine actually says and does."""

import json
from pathlib import Path

from headless_eval.plugin import ENGINE_TOOLS
from inventory_lens.notice import NOTICE

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()


def test_the_readme_quotes_the_one_time_notice_exactly() -> None:
    assert f"> {NOTICE}" in README


def test_the_maintainer_section_points_at_the_release_wizard() -> None:
    assert "scripts/release-wizard.sh" in README
    assert (Path(__file__).resolve().parents[1] / "scripts" / "release-wizard.sh").exists()


def test_the_permission_rule_names_the_plugins_engine_tools() -> None:
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    (server,) = manifest["mcpServers"]
    prefix = f"mcp__plugin_{manifest['name']}_{server}__"

    # Checked against a real install: Claude Code names the tools this way.
    assert f'"allow": ["{prefix}*"]' in README
    assert f'"ask": ["{prefix}run_segmentation"]' in README
    assert prefix + "*" == ENGINE_TOOLS
