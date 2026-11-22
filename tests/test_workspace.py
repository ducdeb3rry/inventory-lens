import json
from pathlib import Path

import pytest
import yaml

from conftest import Engine, new_session
from test_run_history import _confirmed_hand_plan

pytestmark = pytest.mark.anyio


async def test_opening_a_new_workspace_writes_its_layout_with_the_notice_unacknowledged(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = tmp_path / "inventory-lens"

    result = await engine.call("open_workspace", workspace=str(workspace), create=True)

    assert result["created"] is True
    assert result["notice_acknowledged"] is False
    assert "sent to the LLM" in result["notice"]
    state = yaml.safe_load((workspace / "workspace.yaml").read_text())
    assert state["notice"]["acknowledged"] is False
    assert yaml.safe_load((workspace / "data_sources.yaml").read_text()) == {"data_sources": []}


async def test_acknowledging_the_notice_is_remembered_when_the_workspace_is_reopened(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)

    acknowledged = await engine.call("acknowledge_notice", workspace=workspace)
    reopened = await engine.call("open_workspace", workspace=workspace)

    assert acknowledged["notice_acknowledged"] is True
    assert reopened["created"] is False
    assert reopened["notice_acknowledged"] is True


# --- Finding existing Workspaces and creating one only when asked --------------------


def _files_under(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def _last_logged_at(workspace: Path) -> str:
    lines = (workspace / "llm_log.jsonl").read_text().splitlines()
    return str(json.loads(lines[-1])["at"])


async def test_opening_a_folder_with_no_workspace_is_refused_without_the_create_flag(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    refusal = await engine.call_error("open_workspace", workspace=str(project / "inventory-lens"))

    assert "No Workspace" in refusal
    assert "create" in refusal
    assert _files_under(project) == []


async def test_creating_a_workspace_in_an_empty_folder_needs_the_flag_and_records_the_organization(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = tmp_path / "project" / "inventory-lens"

    created = await engine.call(
        "open_workspace", workspace=str(workspace), create=True, organization="Minh's 3PL",
    )
    reopened = await engine.call("open_workspace", workspace=str(workspace))

    assert created["created"] is True
    assert created["organization"] == "Minh's 3PL"
    assert reopened["created"] is False
    assert reopened["organization"] == "Minh's 3PL"
    assert yaml.safe_load((workspace / "workspace.yaml").read_text())["organization"] == "Minh's 3PL"


async def test_opening_the_project_folder_is_refused_and_names_the_workspace_inside_it(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    existing = project / "inventory-lens"
    await engine.call("open_workspace", workspace=str(existing), create=True)
    before = _files_under(project)

    refusal = await engine.call_error("open_workspace", workspace=str(project))

    assert str(existing.resolve()) in refusal
    assert _files_under(project) == before
    assert not (project / "workspace.yaml").exists()


async def test_creating_a_workspace_around_inside_or_next_to_an_existing_one_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    existing = project / "inventory-lens"
    await engine.call("open_workspace", workspace=str(existing), create=True)
    before = _files_under(tmp_path)

    around = await engine.call_error("open_workspace", workspace=str(project), create=True)
    inside = await engine.call_error(
        "open_workspace", workspace=str(existing / "acme"), create=True
    )
    next_to = await engine.call_error(
        "open_workspace", workspace=str(project / "boreal"), create=True
    )

    for refusal in (around, inside, next_to):
        assert str(existing.resolve()) in refusal
    # Only a Workspace next to the existing one may be created, and only if the Analyst insists.
    assert "alongside_existing" in next_to
    assert "alongside_existing" not in around and "alongside_existing" not in inside
    assert _files_under(tmp_path) == before


async def test_a_workspace_next_to_an_existing_one_is_created_when_the_analyst_insists(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    await engine.call("open_workspace", workspace=str(project / "acme"), create=True)

    created = await engine.call(
        "open_workspace", workspace=str(project / "boreal"), create=True,
        alongside_existing=True,
    )
    still_refused = await engine.call_error(
        "open_workspace", workspace=str(project), create=True, alongside_existing=True,
    )

    assert created["created"] is True
    assert str((project / "acme").resolve()) in still_refused


async def test_no_workspaces_are_found_in_a_project_without_one(
    engine: Engine, tmp_path: Path
) -> None:
    (tmp_path / "data").mkdir()

    found = await engine.call("find_workspaces", folder=str(tmp_path))

    assert found["workspaces"] == []
    assert "inventory-lens/" in found["default_location"]
    assert _files_under(tmp_path) == ["data"]


async def test_a_workspace_is_found_with_its_organization_last_activity_and_step_reached(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    workspace = project / "inventory-lens"
    await engine.call("open_workspace", workspace=str(workspace), create=True, organization="Acme")
    await engine.call("acknowledge_notice", workspace=str(workspace))
    log_before = (workspace / "llm_log.jsonl").read_text()

    async with new_session() as later:
        found = (await later.call("find_workspaces", folder=str(project)))["workspaces"]

    assert found == [{
        "workspace": str(workspace.resolve()),
        "organization": "Acme",
        "last_activity": _last_logged_at(workspace),
        "data_sources": [],
        "progress": {
            "notice_acknowledged": True,
            "data_sources_registered": 0,
            "field_mapping_confirmed": False,
            "data_landscape_confirmed": False,
            "discovery_complete": False,
            "segmentation_plan": None,
            "segmentation_runs": 0,
        },
        "step_reached": "Notice acknowledged, no Data Source registered yet",
    }]
    # Looking does not count as activity.
    assert (workspace / "llm_log.jsonl").read_text() == log_before


async def test_several_workspaces_are_found_each_with_how_far_it_has_got(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    advanced = await _confirmed_hand_plan(engine, project)
    await engine.call("run_segmentation", workspace=advanced)
    await engine.call("run_segmentation", workspace=advanced)
    fresh = project / "boreal"
    await engine.call(
        "open_workspace", workspace=str(fresh), create=True, organization="Boreal",
        alongside_existing=True,
    )

    found = (await engine.call("find_workspaces", folder=str(project)))["workspaces"]

    by_path = {entry["workspace"]: entry for entry in found}
    assert set(by_path) == {str(Path(advanced).resolve()), str(fresh.resolve())}
    done = by_path[str(Path(advanced).resolve())]
    assert done["organization"] is None  # created without one, as 0.1.0 Workspaces were
    assert done["data_sources"] == ["moves", "items"]
    assert done["progress"] == {
        "notice_acknowledged": True,
        "data_sources_registered": 2,
        "field_mapping_confirmed": True,
        "data_landscape_confirmed": True,
        "discovery_complete": True,
        "segmentation_plan": "confirmed",
        "segmentation_runs": 2,
    }
    assert done["step_reached"] == "Discovery complete, Segmentation Plan confirmed, 2 Segmentation Runs"
    assert by_path[str(fresh.resolve())]["step_reached"] == "Workspace created, notice not yet acknowledged"


async def test_workspaces_are_found_up_to_three_levels_below_the_folder(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    shallow = project / "a" / "b" / "c"
    deep = project / "x" / "y" / "z" / "too-deep"
    hidden = project / ".cache" / "inventory-lens"
    for folder in (shallow, deep, hidden):
        await engine.call("open_workspace", workspace=str(folder), create=True)

    found = (await engine.call("find_workspaces", folder=str(project)))["workspaces"]
    itself = (await engine.call("find_workspaces", folder=str(shallow)))["workspaces"]

    assert [entry["workspace"] for entry in found] == [str(shallow.resolve())]
    assert [entry["workspace"] for entry in itself] == [str(shallow.resolve())]


async def test_the_tools_name_the_default_workspace_location(
    engine: Engine, tmp_path: Path
) -> None:
    described = await engine.describe()

    assert "inventory-lens/" in described.instructions
    for tool in ("open_workspace", "find_workspaces"):
        assert "inventory-lens/" in described.tools[tool], tool
