"""Appending: Movements and Stock Snapshots may take several Data Sources, such as one export
per month. The Field Mapping maps one part to all of them with one set of columns; the
Canonical Model reads them together. Where two of them cover the same days, the engine
measures the overlap (the days, and the rows that look identical) and the Analyst chooses
to keep the newer file for those days, or to cancel: both are never kept, and the engine
never removes duplicates on its own. A new file is appended through a Data Update, beside
replacing, only on the Analyst's Confirmation."""

import copy
import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace, complete_discovery
from synthetic import generate
from test_segmentation import BASELINE_MAPPING

pytestmark = pytest.mark.anyio

HEADER = ["movement_date", "client", "item_code", "movement_type", "quantity", "order_ref",
          "order_line"]


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _rows(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        header, *rows = csv.reader(stream)
    assert header == HEADER
    return rows


def _write(path: Path, rows: list[list[str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)
    return path


def _baseline(tmp_path: Path) -> dict[str, Path]:
    return generate("clean-baseline-3pl", tmp_path / "data", seed=1).data_sources


def _halves(tmp_path: Path) -> tuple[Path, Path, Path]:
    """clean-baseline-3pl's Item Master, and its Movements split into two files: January
    to June, and July to December."""
    baseline = _baseline(tmp_path)
    rows = _rows(baseline["movements"])
    first = _write(tmp_path / "split" / "movements_h1.csv",
                   [row for row in rows if row[0] < "2025-07-01"])
    second = _write(tmp_path / "split" / "movements_h2.csv",
                    [row for row in rows if row[0] >= "2025-07-01"])
    return baseline["item_master"], first, second


def _appended_mapping(*names: str, **extra: Any) -> dict[str, Any]:
    mapping = copy.deepcopy(BASELINE_MAPPING)
    movements = mapping["movements"]
    del movements["data_source"]
    movements["data_sources"] = list(names)
    movements.update(extra)
    return mapping


async def _mapped(engine: Engine, folder: Path, files: list[Path],
                  mapping: dict[str, Any]) -> str:
    workspace = await acknowledged_workspace(engine, folder)
    for path in files:
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    await complete_discovery(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return await engine.call("run_segmentation", workspace=workspace)


# --- Several Data Sources in the Field Mapping ------------------------------------------


async def test_two_movements_files_give_the_same_classes_as_one_combined_file(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path / "one")
    combined = await _mapped(engine, tmp_path / "one", list(baseline.values()),
                             BASELINE_MAPPING)
    items, first, second = _halves(tmp_path / "two")
    mapping = _appended_mapping("movements_h1", "movements_h2")
    workspace = await acknowledged_workspace(engine, tmp_path / "two")
    for path in (items, first, second):
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    validated = await engine.call("validate_field_mapping", workspace=workspace,
                                  mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    one = await _run(engine, combined)
    two = await _run(engine, workspace)

    assert two["class_summary"] == one["class_summary"]
    assert (Path(two["folder"]) / "classes.csv").read_bytes() == (
        Path(one["folder"]) / "classes.csv").read_bytes()
    evidence = validated["evidence"]["parts"]["movements"]
    assert evidence["data_sources"] == ["movements_h1", "movements_h2"]
    assert evidence["rows"] == 6000
    assert evidence["fields"]["date"]["date_parse_rate"] == 1.0
    assert evidence["movement_types"]["coverage"] == 1.0
    appended = evidence["appended"]
    assert [(s["data_source"], s["first"], s["last"], s["rows_left_out"])
            for s in appended["data_sources"]] == [
        ("movements_h1", "2025-01-01", "2025-06-30", 0),
        ("movements_h2", "2025-07-01", "2025-12-31", 0)]
    assert sum(s["rows"] for s in appended["data_sources"]) == 6000
    assert appended["overlaps"] == []
    assert appended["rows_kept"] == 6000
    assert set(validated["data_sources"]) == {"item_master", "movements_h1", "movements_h2"}
    # The Data Landscape Summary shows each appended Data Source and its date range.
    part = summary["parts"]["movements"]
    assert "data_source" not in part
    assert [(s["data_source"], s["first_date"], s["last_date"]) for s in part["data_sources"]] == [
        ("movements_h1", "2025-01-01", "2025-06-30"),
        ("movements_h2", "2025-07-01", "2025-12-31")]
    assert summary["measures"]["movements"]["value"] == 6000
    assert summary["measures"]["history_days"]["value"] == 365
    # Each appended file keeps its own snapshot and its own Profile.
    for name, last in (("movements_h1", "2025-06-30"), ("movements_h2", "2025-12-31")):
        kept = _yaml(Path(workspace) / "snapshots" / name / "snapshot.yaml")
        assert kept["parts"]["movements"]["dates"]["last"] == last
        profile = await engine.call("profile_data_source", workspace=workspace, name=name)
        assert profile["row_count"] < 6000
        assert profile["data_issues_cover"] == ["movements_h1", "movements_h2"]
    report = await engine.call("render_discovery_report", workspace=workspace)
    assert "movements_h1 (2025-01-01 to 2025-06-30)" in report["report"]


async def test_the_data_sources_are_read_in_the_order_they_were_registered(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second = _halves(tmp_path)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (items, first, second):
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    validated = await engine.call("validate_field_mapping", workspace=workspace,
                                  mapping=_appended_mapping("movements_h2", "movements_h1"))

    assert validated["evidence"]["parts"]["movements"]["data_sources"] == [
        "movements_h1", "movements_h2"]
    assert validated["field_mapping"]["movements"]["data_sources"] == [
        "movements_h1", "movements_h2"]


async def test_only_movements_and_stock_snapshots_take_several_data_sources(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second = _halves(tmp_path)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (items, first, second):
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    mapping = _appended_mapping("movements_h1", "movements_h2")
    mapping["item_master"] = {**mapping["item_master"], "data_sources": ["item_master"]}
    del mapping["item_master"]["data_source"]
    both = _appended_mapping("movements_h1", "movements_h2")
    both["movements"]["data_source"] = "movements_h1"

    item_master = await engine.call_error("validate_field_mapping", workspace=workspace,
                                          mapping=mapping)
    given_twice = await engine.call_error("validate_field_mapping", workspace=workspace,
                                          mapping=both)

    assert "item_master" in item_master and "one Data Source" in item_master
    assert "data_source" in given_twice and "data_sources" in given_twice


async def test_appended_files_must_have_every_column_the_field_mapping_maps(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second = _halves(tmp_path)
    renamed = tmp_path / "split" / "movements_renamed.csv"
    header, rest = second.read_text(encoding="utf-8").split("\n", 1)
    renamed.write_text(header.replace("quantity", "qty") + "\n" + rest, encoding="utf-8")
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (items, first, renamed):
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    refused = await engine.call_error(
        "validate_field_mapping", workspace=workspace,
        mapping=_appended_mapping("movements_h1", "movements_renamed"))

    assert "movements_renamed" in refused and "'quantity'" in refused
    assert "same columns" in refused


# --- Overlapping days -------------------------------------------------------------------


def _overlapping(tmp_path: Path) -> tuple[Path, Path, Path, int]:
    """January to July, and July to December: July is in both files, row for row."""
    items, first, second = _halves(tmp_path)
    july = [row for row in _rows(second) if row[0] < "2025-08-01"]
    _write(first, _rows(first) + july)
    return items, first, second, len(july)


async def test_overlapping_files_are_measured_and_need_the_analysts_choice(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second, july = _overlapping(tmp_path)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (items, first, second):
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    validated = await engine.call("validate_field_mapping", workspace=workspace,
                                  mapping=_appended_mapping("movements_h1", "movements_h2"))
    refused = await engine.call_error("confirm_field_mapping", workspace=workspace)
    keep_both = await engine.call_error(
        "validate_field_mapping", workspace=workspace,
        mapping=_appended_mapping("movements_h1", "movements_h2", overlapping_days="keep_both"))
    chosen = await engine.call(
        "validate_field_mapping", workspace=workspace,
        mapping=_appended_mapping("movements_h1", "movements_h2",
                                  overlapping_days="keep_newer_file"))
    await engine.call("confirm_field_mapping", workspace=workspace)
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    appended = validated["evidence"]["parts"]["movements"]["appended"]
    assert appended["overlaps"] == [{
        "earlier": "movements_h1", "later": "movements_h2",
        "first": "2025-07-01", "last": "2025-07-31", "days": 31,
        "earlier_rows": july, "later_rows": july, "identical_rows": july,
    }]
    assert appended["overlapping_days"] is None
    assert validated["evidence"]["parts"]["movements"]["rows"] == 6000 + july
    assert "2025-07-01" in refused and "31 days" in refused
    assert "keep_newer_file" in refused and "movements_h2" in refused
    assert "keep_both" in keep_both and "never" in keep_both
    kept = chosen["evidence"]["parts"]["movements"]["appended"]
    assert kept["overlapping_days"] == "keep_newer_file"
    assert [s["rows_left_out"] for s in kept["data_sources"]] == [july, 0]
    assert kept["rows_kept"] == 6000
    # Keeping the newer file for July counts each July Movement once.
    assert summary["measures"]["movements"]["value"] == 6000
    assert [s["rows_left_out"] for s in summary["parts"]["movements"]["data_sources"]] == [
        july, 0]


# --- Appending through a Data Update ---------------------------------------------------


async def _first_half_with_a_run(engine: Engine, tmp_path: Path) -> tuple[str, Path]:
    """A Workspace over the Item Master and January-to-June Movements, registered as
    `movements`, with Segmentation Run 0001; and the July-to-December file."""
    items, first, second = _halves(tmp_path)
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(items))
    await engine.call("register_data_source", workspace=workspace, path=str(first),
                      name="movements")
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    await _run(engine, workspace)
    return workspace, second


async def test_the_next_months_file_is_measured_for_appending_and_appended_on_confirmation(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, second = await _first_half_with_a_run(engine, tmp_path)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(second))
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements", how="append",
                                  name="movements_h2")
    opened = await engine.call("open_workspace", workspace=workspace)
    refused = await engine.call_error("run_segmentation", workspace=workspace)

    appending = measured["if_appended"]
    assert appending["possible"] is True
    assert appending["data_sources"] == ["movements"]
    part = appending["parts"]["movements"]
    assert part["current"] == [
        {"data_source": "movements", "first": "2025-01-01", "last": "2025-06-30"}]
    assert part["new"] == {"first": "2025-07-01", "last": "2025-12-31"}
    assert part["overlap"] == {"days": 0, "ranges": [], "rows_left_out": 0, "new_rows": 0,
                               "identical_rows": 0}
    # Replacing would leave the first half out; appending keeps it.
    assert measured["parts"]["movements"]["dates"]["left_out_if_replaced"] == [
        {"first": "2025-01-01", "last": "2025-06-30"}]
    assert confirmed["data_source"] == "movements_h2"
    assert confirmed["how"] == "appended"
    assert confirmed["appended_to"] == ["movements"]
    assert confirmed["by"]["path"] == str(second.resolve())
    to_validate = confirmed["field_mapping_to_validate"]
    assert to_validate["movements"]["data_sources"] == ["movements", "movements_h2"]
    assert "data_source" not in to_validate["movements"]
    assert to_validate["item_master"] == BASELINE_MAPPING["item_master"]
    sources = [s["name"] for s in _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]]
    assert sources == ["item_master", "movements", "movements_h2"]
    update = opened["data_update"]
    assert update["data_sources"] == [{
        "data_source": "movements_h2", "how": "appended", "appended_to": ["movements"],
        "confirmed_at": confirmed["confirmed_at"], "by": str(second.resolve()),
    }]
    assert not any(step["done"] for step in update["to_do_again"])
    # The plan was drafted from fewer Data Sources: a Stale Plan, as for a replaced file.
    assert opened["segmentation_plan"]["stale"] is True
    assert opened["segmentation_plan"]["changed_data_sources"] == ["movements_h2"]
    assert "movements_h2" in refused and "appended" in refused
    assert opened["data_landscape_confirmed"] is False


async def test_after_appending_discovery_is_done_again_and_the_run_comparison_names_the_file(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, second = await _first_half_with_a_run(engine, tmp_path)
    cut_offs = {"value": {"A": 70, "B": 90}, "reasoning": "The Analyst wants a smaller A class."}
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": cut_offs}}}})
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call("measure_data_update", workspace=workspace, data_source="movements",
                      path=str(second))
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements", how="append", name="movements_h2")
    stale_mapping = await engine.call_error("summarize_data_landscape", workspace=workspace)

    await engine.call("profile_data_source", workspace=workspace, name="movements_h2")
    await engine.call("validate_field_mapping", workspace=workspace,
                      mapping=confirmed["field_mapping_to_validate"])
    await engine.call("confirm_field_mapping", workspace=workspace)
    await complete_discovery(engine, workspace)
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    second_run = await engine.call("run_segmentation", workspace=workspace)
    compared = await engine.call("compare_segmentation_runs", workspace=workspace)
    first_read = await engine.call("read_segmentation_run", workspace=workspace, run="0001")
    opened = await engine.call("open_workspace", workspace=workspace)

    assert "movements_h2" in stale_mapping and "appended" in stale_mapping
    assert drafted["carried_over"] == [
        {"setting": "methods.ABC.parameters.abc.cut_offs", "value": {"A": 70, "B": 90}}]
    assert drafted["status"] == "draft"
    assert second_run["run"] == "0002"
    assert compared["data_changes"] == ["movements_h2"]
    assert compared["reading"] == "plan_and_data"
    assert first_read["run"] == "0001"
    assert opened["data_update"] is None
    history = _yaml(Path(workspace) / "data_updates.yaml")["data_updates"]
    assert history[-1]["how"] == "appended"
    assert history[-1]["overlapping_days"] is None


def _corrected_december(tmp_path: Path, baseline: Path) -> tuple[Path, int, int]:
    """A corrected export of December: its first 10 rows with another quantity, and its
    last 5 rows gone. Returns the file, December's rows before, and the rows after."""
    december = [row for row in _rows(baseline) if row[0] >= "2025-12-01"]
    corrected = [[*row[:4], str(int(row[4]) + 1), *row[5:]] if index < 10 else row
                 for index, row in enumerate(december[:-5])]
    return _write(tmp_path / "corrected" / "movements_dec.csv", corrected), len(december), len(
        corrected)


async def _full_year_with_a_run(engine: Engine, tmp_path: Path) -> tuple[str, Path]:
    baseline = _baseline(tmp_path)
    workspace = await _mapped(engine, tmp_path, list(baseline.values()), BASELINE_MAPPING)
    await _run(engine, workspace)
    return workspace, baseline["movements"]


async def test_an_overlapping_file_is_appended_keeping_the_newer_file_for_its_days(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, movements = await _full_year_with_a_run(engine, tmp_path)
    corrected, before, after = _corrected_december(tmp_path, movements)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(corrected))
    unchosen = await engine.call_error("confirm_data_update", workspace=workspace,
                                       data_source="movements", how="append")
    keep_both = await engine.call_error("confirm_data_update", workspace=workspace,
                                        data_source="movements", how="append",
                                        overlapping_days="keep_both")
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements", how="append",
                                  overlapping_days="keep_newer_file")
    await engine.call("profile_data_source", workspace=workspace, name="movements_dec")
    validated = await engine.call("validate_field_mapping", workspace=workspace,
                                  mapping=confirmed["field_mapping_to_validate"])
    await engine.call("confirm_field_mapping", workspace=workspace)
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    overlap = measured["if_appended"]["parts"]["movements"]["overlap"]
    assert overlap == {
        "days": 31, "ranges": [{"first": "2025-12-01", "last": "2025-12-31"}],
        "rows_left_out": before, "new_rows": after, "identical_rows": after - 10,
    }
    assert "31 days" in unchosen and "keep_newer_file" in unchosen
    assert "cancel" in unchosen
    assert "never" in keep_both
    # The file is named after itself by default.
    assert confirmed["data_source"] == "movements_dec"
    assert confirmed["field_mapping_to_validate"]["movements"]["overlapping_days"] == (
        "keep_newer_file")
    appended = validated["evidence"]["parts"]["movements"]["appended"]
    assert [s["rows_left_out"] for s in appended["data_sources"]] == [before, 0]
    assert summary["measures"]["movements"]["value"] == 6000 - before + after
    history = _yaml(Path(workspace) / "data_updates.yaml")["data_updates"]
    assert history[-1]["overlapping_days"] == "keep_newer_file"


async def test_cancelling_an_overlapping_append_changes_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, movements = await _full_year_with_a_run(engine, tmp_path)
    corrected, _, _ = _corrected_december(tmp_path, movements)
    registered = (Path(workspace) / "data_sources.yaml").read_text(encoding="utf-8")

    await engine.call("measure_data_update", workspace=workspace, data_source="movements",
                      path=str(corrected))
    # The Analyst cancels: confirm_data_update is not called.
    opened = await engine.call("open_workspace", workspace=workspace)
    again = await engine.call("run_segmentation", workspace=workspace)

    assert (Path(workspace) / "data_sources.yaml").read_text(encoding="utf-8") == registered
    assert opened["data_update"] is None
    assert opened["segmentation_plan"]["stale"] is False
    assert again["run"] == "0002"


async def test_a_file_with_other_columns_is_not_appended(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, second = await _first_half_with_a_run(engine, tmp_path)
    renamed = tmp_path / "renamed" / "movements_h2.csv"
    renamed.parent.mkdir()
    header, rest = second.read_text(encoding="utf-8").split("\n", 1)
    renamed.write_text(header.replace("quantity", "qty") + "\n" + rest, encoding="utf-8")

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(renamed))
    refused = await engine.call_error("confirm_data_update", workspace=workspace,
                                      data_source="movements", how="append")

    assert measured["if_appended"]["possible"] is False
    assert "quantity" in measured["if_appended"]["reason"]
    assert "quantity" in refused and "same columns" in refused
    assert [s["name"] for s in _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]] == [
        "item_master", "movements"]


async def test_the_item_master_is_never_appended_to(engine: Engine, tmp_path: Path) -> None:
    baseline = _baseline(tmp_path)
    workspace = await _mapped(engine, tmp_path, list(baseline.values()), BASELINE_MAPPING)
    other = tmp_path / "other" / "item_master.csv"
    other.parent.mkdir()
    other.write_text(baseline["item_master"].read_text(encoding="utf-8")
                     + "ACME,ACM-9999,New Item,Home,1.00\n", encoding="utf-8")

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="item_master", path=str(other))
    refused = await engine.call_error("confirm_data_update", workspace=workspace,
                                      data_source="item_master", how="append")

    assert measured["if_appended"]["possible"] is False
    assert "Item Master" in measured["if_appended"]["reason"]
    assert "Item Master" in refused and "replace" in refused


async def test_a_plan_is_stale_when_one_appended_file_changes(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second = _halves(tmp_path)
    workspace = await _mapped(engine, tmp_path, [items, first, second],
                              _appended_mapping("movements_h1", "movements_h2"))
    await complete_discovery(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    with second.open("a", encoding="utf-8", newline="") as stream:
        stream.write("2025-12-31,ACME,ACM-0001,PICK,1,SO-999999,1\n")

    opened = await engine.call("open_workspace", workspace=workspace)
    refused = await engine.call_error("run_segmentation", workspace=workspace)
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements_h2", path=str(second))

    assert opened["segmentation_plan"]["stale"] is True
    assert opened["segmentation_plan"]["changed_data_sources"] == ["movements_h2"]
    assert "Stale Plan" in refused and "movements_h2" in refused
    assert "movements_h1" not in refused
    # The changed file is measured against its own snapshot, as replacing it.
    assert measured["current"]["rows"] == len(_rows(second)) - 1
    assert measured["parts"]["movements"]["dates"]["relation"] == "same"


async def test_one_of_several_files_is_replaced_keeping_the_others(
    engine: Engine, tmp_path: Path
) -> None:
    items, first, second = _halves(tmp_path)
    mapping = _appended_mapping("movements_h1", "movements_h2")
    workspace = await _mapped(engine, tmp_path, [items, first, second], mapping)
    corrected = _write(tmp_path / "corrected" / "movements_h2.csv", _rows(second)[:-5])

    await engine.call("measure_data_update", workspace=workspace, data_source="movements_h2",
                      path=str(corrected))
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements_h2")
    await engine.call("profile_data_source", workspace=workspace, name="movements_h2")
    await engine.call("validate_field_mapping", workspace=workspace,
                      mapping=confirmed["field_mapping_to_validate"])
    await engine.call("confirm_field_mapping", workspace=workspace)
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    assert confirmed["how"] == "replaced"
    assert confirmed["field_mapping_to_validate"]["movements"]["data_sources"] == [
        "movements_h1", "movements_h2"]
    assert summary["measures"]["movements"]["value"] == 6000 - 5
    # The earlier file is left untouched.
    assert len(_rows(second)) == len(_rows(corrected)) + 5


async def test_stock_snapshots_are_appended_from_several_files_too(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path)
    snapshots = tmp_path / "data"
    (snapshots / "stock_june.csv").write_text(
        "snapshot_date,client,item_code,on_hand\n2025-06-30,ACME,ACM-0001,40\n"
        "2025-06-30,ACME,ACM-0002,12\n", encoding="utf-8")
    (snapshots / "stock_july.csv").write_text(
        "snapshot_date,client,item_code,on_hand\n2025-06-30,ACME,ACM-0001,40\n"
        "2025-07-31,ACME,ACM-0001,38\n", encoding="utf-8")
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (*baseline.values(), snapshots / "stock_june.csv", snapshots / "stock_july.csv"):
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    mapping = {**BASELINE_MAPPING, "stock_snapshots": {
        "data_sources": ["stock_june", "stock_july"],
        "columns": {"date": "snapshot_date", "client": "client", "item_code": "item_code",
                    "quantity": "on_hand"},
    }}

    validated = await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    refused = await engine.call_error("confirm_field_mapping", workspace=workspace)

    appended = validated["evidence"]["parts"]["stock_snapshots"]["appended"]
    assert appended["overlaps"] == [{
        "earlier": "stock_june", "later": "stock_july", "first": "2025-06-30",
        "last": "2025-06-30", "days": 1, "earlier_rows": 2, "later_rows": 1,
        "identical_rows": 1,
    }]
    assert "stock_snapshots" in refused and "keep_newer_file" in refused


# --- The gap between the current data and an appended file ----------------------------------
#
# The engine reports the days strictly between the current last date and the new file's first
# date as a fact (`gap`), beside `longest_gap_in_current_data_days`, the longest run of missing
# days between two consecutive dates inside the current data of that part. It never judges
# the gap and refuses nothing: Movements can skip days.


def _from(path: Path, start: str, end: str = "9999") -> list[list[str]]:
    """The rows of `path` dated from `start` to `end`, both included."""
    return [row for row in _rows(path) if start <= row[0] <= end]


async def _measure_after(
    engine: Engine, tmp_path: Path, current: list[list[str]], new: list[list[str]],
) -> tuple[str, dict[str, Any], Path]:
    """A Workspace whose Movements are the rows `current` (a Data Source `movements`), and
    the measurement of appending a file of the rows `new` to it."""
    baseline = _baseline(tmp_path)
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace,
                      path=str(baseline["item_master"]))
    await engine.call("register_data_source", workspace=workspace, name="movements",
                      path=str(_write(tmp_path / "split" / "current.csv", current)))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    appended = _write(tmp_path / "split" / "new.csv", new)
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(appended))
    return workspace, measured["if_appended"]["parts"]["movements"], appended


@pytest.mark.parametrize(("start", "gap"), [
    # The day after the current last date (2025-06-30): nothing is missing.
    ("2025-07-01", None),
    # One day strictly between 2025-06-30 and 2025-07-02.
    ("2025-07-02", {"first": "2025-07-01", "last": "2025-07-01", "days": 1}),
    # A missing week.
    ("2025-07-08", {"first": "2025-07-01", "last": "2025-07-07", "days": 7}),
    # A file covering days the current data covers: nothing is missing.
    ("2025-06-30", None),
    ("2025-06-15", None),
])
async def test_the_days_between_the_current_last_date_and_the_new_first_date_are_the_gap(
    engine: Engine, tmp_path: Path, start: str, gap: dict[str, Any] | None
) -> None:
    baseline = _baseline(tmp_path / "source")["movements"]
    current = _from(baseline, "2025-01-01", "2025-06-30")

    _, part, _ = await _measure_after(
        engine, tmp_path, current, _from(baseline, start, "2025-12-31"))

    if gap is None:
        assert "gap" not in part
    else:
        assert part["gap"] == gap
    # Every day of the current data is there: no run of missing days inside it.
    assert part["longest_gap_in_current_data_days"] == 0
    assert part["current"] == [
        {"data_source": "movements", "first": "2025-01-01", "last": "2025-06-30"}]


async def test_the_longest_gap_in_the_current_data_is_the_yardstick_for_the_gap(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path / "source")["movements"]
    # The current data misses 2025-03-10 to 2025-03-12 (3 days) and, later, 2025-05-20.
    current = [row for row in _from(baseline, "2025-01-01", "2025-06-30")
               if not ("2025-03-10" <= row[0] <= "2025-03-12") and row[0] != "2025-05-20"]

    workspace, part, _ = await _measure_after(
        engine, tmp_path, current, _from(baseline, "2025-07-03", "2025-12-31"))
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements", how="append", name="movements_h2")

    assert part["longest_gap_in_current_data_days"] == 3
    assert part["gap"] == {"first": "2025-07-01", "last": "2025-07-02", "days": 2}
    # The engine reports the gap and refuses nothing: the Analyst decides.
    assert confirmed["how"] == "appended"


async def test_the_longest_gap_is_taken_across_every_current_data_source_of_the_part(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path / "source")["movements"]
    workspace = await acknowledged_workspace(engine, tmp_path)
    paths = [
        _baseline(tmp_path)["item_master"],
        _write(tmp_path / "split" / "q1.csv", _from(baseline, "2025-01-01", "2025-02-28")),
        # March is missing between the two files.
        _write(tmp_path / "split" / "q2.csv", _from(baseline, "2025-04-01", "2025-06-30")),
        _write(tmp_path / "split" / "q4.csv", _from(baseline, "2025-07-10", "2025-12-31")),
    ]
    for path in paths:
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace,
                      mapping=_appended_mapping("q1", "q2", "q4"))
    await engine.call("confirm_field_mapping", workspace=workspace)
    new = _write(tmp_path / "split" / "next.csv",
                 [["2026-01-05", "ACME", "ACM-0037", "PICK", "6", "SO-9", "1"]])

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="q4", path=str(new))

    part = measured["if_appended"]["parts"]["movements"]
    # 2025-03-01 to 2025-03-31, between the last date of q1 and the first date of q2; the
    # 9 days from 2025-07-01 to 2025-07-09 are shorter.
    assert part["longest_gap_in_current_data_days"] == 31
    assert part["gap"] == {"first": "2026-01-01", "last": "2026-01-04", "days": 4}


async def test_stock_snapshots_report_the_gap_between_snapshot_dates_the_same_way(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path)
    header = "snapshot_date,client,item_code,on_hand\n"
    stock = tmp_path / "stock"
    stock.mkdir()
    (stock / "stock_h1.csv").write_text(
        header + "2025-04-30,ACME,ACM-0001,40\n2025-05-31,ACME,ACM-0001,38\n"
        "2025-06-30,ACME,ACM-0001,35\n", encoding="utf-8")
    # The snapshot of 2025-07-31 never arrived.
    (stock / "stock_next.csv").write_text(
        header + "2025-08-31,ACME,ACM-0001,30\n", encoding="utf-8")
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in (*baseline.values(), stock / "stock_h1.csv"):
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    mapping = {**BASELINE_MAPPING, "stock_snapshots": {
        "data_source": "stock_h1",
        "columns": {"date": "snapshot_date", "client": "client", "item_code": "item_code",
                    "quantity": "on_hand"},
    }}
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="stock_h1", path=str(stock / "stock_next.csv"))

    part = measured["if_appended"]["parts"]["stock_snapshots"]
    # 2025-04-30 to 2025-05-31 leaves 30 days between; 2025-05-31 to 2025-06-30 leaves 29.
    assert part["longest_gap_in_current_data_days"] == 30
    assert part["gap"] == {"first": "2025-07-01", "last": "2025-08-30", "days": 61}


async def test_a_single_dated_current_part_has_no_gap_inside_it(
    engine: Engine, tmp_path: Path
) -> None:
    baseline = _baseline(tmp_path / "source")["movements"]

    _, part, _ = await _measure_after(
        engine, tmp_path, _from(baseline, "2025-06-30", "2025-06-30"),
        _from(baseline, "2025-07-02", "2025-07-05"))

    assert part["longest_gap_in_current_data_days"] == 0
    assert part["gap"] == {"first": "2025-07-01", "last": "2025-07-01", "days": 1}
