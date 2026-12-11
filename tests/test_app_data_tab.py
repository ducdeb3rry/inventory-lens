"""The desktop app's Data tab: the open Workspace read through the engine's read-only API.
Each call returns what `inventory_lens.reading` returns (and so what the matching tool
returns, tests/test_reading.py), writes nothing to the Workspace, appends nothing to its LLM
log, and confirms nothing.

The app's server is started for real, as in tests/test_app_server.py, and spoken to over HTTP."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import anyio
import pytest

from conftest import new_session
from inventory_lens import reading
from inventory_lens.app import web
from test_app_server import Running, app  # noqa: F401  (the running app fixture)
from test_run_results import _baseline_run, _second_run

PAGE = Path(web.__file__).with_name("page.html")


def _contents(workspace: str) -> dict[str, str]:
    root = Path(workspace)
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


@pytest.fixture
def two_runs(tmp_path: Path) -> str:
    """A Synthetic Organization's Workspace with two Segmentation Runs, made through the
    engine's tools."""

    async def make() -> str:
        async with new_session() as engine:
            workspace, _ = await _baseline_run(engine, tmp_path / "project")
            await _second_run(engine, workspace)
            return workspace

    return anyio.run(make)


def test_the_data_tab_shows_what_the_engine_returns_and_writes_nothing(
    app: Running, two_runs: str  # noqa: F811
) -> None:
    assert app.call("open", {"workspace": two_runs})["workspace"]["workspace"] == two_runs
    before = _contents(two_runs)

    data = app.call("data")
    landscape = app.call("landscape")
    latest = app.call("run")
    first = app.call("run", {"run": "0001"})
    items = app.call("items", {"run": "0002", "classes": {"ABC": "A", "XYZ": ""}, "page": 1})
    compared = app.call("comparison", {"earlier": "0001", "later": "0002"})
    cell = app.call("comparison", {"earlier": "0001", "later": "0002", "segmentation": "ABC",
                                   "from_class": "A", "to_class": "B", "page": 1})

    assert _contents(two_runs) == before
    assert data["status"] == reading.workspace(two_runs)
    assert data["runs"] == reading.segmentation_runs(two_runs)["runs"]
    assert data["workspace"] == reading.workspaces(str(Path(two_runs).parent))["workspaces"][0]
    assert landscape["landscape"] == reading.data_landscape_summary(two_runs)
    assert latest["run"] == reading.segmentation_run(two_runs)
    assert first["run"] == reading.segmentation_run(two_runs, "0001")
    assert items["items"] == reading.items(two_runs, "0002", classes={"ABC": "A"})
    assert items["items"]["filters"] == {"classes": {"ABC": "A"}}
    assert compared["comparison"] == reading.run_comparison(two_runs, "0001", "0002")
    assert cell["comparison"] == reading.run_comparison(
        two_runs, "0001", "0002", segmentation="ABC", from_class="A", to_class="B", page=1)
    assert not (Path(two_runs) / "runs" / "0002" / "class_changes.csv").exists()
    assert _contents(two_runs) == before


def test_a_refusal_reaches_the_page_in_the_engines_words(
    app: Running, two_runs: str  # noqa: F811
) -> None:
    app.call("open", {"workspace": two_runs})
    before = _contents(two_runs)

    refused = app.call("run", {"run": "7"})
    backwards = app.call("comparison", {"earlier": "0002", "later": "0001"})

    assert refused["error"] == "generic" and "7" in refused["reason"]
    assert backwards["error"] == "generic" and "earlier" in backwards["reason"]
    assert _contents(two_runs) == before


def test_nothing_is_read_without_an_open_workspace(app: Running) -> None:  # noqa: F811
    for name in ("data", "landscape", "run", "items", "comparison"):
        assert app.call(name) == {"error": "no_workspace"}


def test_a_workspace_not_yet_mapped_has_no_landscape_but_its_status_is_shown(
    app: Running, tmp_path: Path  # noqa: F811
) -> None:
    created = app.call("create", {"workspace": str(tmp_path / "project" / "inventory-lens"),
                                  "organization": "Acme 3PL"})["workspace"]["workspace"]
    before = _contents(created)

    data = app.call("data")
    landscape = app.call("landscape")

    assert data["status"]["organization"] == "Acme 3PL"
    assert data["workspace"]["progress"]["field_mapping_confirmed"] is False
    assert data["runs"] == []
    assert landscape["error"] == "generic" and "Field Mapping" in landscape["reason"]
    assert _contents(created) == before


def test_the_page_calls_only_the_apps_routes_and_none_confirms() -> None:
    page = PAGE.read_text(encoding="utf-8")
    called = set(re.findall(r'(?:call|read)\("([\w-]+)"', page))
    assert {"data", "landscape", "run", "items", "comparison"} <= called
    assert called <= set(web.CALLS)
    assert not [name for name in web.CALLS if "confirm" in name or "acknowledge" in name]
    assert 'id="pending"' in page
