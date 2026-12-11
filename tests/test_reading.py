"""The engine's read-only API (`inventory_lens.reading`), which the desktop app's Data tab
reads through: for a Synthetic Organization with two Segmentation Runs, it returns what the
matching tools return, writes nothing to the Workspace and appends nothing to its LLM log."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from conftest import Engine, new_session
from inventory_lens import reading
from inventory_lens.errors import EngineError
from test_run_results import _baseline_run, _second_run

pytestmark = pytest.mark.anyio


def _contents(workspace: str) -> dict[str, str]:
    """Every file in the Workspace, by path, with a digest of its bytes."""
    root = Path(workspace)
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


async def _two_runs(engine: Engine, tmp_path: Path) -> str:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    return workspace


async def test_it_returns_what_the_tools_return_and_writes_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _two_runs(engine, tmp_path)
    tools: dict[str, Any] = {
        "open": await engine.call("open_workspace", workspace=workspace),
        "landscape": await engine.call("summarize_data_landscape", workspace=workspace),
        "runs": await engine.call("list_segmentation_runs", workspace=workspace),
        "latest": await engine.call("read_segmentation_run", workspace=workspace),
        "first": await engine.call("read_segmentation_run", workspace=workspace, run="1"),
        "items": await engine.call("look_up_items", workspace=workspace),
        "filtered": await engine.call(
            "look_up_items", workspace=workspace, run="0001", classes={"ABC": "A"}, page=1),
        "compared": await engine.call("compare_segmentation_runs", workspace=workspace),
        "changed": await engine.call(
            "compare_segmentation_runs", workspace=workspace, earlier="1", later="2",
            segmentation="ABC", from_class="A", to_class="B"),
    }
    # Last, since a Workspace's `last_activity` is the time of its latest LLM log entry.
    tools["find"] = await engine.call("find_workspaces", folder=str(tmp_path))
    before = _contents(workspace)

    read: dict[str, Any] = {
        "find": reading.workspaces(str(tmp_path)),
        "open": reading.workspace(workspace),
        "landscape": reading.data_landscape_summary(workspace),
        "runs": reading.segmentation_runs(workspace),
        "latest": reading.segmentation_run(workspace),
        "first": reading.segmentation_run(workspace, "1"),
        "items": reading.items(workspace),
        "filtered": reading.items(workspace, "0001", classes={"ABC": "A"}, page=1),
        "compared": reading.run_comparison(workspace),
        "changed": reading.run_comparison(
            workspace, "1", "2", segmentation="ABC", from_class="A", to_class="B"),
    }

    assert _contents(workspace) == before
    assert read["find"] == tools["find"]
    assert read["open"] == {key: value for key, value in tools["open"].items()
                            if key != "created"}
    assert read["landscape"] == tools["landscape"]
    assert read["runs"] == tools["runs"] and len(read["runs"]["runs"]) == 2
    assert read["latest"] == tools["latest"] and read["latest"]["run"] == "0002"
    assert read["first"] == tools["first"] and read["first"]["run"] == "0001"
    assert read["items"] == tools["items"]
    assert read["filtered"] == tools["filtered"] and read["filtered"]["total"] > 0
    # The tool also says where it wrote the Item list; reading writes no files.
    assert read["compared"] == {key: value for key, value in tools["compared"].items()
                                if key not in ("files", "output_language")}
    assert read["compared"]["segmentations"]["ABC"]["changed"] > 0
    assert read["changed"] == tools["changed"] and read["changed"]["total"] > 0


async def test_the_workspace_reads_as_the_engine_for_a_vendor_returns_it(
    engine: Engine, tmp_path: Path
) -> None:
    """The app's Data tab reads a Workspace as its own engine, started for the Workspace's
    vendor, opens it: the notice names that vendor, and counts only if acknowledged for it."""
    workspace = await _two_runs(engine, tmp_path)  # acknowledged with no vendor (the plugin)
    async with new_session(vendor="Google") as app:
        for_google = await app.call("open_workspace", workspace=workspace)
    plugin = await engine.call("open_workspace", workspace=workspace)
    before = _contents(workspace)

    read_for_google = reading.workspace(workspace, "Google")
    read_plain = reading.workspace(workspace)

    assert _contents(workspace) == before
    assert read_for_google == {k: v for k, v in for_google.items() if k != "created"}
    assert read_plain == {k: v for k, v in plugin.items() if k != "created"}
    assert "Google" in read_for_google["notice"]
    assert read_for_google["notice_acknowledged"] is False
    assert read_plain["notice_acknowledged"] is True


async def test_a_run_comparison_writes_no_item_list(engine: Engine, tmp_path: Path) -> None:
    workspace = await _two_runs(engine, tmp_path)
    before = _contents(workspace)

    compared = reading.run_comparison(workspace)

    assert compared["comparable"] is True
    assert "files" not in compared
    assert _contents(workspace) == before
    assert not (Path(workspace) / "runs" / "0002" / "class_changes.csv").exists()


async def test_the_data_landscape_summary_is_not_recorded_for_confirmation(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _two_runs(engine, tmp_path)
    waiting = Path(workspace) / "proposals" / "data_landscape.yaml"
    assert not waiting.exists()

    summary = reading.data_landscape_summary(workspace)

    assert summary["confirmed"] is True
    assert summary["measures"]["items"]["value"] == 120
    assert not waiting.exists()


async def test_it_refuses_what_the_tools_refuse_in_the_same_words(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _two_runs(engine, tmp_path)
    unknown = await engine.call_error("read_segmentation_run", workspace=workspace, run="7")
    backwards = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, earlier="2", later="1")
    bad_class = await engine.call_error(
        "look_up_items", workspace=workspace, classes={"ABC": "Q"})
    before = _contents(workspace)

    with pytest.raises(EngineError) as read_unknown:
        reading.segmentation_run(workspace, "7")
    with pytest.raises(EngineError) as read_backwards:
        reading.run_comparison(workspace, "2", "1")
    with pytest.raises(EngineError) as read_bad_class:
        reading.items(workspace, classes={"ABC": "Q"})

    assert str(read_unknown.value) in unknown
    assert str(read_backwards.value) in backwards
    assert str(read_bad_class.value) in bad_class
    assert _contents(workspace) == before


async def test_there_is_nothing_to_read_where_there_is_no_workspace(tmp_path: Path) -> None:
    with pytest.raises(EngineError, match="No Workspace"):
        reading.workspace(str(tmp_path / "inventory-lens"))
    assert list(tmp_path.iterdir()) == []
