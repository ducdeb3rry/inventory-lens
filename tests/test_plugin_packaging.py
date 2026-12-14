"""The plugin's MCP config launches the engine with no manual Python setup.

The plugin pins the engine to its published version (`inventory-lens==<version>`), which
does not exist on PyPI until the release is published. So these tests build the wheel
the release would publish and launch the plugin's own config with the pin pointed at it.
"""

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from inventory_lens.workspace import Workspace

pytestmark = [pytest.mark.anyio, pytest.mark.packaging]

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out), str(PLUGIN_ROOT)],
                   check=True, capture_output=True)
    (built,) = out.glob("inventory_lens-*.whl")
    return built


def test_the_wheel_carries_the_defaults_and_the_server_entry_point(wheel: Path) -> None:
    manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        entry_points = next(
            archive.read(n).decode() for n in names if n.endswith(".dist-info/entry_points.txt")
        )
    assert "inventory_lens/defaults/base.yaml" in names
    assert "inventory-lens-mcp = inventory_lens.server:main" in entry_points
    assert "inventory-lens-weekly-check = inventory_lens.weekly_check:main" in entry_points
    assert "inventory-lens-app = inventory_lens.app.main:main" in entry_points
    assert "inventory_lens/app/page.html" in names
    assert wheel.name.startswith(f"inventory_lens-{manifest['version']}-")


def test_the_plugins_engine_installs_none_of_the_apps_parts(wheel: Path) -> None:
    """The plugin's engine, installed as the plugin installs it, has no window library and
    no LiteLLM: those come only with the app's extra."""
    assert shutil.which("uvx")
    found = subprocess.run(
        ["uvx", "--from", str(wheel), "python", "-c",
         "import importlib.util as u; print([m for m in ('litellm', 'webview', 'mcp') "
         "if u.find_spec(m)])"],
        check=True, capture_output=True, text=True)
    assert found.stdout.strip().splitlines()[-1] == "['mcp']"


async def test_the_plugin_mcp_config_launches_the_engine_with_its_tools(
    wheel: Path, tmp_path: Path,
) -> None:
    assert shutil.which("uvx"), "uvx is how the plugin launches the engine"
    manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())
    config = manifest["mcpServers"]["inventory-lens"]
    pin = f"inventory-lens=={manifest['version']}"
    assert pin in config["args"], "the plugin launches the engine at its own version"
    args = [str(wheel) if arg == pin else arg for arg in config["args"]]
    server = StdioServerParameters(command=config["command"], args=args, env=dict(os.environ))

    async with Client(server) as client:
        listed = await client.list_tools()
        # A real tool call through the launched engine: creating a Workspace writes its
        # files (and DuckDB database), which is where Windows and macOS differ from Linux.
        folder = tmp_path / "project"
        folder.mkdir()
        opened = await client.call_tool(
            "open_workspace",
            {"workspace": str(folder / "inventory-lens"), "create": True,
             "organization": "Platform check"},
        )
        found = await client.call_tool("find_workspaces", {"folder": str(folder)})

    assert not opened.is_error, opened
    assert not found.is_error, found
    assert (folder / "inventory-lens").is_dir()
    assert "Platform check" in json.dumps(found.structured_content)
    tools = listed if isinstance(listed, list) else listed.tools
    assert {tool.name for tool in tools} == {
        "find_workspaces",
        "open_workspace",
        "acknowledge_notice",
        "register_data_source",
        "profile_data_source",
        "suggest_field_mapping",
        "validate_field_mapping",
        "confirm_field_mapping",
        "measure_data_update",
        "confirm_data_update",
        "set_weekly_check",
        "show_weekly_check",
        "remove_weekly_check",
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
        "read_segmentation_run",
        "look_up_items",
        "compare_segmentation_runs",
        "record_advice",
        "render_class_policies",
        "render_classes_workbook",
        "set_output_language",
    }


def test_the_weekly_check_command_runs_at_the_plugins_pinned_version(
    wheel: Path, tmp_path: Path,
) -> None:
    """The scheduled task runs `uvx --from inventory-lens==<version>
    inventory-lens-weekly-check <workspace>`: launched that way, with the pin pointed at the
    wheel, it skips a Workspace with no Export Folder and changes nothing."""
    assert shutil.which("uvx"), "uvx is how the scheduled task launches the Weekly Check"
    workspace = Workspace.create(str(tmp_path / "inventory-lens")).root
    before = {path.name: path.read_bytes() for path in workspace.iterdir()}

    result = subprocess.run(
        ["uvx", "--from", str(wheel), "inventory-lens-weekly-check", str(workspace)],
        capture_output=True, text=True, check=False, env=dict(os.environ), timeout=600)

    assert result.returncode == 0, result.stderr
    assert "no Export Folder" in result.stdout
    assert {path.name: path.read_bytes() for path in workspace.iterdir()} == before
