"""The plugin's side of the Segmentation Run gate: the run tool is never pre-approved,
so the host asks the Analyst each time, and the instructions forbid calling it unasked."""

from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_the_plugin_does_not_pre_approve_the_run_tool() -> None:
    configs = [*(PLUGIN_ROOT / ".claude-plugin").glob("*.json"),
               *(PLUGIN_ROOT / ".claude").glob("**/*.json")]

    assert configs
    for config in configs:
        assert "run_segmentation" not in config.read_text(encoding="utf-8"), config.name


def test_the_instructions_forbid_a_segmentation_run_unless_the_analyst_asks() -> None:
    skill = (PLUGIN_ROOT / "skills" / "discovery" / "SKILL.md").read_text(encoding="utf-8")

    assert "Never call `run_segmentation` unless the Analyst explicitly asks" in skill
