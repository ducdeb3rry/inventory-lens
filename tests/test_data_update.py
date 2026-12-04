"""Data Update: new files the Analyst brings to an existing Workspace. The engine measures
them against the Workspace's current Data Sources (columns, Clients and Items in common,
how the dates relate); the LLM proposes an update or a new Workspace from those
measurements; and only the Analyst's Confirmation replaces a Data Source. What the Analyst
gave is kept, what depends on the data is done again, and earlier Segmentation Runs stay
readable and comparable."""

import csv
import gzip
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace, complete_discovery, new_session
from synthetic import LATER_EXPORTS, generate, generate_later_export
from test_segmentation import BASELINE_MAPPING, _hand_made

pytestmark = pytest.mark.anyio


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


async def _mapped_baseline(engine: Engine, tmp_path: Path) -> str:
    """A Workspace over clean-baseline-3pl with its Field Mapping confirmed."""
    organization = generate("clean-baseline-3pl", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


async def _baseline_with_a_run(engine: Engine, tmp_path: Path) -> str:
    """clean-baseline-3pl through Discovery, a confirmed plan and Segmentation Run 0001."""
    workspace = await _mapped_baseline(engine, tmp_path)
    await complete_discovery(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)
    return workspace


def _newer(tmp_path: Path) -> dict[str, Path]:
    return generate_later_export(
        "clean-baseline-3pl-newer", tmp_path / "newer", seed=1).data_sources


def _other(tmp_path: Path) -> dict[str, Path]:
    return generate_later_export("another-3pl", tmp_path / "other", seed=1).data_sources


# --- Measuring new files -----------------------------------------------------------------


def test_later_exports_are_deterministic_for_a_seed(tmp_path: Path) -> None:
    for name in LATER_EXPORTS:
        first = generate_later_export(name, tmp_path / name / "first", seed=7)
        second = generate_later_export(name, tmp_path / name / "second", seed=7)
        for source, path in first.data_sources.items():
            assert path.read_bytes() == second.data_sources[source].read_bytes()


async def test_a_newer_export_of_the_same_organization_is_measured_against_the_current_data(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    newer = _newer(tmp_path)
    registered = (Path(workspace) / "data_sources.yaml").read_text(encoding="utf-8")

    movements = await engine.call("measure_data_update", workspace=workspace,
                                  data_source="movements", path=str(newer["movements"]))
    items = await engine.call("measure_data_update", workspace=workspace,
                              data_source="item_master", path=str(newer["item_master"]))

    assert movements["data_source"] == "movements"
    assert movements["current"]["path"] == str((tmp_path / "data" / "movements.csv").resolve())
    assert movements["new"]["path"] == str(newer["movements"].resolve())
    assert movements["current"]["rows"] == 6000
    assert movements["columns"] == {
        "same": True, "count_in_current": 7, "count_in_new": 7, "only_in_current": [],
        "only_in_new": [], "mapped_missing_from_new": [],
    }
    measured = movements["parts"]["movements"]
    assert measured["clients"] == {
        "current": 3, "new": 3, "in_both": 3, "only_in_current": 0, "only_in_new": 0,
        "in_both_share_of_current": 1.0, "in_both_share_of_new": 1.0,
    }
    assert measured["items"]["current"] == 120
    assert measured["items"]["new"] == 126
    assert measured["items"]["in_both"] == 120
    assert measured["items"]["only_in_new"] == 6
    assert measured["items"]["only_in_current"] == 0
    assert measured["dates"] == {
        "current": {"first": "2025-01-01", "last": "2025-12-31"},
        "new": {"first": "2025-07-01", "last": "2026-06-30"},
        "relation": "overlapping", "later": "new", "days_in_both": 184,
        "left_out_if_replaced": [{"first": "2025-01-01", "last": "2025-06-30"}],
    }
    assert movements["field_mapping_reusable"] is True
    assert movements["not_measured"] == []
    # The Item Master holds no dates: only its Clients and Items are measured.
    assert items["parts"]["item_master"]["items"]["in_both"] == 120
    assert items["parts"]["item_master"]["items"]["only_in_new"] == 6
    assert "dates" not in items["parts"]["item_master"]
    # Measuring changes nothing in the Workspace.
    assert (Path(workspace) / "data_sources.yaml").read_text(encoding="utf-8") == registered
    opened = await engine.call("open_workspace", workspace=workspace)
    assert opened["data_update"] is None


async def test_another_organizations_files_share_no_client_or_item_whatever_their_dates(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    other = _other(tmp_path)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(other["movements"]))

    part = measured["parts"]["movements"]
    assert measured["columns"]["same"] is True
    assert part["clients"]["in_both"] == 0
    assert part["clients"]["in_both_share_of_current"] == 0.0
    assert part["clients"]["only_in_new"] == 2
    assert part["items"]["in_both"] == 0
    assert part["items"]["only_in_new"] == 60
    assert part["dates"]["relation"] == "same"
    assert part["dates"]["days_in_both"] == 365
    assert part["dates"]["left_out_if_replaced"] == []


async def test_changed_columns_are_named_and_the_field_mapping_is_not_reusable(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    newer = _newer(tmp_path)
    renamed = tmp_path / "renamed" / "movements.csv"
    renamed.parent.mkdir()
    header, rest = newer["movements"].read_text(encoding="utf-8").split("\n", 1)
    renamed.write_text(header.replace("movement_date", "posting_date")
                       .replace("quantity", "qty") + "\n" + rest, encoding="utf-8")

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(renamed))
    given = await engine.call("measure_data_update", workspace=workspace,
                              data_source="movements", path=str(renamed),
                              columns={"date": "posting_date"})

    assert measured["columns"] == {
        "same": False,
        "count_in_current": 7,
        "count_in_new": 7,
        "only_in_current": ["movement_date", "quantity"],
        "only_in_new": ["posting_date", "qty"],
        "mapped_missing_from_new": ["movement_date", "quantity"],
    }
    assert measured["field_mapping_reusable"] is False
    # Clients and Items are still measured; the dates need the new file's date column.
    assert measured["parts"]["movements"]["items"]["in_both"] == 120
    assert "dates" not in measured["parts"]["movements"]
    assert any("movement_date" in note and "columns" in note for note in measured["not_measured"])
    assert given["parts"]["movements"]["dates"]["relation"] == "overlapping"
    assert given["not_measured"] == []


async def test_measuring_is_refused_before_the_field_mapping_is_confirmed_or_for_unknown_columns(
    engine: Engine, tmp_path: Path
) -> None:
    organization = generate("clean-baseline-3pl", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    newer = _newer(tmp_path)

    early = await engine.call_error("measure_data_update", workspace=workspace,
                                    data_source="movements", path=str(newer["movements"]))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    unknown = await engine.call_error("measure_data_update", workspace=workspace,
                                      data_source="movements", path=str(newer["movements"]),
                                      columns={"date": "no_such_column"})
    bad_field = await engine.call_error("measure_data_update", workspace=workspace,
                                        data_source="movements", path=str(newer["movements"]),
                                        columns={"quantity": "quantity"})

    assert "no confirmed Field Mapping" in early
    assert "register_data_source" in early
    assert "no_such_column" in unknown
    assert "quantity" in bad_field and "client, item_code and date" in bad_field


async def test_the_field_mappings_confirmation_keeps_a_compact_snapshot_of_each_data_source(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    folder = Path(workspace) / "snapshots" / "movements"

    record = _yaml(folder / "snapshot.yaml")
    with gzip.open(folder / "movements.items.csv.gz", "rt", encoding="utf-8") as stream:
        items = list(csv.reader(stream))
    first = (folder / "movements.items.csv.gz").read_bytes()
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)

    assert sorted(path.name for path in folder.iterdir()) == [
        "movements.items.csv.gz", "snapshot.yaml"]
    assert record["data_source"] == "movements"
    assert record["path"] == str((tmp_path / "data" / "movements.csv").resolve())
    assert record["rows"] == 6000
    assert record["columns"][0] == "movement_date"
    assert record["parts"] == {"movements": {
        "clients": ["ACME", "BOREAL", "CASCADE"], "items": "movements.items.csv.gz",
        "dates": {"first": "2025-01-01", "last": "2025-12-31"},
    }}
    assert items[0] == ["client", "item_code"] and len(items) == 121
    assert items[1:3] == [["ACME", "ACM-0001"], ["ACME", "ACM-0002"]]
    # The same data gives the same snapshot, byte for byte.
    assert (folder / "movements.items.csv.gz").read_bytes() == first
    assert (Path(workspace) / "snapshots" / "item_master" / "snapshot.yaml").is_file()


async def test_a_newer_export_written_over_the_same_file_is_measured_against_the_snapshot(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline_with_a_run(engine, tmp_path)
    newer = _newer(tmp_path)
    elsewhere = await engine.call("measure_data_update", workspace=workspace,
                                  data_source="movements", path=str(newer["movements"]))
    moves = tmp_path / "data" / "movements.csv"
    shutil.copyfile(newer["movements"], moves)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(moves))
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements")

    assert "snapshot" in measured["current"]["measured_from"]
    assert measured["parts"] == elsewhere["parts"]
    assert measured["columns"] == elsewhere["columns"]
    assert measured["current"]["rows"] == 6000
    assert confirmed["replaced"]["path"] == confirmed["by"]["path"] == str(moves.resolve())
    assert confirmed["replaced"]["fingerprint"] != confirmed["by"]["fingerprint"]
    read = await engine.call("read_segmentation_run", workspace=workspace)
    assert read["run"] == "0001"


async def test_a_workspace_without_a_snapshot_measures_an_unchanged_file_and_refuses_an_overwrite(
    engine: Engine, tmp_path: Path
) -> None:
    # A Workspace whose Field Mapping was confirmed before snapshots were kept.
    workspace = await _mapped_baseline(engine, tmp_path)
    shutil.rmtree(Path(workspace) / "snapshots")
    newer = _newer(tmp_path)

    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(newer["movements"]))
    shutil.copyfile(newer["movements"], tmp_path / "data" / "movements.csv")
    error = await engine.call_error("measure_data_update", workspace=workspace,
                                    data_source="movements",
                                    path=str(tmp_path / "data" / "movements.csv"))

    assert "file as it is now" in measured["current"]["measured_from"]
    assert measured["parts"]["movements"]["items"]["in_both"] == 120
    assert "changed in place" in error
    assert "keeps no snapshot" in error
    assert "fresh round of Profiling" in error


async def test_registering_another_file_under_a_data_sources_name_points_to_a_data_update(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    newer = _newer(tmp_path)

    error = await engine.call_error("register_data_source", workspace=workspace,
                                    path=str(newer["movements"]))

    assert "already registered" in error
    assert "measure_data_update" in error


# --- Confirming a Data Update --------------------------------------------------------------


async def test_a_data_update_is_confirmed_only_for_a_measured_unchanged_file(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline_with_a_run(engine, tmp_path)
    newer = _newer(tmp_path)

    unmeasured = await engine.call_error("confirm_data_update", workspace=workspace,
                                         data_source="movements")
    await engine.call("measure_data_update", workspace=workspace, data_source="movements",
                      path=str(newer["movements"]))
    with newer["movements"].open("a", encoding="utf-8") as stream:
        stream.write("2026-06-30,ACME,ACM-0001,PICK,1,SO-999999,1\n")
    changed = await engine.call_error("confirm_data_update", workspace=workspace,
                                      data_source="movements")

    assert "measure_data_update" in unmeasured
    assert "changed since it was measured" in changed
    sources = {s["name"]: s for s in _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]}
    assert sources["movements"]["path"] == str((tmp_path / "data" / "movements.csv").resolve())


async def _criticality_and_a_discrepancy(engine: Engine, workspace: str) -> None:
    """The Analyst's Interview, Criticality Rules, a VED label and a resolved Discrepancy,
    as Discovery records them."""
    await engine.call("record_interview_answer", workspace=workspace, topic="objectives",
                      answer="Re-slot the pick faces.")
    await engine.call("record_criticality_rules", workspace=workspace,
                      answer="Every ACME Item is on a same-day contract.", rules=[{
                          "condition": {"client": "ACME"}, "ved_class": "V",
                          "commitment": "ACME: same-day dispatch.",
                      }])
    labels = [{"client": client, "item_code": f"{prefix}-{n:04d}", "ved_class": "D"}
              for client, prefix in (("BOREAL", "BOR"), ("CASCADE", "CAS"))
              for n in range(1, 41)]
    await engine.call("confirm_ved_classes", workspace=workspace, confirmations=labels)
    await engine.call("record_discrepancy", workspace=workspace, measure="history_days",
                      statement="We have two years of history.")
    await engine.call("resolve_discrepancy", workspace=workspace, discrepancy=1,
                      resolution="The export holds one year; the measured value stands.")
    for topic in ("operating_model", "target_kpis", "preferences"):
        await engine.call("set_interview_topic_status", workspace=workspace, topic=topic,
                          status="not_applicable", reason="Not relevant for this test.")
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)


async def test_an_update_keeps_what_the_analyst_gave_and_resets_what_depends_on_the_data(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    await _criticality_and_a_discrepancy(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    interview_before = _yaml(Path(workspace) / "interview.yaml")
    newer = _newer(tmp_path)
    for name in ("item_master", "movements"):
        await engine.call("measure_data_update", workspace=workspace, data_source=name,
                          path=str(newer[name]))

    first = await engine.call("confirm_data_update", workspace=workspace,
                              data_source="item_master")
    confirmed = await engine.call("confirm_data_update", workspace=workspace,
                                  data_source="movements")
    async with new_session() as later:
        opened = await later.call("open_workspace", workspace=workspace)
        found = (await later.call("find_workspaces", folder=str(tmp_path)))["workspaces"]

    # The Data Sources now read the newer files, under the same names.
    sources = {s["name"]: s for s in _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]}
    assert sources["movements"]["path"] == str(newer["movements"].resolve())
    assert sources["item_master"]["path"] == str(newer["item_master"].resolve())
    assert confirmed["replaced"]["path"] == str((tmp_path / "data" / "movements.csv").resolve())
    assert confirmed["by"]["path"] == str(newer["movements"].resolve())
    # Same columns: the earlier Field Mapping is proposed again, for the Analyst to confirm.
    assert first["field_mapping_to_validate"] == BASELINE_MAPPING
    assert confirmed["field_mapping_to_validate"] == BASELINE_MAPPING
    # Kept: the Interview, Criticality Rules, Discrepancy resolutions and VED labels.
    assert _yaml(Path(workspace) / "interview.yaml") == interview_before
    update = opened["data_update"]
    assert update == confirmed["data_update"]
    assert [entry["data_source"] for entry in update["data_sources"]] == [
        "item_master", "movements"]
    assert update["kept"] == {
        "interview_topics": 5, "target_kpis": 0, "criticality_rules": 1, "discrepancies": 1,
        "ved_classes_confirmed": 80, "segmentation_runs": 1, "output_language": "english",
    }
    assert "Segmentation Run" in update["kept_note"]
    assert [step["step"] for step in update["to_do_again"]] == [
        "profile_data_source", "confirm_field_mapping", "confirm_ved_classes",
        "confirm_data_landscape", "complete_discovery", "draft_segmentation_plan",
        "confirm_segmentation_plan",
    ]
    assert not any(step["done"] for step in update["to_do_again"])
    # Reset: the Data Landscape's Confirmation, Discovery's completion and the plan.
    assert opened["data_landscape_confirmed"] is False
    assert opened["discovery_complete"] is False
    assert opened["segmentation_plan"]["stale"] is True
    assert "Data Update" in found[0]["step_reached"]
    assert [topic["status"] for topic in opened["interview"]["topics"]] == [
        "covered", "not_applicable", "not_applicable", "covered", "not_applicable"]
    assert opened["discrepancies"][0]["status"] == "resolved"
    # The earlier run is still readable as it ran.
    read = await engine.call("read_segmentation_run", workspace=workspace, run=run["run"])
    assert read["class_summary"] == run["class_summary"]
    looked = await engine.call("look_up_items", workspace=workspace, item_code="ACM-0001")
    assert looked["total"] == 1


async def test_after_an_update_discovery_is_done_again_and_runs_stay_comparable(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_baseline(engine, tmp_path)
    await _criticality_and_a_discrepancy(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)
    newer = _newer(tmp_path)
    for name in ("item_master", "movements"):
        await engine.call("measure_data_update", workspace=workspace, data_source=name,
                          path=str(newer[name]))
        await engine.call("confirm_data_update", workspace=workspace, data_source=name)

    for name in ("item_master", "movements"):
        await engine.call("profile_data_source", workspace=workspace, name=name)
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    ved = await engine.call("summarize_ved_classes", workspace=workspace)
    midway = (await engine.call("open_workspace", workspace=workspace))["data_update"]
    await engine.call("confirm_ved_classes", workspace=workspace, confirmations=[
        {"client": client, "item_code": f"{prefix}-{n:04d}", "ved_class": "E"}
        for client, prefix in (("BOREAL", "BOR"), ("CASCADE", "CAS")) for n in (41, 42)
    ])
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    before_confirming = (await engine.call("open_workspace", workspace=workspace))["data_update"]
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    second = await engine.call("run_segmentation", workspace=workspace)
    after = await engine.call("open_workspace", workspace=workspace)
    compared = await engine.call("compare_segmentation_runs", workspace=workspace)

    # Only the new Items need a VED class: ACME's are covered by the rule, the rest wait.
    assert ved["to_propose"]["count"] == 4
    assert {(i["client"], i["item_code"]) for i in ved["to_propose"]["listed"]} == {
        ("BOREAL", "BOR-0041"), ("BOREAL", "BOR-0042"),
        ("CASCADE", "CAS-0041"), ("CASCADE", "CAS-0042")}
    steps = {step["step"]: step["done"] for step in midway["to_do_again"]}
    assert steps["profile_data_source"] and steps["confirm_field_mapping"]
    assert not steps["confirm_ved_classes"] and not steps["confirm_data_landscape"]
    assert {step["step"]: step["done"] for step in before_confirming["to_do_again"]} == {
        "profile_data_source": True, "confirm_field_mapping": True, "confirm_ved_classes": True,
        "confirm_data_landscape": True, "complete_discovery": True,
        "draft_segmentation_plan": True, "confirm_segmentation_plan": False,
    }
    # Once the plan is confirmed again, the Data Update is done.
    assert after["data_update"] is None
    assert second["run"] == "0002"
    assert compared["reading"] == "data_only"
    assert sorted(compared["data_changes"]) == ["item_master", "movements"]
    assert compared["items_new_in_later"] == 6
    assert compared["items_gone_from_earlier"] == 0
    history = _yaml(Path(workspace) / "data_updates.yaml")["data_updates"]
    assert [entry["data_source"] for entry in history] == ["item_master", "movements"]


async def test_the_analysts_plan_choices_are_carried_over_into_the_plan_after_an_update(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline_with_a_run(engine, tmp_path)
    cut_offs = {"value": {"A": 70, "B": 90}, "reasoning": "The Analyst wants a smaller A class."}
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": cut_offs}}},
    })
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    newer = _newer(tmp_path)
    await engine.call("measure_data_update", workspace=workspace, data_source="movements",
                      path=str(newer["movements"]))
    await engine.call("confirm_data_update", workspace=workspace, data_source="movements")
    await engine.call("profile_data_source", workspace=workspace, name="movements")
    await engine.call("validate_field_mapping", workspace=workspace, mapping=BASELINE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    await complete_discovery(engine, workspace)

    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)
    again = await engine.call("draft_segmentation_plan", workspace=workspace)

    abc = drafted["methods"]["ABC"]["parameters"]["abc.cut_offs"]
    assert abc["value"] == {"A": 70, "B": 90}
    assert abc["source"] == "Analyst"
    assert abc["reasoning"] == cut_offs["reasoning"]
    assert drafted["status"] == "draft"
    assert drafted["carried_over"] == [
        {"setting": "methods.ABC.parameters.abc.cut_offs", "value": {"A": 70, "B": 90}}]
    # Drafting again afterwards starts from the Defaults, as before any Data Update.
    assert again["methods"]["ABC"]["parameters"]["abc.cut_offs"]["value"] == {"A": 80, "B": 95}
    assert "carried_over" not in again


async def test_an_override_is_not_carried_over_once_its_infeasible_reason_no_longer_holds(
    engine: Engine, tmp_path: Path
) -> None:
    # Picks recorded as negative quantities make ABC Infeasible; the Analyst overrides it
    # and leaves XYZ out. The newer export records its picks as positive quantities.
    workspace = await _hand_made(
        engine, tmp_path, "2025-06-01,ACME,A1,PICK,-5\n2025-06-02,ACME,A2,PICK,-3\n"
    )
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={"methods": {
        "ABC": {"included": True, "override": "Negative picks are our returns."},
        "XYZ": {"included": False, "reasoning": "Demand variability is not our question."},
    }})
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    newer = tmp_path / "newer" / "moves.csv"
    newer.parent.mkdir()
    newer.write_text("date,client,sku,type,qty\n2025-06-01,ACME,A1,PICK,5\n"
                     "2025-07-02,ACME,A2,PICK,3\n2025-07-03,ACME,A3,PICK,4\n")
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="moves", path=str(newer))
    await engine.call("confirm_data_update", workspace=workspace, data_source="moves")
    await engine.call("profile_data_source", workspace=workspace, name="moves")
    mapping = _yaml(Path(workspace) / "data_landscape.yaml")["field_mapping"]["mapping"]
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)
    await complete_discovery(engine, workspace)

    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert measured["parts"]["movements"]["items"]["only_in_new"] == 1
    assert drafted["carried_over"] == [{"setting": "methods.XYZ.included", "value": False}]
    (refused,) = drafted["not_carried_over"]
    assert refused["setting"] == "methods.ABC.override"
    assert "Negative picks are our returns." == refused["value"]
    assert "decides again" in refused["reason"]
    assert drafted["methods"]["XYZ"]["left_out_by"] == "Analyst"
    assert "override" not in drafted["methods"]["ABC"]
