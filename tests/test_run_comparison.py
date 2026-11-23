"""Run Comparison: two kept Segmentation Runs compared per method and per Combined
Segmentation, driven through the engine's tools against Synthetic Organizations. Expected
counts are read from the runs' own classes files, which the engine wrote."""

import csv
from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from conftest import Engine, new_session
from test_run_results import _baseline_run, _classes_file, _confirmed_run, _second_run
from test_segmentation import HAND_MOVEMENTS, _hand_made
from test_segmentation_levels import STOCKING_POINTS, _at_level, _multi_site

pytestmark = pytest.mark.anyio

NO_CLASS = "no_class"
PAGE_SIZE = 50


def _cells(segmentation: dict[str, Any]) -> dict[tuple[str, str], int]:
    return {(cell["from"], cell["to"]): cell["items"] for cell in segmentation["grid"]}


def _expected_cells(workspace: str, earlier: str, later: str, column: str) -> Counter[Any]:
    before = {(r["client"], r["item_code"]): r[column] or NO_CLASS
              for r in _classes_file(workspace, earlier)}
    after = {(r["client"], r["item_code"]): r[column] or NO_CLASS
             for r in _classes_file(workspace, later)}
    return Counter((before[key], after[key]) for key in before.keys() & after.keys())


def _changes_file(workspace: str, run: str) -> list[dict[str, str]]:
    path = Path(workspace) / "runs" / run / "class_changes.csv"
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


async def _hand_runs(engine: Engine, tmp_path: Path) -> str:
    """A hand-made Workspace without an Item Master (so its Items are those with
    Movements) with one run."""
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await _confirmed_run(engine, workspace)
    return workspace


async def _next_data(engine: Engine, workspace: str, tmp_path: Path, extra: str,
                     without: str | None = None, confirm: bool = True) -> dict[str, Any] | None:
    """Change the Movements file, Profile it again, draft the same plan again and run it
    (unless `confirm` is false: the plan is then left for the test to change)."""
    moves = tmp_path / "moves.csv"
    lines = moves.read_text().splitlines(keepends=True)
    kept = [line for line in lines if without is None or f",{without}," not in line]
    moves.write_text("".join(kept) + extra)
    await engine.call("profile_data_source", workspace=workspace, name="moves")
    await engine.call("validate_field_mapping", workspace=workspace, mapping=_mapping())
    await engine.call("confirm_field_mapping", workspace=workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return await _confirmed_run(engine, workspace) if confirm else None


def _mapping() -> dict[str, Any]:
    return {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    }}


# --- Which runs ------------------------------------------------------------------------


async def test_the_default_pair_is_the_latest_run_against_the_one_before(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 60, "B": 90}, "reasoning": "Another look."}}}},
    })
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert (comparison["earlier"], comparison["later"]) == ("0002", "0003")
    assert comparison["comparable"] is True


async def test_any_two_runs_can_be_compared_by_number(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 60, "B": 90}, "reasoning": "Another look."}}}},
    })
    await _confirmed_run(engine, workspace)

    comparison = await engine.call(
        "compare_segmentation_runs", workspace=workspace, earlier="1", later="0003"
    )

    assert (comparison["earlier"], comparison["later"]) == ("0001", "0003")
    assert _cells(comparison["segmentations"]["ABC"]) == dict(
        _expected_cells(workspace, "0001", "0003", "abc_class")
    )
    assert (Path(workspace) / "runs" / "0003" / "class_changes.csv").is_file()
    assert not (Path(workspace) / "runs" / "0002" / "class_changes.csv").exists()


async def test_one_run_alone_has_nothing_to_compare(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)

    error = await engine.call_error("compare_segmentation_runs", workspace=workspace)

    assert "at least two Segmentation Runs" in error
    assert "run_segmentation" in error


async def test_a_run_not_kept_a_run_with_itself_and_a_reversed_pair_are_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    unknown = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, earlier="0001", later="0009")
    same = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, earlier="2", later="0002")
    reversed_ = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, earlier="0002", later="0001")
    one_only = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, later="0002")

    assert "no Segmentation Run '0009'" in unknown and "0001, 0002" in unknown
    assert "itself" in same
    assert "earlier" in reversed_ and "0001" in reversed_
    assert "both" in one_only


# --- Identical runs, a plan change, a data change --------------------------------------


async def test_identical_runs_have_no_class_changes(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["reading"] == "identical"
    assert comparison["plan_changes"] == []
    assert comparison["data_changes"] == []
    assert comparison["items_new_in_later"] == 0 and comparison["items_gone_from_earlier"] == 0
    assert comparison["items_in_both"] == 120
    for name in ("ABC", "XYZ", "FSN", "HML", "ABC-XYZ", "Lifecycle Class"):
        segmentation = comparison["segmentations"][name]
        assert segmentation["changed"] == 0, name
        assert segmentation["unchanged"] == 120, name
        assert all(cell["from"] == cell["to"] for cell in segmentation["grid"]), name
    assert comparison["files"]["rows"] == 0
    assert _changes_file(workspace, "0002") == []


async def test_a_plan_change_is_named_and_its_class_changes_are_the_plans(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["reading"] == "plan_only"
    assert comparison["data_changes"] == []
    (change,) = comparison["plan_changes"]
    assert change["area"] == "method" and change["method"] == "ABC"
    assert change["setting"] == "abc.cut_offs"
    assert change["later"] == {"A": 50, "B": 80}
    assert change["earlier"] != change["later"]
    abc = comparison["segmentations"]["ABC"]
    assert abc["changed"] > 0
    assert _cells(abc) == dict(_expected_cells(workspace, "0001", "0002", "abc_class"))
    assert comparison["segmentations"]["XYZ"]["changed"] == 0
    # The Combined Segmentation that joins ABC moves with it; the rest does not.
    assert comparison["segmentations"]["ABC-XYZ"]["changed"] == abc["changed"]


async def test_each_plan_choice_that_differs_is_named(engine: Engine, tmp_path: Path) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.basis": {
            "value": "hits", "reasoning": "Hits drive the work."}}}},
        "choices": {"segmentation_level": {
            "value": "items_within_each_client", "reasoning": "Per Client."}},
    })
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    named = {(c["area"], c.get("method"), c["setting"]) for c in comparison["plan_changes"]}
    assert ("method", "ABC", "abc.basis") in named
    assert ("choice", None, "segmentation_level") in named
    basis = next(c for c in comparison["plan_changes"] if c["setting"] == "abc.basis")
    assert (basis["earlier"], basis["later"]) == ("units_picked", "hits")
    # Items warehouse-wide and within each Client share their keys: compared, not refused.
    assert comparison["comparable"] is True
    assert comparison["reading"] == "plan_only"


async def test_a_data_change_names_the_data_source_and_no_plan_choice(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_runs(engine, tmp_path)
    await _next_data(engine, workspace, tmp_path, "2025-12-30,ACME,A6,PICK,40\n")

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["reading"] == "data_only"
    assert comparison["data_changes"] == ["moves"]
    assert comparison["plan_changes"] == []
    abc = comparison["segmentations"]["ABC"]
    assert abc["changed"] > 0
    assert _cells(abc) == dict(_expected_cells(workspace, "0001", "0002", "abc_class"))
    changed = {r["item_code"]: r for r in _changes_file(workspace, "0002")}
    assert changed["A6"]["abc_class_from"] == "C"
    assert changed["A6"]["abc_class_to"] != "C"
    assert changed["A6"]["change"] == "changed"


async def test_a_plan_and_a_data_change_together_are_both_named(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_runs(engine, tmp_path)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 70, "B": 90}, "reasoning": "Smaller A."}}}},
    })
    await _next_data(
        engine, workspace, tmp_path, "2025-12-30,ACME,A6,PICK,40\n", confirm=False
    )
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 70, "B": 90}, "reasoning": "Smaller A."}}}},
    })
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["reading"] == "plan_and_data"
    assert comparison["data_changes"] == ["moves"]
    assert [c["setting"] for c in comparison["plan_changes"]] == ["abc.cut_offs"]


# --- Items new in or gone from the later run -------------------------------------------


async def test_items_new_in_or_gone_from_the_later_run_are_counted_not_compared(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_runs(engine, tmp_path)
    await _next_data(engine, workspace, tmp_path, "2025-06-15,ACME,A9,PICK,12\n", without="A6")

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["items_new_in_later"] == 1
    assert comparison["items_gone_from_earlier"] == 1
    assert comparison["items_in_both"] == 5
    assert comparison["segmentations"]["ABC"]["items_compared"] == 5
    rows = {r["item_code"]: r for r in _changes_file(workspace, "0002")}
    assert rows["A9"]["change"] == "new"
    assert rows["A9"]["abc_class_from"] == "" and rows["A9"]["abc_class_to"] != ""
    assert rows["A6"]["change"] == "gone"
    assert rows["A6"]["abc_class_from"] == "C" and rows["A6"]["abc_class_to"] == ""


async def test_an_item_that_became_new_or_obsolete_changes_its_lifecycle_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_runs(engine, tmp_path)
    # A first Movement on the last day makes an Item New and keeps it out of ABC.
    await _next_data(engine, workspace, tmp_path, "2025-12-31,ACME,A6,PICK,40\n")

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    lifecycle = comparison["segmentations"]["Lifecycle Class"]
    assert lifecycle["classes"] == ["New", "Obsolete"]
    assert _expected_cells(workspace, "0001", "0002", "lifecycle_class") == Counter(
        {(cell["from"], cell["to"]): cell["items"] for cell in lifecycle["grid"]}
    )


# --- Combined Segmentations and the grids -----------------------------------------------


async def test_a_combined_segmentation_is_compared_cell_by_cell(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    combined = comparison["segmentations"]["ABC-XYZ"]
    assert combined["column"] == "abc_xyz_class"
    assert "AX" in combined["classes"] and len(combined["classes"]) == 9
    assert _cells(combined) == dict(_expected_cells(workspace, "0001", "0002", "abc_xyz_class"))
    assert combined["changed"] + combined["unchanged"] == combined["items_compared"]
    assert comparison["segmentations"]["ABC"]["classes"] == ["A", "B", "C"]


async def test_a_method_applied_in_only_one_run_is_named_not_compared(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"HML": {"included": False, "reasoning": "Not wanted."}},
    })
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["only_in_earlier"] == ["HML"]
    assert "HML" not in comparison["segmentations"]
    assert any(c["setting"] == "included" and c["method"] == "HML"
               for c in comparison["plan_changes"])


# --- Segmentation Levels that cannot be matched -----------------------------------------


async def test_runs_at_levels_whose_rows_cannot_be_matched_are_not_compared(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _confirmed_run(engine, workspace)
    await _at_level(engine, workspace, STOCKING_POINTS)
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["comparable"] is False
    assert "Stocking Points" in comparison["reason"] and "Items" in comparison["reason"]
    assert "segmentations" not in comparison and "files" not in comparison
    assert any(c["setting"] == "segmentation_level" for c in comparison["plan_changes"])
    assert not (Path(workspace) / "runs" / "0002" / "class_changes.csv").exists()


async def test_stocking_point_runs_are_compared_by_item_and_site(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, STOCKING_POINTS)
    await _confirmed_run(engine, workspace)
    await _confirmed_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    assert comparison["comparable"] is True
    assert comparison["stocking_points_in_both"] > 0
    assert "items_in_both" not in comparison
    assert comparison["segmentations"]["ABC"]["stocking_points_compared"] > 0
    header = (Path(workspace) / "runs" / "0002" / "class_changes.csv").read_text().splitlines()[0]
    assert header.startswith("client,item_code,site,change,")


# --- The files, and what chat carries ----------------------------------------------------


async def test_the_files_hold_the_item_list_and_the_result_holds_no_item(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)

    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)

    folder = Path(workspace) / "runs" / "0002"
    assert comparison["files"] == {
        "csv": str(folder / "class_changes.csv"), "xlsx": str(folder / "class_changes.xlsx"),
        "rows": comparison["files"]["rows"],
    }
    rows = _changes_file(workspace, "0002")
    assert len(rows) == comparison["files"]["rows"] > 0
    assert {r["change"] for r in rows} == {"changed"}
    moved = {(r["client"], r["item_code"]) for r in rows}
    assert moved == {(r["client"], r["item_code"])
                     for r, b in zip(_classes_file(workspace, "0002"),
                                     _classes_file(workspace, "0001"))
                     if r["abc_class"] != b["abc_class"]}
    codes = {r["item_code"] for r in _classes_file(workspace, "0002")}
    assert not [code for code in codes if code in str(comparison)]
    assert "items" not in comparison


async def test_the_workbook_is_in_the_output_language_with_a_glossary_sheet(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    await engine.call("set_output_language", workspace=workspace, language="vietnamese")

    await engine.call("compare_segmentation_runs", workspace=workspace)

    book = openpyxl.load_workbook(Path(workspace) / "runs" / "0002" / "class_changes.xlsx")
    assert len(book.sheetnames) == 2
    changes, glossary = (book[name] for name in book.sheetnames)
    header = [str(cell.value) for cell in changes[1]]
    assert header[:2] == ["Khách hàng", "Mã hàng"]
    assert not any(value in header for value in ("abc_class_from", "Change"))
    assert any("0001" in value for value in header) and any("0002" in value for value in header)
    terms = {row[1].value for row in glossary.iter_rows(min_row=2)}
    assert "Căn cứ ABC: số lượng đã lấy" in terms
    assert "Nhóm A (ABC)" in terms
    csv_header = (Path(workspace) / "runs" / "0002" / "class_changes.csv").read_text(
        encoding="utf-8").splitlines()[0]
    assert csv_header.startswith("client,item_code,change,")


async def test_the_comparison_is_read_from_kept_files_by_a_later_session(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    first = await engine.call("compare_segmentation_runs", workspace=workspace)

    async with new_session() as later:
        again = await later.call("compare_segmentation_runs", workspace=workspace)

    assert again == first


# --- Paging the Items of a comparison -----------------------------------------------------


async def _abc_changes(engine: Engine, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    workspace, _ = await _baseline_run(engine, tmp_path)
    await _second_run(engine, workspace)
    return workspace, await engine.call("compare_segmentation_runs", workspace=workspace)


async def test_a_filter_returns_the_matching_rows_of_the_comparison_not_the_counts(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, counts = await _abc_changes(engine, tmp_path)

    found = await engine.call(
        "compare_segmentation_runs", workspace=workspace, segmentation="abc",
        from_class="A", to_class="B",
    )

    expected = [r for r in _changes_file(workspace, "0002")
                if r["abc_class_from"] == "A" and r["abc_class_to"] == "B"]
    assert found["total"] == len(expected) == _cells(counts["segmentations"]["ABC"])[("A", "B")]
    assert [i["item_code"] for i in found["items"]] == [r["item_code"] for r in expected]
    assert found["items"][0]["classes"]["ABC"] == {"from": "A", "to": "B"}
    assert found["items"][0]["change"] == "changed"
    assert found["filters"] == {"segmentation": "ABC", "from_class": "A", "to_class": "B"}
    assert (found["earlier"], found["later"], found["page"]) == ("0001", "0002", 1)
    assert "segmentations" not in found


async def test_no_filter_stays_counts_only_and_a_page_alone_pages_every_row(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, counts = await _abc_changes(engine, tmp_path)

    paged = await engine.call("compare_segmentation_runs", workspace=workspace, page=1)

    assert "items" not in counts
    assert paged["total"] == counts["files"]["rows"]
    assert paged["pages"] == 2 and paged["next_page"] == 2 and len(paged["items"]) == PAGE_SIZE
    second = await engine.call("compare_segmentation_runs", workspace=workspace, page=2)
    assert second["next_page"] is None
    assert len(paged["items"]) + len(second["items"]) == counts["files"]["rows"]


async def test_filters_combine_and_a_segmentation_alone_means_its_class_differs(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, counts = await _abc_changes(engine, tmp_path)

    moved = await engine.call(
        "compare_segmentation_runs", workspace=workspace, segmentation="ABC")
    xyz = await engine.call(
        "compare_segmentation_runs", workspace=workspace, segmentation="XYZ")
    to_c = await engine.call(
        "compare_segmentation_runs", workspace=workspace, segmentation="ABC", to_class="C",
        change="changed")

    assert moved["total"] == counts["segmentations"]["ABC"]["changed"]
    assert xyz["total"] == 0 and xyz["items"] == [] and xyz["pages"] == 0
    assert to_c["total"] == _cells(counts["segmentations"]["ABC"])[("B", "C")]


async def test_new_and_gone_items_are_found_by_change(engine: Engine, tmp_path: Path) -> None:
    workspace = await _hand_runs(engine, tmp_path)
    await _next_data(engine, workspace, tmp_path, "2025-06-15,ACME,A9,PICK,12\n", without="A6")

    new = await engine.call("compare_segmentation_runs", workspace=workspace, change="new")
    gone = await engine.call("compare_segmentation_runs", workspace=workspace, change="gone")

    assert [i["item_code"] for i in new["items"]] == ["A9"]
    assert [i["item_code"] for i in gone["items"]] == ["A6"]
    assert gone["items"][0]["classes"]["ABC"] == {"from": "C", "to": None}


async def test_a_filter_the_comparison_cannot_have_is_refused_naming_what_it_has(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, _ = await _abc_changes(engine, tmp_path)

    method = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, segmentation="VED")
    klass = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, segmentation="ABC", from_class="Q")
    alone = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, to_class="A")
    kind = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, change="moved")
    page = await engine.call_error(
        "compare_segmentation_runs", workspace=workspace, segmentation="ABC", page=9)

    assert "no 'VED'" in method and "ABC-XYZ" in method
    assert "no class 'Q'" in klass and "A, B, C" in klass
    assert "segmentation" in alone
    assert "changed, new, gone" in kind
    assert "no page 9" in page


async def test_filters_on_runs_that_cannot_be_compared_say_so_instead(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _confirmed_run(engine, workspace)
    await _at_level(engine, workspace, STOCKING_POINTS)
    await _confirmed_run(engine, workspace)

    found = await engine.call("compare_segmentation_runs", workspace=workspace, change="new")

    assert found["comparable"] is False and "items" not in found
