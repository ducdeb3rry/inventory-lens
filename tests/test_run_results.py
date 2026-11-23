"""Reading a past Segmentation Run back, and looking up its Items or Stocking Points, driven
through the engine's tools against Synthetic Organizations. Every expected Item list is
read from the run's own classes file, which the engine wrote."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, new_session
from test_data_treatments import _lifecycle
from test_segmentation import _baseline
from test_segmentation_levels import STOCKING_POINTS, _at_level, _multi_site

pytestmark = pytest.mark.anyio

PAGE_SIZE = 50


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _classes_file(workspace: str, run: str) -> list[dict[str, str]]:
    with (Path(workspace) / "runs" / run / "classes.csv").open(newline="") as stream:
        return list(csv.DictReader(stream))


def _codes(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(row["client"], row["item_code"]) for row in rows]


async def _confirmed_run(engine: Engine, workspace: str) -> dict[str, Any]:
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return await engine.call("run_segmentation", workspace=workspace)


async def _baseline_run(engine: Engine, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    """The clean baseline's 120 Items, run with the drafted plan (ABC, XYZ, FSN, HML and
    ABC-XYZ)."""
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace, await _confirmed_run(engine, workspace)


async def _second_run(engine: Engine, workspace: str) -> dict[str, Any]:
    """A second run with a smaller ABC A class."""
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 50, "B": 80}, "reasoning": "The Analyst wants a smaller A class.",
        }}}},
    })
    return await _confirmed_run(engine, workspace)


async def _all_pages(engine: Engine, workspace: str, **filters: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    page: int | None = 1
    while page is not None:
        result = await engine.call("look_up_items", workspace=workspace, page=page, **filters)
        found += result["items"]
        page = result["next_page"]
    return found


# --- Reading a run back -----------------------------------------------------------------


async def test_reading_back_gives_the_latest_run_by_default_as_saved_in_its_folder(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    second = await _second_run(engine, workspace)

    # A later host session reads the run back from the Workspace alone.
    async with new_session() as later:
        read = await later.call("read_segmentation_run", workspace=workspace)

    folder = Path(workspace) / "runs" / "0002"
    assert read["run"] == second["run"] == "0002"
    assert read["folder"] == str(folder.resolve())
    assert read["ran_at"] == _yaml(folder / "run.yaml")["ran_at"]
    assert read["segmentation_level"] == "items_warehouse_wide"
    assert read["class_summary"] == second["class_summary"] == _yaml(folder / "class_summary.yaml")
    assert read["class_policies"] == second["class_policies"]
    assert read["class_policies"] == _yaml(folder / "class_policies.yaml")
    assert read["policy_library_version"] == second["class_policies"]["policy_library_version"]
    assert read["plan_summary"]["methods"]["ABC"]["parameters"]["abc.cut_offs"] == {
        "A": 50, "B": 80,
    }
    assert read["overrides"] == {}
    assert read["advice"] == {}
    assert read["runs"] == ["0001", "0002"]


async def test_reading_back_a_run_by_number_gives_that_run_not_the_latest(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, first = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    by_id = await engine.call("read_segmentation_run", workspace=workspace, run="0001")
    by_number = await engine.call("read_segmentation_run", workspace=workspace, run="1")

    assert by_id == by_number
    assert by_id["run"] == "0001"
    assert by_id["class_summary"] == first["class_summary"]
    assert by_id["plan_summary"]["methods"]["ABC"]["parameters"]["abc.cut_offs"] == {
        "A": 80, "B": 95,
    }


async def test_reading_back_gives_the_advice_recorded_on_the_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)
    advice = "Keep ACME's A Items in the golden zone nearest the dispatch doors."
    await engine.call(
        "record_advice", workspace=workspace, run=run["run"], segmentation="ABC",
        class_name="A", advice=advice,
    )

    read = await engine.call("read_segmentation_run", workspace=workspace)

    assert read["advice"] == {"ABC": {"A": {
        "advice": advice,
        "recorded_at": _yaml(Path(workspace) / "runs" / "0001" / "advice.yaml")
        ["advice"]["ABC"]["A"]["recorded_at"],
    }}}


async def test_an_unknown_run_number_is_refused_naming_the_runs_kept(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)

    read = await engine.call_error("read_segmentation_run", workspace=workspace, run="0042")
    looked_up = await engine.call_error("look_up_items", workspace=workspace, run="7")

    assert "no Segmentation Run '0042'" in read
    assert "no Segmentation Run '0007'" in looked_up
    for error in (read, looked_up):
        assert "Runs: 0001." in error


async def test_reading_back_before_any_run_is_refused(engine: Engine, tmp_path: Path) -> None:
    workspace = await _baseline(engine, tmp_path)

    read = await engine.call_error("read_segmentation_run", workspace=workspace)
    looked_up = await engine.call_error("look_up_items", workspace=workspace)

    for error in (read, looked_up):
        assert "no Segmentation Run yet" in error
        assert "run_segmentation" in error


# --- Looking up Items -------------------------------------------------------------------


async def test_items_come_a_page_at_a_time_with_the_total_and_the_next_page(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    expected = _classes_file(workspace, "0001")

    first = await engine.call("look_up_items", workspace=workspace)
    last = await engine.call("look_up_items", workspace=workspace, page=3)

    assert len(expected) == 120
    assert (first["total"], first["page"], first["pages"], first["page_size"]) == (
        120, 1, 3, PAGE_SIZE,
    )
    assert first["next_page"] == 2
    assert len(first["items"]) == PAGE_SIZE
    assert (last["page"], last["next_page"], len(last["items"])) == (3, None, 20)
    assert first["run"] == "0001"
    assert first["segmentation_level"] == "items_warehouse_wide"
    # Every page together is the classes file, in its order.
    assert _codes(await _all_pages(engine, workspace)) == _codes(expected)


async def test_a_page_past_the_last_is_refused(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)

    past = await engine.call_error("look_up_items", workspace=workspace, page=4)
    zero = await engine.call_error("look_up_items", workspace=workspace, page=0)

    assert "page 4" in past and "3 pages" in past
    assert "page 0" in zero


async def test_each_item_gives_its_classes_file_row_with_numbers_as_numbers(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    row = _classes_file(workspace, "0001")[0]

    (item,) = (await engine.call(
        "look_up_items", workspace=workspace, client=row["client"], item_code=row["item_code"],
    ))["items"]

    assert list(item) == list(row)
    for column, value in row.items():
        if column in ("client", "item_code") or column.endswith("_class"):
            assert item[column] == (value or None), column
        else:
            assert item[column] == pytest.approx(float(value)), column
    assert item["lifecycle_class"] is None
    assert isinstance(item["units_picked"], int)


async def test_items_are_looked_up_by_client(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    expected = [row for row in _classes_file(workspace, "0001") if row["client"] == "BOREAL"]

    found = await engine.call("look_up_items", workspace=workspace, client="BOREAL")

    assert found["total"] == len(expected) == 40
    assert found["filters"] == {"client": "BOREAL"}
    assert _codes(found["items"]) == _codes(expected)


async def test_an_item_is_looked_up_by_its_item_code_across_clients(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    row = _classes_file(workspace, "0001")[5]

    found = await engine.call("look_up_items", workspace=workspace, item_code=row["item_code"])
    unknown = await engine.call("look_up_items", workspace=workspace, item_code="NOPE-1")

    assert _codes(found["items"]) == [(row["client"], row["item_code"])]
    assert found["items"][0]["abc_class"] == row["abc_class"]
    assert (unknown["total"], unknown["items"], unknown["next_page"]) == (0, [], None)
    assert unknown["pages"] == 0


async def test_items_are_looked_up_by_the_class_of_each_method(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)
    rows = _classes_file(workspace, "0001")

    abc_a = await _all_pages(engine, workspace, classes={"ABC": "A"})
    fsn_f = await _all_pages(engine, workspace, classes={"FSN": "F"})
    both = await _all_pages(engine, workspace, classes={"ABC": "C", "HML": "L"})

    assert _codes(abc_a) == _codes([row for row in rows if row["abc_class"] == "A"])
    (a,) = [entry for entry in run["class_summary"]["ABC"]["classes"] if entry["class"] == "A"]
    assert len(abc_a) == a["items"]
    assert _codes(fsn_f) == _codes([row for row in rows if row["fsn_class"] == "F"])
    assert _codes(both) == _codes(
        [row for row in rows if row["abc_class"] == "C" and row["hml_class"] == "L"]
    )


async def test_items_are_looked_up_by_a_combined_segmentation_cell(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)
    rows = _classes_file(workspace, "0001")

    ax = await engine.call("look_up_items", workspace=workspace, classes={"ABC-XYZ": "AX"})
    acme_ax = await engine.call(
        "look_up_items", workspace=workspace, client="ACME", classes={"ABC-XYZ": "AX"},
    )

    grid = run["class_summary"]["ABC-XYZ"]["grid"]
    assert ax["total"] == grid["A"]["X"]["items"]
    assert _codes(ax["items"]) == _codes([row for row in rows if row["abc_xyz_class"] == "AX"])
    assert acme_ax["total"] == run["class_summary"]["ABC-XYZ"]["by_client"]["ACME"]["grid"][
        "A"]["X"]["items"]
    assert _codes(acme_ax["items"]) == _codes(
        [row for row in rows if row["abc_xyz_class"] == "AX" and row["client"] == "ACME"]
    )
    assert acme_ax["filters"] == {"client": "ACME", "classes": {"ABC-XYZ": "AX"}}


async def test_a_class_filter_the_run_does_not_have_is_refused_naming_what_it_has(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)

    method = await engine.call_error("look_up_items", workspace=workspace, classes={"VED": "V"})
    class_ = await engine.call_error("look_up_items", workspace=workspace, classes={"ABC": "D"})
    cell = await engine.call_error(
        "look_up_items", workspace=workspace, classes={"ABC-XYZ": "XA"},
    )
    lifecycle = await engine.call_error(
        "look_up_items", workspace=workspace, lifecycle_class="Dormant",
    )
    site = await engine.call_error("look_up_items", workspace=workspace, site="HCM")

    assert "'VED'" in method and "ABC, XYZ, FSN, HML, ABC-XYZ" in method
    assert "no class 'D'" in class_ and "A, B, C" in class_
    assert "no class 'XA'" in cell and "AX" in cell
    assert "'Dormant'" in lifecycle and "New, Obsolete" in lifecycle
    assert "Stocking Points" in site and "items_warehouse_wide" in site


async def test_a_looked_up_run_by_number_is_that_run(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    first = await _all_pages(engine, workspace, run="0001", classes={"ABC": "A"})
    latest = await engine.call("look_up_items", workspace=workspace, classes={"ABC": "A"})

    assert _codes(first) == _codes(
        [row for row in _classes_file(workspace, "0001") if row["abc_class"] == "A"]
    )
    assert latest["run"] == "0002"
    assert latest["total"] == len(
        [row for row in _classes_file(workspace, "0002") if row["abc_class"] == "A"]
    )
    assert latest["total"] < len(first)


# --- Stocking Points and Lifecycle Classes ----------------------------------------------


async def test_a_stocking_point_run_is_read_back_and_looked_up_by_site(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, STOCKING_POINTS)
    run = await _confirmed_run(engine, workspace)
    rows = _classes_file(workspace, run["run"])
    site = rows[0]["site"]

    read = await engine.call("read_segmentation_run", workspace=workspace)
    found = await engine.call("look_up_items", workspace=workspace, site=site)
    at_site_a = await engine.call(
        "look_up_items", workspace=workspace, site=site, classes={"ABC": "A"},
    )

    assert read["segmentation_level"] == STOCKING_POINTS
    assert read["class_summary"] == run["class_summary"]
    assert found["segmentation_level"] == STOCKING_POINTS
    assert "items" not in found
    expected = [row for row in rows if row["site"] == site]
    assert found["total"] == len(expected) > 0
    assert [(row["client"], row["item_code"], row["site"]) for row in found["stocking_points"]] \
        == [(row["client"], row["item_code"], row["site"]) for row in expected]
    assert at_site_a["total"] == run["class_summary"]["ABC"]["sites"][site]["classes"][0][
        "stocking_points"]
    assert {row["abc_class"] for row in at_site_a["stocking_points"]} == {"A"}


async def test_items_kept_out_as_new_or_obsolete_are_looked_up_by_their_lifecycle_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _lifecycle(engine, tmp_path)
    await _confirmed_run(engine, workspace)

    new = await engine.call("look_up_items", workspace=workspace, lifecycle_class="New")
    obsolete = await engine.call("look_up_items", workspace=workspace, lifecycle_class="obsolete")
    obsolete_a = await engine.call(
        "look_up_items", workspace=workspace, lifecycle_class="Obsolete", classes={"ABC": "C"},
    )

    assert [row["item_code"] for row in new["items"]] == ["FRESH"]
    assert new["items"][0]["lifecycle_class"] == "New"
    # Kept out of ABC, a New Item has no ABC class.
    assert new["items"][0]["abc_class"] is None
    assert [row["item_code"] for row in obsolete["items"]] == ["OLD", "OLD2"]
    assert obsolete["filters"] == {"lifecycle_class": "Obsolete"}
    assert obsolete_a["total"] == 0
