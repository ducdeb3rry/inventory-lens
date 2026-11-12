"""Data Treatments and Lifecycle Classes: Profiling detects returns, negative quantities,
outliers, internal moves and adjustments, and New and Obsolete Items; the Segmentation
Plan gives each data issue an explicit Data Treatment and keeps Items with a Lifecycle
Class out of the methods that would misclassify them."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import (
    MESSY_ADJUSTMENTS, MESSY_INTERNAL_MOVES, MESSY_NEGATIVE_PICKS, MESSY_NEW, MESSY_OBSOLETE,
    MESSY_OUTLIERS, MESSY_RETURNS, generate,
)
from test_segmentation import _hand_made, _mapped

pytestmark = pytest.mark.anyio

CODES = {
    "PICK": "pick", "RCV": "receipt", "RET": "return", "MOVE": "internal_move",
    "ADJ": "adjustment",
}
REASON = "Asked by the Analyst."


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _counts(issues: dict[str, Any]) -> dict[str, int]:
    return {name: issue["count"] for name, issue in issues.items()}


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        run["rows"] = list(csv.DictReader(stream))
    return run


def _units(run: dict[str, Any]) -> dict[str, str]:
    return {row["item_code"]: row["units_picked"] for row in run["rows"]}


def _update(engine: Engine, workspace: str, **changes: Any) -> Any:
    return engine.call("update_segmentation_plan", workspace=workspace, changes=changes)


def _treatment(value: Any, reasoning: str = REASON) -> dict[str, Any]:
    return {"value": value, "reasoning": reasoning}


# Hand-checkable data issues. A1's positive picks are 4, 5, 6, 200 and 5: their median is
# 5, so 200 is more than 10 times it, an outlier. A1's pick of -5 is the one pick with a
# negative quantity; the ADJ of -2 is an adjustment, not a pick. Returns: 2 (RET).
# Internal moves: 1 (MOVE). Adjustments: 2 (ADJ). History runs 2025-01-10..2025-09-01,
# and both Items start before 2025-06-02 (91 days before the end), so neither is New.
ISSUES = (
    "2025-01-10,ACME,A1,RCV,100\n"
    "2025-02-01,ACME,A1,PICK,4\n"
    "2025-02-15,ACME,A2,PICK,10\n"
    "2025-03-01,ACME,A1,PICK,5\n"
    "2025-04-01,ACME,A1,PICK,6\n"
    "2025-05-01,ACME,A1,PICK,200\n"
    "2025-05-02,ACME,A1,PICK,-5\n"
    "2025-06-01,ACME,A1,PICK,5\n"
    "2025-06-02,ACME,A1,RET,3\n"
    "2025-06-03,ACME,A1,MOVE,10\n"
    "2025-06-04,ACME,A1,ADJ,-2\n"
    "2025-07-01,ACME,A2,PICK,10\n"
    "2025-08-01,ACME,A2,PICK,10\n"
    "2025-08-02,ACME,A2,RET,1\n"
    "2025-09-01,ACME,A2,ADJ,4\n"
)
ISSUE_COUNTS = {
    "returns": 2, "negative_quantities": 1, "outliers": 1, "internal_moves": 1,
    "adjustments": 2, "new_items": 0, "obsolete_items": 0,
}


async def _issues(engine: Engine, tmp_path: Path) -> str:
    return await _hand_made(engine, tmp_path, ISSUES, movement_types=CODES)


async def test_each_detected_data_issue_appears_in_the_profile_with_its_count(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)

    profile = await engine.call("profile_data_source", workspace=workspace, name="moves")

    assert _counts(profile["data_issues"]) == ISSUE_COUNTS
    assert all(issue["description"] for issue in profile["data_issues"].values())
    assert _yaml(Path(workspace) / "profiles" / "moves.yaml") == profile


async def test_data_issues_are_profiled_only_once_a_field_mapping_says_what_movements_are(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text("date,client,sku,type,qty\n" + ISSUES)
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))

    before = await engine.call("profile_data_source", workspace=workspace, name="moves")
    await engine.call("validate_field_mapping", workspace=workspace, mapping={"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": CODES,
    }})
    await engine.call("confirm_field_mapping", workspace=workspace)

    assert "data_issues" not in before
    # Confirming the Field Mapping profiles the mapped Data Sources again.
    stored = _yaml(Path(workspace) / "profiles" / "moves.yaml")
    assert _counts(stored["data_issues"]) == ISSUE_COUNTS


async def test_each_detected_data_issue_is_a_measure_of_the_data_landscape(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)

    summary = await engine.call("summarize_data_landscape", workspace=workspace)
    recorded = await engine.call(
        "record_discrepancy", workspace=workspace, measure="returns",
        statement="We never get returns.",
    )

    measures = {name: measure["value"] for name, measure in summary["measures"].items()}
    assert {name: measures[name] for name in ISSUE_COUNTS} == ISSUE_COUNTS
    # The measured count is recorded against the Analyst's statement.
    assert recorded["discrepancy"]["measured"] == 2


async def test_the_draft_plan_gives_every_data_issue_its_default_data_treatment(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    treatments = plan["data_treatments"]
    assert {key: entry["value"] for key, entry in treatments.items()} == {
        "returns": "excluded",
        "negative_quantities": "netted",
        "outliers": "capped",
        "outliers.median_multiple": 10,
        "internal_moves": "excluded",
        "adjustments": "excluded",
    }
    # Only picks count as demand by default.
    assert plan["choices"]["demand.movement_types"]["value"] == ["pick"]
    assert treatments["returns"]["reasoning"].startswith("Profiling found 2 returns.")
    assert treatments["outliers"]["reasoning"].startswith("Profiling found 1 outlier pick.")
    for key, entry in treatments.items():
        assert entry["reasoning"].strip(), key
        assert entry["source"].strip(), key
    assert plan == _yaml(Path(workspace) / "segmentation_plan.yaml")


async def test_the_default_data_treatments_count_only_picks_netted_and_capped(
    engine: Engine, tmp_path: Path
) -> None:
    # A1: 4 + 5 + 6 + 50 (200 capped at 10 x the median of 5) - 5 + 5 = 65; returns,
    # internal moves and adjustments are not demand. A2: 10 + 10 + 10 = 30.
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    run = await _run(engine, workspace)

    assert _units(run) == {"A1": "65", "A2": "30"}
    assert run["class_summary"]["ABC"]["total_units_picked"] == 95


@pytest.mark.parametrize(("key", "value", "units"), [
    # The outlier counts in full: 4 + 5 + 6 + 200 - 5 + 5.
    ("outliers", "kept", {"A1": "215", "A2": "30"}),
    # The outlier is left out: 4 + 5 + 6 - 5 + 5.
    ("outliers", "excluded", {"A1": "15", "A2": "30"}),
    # The pick of -5 is left out: 4 + 5 + 6 + 50 + 5.
    ("negative_quantities", "excluded", {"A1": "70", "A2": "30"}),
    # The pick of -5 counts as 5; the median of 4, 5, 6, 200, 5 and 5 is still 5.
    ("negative_quantities", "absolute", {"A1": "75", "A2": "30"}),
    # Returns count as demand: A1 + 3, A2 + 1.
    ("returns", "counted_as_demand", {"A1": "68", "A2": "31"}),
    # Adjustments count as demand, A1's -2 netted like a pick: A1 - 2, A2 + 4.
    ("adjustments", "counted_as_demand", {"A1": "63", "A2": "34"}),
])
async def test_the_analyst_changes_a_data_treatment_and_the_run_applies_it(
    engine: Engine, tmp_path: Path, key: str, value: str, units: dict[str, str]
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await _update(
        engine, workspace, data_treatments={key: _treatment(value, "The Analyst's reason.")},
    )
    run = await _run(engine, workspace)

    entry = plan["data_treatments"][key]
    assert (entry["value"], entry["reasoning"], entry["source"]) == (
        value, "The Analyst's reason.", "Analyst",
    )
    assert _units(run) == units
    # Run history says which Data Treatments each run applied.
    (listed,) = (await engine.call("list_segmentation_runs", workspace=workspace))["runs"]
    assert listed["plan_summary"]["data_treatments"][key] == value
    assert listed["plan_summary"]["lifecycle_classes"]["lifecycle.new_days"] == 91


async def test_a_lower_outlier_cut_off_caps_more_picks(engine: Engine, tmp_path: Path) -> None:
    # At 1.5 times the median: A1's picks above 7.5 are capped at 7.5 (200 -> 7.5), so A1
    # is 4 + 5 + 6 + 7.5 - 5 + 5 = 22.5. A2's picks are all 10, its median, so none is.
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    await _update(
        engine, workspace, data_treatments={"outliers.median_multiple": _treatment(1.5)},
    )
    run = await _run(engine, workspace)

    assert _units(run) == {"A2": "30", "A1": "22.5"}


async def test_counting_a_movement_type_as_demand_changes_demand_in_the_plan_too(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    counted = await _update(
        engine, workspace,
        data_treatments={"returns": _treatment("counted_as_demand", "Returns take labour.")},
    )
    excluded = await _update(
        engine, workspace,
        choices={"demand.movement_types": _treatment(["pick"], "Only picks after all.")},
    )

    demand = counted["choices"]["demand.movement_types"]
    assert (demand["value"], demand["reasoning"], demand["source"]) == (
        ["pick", "return"], "Returns take labour.", "Analyst",
    )
    returns = excluded["data_treatments"]["returns"]
    assert (returns["value"], returns["reasoning"], returns["source"]) == (
        "excluded", "Only picks after all.", "Analyst",
    )


async def test_demand_and_a_data_treatment_that_disagree_are_rejected(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    before = (Path(workspace) / "segmentation_plan.yaml").read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes={
            "choices": {"demand.movement_types": _treatment(["pick", "return"])},
            "data_treatments": {"returns": _treatment("excluded")},
        },
    )

    assert "Data Treatment returns" in error and "demand.movement_types" in error
    assert (Path(workspace) / "segmentation_plan.yaml").read_text(encoding="utf-8") == before


@pytest.mark.parametrize(("changes", "problem"), [
    ({"data_treatments": {"returnz": _treatment("excluded")}},
     "There is no Data Treatment 'returnz'. Data Treatments: returns, negative_quantities, "
     "outliers, outliers.median_multiple, internal_moves, adjustments."),
    ({"data_treatments": {"returns": _treatment("netted")}},
     "Data Treatment returns: 'netted' is not supported. Supported: excluded, "
     "counted_as_demand."),
    ({"data_treatments": {"negative_quantities": _treatment("dropped")}},
     "Supported: netted, excluded, absolute."),
    ({"data_treatments": {"outliers": _treatment("trimmed")}},
     "Supported: capped, kept, excluded."),
    ({"data_treatments": {"outliers.median_multiple": _treatment(1)}},
     "outliers.median_multiple: 1 must be a number above 1"),
    ({"data_treatments": {"returns": {"reasoning": REASON}}},
     "Data Treatment returns needs a `value` and the Analyst's `reasoning`."),
    ({"lifecycle_classes": {"lifecycle.new_days": _treatment(0)}},
     "lifecycle.new_days: 0 must be a whole number of days, at least 1."),
    ({"lifecycle_classes": {"lifecycle.new_days": _treatment(400)}},
     "lifecycle.new_days (400) must be below lifecycle.obsolete_days (365)"),
    ({"lifecycle_classes": {"lifecycle.kept_out_of": _treatment(["ABC", "ZZZ"])}},
     "'ZZZ' is not a Segmentation Method. Methods: ABC, XYZ, VED, FSN, HML."),
    ({"lifecycle_classes": {"lifecycle.new": _treatment(91)}},
     "There is no Lifecycle Class choice 'lifecycle.new'. Lifecycle Class choices: "
     "lifecycle.new_days, lifecycle.obsolete_days, lifecycle.kept_out_of."),
    ({"treatments": {}},
     "Changes may only name `choices`, `data_treatments`, `lifecycle_classes` and `methods`"),
])
async def test_data_treatments_and_lifecycle_classes_that_cannot_be_used_are_rejected(
    engine: Engine, tmp_path: Path, changes: dict[str, Any], problem: str
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    before = (Path(workspace) / "segmentation_plan.yaml").read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes=changes,
    )

    assert problem in error
    assert (Path(workspace) / "segmentation_plan.yaml").read_text(encoding="utf-8") == before


async def test_negative_picks_need_not_make_abc_infeasible_once_treated_as_absolute(
    engine: Engine, tmp_path: Path
) -> None:
    # The WMS records picks as negative quantities: under the Defaults, ABC has nothing to
    # rank, and the reason names the Data Treatment that fixes it.
    workspace = await _hand_made(
        engine, tmp_path, "2025-06-01,ACME,A1,PICK,-5\n2025-06-02,ACME,A2,PICK,-3\n",
    )
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await _update(
        engine, workspace,
        data_treatments={"negative_quantities": _treatment("absolute", "Picks are negative.")},
        methods={"ABC": {"included": True}},
    )
    run = await _run(engine, workspace)

    assert drafted["methods"]["ABC"]["verdict"] == "infeasible"
    assert "negative_quantities" in drafted["methods"]["ABC"]["reasoning"]
    # Only 2 days of history remain a caveat; the negative quantities no longer are.
    assert plan["methods"]["ABC"]["verdict"] == "feasible_with_caveats"
    assert "negative" not in plan["methods"]["ABC"]["reasoning"]
    assert _units(run) == {"A1": "5", "A2": "3"}


def _edited(plan: dict[str, Any]) -> None:
    plan["data_treatments"]["returns"]["value"] = "counted_as_demand"


async def test_a_plan_edited_by_hand_to_disagree_with_demand_is_refused_before_a_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    path = Path(workspace) / "segmentation_plan.yaml"
    plan = _yaml(path)
    _edited(plan)
    path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    error = await engine.call_error("confirm_segmentation_plan", workspace=workspace)

    assert "segmentation_plan.yaml" in error
    assert "Data Treatment returns is counted_as_demand" in error
    assert "demand.movement_types does not list return" in error


@pytest.mark.parametrize(("path", "problem"), [
    (["data_treatments"], "The plan has no `data_treatments`."),
    (["data_treatments", "outliers"], "The plan is missing Data Treatment outliers."),
    (["lifecycle_classes"], "The plan has no `lifecycle_classes`."),
])
async def test_a_plan_without_its_data_treatments_or_lifecycle_classes_is_refused(
    engine: Engine, tmp_path: Path, path: list[str], problem: str
) -> None:
    workspace = await _issues(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    file = Path(workspace) / "segmentation_plan.yaml"
    plan = _yaml(file)
    target = plan
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    file.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    error = await engine.call_error("confirm_segmentation_plan", workspace=workspace)

    assert problem in error


# Hand-checkable Lifecycle Classes, with the data ending on 2025-12-31 and starting on
# 2024-01-01 (so there is enough history to tell both):
# - FRESH's first Movement, 2025-10-02, is 90 days before the end: New (under 91).
# - EDGE's first Movement, 2025-10-01, is 91 days before the end: not New.
# - OLD was last picked 2024-02-01 (699 days before the end); an internal move in 2025 is
#   not a pick: Obsolete.
# - OLD2 was last picked 2024-12-31, 365 days before the end: Obsolete.
# - BORDER was last picked 2025-01-01, 364 days before the end: not Obsolete.
# ABC then ranks only STEADY, EDGE and BORDER over 2025-01-02..2025-12-31: STEADY
# 10 + 10 = 20 (87%) is A, EDGE 3 is B, BORDER, with no pick in the window, is C.
LIFECYCLE = (
    "2024-01-01,ACME,STEADY,PICK,10\n"
    "2024-01-05,ACME,OLD,RCV,50\n"
    "2024-02-01,ACME,OLD,PICK,5\n"
    "2024-06-01,ACME,OLD2,RCV,50\n"
    "2024-12-31,ACME,OLD2,PICK,7\n"
    "2024-06-01,ACME,BORDER,RCV,50\n"
    "2025-01-01,ACME,BORDER,PICK,4\n"
    "2025-03-01,ACME,STEADY,PICK,10\n"
    "2025-06-01,ACME,OLD,MOVE,5\n"
    "2025-10-01,ACME,EDGE,RCV,20\n"
    "2025-10-02,ACME,FRESH,RCV,20\n"
    "2025-10-15,ACME,FRESH,PICK,40\n"
    "2025-11-01,ACME,EDGE,PICK,3\n"
    "2025-12-31,ACME,STEADY,PICK,10\n"
)


async def _lifecycle(engine: Engine, tmp_path: Path) -> str:
    workspace = await _hand_made(engine, tmp_path, LIFECYCLE, movement_types=CODES)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


def _classes(run: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(row["item_code"], row["abc_class"], row["lifecycle_class"]) for row in run["rows"]]


async def test_the_draft_plan_takes_its_lifecycle_cut_offs_from_the_defaults(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _lifecycle(engine, tmp_path)

    plan = _yaml(Path(workspace) / "segmentation_plan.yaml")
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    lifecycle = plan["lifecycle_classes"]
    assert {key: entry["value"] for key, entry in lifecycle.items()} == {
        "lifecycle.new_days": 91,
        "lifecycle.obsolete_days": 365,
        "lifecycle.kept_out_of": ["ABC", "XYZ", "FSN"],
    }
    for key, entry in lifecycle.items():
        assert entry["reasoning"].strip(), key
        assert entry["source"].strip(), key
    assert summary["measures"]["new_items"]["value"] == 1
    assert summary["measures"]["obsolete_items"]["value"] == 2


async def test_new_and_obsolete_items_are_kept_out_of_the_methods_with_their_lifecycle_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _lifecycle(engine, tmp_path)

    run = await _run(engine, workspace)

    assert _classes(run) == [
        ("STEADY", "A", ""), ("EDGE", "B", ""), ("BORDER", "C", ""),
        ("FRESH", "", "New"), ("OLD", "", "Obsolete"), ("OLD2", "", "Obsolete"),
    ]
    abc = run["class_summary"]["ABC"]
    assert (abc["items"], abc["total_units_picked"]) == (3, 23)
    for method in ("ABC", "XYZ", "FSN"):
        assert run["class_summary"][method]["kept_out"] == {"New": 1, "Obsolete": 2}, method


async def test_an_item_kept_out_of_one_method_only_is_classed_by_the_others(
    engine: Engine, tmp_path: Path
) -> None:
    # Kept out of ABC alone, FRESH is still classed by XYZ and FSN; with no ABC class, it
    # has no ABC-XYZ joint class either.
    workspace = await _lifecycle(engine, tmp_path)

    await _update(
        engine, workspace,
        lifecycle_classes={"lifecycle.kept_out_of": _treatment(["ABC"], "Rank only known Items.")},
    )
    run = await _run(engine, workspace)

    rows = {row["item_code"]: row for row in run["rows"]}
    fresh = rows["FRESH"]
    assert (fresh["lifecycle_class"], fresh["abc_class"], fresh["abc_xyz_class"]) == ("New", "", "")
    assert fresh["xyz_class"] and fresh["fsn_class"]
    assert rows["STEADY"]["abc_xyz_class"] == "A" + rows["STEADY"]["xyz_class"]
    assert run["class_summary"]["ABC"]["kept_out"] == {"New": 1, "Obsolete": 2}
    assert run["class_summary"]["XYZ"]["kept_out"] == {"New": 0, "Obsolete": 0}
    assert run["class_summary"]["ABC-XYZ"]["items"] == 3


async def test_the_analyst_changes_a_lifecycle_cut_off_and_the_run_uses_it(
    engine: Engine, tmp_path: Path
) -> None:
    # At 120 days, EDGE (first Movement 91 days before the end) is New too.
    workspace = await _lifecycle(engine, tmp_path)

    await _update(
        engine, workspace,
        lifecycle_classes={"lifecycle.new_days": _treatment(120, "Launches ramp up slowly.")},
    )
    run = await _run(engine, workspace)

    assert _classes(run) == [
        ("STEADY", "A", ""), ("BORDER", "C", ""),
        ("EDGE", "", "New"), ("FRESH", "", "New"), ("OLD", "", "Obsolete"),
        ("OLD2", "", "Obsolete"),
    ]


async def test_items_with_a_lifecycle_class_are_classed_by_a_method_they_are_not_kept_out_of(
    engine: Engine, tmp_path: Path
) -> None:
    # With no method keeping them out, FRESH's 40 units rank first: of 63 units in the
    # window, FRESH 40 (63%) is A, STEADY 20 takes the total to 95%, past 80% while A has
    # an Item: B; EDGE 3 is C.
    workspace = await _lifecycle(engine, tmp_path)

    await _update(
        engine, workspace,
        lifecycle_classes={"lifecycle.kept_out_of": _treatment([], "Rank every Item.")},
    )
    run = await _run(engine, workspace)

    assert _classes(run)[:3] == [("FRESH", "A", "New"), ("STEADY", "B", ""), ("EDGE", "C", "")]
    assert ("OLD", "C", "Obsolete") in _classes(run)


async def test_no_item_is_new_when_the_whole_history_is_shorter_than_the_cut_off(
    engine: Engine, tmp_path: Path
) -> None:
    # The history, 2025-11-01..2025-12-31, is 61 days: every Item's first Movement is
    # recent, which says nothing about whether it is New when the data hold no older
    # Movements. Nor can any Item have gone 365 days without a pick.
    workspace = await _hand_made(
        engine, tmp_path, "2025-11-01,ACME,A1,PICK,5\n2025-12-31,ACME,A2,PICK,3\n",
    )
    await engine.call("draft_segmentation_plan", workspace=workspace)

    run = await _run(engine, workspace)

    assert _classes(run) == [("A1", "A", ""), ("A2", "B", "")]
    reasoning = _yaml(Path(workspace) / "segmentation_plan.yaml")["lifecycle_classes"]
    assert "61 days of history" in reasoning["lifecycle.new_days"]["reasoning"]
    assert "61 days of history" in reasoning["lifecycle.obsolete_days"]["reasoning"]


# --- the messy-data Synthetic Organization -----------------------------------------

MESSY_MAPPING: dict[str, Any] = {
    "item_master": {"data_source": "items", "columns": {"client": "client", "item_code": "item_code"}},
    "movements": {
        "data_source": "movements",
        "columns": {"date": "date", "client": "client", "item_code": "item_code",
                    "movement_type": "code", "quantity": "qty"},
        "movement_types": CODES,
    },
}


async def _messy(engine: Engine, tmp_path: Path) -> str:
    organization = generate("messy-data", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, MESSY_MAPPING)
    return workspace


async def test_the_messy_data_organization_profiles_every_data_issue_as_specified(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _messy(engine, tmp_path)

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")
    items = await engine.call("profile_data_source", workspace=workspace, name="items")

    assert _counts(profile["data_issues"]) == {
        "returns": MESSY_RETURNS,
        "negative_quantities": MESSY_NEGATIVE_PICKS,
        "outliers": MESSY_OUTLIERS,
        "internal_moves": MESSY_INTERNAL_MOVES,
        "adjustments": MESSY_ADJUSTMENTS,
        "new_items": len(MESSY_NEW),
        "obsolete_items": len(MESSY_OBSOLETE),
    }
    assert "data_issues" not in items


async def test_the_messy_data_organization_drafts_a_data_treatment_for_every_issue(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _messy(engine, tmp_path)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    treatments = plan["data_treatments"]
    for key, count, label in [
        ("returns", MESSY_RETURNS, "returns"),
        ("negative_quantities", MESSY_NEGATIVE_PICKS, "picks with a negative quantity"),
        ("outliers", MESSY_OUTLIERS, "outlier picks"),
        ("internal_moves", MESSY_INTERNAL_MOVES, "internal moves"),
        ("adjustments", MESSY_ADJUSTMENTS, "adjustments"),
    ]:
        assert treatments[key]["reasoning"].startswith(f"Profiling found {count} {label}."), key
    assert plan["choices"]["demand.movement_types"]["value"] == ["pick"]
    assert plan["methods"]["ABC"]["included"] is True


async def test_the_messy_data_organization_is_classed_as_worked_out_independently(
    engine: Engine, tmp_path: Path
) -> None:
    # Worked out once from the generated CSVs (seed 1) with a plain-Python script using
    # the csv module and exact fractions, not DuckDB or engine code. Under the Defaults:
    # picks only, negative picks netted, picks above 10 times the Item's median capped,
    # and the 3 New and 2 Obsolete Items kept out: 11,113 units picked from 2025-01-02 to
    # 2025-12-31 by 25 Items; A 12 Items / 8,887 units, B 8 / 1,548, C 5 / 678.
    workspace = await _messy(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    run = await _run(engine, workspace)

    abc = run["class_summary"]["ABC"]
    assert abc["total_units_picked"] == 11113
    assert [(c["class"], c["items"], c["units_picked"]) for c in abc["classes"]] == [
        ("A", 12, 8887), ("B", 8, 1548), ("C", 5, 678),
    ]
    assert [(r["item_code"], r["units_picked"]) for r in run["rows"][:3]] == [
        ("EMB-0006", "1671"), ("EMB-0011", "1516"), ("EMB-0007", "1125"),
    ]
    lifecycle = {(r["client"], r["item_code"]): r["lifecycle_class"] for r in run["rows"]}
    assert {item for item, class_ in lifecycle.items() if class_ == "New"} == MESSY_NEW
    assert {item for item, class_ in lifecycle.items() if class_ == "Obsolete"} == MESSY_OBSOLETE


@pytest.mark.parametrize(("treatments", "total", "classes"), [
    # Outliers counted in full.
    ({"outliers": "kept"}, 13358, [("A", 10, 10611), ("B", 10, 2069), ("C", 5, 678)]),
    # Negative picks as positive, outliers left out.
    ({"negative_quantities": "absolute", "outliers": "excluded"}, 10773,
     [("A", 12, 8545), ("B", 8, 1550), ("C", 5, 678)]),
])
async def test_the_messy_data_organization_is_classed_under_other_data_treatments(
    engine: Engine, tmp_path: Path, treatments: dict[str, str], total: int,
    classes: list[tuple[str, int, int]],
) -> None:
    # Worked out with the same plain-Python script as the test above.
    workspace = await _messy(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    await _update(engine, workspace, data_treatments={
        key: _treatment(value) for key, value in treatments.items()
    })
    run = await _run(engine, workspace)

    abc = run["class_summary"]["ABC"]
    assert abc["total_units_picked"] == total
    assert [(c["class"], c["items"], c["units_picked"]) for c in abc["classes"]] == classes


async def test_the_discovery_report_gives_every_data_issue_count_of_the_messy_data_organization(
    engine: Engine, tmp_path: Path
) -> None:
    # The report lists the confirmed Data Landscape Summary's Measures, whatever they are.
    workspace = await _messy(engine, tmp_path)

    report = (await engine.call("render_discovery_report", workspace=workspace))["report"]

    for measure, count in [
        ("returns", MESSY_RETURNS), ("negative_quantities", MESSY_NEGATIVE_PICKS),
        ("outliers", MESSY_OUTLIERS), ("internal_moves", MESSY_INTERNAL_MOVES),
        ("adjustments", MESSY_ADJUSTMENTS), ("new_items", len(MESSY_NEW)),
        ("obsolete_items", len(MESSY_OBSOLETE)),
    ]:
        assert f"| {measure} | {count} |" in report, measure
