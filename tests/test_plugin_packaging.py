"""The plugin's MCP config launches the engine with no manual Python setup."""

import json
import os
import shutil
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

pytestmark = pytest.mark.anyio

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("uvx") is None, reason="uvx is how the plugin launches the engine")
async def test_the_plugin_mcp_config_launches_the_engine_with_its_tools() -> None:
    config = json.loads((PLUGIN_ROOT / ".mcp.json").read_text())["mcpServers"]["inventory-lens"]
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
    }
