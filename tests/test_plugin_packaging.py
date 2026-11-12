"""The plugin's MCP config launches the engine with no manual Python setup."""

import json
import os
import shutil
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

pytestmark = [pytest.mark.anyio, pytest.mark.packaging]

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


async def test_the_plugin_mcp_config_launches_the_engine_with_its_tools() -> None:
    assert shutil.which("uvx"), "uvx is how the plugin launches the engine"
    manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())
    config = manifest["mcpServers"]["inventory-lens"]
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_ROOT)) for arg in config["args"]]
    server = StdioServerParameters(command=config["command"], args=args, env=dict(os.environ))

    async with Client(server) as client:
        listed = await client.list_tools()

    tools = listed if isinstance(listed, list) else listed.tools
    assert {tool.name for tool in tools} == {
        "open_workspace",
        "acknowledge_notice",
        "register_data_source",
        "profile_data_source",
        "suggest_field_mapping",
        "validate_field_mapping",
        "confirm_field_mapping",
        "record_interview_answer",
        "set_interview_topic_status",
        "record_criticality_rules",
        "summarize_ved_classes",
        "propose_ved_classes",
        "confirm_ved_classes",
        "summarize_data_landscape",
        "record_discrepancy",
        "resolve_discrepancy",
        "confirm_data_landscape",
        "complete_discovery",
        "check_feasibility",
        "render_discovery_report",
        "record_report_narrative",
        "draft_segmentation_plan",
        "update_segmentation_plan",
        "confirm_segmentation_plan",
        "run_segmentation",
        "list_segmentation_runs",
        "record_advice",
        "render_class_policies",
    }
