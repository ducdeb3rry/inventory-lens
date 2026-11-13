"""Segmentation Plan editing: through update_segmentation_plan or by hand in
segmentation_plan.yaml, and overrides of an Infeasible verdict."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, new_session
from test_segmentation import HAND_ITEMS, HAND_MOVEMENTS, _hand_made

pytestmark = pytest.mark.anyio


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _plan_file(workspace: str) -> Path:
    return Path(workspace) / "segmentation_plan.yaml"


async def _drafted(engine: Engine, tmp_path: Path) -> str:
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS, items=HAND_ITEMS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        run["rows"] = list(csv.DictReader(stream))
    return run


def _classes(run: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["item_code"], row["abc_class"]) for row in run["rows"]]


def _cut_offs(a: float, b: float, reasoning: str = "The Analyst wants a smaller A class.") -> dict[str, Any]:
    return {"methods": {"ABC": {"parameters": {
        "abc.cut_offs": {"value": {"A": a, "B": b}, "reasoning": reasoning},
    }}}}


async def test_the_analyst_changes_the_cut_offs_and_the_run_uses_them(
    engine: Engine, tmp_path: Path
) -> None:
    # HAND_MOVEMENTS' running totals of units picked are 50, 75, 85, 93, 98 and 100 (of
    # 100). With Cut-offs of 70% and 90%: A1 (50) is A; A2 takes the total past 70%
    # while A already has an Item, so it is B; A3 (85) is B; A4 takes it past 90% while
    # B already has Items, so it is C, with every Item after it.
    workspace = await _drafted(engine, tmp_path)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes=_cut_offs(70, 90, "Golden-zone space holds only about 70% of picks."),
    )
    stored = _yaml(_plan_file(workspace))
    run = await _run(engine, workspace)

    cut_offs = plan["methods"]["ABC"]["parameters"]["abc.cut_offs"]
    assert cut_offs["value"] == {"A": 70, "B": 90}
    assert cut_offs["reasoning"] == "Golden-zone space holds only about 70% of picks."
    assert cut_offs["source"] == "Analyst"
    assert plan == stored
    assert _classes(run)[:5] == [
        ("A1", "A"), ("A2", "B"), ("A3", "B"), ("A4", "C"), ("A5", "C"),
    ]


@pytest.mark.parametrize(("value", "problem"), [
    ({"A": 95, "B": 90}, "B (90) must be above A (95)"),
    ({"A": 80, "B": 100}, "B (100) must be below 100"),
    ({"A": 0, "B": 95}, "A (0) must be above 0"),
    ({"A": 80}, "needs a Cut-off for A and for B"),
    ({"A": 80, "B": 95, "C": 100}, "needs a Cut-off for A and for B"),
    ({"A": "eighty", "B": 95}, "A ('eighty') must be a percentage"),
    (80, "needs a Cut-off for A and for B"),
])
async def test_cut_offs_that_do_not_add_up_are_rejected_and_the_plan_is_unchanged(
    engine: Engine, tmp_path: Path, value: Any, problem: str
) -> None:
    workspace = await _drafted(engine, tmp_path)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"parameters": {
            "abc.cut_offs": {"value": value, "reasoning": "Asked by the Analyst."},
        }}}},
    )

    assert "abc.cut_offs" in error
    assert problem in error
    assert _plan_file(workspace).read_text(encoding="utf-8") == before


REASON = "Asked by the Analyst."
# The methods measured from picks. VED, with no VED class confirmed here, is Infeasible
# and left out of every plan in these tests.
METHODS = ("ABC", "XYZ", "FSN")


@pytest.mark.parametrize(("changes", "problem"), [
    ({"methods": {"ABC": {"parameters": {"abc.cutoffs": {"value": 1, "reasoning": REASON}}}}},
     "ABC has no parameter 'abc.cutoffs'. Its parameters: abc.basis, abc.cut_off_rule, "
     "abc.cut_offs, abc.boundary_item, abc.look_back_weeks."),
    ({"methods": {"ZZZ": {"parameters": {}}}},
     "There is no Segmentation Method 'ZZZ' in the plan. Methods: ABC, XYZ, VED, FSN, HML."),
    ({"choices": {"demand": {"value": ["pick"], "reasoning": REASON}}},
     "There is no plan choice 'demand'. Choices: segmentation_level, demand.movement_types, "
     "combined_segmentations."),
    ({"methods": {"ABC": {"parameters": {"abc.basis": {"value": "weight", "reasoning": REASON}}}}},
     "ABC parameter abc.basis: 'weight' is not supported. Supported: units_picked, hits, "
     "cube_moved, value."),
    ({"methods": {"ABC": {"parameters": {"abc.look_back_weeks": {"value": 0, "reasoning": REASON}}}}},
     "ABC parameter abc.look_back_weeks: 0 must be a whole number of weeks, at least 1."),
    ({"methods": {"ABC": {"parameters": {"abc.look_back_weeks": {"value": 26}}}}},
     "ABC parameter abc.look_back_weeks needs the Analyst's reasoning"),
    ({"choices": {"segmentation_level": {"value": "sku_location", "reasoning": REASON}}},
     "segmentation_level: 'sku_location' is not supported. Supported: items_warehouse_wide, "
     "items_within_each_client, stocking_points."),
    ({"choices": {"demand.movement_types": {"value": ["pick", "sale"], "reasoning": REASON}}},
     "demand.movement_types: 'sale' is not a Movement Type."),
    ({"choices": {"demand.movement_types": {"value": [], "reasoning": REASON}}},
     "demand.movement_types: needs at least one Movement Type"),
    ({"plan": "replace"},
     "Changes may only name `choices`, `data_treatments`, `lifecycle_classes` and `methods`"),
])
async def test_changes_naming_unknown_parameters_or_values_are_rejected(
    engine: Engine, tmp_path: Path, changes: dict[str, Any], problem: str
) -> None:
    workspace = await _drafted(engine, tmp_path)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error("update_segmentation_plan", workspace=workspace, changes=changes)

    assert problem in error
    assert _plan_file(workspace).read_text(encoding="utf-8") == before


async def test_every_problem_in_a_change_is_named_at_once(engine: Engine, tmp_path: Path) -> None:
    workspace = await _drafted(engine, tmp_path)

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"parameters": {
            "abc.cut_offs": {"value": {"A": 95, "B": 90}, "reasoning": REASON},
            "abc.look_back_weeks": {"value": -1, "reasoning": REASON},
        }}}},
    )

    assert "abc.cut_offs" in error and "abc.look_back_weeks" in error


# Every pick is recorded as a negative quantity, so ABC is Infeasible: no Item's picks
# add up to more than zero.
NEGATIVE_PICKS = "2025-06-01,ACME,A1,PICK,-5\n2025-06-02,ACME,A2,PICK,-3\n"
OVERRIDE = "The Analyst wants every Item listed in C to review its negative picks."


async def test_an_overridden_infeasible_method_is_included_and_the_override_shows_in_the_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(engine, tmp_path, NEGATIVE_PICKS)
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"override": OVERRIDE}}},
    )
    run = await _run(engine, workspace)

    assert drafted["methods"]["ABC"]["included"] is False
    abc = plan["methods"]["ABC"]
    assert abc["included"] is True
    assert abc["verdict"] == "infeasible"
    assert abc["override"]["reason"] == OVERRIDE
    assert "negative" in abc["override"]["verdict_reason"]
    assert OVERRIDE in abc["reasoning"]
    folder = Path(workspace) / "runs" / run["run"]
    summary = run["class_summary"]["ABC"]
    assert summary["verdict"] == "infeasible"
    assert summary["override"]["reason"] == OVERRIDE
    assert _yaml(folder / "class_summary.yaml") == run["class_summary"]
    assert _yaml(folder / "run.yaml")["overrides"] == {"ABC": OVERRIDE}
    assert _yaml(folder / "plan.yaml")["methods"]["ABC"]["override"]["reason"] == OVERRIDE
    assert _classes(run) == [("A2", "C"), ("A1", "C")]


async def test_an_infeasible_method_cannot_be_included_without_an_override(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(engine, tmp_path, NEGATIVE_PICKS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"included": True}}},
    )

    assert "ABC is Infeasible with this plan" in error
    assert "negative" in error
    assert "`override`" in error
    assert _plan_file(workspace).read_text(encoding="utf-8") == before


async def test_a_feasible_method_has_no_verdict_to_override(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _drafted(engine, tmp_path)

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"override": OVERRIDE}}},
    )

    assert "no Infeasible verdict to override" in error


async def test_a_change_that_makes_an_included_method_infeasible_needs_an_override(
    engine: Engine, tmp_path: Path
) -> None:
    # HAND_MOVEMENTS map no movement code to return, so with returns as the only demand
    # ABC has nothing to rank, and XYZ and FSN no demand to measure.
    workspace = await _drafted(engine, tmp_path)
    returns = {"demand.movement_types": {"value": ["return"], "reasoning": REASON}}

    refused = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes={"choices": returns},
    )
    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": returns,
                 "methods": {name: {"override": OVERRIDE} for name in METHODS}},
    )

    assert "ABC is Infeasible with this plan" in refused
    assert "return" in refused
    assert plan["methods"]["ABC"]["verdict"] == "infeasible"
    assert plan["methods"]["ABC"]["override"]["reason"] == OVERRIDE


async def test_a_longer_look_back_window_lets_the_analyst_include_a_method_left_out(
    engine: Engine, tmp_path: Path
) -> None:
    # The only pick is on 2024-01-01, outside the 52 weeks ending 2025-06-01, but inside
    # 104 weeks (from 2023-06-05). With 518 days of history, less than 104 weeks, ABC is
    # Feasible with Caveats. A1, unpicked for 517 days, would be Obsolete and kept out of
    # ABC under the Defaults' 365 days, so the Analyst moves that Cut-off to two years too.
    workspace = await _hand_made(
        engine, tmp_path, "2024-01-01,ACME,A1,PICK,5\n2025-06-01,ACME,A1,RCV,5\n"
    )
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"included": True, "parameters": {
            "abc.look_back_weeks": {"value": 104, "reasoning": "Two seasons of picks."},
        }}}, "lifecycle_classes": {
            "lifecycle.obsolete_days": {"value": 730, "reasoning": "Two seasons of picks."},
        }},
    )
    run = await _run(engine, workspace)

    assert drafted["methods"]["ABC"]["verdict"] == "infeasible"
    abc = plan["methods"]["ABC"]
    assert (abc["included"], abc["verdict"]) == (True, "feasible_with_caveats")
    assert "override" not in abc
    assert "518 days" in abc["reasoning"]
    assert run["class_summary"]["ABC"]["look_back_window"]["start"] == "2024-01-01"
    assert _classes(run) == [("A1", "A")]


def _left_out(*methods: str) -> dict[str, Any]:
    """Changes leaving `methods` out for the Analyst's reason, "Slotting is fixed.", with
    the Combined Segmentations, which would need them, taken out too."""
    return {
        "methods": {name: {"included": False, "reasoning": "Slotting is fixed."}
                    for name in methods},
        "choices": {"combined_segmentations": {"value": [], "reasoning": REASON}},
    }


async def test_leaving_a_method_out_records_the_analysts_reason(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _drafted(engine, tmp_path)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_left_out(*METHODS),
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert plan["methods"]["ABC"]["included"] is False
    assert "Slotting is fixed." in plan["methods"]["ABC"]["reasoning"]
    assert "no Segmentation Method" in error


async def _hand_edited(
    engine: Engine, tmp_path: Path, edit: Any, movements: str = HAND_MOVEMENTS
) -> str:
    """A confirmed plan, then edited by hand: `edit` changes the YAML data in place."""
    workspace = await _hand_made(engine, tmp_path, movements, items=HAND_ITEMS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    plan = _yaml(_plan_file(workspace))
    edit(plan)
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    return workspace


def _abc_parameter(plan: dict[str, Any], key: str) -> dict[str, Any]:
    parameter = plan["methods"]["ABC"]["parameters"][key]
    assert isinstance(parameter, dict)
    return parameter


async def test_a_plan_edited_by_hand_runs_with_its_values(engine: Engine, tmp_path: Path) -> None:
    def edit(plan: dict[str, Any]) -> None:
        _abc_parameter(plan, "abc.cut_offs").update(
            value={"A": 70, "B": 90}, reasoning="Golden-zone space.", source="Analyst",
        )

    workspace = await _hand_edited(engine, tmp_path, edit)

    unconfirmed = await engine.call_error("run_segmentation", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)

    assert "changed since the Analyst confirmed it" in unconfirmed
    # As worked by hand in the first test: Cut-offs of 70% and 90%.
    classes = run["class_summary"]["ABC"]["classes"]
    assert [(c["class"], c["items"]) for c in classes] == [("A", 1), ("B", 2), ("C", 5)]


def _set(path: list[Any], value: Any) -> Any:
    def edit(plan: dict[str, Any]) -> None:
        target = plan
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return edit


def _delete(path: list[Any]) -> Any:
    def edit(plan: dict[str, Any]) -> None:
        target = plan
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    return edit


ABC_PARAMETERS = ["methods", "ABC", "parameters"]


@pytest.mark.parametrize(("edit", "problem"), [
    (_set([*ABC_PARAMETERS, "abc.cut_offs", "value"], {"A": 95, "B": 90}),
     "ABC parameter abc.cut_offs: B (90) must be above A (95)"),
    (_set([*ABC_PARAMETERS, "abc.cutoffs"], {"value": 1, "reasoning": "x", "source": "x"}),
     "ABC has no parameter 'abc.cutoffs'"),
    (_delete([*ABC_PARAMETERS, "abc.look_back_weeks"]),
     "ABC is missing parameter abc.look_back_weeks"),
    (_set([*ABC_PARAMETERS, "abc.look_back_weeks", "vlaue"], 26),
     "ABC parameter abc.look_back_weeks has 'vlaue', which a plan entry does not take"),
    (_set([*ABC_PARAMETERS, "abc.basis", "reasoning"], ""),
     "ABC parameter abc.basis needs its reasoning"),
    (_delete(["choices", "demand.movement_types", "source"]),
     "demand.movement_types needs its source"),
    (_set(["choices", "demand.movement_types", "value"], "pick"),
     "demand.movement_types: needs at least one Movement Type"),
    (_set(["methods", "ABC", "included"], "yes"),
     "ABC `included` must be true or false"),
    (_set(["methods", "ZZZ"], {}),
     "There is no Segmentation Method 'ZZZ'"),
    (_set(["status"], "approved"),
     "`status` must be draft or confirmed"),
    (_delete(["choices"]),
     "The plan has no `choices`"),
    (_set(["methods", "ABC", "verdict"], ["infeasible"]),
     "ABC `verdict` must be one of"),
    (_set([2024], "x"),
     "The plan has 2024, which a plan does not take"),
    (_set([*ABC_PARAMETERS, "abc.cut_offs", "value"], {"A": 80, "B": 95, 3: 1}),
     "needs a Cut-off for A and for B"),
    (_set([*ABC_PARAMETERS, "abc.cut_offs", "value"], {"A": float("nan"), "B": 95}),
     "A (nan) must be a percentage"),
    (_set(["data_sources"], ["moves"]),
     "`data_sources` must give each Data Source's fingerprint"),
    (_set(["field_mapping"], 3),
     "`field_mapping` must be the digest of the confirmed Field Mapping"),
    (_set(["methods", "ABC", "override"], {"reason": OVERRIDE}),
     "ABC `override` needs the Analyst's `reason` and the `verdict_reason` it overrides"),
])
async def test_a_plan_edited_by_hand_is_refused_before_a_run_naming_the_problem(
    engine: Engine, tmp_path: Path, edit: Any, problem: str
) -> None:
    workspace = await _hand_edited(engine, tmp_path, edit)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "segmentation_plan.yaml" in error
    assert problem in error
    assert not (Path(workspace) / "runs").exists()


def _infeasible_reason(workspace: str) -> str:
    """Why ABC was Infeasible when the plan was drafted, as feasibility.yaml records it."""
    verdicts = _yaml(Path(workspace) / "feasibility.yaml")["verdicts"]
    (abc,) = [verdict for verdict in verdicts if verdict["method"] == "ABC"]
    return str(abc["reason"])


async def test_a_plan_edited_by_hand_to_include_an_infeasible_method_needs_an_override(
    engine: Engine, tmp_path: Path
) -> None:
    def include(plan: dict[str, Any]) -> None:
        plan["methods"]["ABC"]["included"] = True

    without = await _hand_edited(engine, tmp_path, include, NEGATIVE_PICKS)

    error = await engine.call_error("run_segmentation", workspace=without)

    assert "ABC is included although it is Infeasible" in error
    assert "`override`" in error


async def test_an_override_written_by_hand_runs_only_if_it_overrides_the_current_reason(
    engine: Engine, tmp_path: Path
) -> None:
    def override(verdict_reason: str | None) -> Any:
        def edit(plan: dict[str, Any]) -> None:
            reason = verdict_reason or _infeasible_reason(str(tmp_path / "current" / "inventory-lens"))
            plan["methods"]["ABC"].update(
                included=True, override={"reason": OVERRIDE, "verdict_reason": reason},
            )
        return edit

    stale = await _hand_edited(engine, tmp_path / "stale", override("Negative picks."), NEGATIVE_PICKS)
    current = await _hand_edited(engine, tmp_path / "current", override(None), NEGATIVE_PICKS)
    for workspace in (stale, current):
        await engine.call("confirm_segmentation_plan", workspace=workspace)

    error = await engine.call_error("run_segmentation", workspace=stale)
    run = await engine.call("run_segmentation", workspace=current)

    assert "The override recorded was of: Negative picks." in error
    assert "negative quantities" in error
    assert run["class_summary"]["ABC"]["override"]["reason"] == OVERRIDE
    assert _yaml(Path(current) / "runs" / run["run"] / "run.yaml")["overrides"] == {"ABC": OVERRIDE}


async def test_an_override_of_a_verdict_that_no_longer_holds_is_not_shown_in_the_run(
    engine: Engine, tmp_path: Path
) -> None:
    # ABC is Feasible for HAND_MOVEMENTS whatever the plan file says.
    def stale(plan: dict[str, Any]) -> None:
        plan["methods"]["ABC"].update(
            verdict="infeasible", override={"reason": OVERRIDE, "verdict_reason": "Old."},
        )

    workspace = await _hand_edited(engine, tmp_path, stale)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    summary = run["class_summary"]["ABC"]
    assert summary["verdict"] == "feasible"
    assert "override" not in summary
    assert _yaml(Path(workspace) / "runs" / run["run"] / "run.yaml")["overrides"] == {}


async def test_a_plan_edited_by_hand_to_say_an_infeasible_method_is_feasible_still_needs_an_override(
    engine: Engine, tmp_path: Path
) -> None:
    def feasible(plan: dict[str, Any]) -> None:
        plan["methods"]["ABC"].update(included=True, verdict="feasible")

    workspace = await _hand_edited(engine, tmp_path, feasible, NEGATIVE_PICKS)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "ABC is Infeasible with this Segmentation Plan" in error
    assert "negative" in error


async def test_a_plan_that_is_not_valid_yaml_is_refused_naming_where(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_edited(engine, tmp_path, lambda plan: None)
    with _plan_file(workspace).open("a", encoding="utf-8") as stream:
        stream.write("methods: [unclosed\n")

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "segmentation_plan.yaml is not valid YAML" in error
    assert "line" in error


async def test_confirming_a_plan_edited_by_hand_checks_it_first(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _drafted(engine, tmp_path)
    plan = _yaml(_plan_file(workspace))
    _abc_parameter(plan, "abc.look_back_weeks")["value"] = 2.5
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    error = await engine.call_error("confirm_segmentation_plan", workspace=workspace)

    assert "ABC parameter abc.look_back_weeks: 2.5 must be a whole number" in error
    assert _yaml(_plan_file(workspace))["status"] == "draft"


async def test_reformatting_or_commenting_a_confirmed_plan_does_not_need_confirming_again(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_edited(engine, tmp_path, lambda plan: None)
    text = _plan_file(workspace).read_text(encoding="utf-8")
    _plan_file(workspace).write_text("# Checked with the Analyst.\n" + text, encoding="utf-8")

    run = await engine.call("run_segmentation", workspace=workspace)

    assert run["run"] == "0001"


async def test_undoing_an_edit_to_a_confirmed_plan_lets_it_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_edited(
        engine, tmp_path, _set([*ABC_PARAMETERS, "abc.look_back_weeks", "value"], 26)
    )
    refused = await engine.call_error("run_segmentation", workspace=workspace)
    plan = _yaml(_plan_file(workspace))
    _abc_parameter(plan, "abc.look_back_weeks")["value"] = 52
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    run = await engine.call("run_segmentation", workspace=workspace)

    assert "changed since the Analyst confirmed it" in refused
    assert run["run"] == "0001"


async def test_an_override_with_fields_it_does_not_take_is_refused_naming_them(
    engine: Engine, tmp_path: Path
) -> None:
    def extra(plan: dict[str, Any]) -> None:
        plan["methods"]["ABC"].update(included=True, override={
            "reason": OVERRIDE, "verdict_reason": "x", "recorded_at": "2026-11-09", 5: "x",
        })

    workspace = await _hand_edited(engine, tmp_path, extra, NEGATIVE_PICKS)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "ABC `override` has 5, which an override does not take" in error


# A plan whose Data Sources are unchanged since it was drafted is not a Stale Plan.
CURRENT = {"stale": False, "changed_data_sources": []}


async def _plan_on_reopen(workspace: str) -> Any:
    """What open_workspace reports about the Segmentation Plan in a later session."""
    async with new_session() as later:
        opened = await later.call("open_workspace", workspace=workspace)
    return opened["segmentation_plan"]


async def test_open_workspace_reports_no_plan_before_one_is_drafted(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS, items=HAND_ITEMS)

    reopened = await _plan_on_reopen(workspace)

    assert reopened is None


async def test_open_workspace_reports_a_confirmed_plan_edited_by_hand_since(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_edited(engine, tmp_path, lambda plan: None)
    untouched = await _plan_on_reopen(workspace)
    commented = _plan_file(workspace).read_text(encoding="utf-8")
    _plan_file(workspace).write_text("# Checked.\n" + commented, encoding="utf-8")
    after_comment = await _plan_on_reopen(workspace)
    plan = _yaml(_plan_file(workspace))
    _abc_parameter(plan, "abc.look_back_weeks")["value"] = 26
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    edited = await _plan_on_reopen(workspace)
    refused = await engine.call_error("run_segmentation", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    confirmed_again = await _plan_on_reopen(workspace)

    holds = {
        "status": "confirmed", "edited_since_confirmation": False, "confirmation_recorded": True,
        **CURRENT,
    }
    assert untouched == holds
    assert after_comment == holds
    assert edited == {**holds, "edited_since_confirmation": True}
    assert "changed since the Analyst confirmed it" in refused
    assert confirmed_again == holds


async def test_open_workspace_reports_a_draft_as_not_edited_since_confirmation(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _drafted(engine, tmp_path)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_cut_offs(70, 90),
    )

    reopened = await _plan_on_reopen(workspace)

    assert reopened == {"status": "draft", "edited_since_confirmation": False, **CURRENT}


@pytest.mark.parametrize(("text", "problem"), [
    ("methods: [unclosed\n", "segmentation_plan.yaml is not valid YAML"),
    ("- confirmed\n", "segmentation_plan.yaml must hold a Segmentation Plan"),
    ("", "segmentation_plan.yaml must hold a Segmentation Plan"),
])
async def test_open_workspace_still_opens_when_the_plan_file_cannot_be_read(
    engine: Engine, tmp_path: Path, text: str, problem: str
) -> None:
    workspace = await _hand_edited(engine, tmp_path, lambda plan: None)
    _plan_file(workspace).write_text(text, encoding="utf-8")

    reopened = await _plan_on_reopen(workspace)
    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert reopened["status"] == "unreadable"
    assert problem in reopened["problem"]
    assert problem in error


@pytest.mark.parametrize("status", ["Confirmed", None, 2022, ["confirmed"]])
async def test_open_workspace_reports_a_plan_the_run_would_refuse_as_invalid(
    engine: Engine, tmp_path: Path, status: Any
) -> None:
    workspace = await _hand_edited(engine, tmp_path, _set(["status"], status))

    reopened = await _plan_on_reopen(workspace)
    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert reopened["status"] == "invalid"
    assert "`status` must be draft or confirmed" in reopened["problem"]
    assert "`status` must be draft or confirmed" in error


async def test_open_workspace_reports_a_plan_marked_confirmed_with_no_confirmation_recorded(
    engine: Engine, tmp_path: Path
) -> None:
    # A draft the Analyst never confirmed, marked confirmed by hand.
    workspace = await _drafted(engine, tmp_path)
    plan = _yaml(_plan_file(workspace))
    plan["status"] = "confirmed"
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    reopened = await _plan_on_reopen(workspace)
    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert reopened == {
        "status": "confirmed", "edited_since_confirmation": False,
        "confirmation_recorded": False, **CURRENT,
    }
    assert "no Confirmation of it is recorded" in error
    assert not (Path(workspace) / "runs").exists()


async def test_the_analysts_reason_for_leaving_a_method_out_survives_a_change_of_verdict(
    engine: Engine, tmp_path: Path
) -> None:
    # HAND_MOVEMENTS map no movement code to return: with returns as the only demand, ABC
    # is Infeasible; with picks it is Feasible again. XYZ and FSN, which go the same way,
    # are left out too.
    workspace = await _drafted(engine, tmp_path)
    left_out = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_left_out(*METHODS),
    )

    def demand(types: list[str]) -> dict[str, Any]:
        return {"choices": {"demand.movement_types": {"value": types, "reasoning": REASON}}}

    infeasible = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=demand(["return"]),
    )
    feasible_again = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=demand(["pick"]),
    )

    assert left_out["methods"]["ABC"]["left_out_by"] == "Analyst"
    for plan, verdict in [(infeasible, "infeasible"), (feasible_again, "feasible")]:
        abc = plan["methods"]["ABC"]
        assert (abc["included"], abc["verdict"]) == (False, verdict)
        assert abc["left_out_by"] == "Analyst"
        assert abc["reasoning"] == "Left out by the Analyst: Slotting is fixed."
    assert _yaml(_plan_file(workspace))["methods"]["ABC"] == feasible_again["methods"]["ABC"]


async def test_a_method_inventory_lens_left_out_explains_its_new_verdict(
    engine: Engine, tmp_path: Path
) -> None:
    # The only pick is outside the 52-week Look-back Window but inside 104 weeks.
    workspace = await _hand_made(
        engine, tmp_path, "2024-01-01,ACME,A1,PICK,5\n2025-06-01,ACME,A1,RCV,5\n"
    )
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"parameters": {
            "abc.look_back_weeks": {"value": 104, "reasoning": "Two seasons of picks."},
        }}}},
    )

    assert drafted["methods"]["ABC"]["left_out_by"] == "Inventory Lens"
    abc = plan["methods"]["ABC"]
    assert (abc["included"], abc["left_out_by"]) == (False, "Inventory Lens")
    assert "now Feasible with Caveats" in abc["reasoning"]


async def test_including_a_method_clears_who_left_it_out(engine: Engine, tmp_path: Path) -> None:
    workspace = await _drafted(engine, tmp_path)
    await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_left_out("ABC"),
    )

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"included": True}}},
    )

    assert plan["methods"]["ABC"]["included"] is True
    assert "left_out_by" not in plan["methods"]["ABC"]


def _write_plan(workspace: str, plan: dict[str, Any]) -> None:
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")


def _demand(types: list[str]) -> dict[str, Any]:
    return {"choices": {"demand.movement_types": {"value": types, "reasoning": REASON}}}


async def test_a_reason_for_leaving_a_method_out_written_by_hand_is_the_analysts(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _drafted(engine, tmp_path)
    plan = _yaml(_plan_file(workspace))
    # XYZ and FSN, Infeasible with returns as demand like ABC, and ABC-XYZ go too.
    for name in METHODS:
        plan["methods"][name].update(included=False, reasoning="Slotting is fixed.")
    plan["choices"]["combined_segmentations"]["value"] = []
    _write_plan(workspace, plan)

    updated = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_demand(["return"]),
    )

    abc = updated["methods"]["ABC"]
    assert (abc["verdict"], abc["left_out_by"]) == ("infeasible", "Analyst")
    assert abc["reasoning"] == "Slotting is fixed."


async def test_a_plan_saved_before_left_out_by_was_recorded_still_works(
    engine: Engine, tmp_path: Path
) -> None:
    # The only pick is outside the 52-week Look-back Window but inside 104 weeks.
    workspace = await _hand_made(
        engine, tmp_path, "2024-01-01,ACME,A1,PICK,5\n2025-06-01,ACME,A1,RCV,5\n"
    )
    await engine.call("draft_segmentation_plan", workspace=workspace)
    plan = _yaml(_plan_file(workspace))
    del plan["methods"]["ABC"]["left_out_by"]
    _write_plan(workspace, plan)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    async with new_session() as later:
        opened = await later.call("open_workspace", workspace=workspace)
    updated = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"ABC": {"parameters": {
            "abc.look_back_weeks": {"value": 104, "reasoning": "Two seasons of picks."},
        }}}},
    )

    assert opened["segmentation_plan"]["status"] == "confirmed"
    abc = updated["methods"]["ABC"]
    assert abc["left_out_by"] == "Inventory Lens"
    assert "now Feasible with Caveats" in abc["reasoning"]


@pytest.mark.parametrize("value", ["analyst", None, 5, {"junk": [1]}])
async def test_who_left_a_method_out_must_be_the_analyst_or_inventory_lens(
    engine: Engine, tmp_path: Path, value: Any
) -> None:
    # On an included method too, so nothing unusable is frozen into a run's plan.
    workspace = await _hand_edited(engine, tmp_path, _set(["methods", "ABC", "left_out_by"], value))

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "ABC `left_out_by` must be Analyst or Inventory Lens" in error
