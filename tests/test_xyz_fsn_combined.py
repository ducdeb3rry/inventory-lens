"""XYZ (demand variability), FSN (movement frequency) and Combined Segmentations such as
ABC-XYZ, driven through the engine's tools against Synthetic Organizations."""

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate
from test_segmentation import BASELINE_MAPPING, _baseline, _hand_made, _mapped

pytestmark = pytest.mark.anyio

REASON = "Asked by the Analyst."


def _verdict(feasibility: dict[str, Any], method: str) -> dict[str, Any]:
    (found,) = [verdict for verdict in feasibility["verdicts"] if verdict["method"] == method]
    return dict(found)


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _plan_file(workspace: str) -> Path:
    return Path(workspace) / "segmentation_plan.yaml"


# --- Feasibility -----------------------------------------------------------------------

async def test_xyz_and_fsn_are_feasible_for_the_clean_baseline_with_every_requirement_met(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    feasibility = await engine.call("check_feasibility", workspace=workspace)

    assert [verdict["method"] for verdict in feasibility["verdicts"]] == [
        "ABC", "XYZ", "VED", "FSN", "HML",
    ]
    xyz, fsn = _verdict(feasibility, "XYZ"), _verdict(feasibility, "FSN")
    assert xyz["verdict"] == fsn["verdict"] == "feasible"
    assert [r["requirement"] for r in xyz["requirements"]] == [
        "required_fields", "picks", "history", "readable_picks", "pick_quantities",
        "movement_types", "scale",
    ]
    assert [r["requirement"] for r in fsn["requirements"]] == [
        "required_fields", "picks", "history", "readable_picks", "pick_quantities",
        "movement_types", "scale",
    ]
    assert {r["status"] for r in xyz["requirements"] + fsn["requirements"]} == {"met"}
    # Each method measures its own Look-back Window: 52 weeks for XYZ, 26 for FSN, both
    # ending on the latest Movement, 2025-12-31.
    assert xyz["measured"]["look_back_window"] == {"start": "2025-01-02", "end": "2025-12-31"}
    assert fsn["measured"]["look_back_window"] == {"start": "2025-07-03", "end": "2025-12-31"}


async def test_xyz_and_fsn_have_caveats_for_short_history(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: 153 days of history, 2025-08-01 to 2025-12-31. That is 21
    # whole weeks: at least the 13 XYZ needs, but under the 26 it needs to see a season,
    # and under FSN's 26-week Look-back Window.
    organization = generate("short-history", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, BASELINE_MAPPING)

    feasibility = await engine.call("check_feasibility", workspace=workspace)

    xyz, fsn = _verdict(feasibility, "XYZ"), _verdict(feasibility, "FSN")
    assert xyz["verdict"] == fsn["verdict"] == "feasible_with_caveats"
    xyz_history = {r["requirement"]: r for r in xyz["requirements"]}["history"]
    fsn_history = {r["requirement"]: r for r in fsn["requirements"]}["history"]
    assert xyz_history["status"] == fsn_history["status"] == "caveat"
    assert "21 whole weeks" in xyz_history["detail"] and "26" in xyz_history["detail"]
    assert "153 days" in fsn_history["detail"] and "26-week" in fsn_history["detail"]


async def test_xyz_is_infeasible_with_under_13_weeks_of_history_and_fsn_has_a_caveat(
    engine: Engine, tmp_path: Path
) -> None:
    # 2025-03-01 to 2025-04-25 is 56 days: 8 whole weeks, under the 13 XYZ needs.
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n2025-04-25,ACME,A1,PICK,5\n",
    )

    feasibility = await engine.call("check_feasibility", workspace=workspace)

    xyz, fsn = _verdict(feasibility, "XYZ"), _verdict(feasibility, "FSN")
    assert xyz["verdict"] == "infeasible"
    assert "8 whole weeks" in xyz["reason"] and "13" in xyz["reason"]
    assert fsn["verdict"] == "feasible_with_caveats"


async def test_xyz_and_fsn_are_infeasible_when_no_movement_code_is_mapped_to_pick(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n2025-03-02,ACME,A1,RCV,5\n",
        movement_types={"RCV": "receipt"},
    )

    feasibility = await engine.call("check_feasibility", workspace=workspace)

    for method in ("XYZ", "FSN"):
        verdict = _verdict(feasibility, method)
        assert verdict["verdict"] == "infeasible", method
        assert "pick" in verdict["reason"], method


# --- The drafted plan --------------------------------------------------------------------

async def test_the_drafted_plan_includes_xyz_fsn_and_abc_xyz_with_values_from_the_defaults(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert list(plan["methods"]) == ["ABC", "XYZ", "VED", "FSN", "HML"]
    xyz, fsn = plan["methods"]["XYZ"], plan["methods"]["FSN"]
    assert xyz["included"] is fsn["included"] is True
    assert {key: entry["value"] for key, entry in xyz["parameters"].items()} == {
        "xyz.measure": "coefficient_of_variation",
        "xyz.demand_period": "week",
        "xyz.cut_offs": {"X": 0.5, "Y": 1.0},
        "xyz.look_back_weeks": 52,
    }
    assert {key: entry["value"] for key, entry in fsn["parameters"].items()} == {
        "fsn.measure": "share_of_weeks_picked",
        "fsn.cut_offs": {"F": 50},
        "fsn.look_back_weeks": 26,
    }
    combined = plan["choices"]["combined_segmentations"]
    assert combined["value"] == ["ABC-XYZ"]
    for name, entry in [*xyz["parameters"].items(), *fsn["parameters"].items(),
                        ("combined_segmentations", combined)]:
        assert entry["reasoning"].strip(), name
        assert entry["source"].strip(), name


async def test_a_combined_segmentation_whose_method_is_infeasible_is_left_out_of_the_draft(
    engine: Engine, tmp_path: Path
) -> None:
    # 8 whole weeks of history: XYZ is Infeasible, so ABC-XYZ cannot be produced.
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n2025-04-25,ACME,A1,PICK,5\n",
    )

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert plan["methods"]["XYZ"]["included"] is False
    combined = plan["choices"]["combined_segmentations"]
    assert combined["value"] == []
    assert "ABC-XYZ" in combined["reasoning"] and "XYZ is Infeasible" in combined["reasoning"]


# --- Classes for a small Synthetic Organization, worked out by hand ------------------------

async def _small_hand_checked(engine: Engine, tmp_path: Path) -> str:
    organization = generate("small-hand-checked", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, {
        "item_master": {"data_source": "item_master",
                        "columns": {"client": "client", "item_code": "item_code"}},
        "movements": {"data_source": "movements",
                      "columns": {"date": "movement_date", "client": "client",
                                  "item_code": "item_code", "movement_type": "movement_type",
                                  "quantity": "quantity", "order_ref": "order_ref"},
                      "movement_types": {"PICK": "pick", "RCV": "receipt"}},
    })
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        run["rows"] = list(csv.DictReader(stream))
    return run


def _by_item(run: dict[str, Any], column: str) -> dict[str, str]:
    return {row["item_code"]: row[column] for row in run["rows"]}


# The hand calculation, for the 7 Items of the small-hand-checked organization. Week w
# ends 7w days before 2025-12-30; the 52-week Look-back Window runs 2025-01-01 to
# 2025-12-30, which is exactly weeks 0 to 51, and FSN's 26 weeks are weeks 0 to 25.
#
# XYZ: CV = population standard deviation / mean of the 52 weekly units picked, weeks with
# no pick counted as 0. For an Item picked the same quantity in k of the n weeks, CV is
# sqrt(n / k - 1). X is CV <= 0.5, Y is CV <= 1.0, Z is above.
#   STEADY       30 every week                       CV 0                     X
#   LUMPY        300 in weeks 0, 13, 26, 39          CV sqrt(52/4 - 1) = 3.46 Z
#   FORTNIGHTLY  20 in the 26 even weeks             CV sqrt(52/26 - 1) = 1   Y (on the Cut-off)
#   ALTERNATING  9, 3, 9, 3, ...: mean 6, sd 3       CV 3 / 6 = 0.5           X (on the Cut-off)
#   DORMANT      50 in weeks 30 and 40               CV sqrt(52/2 - 1) = 5    Z
#   ONE-OFF      10 in week 3                        CV sqrt(52 - 1) = 7.14   Z
#   NEVER        no picks: no demand to vary         no CV                    Z
#
# FSN: the share of the 26 latest weeks with a pick. F is 50% or more, S above 0, N none.
#   STEADY 26/26 F, LUMPY 2/26 (weeks 0, 13) S, FORTNIGHTLY 13/26 = 50% F (on the
#   Cut-off), ALTERNATING 26/26 F, DORMANT 0/26 N, ONE-OFF 1/26 S, NEVER 0/26 N.
#
# ABC: units picked are 1,560, 1,200, 520, 312, 100, 10 and 0, of 3,702. Running shares
# are 42.1%, 74.6% | 88.6% | 97.0%, ...: STEADY and LUMPY are A; FORTNIGHTLY takes the
# total past 80% while A has Items, so it is B; ALTERNATING takes it past 95% while B has
# an Item, so it is C, with every Item after it.
HAND_XYZ = {"STEADY": "X", "LUMPY": "Z", "FORTNIGHTLY": "Y", "ALTERNATING": "X",
            "DORMANT": "Z", "ONE-OFF": "Z", "NEVER": "Z"}
HAND_FSN = {"STEADY": "F", "LUMPY": "S", "FORTNIGHTLY": "F", "ALTERNATING": "F",
            "DORMANT": "N", "ONE-OFF": "S", "NEVER": "N"}
HAND_ABC = {"STEADY": "A", "LUMPY": "A", "FORTNIGHTLY": "B", "ALTERNATING": "C",
            "DORMANT": "C", "ONE-OFF": "C", "NEVER": "C"}


async def test_the_small_organization_is_classed_as_worked_out_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)

    run = await _run(engine, workspace)

    assert _by_item(run, "abc_class") == HAND_ABC
    assert _by_item(run, "xyz_class") == HAND_XYZ
    assert _by_item(run, "fsn_class") == HAND_FSN
    # ABC-XYZ's joint class is the ABC class followed by the XYZ class.
    assert _by_item(run, "abc_xyz_class") == {
        item: HAND_ABC[item] + HAND_XYZ[item] for item in HAND_ABC
    }
    assert _by_item(run, "xyz_cv") == {
        "STEADY": "0", "LUMPY": "3.464102", "FORTNIGHTLY": "1", "ALTERNATING": "0.5",
        "DORMANT": "5", "ONE-OFF": "7.141428", "NEVER": "",
    }
    assert _by_item(run, "xyz_mean_units_picked")["LUMPY"] == "23.076923"  # 1,200 / 52
    assert _by_item(run, "fsn_weeks_picked") == {
        "STEADY": "26", "LUMPY": "2", "FORTNIGHTLY": "13", "ALTERNATING": "26",
        "DORMANT": "0", "ONE-OFF": "1", "NEVER": "0",
    }
    # Rows follow ABC's ranking, as in a run of ABC alone.
    assert [row["item_code"] for row in run["rows"]] == [
        "STEADY", "LUMPY", "FORTNIGHTLY", "ALTERNATING", "DORMANT", "ONE-OFF", "NEVER",
    ]


async def test_the_class_summary_counts_each_class_and_has_the_abc_xyz_grid(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)

    run = await _run(engine, workspace)

    summary = run["class_summary"]
    assert list(summary) == ["ABC", "XYZ", "FSN", "ABC-XYZ"]
    xyz = summary["XYZ"]
    assert xyz["verdict"] == "feasible"
    assert xyz["demand_periods"] == {
        "period": "week", "count": 52, "start": "2025-01-01", "end": "2025-12-30",
    }
    assert xyz["items_without_demand"] == 1
    assert [(c["class"], c["items"]) for c in xyz["classes"]] == [("X", 2), ("Y", 1), ("Z", 4)]
    fsn = summary["FSN"]
    assert fsn["weeks"] == {"count": 26, "start": "2025-07-02", "end": "2025-12-30"}
    assert [(c["class"], c["items"]) for c in fsn["classes"]] == [("F", 3), ("S", 2), ("N", 2)]
    combined = summary["ABC-XYZ"]
    assert combined["methods"] == ["ABC", "XYZ"]
    assert combined["items"] == 7
    # Items per cell: one row per ABC class, one column per XYZ class.
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in combined["grid"].items()
    } == {
        "A": {"X": 1, "Y": 0, "Z": 1},
        "B": {"X": 0, "Y": 1, "Z": 0},
        "C": {"X": 1, "Y": 0, "Z": 3},
    }
    assert combined["grid"]["C"]["Z"] == {"class": "CZ", "items": 3, "item_share": 0.428571}
    folder = Path(workspace) / "runs" / run["run"]
    assert _yaml(folder / "class_summary.yaml") == summary


async def test_the_analyst_adds_a_combined_segmentation_and_the_run_produces_its_grid(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-XYZ", "ABC-FSN"],
            "reasoning": "Cycle counts follow ABC, and slow movers are raised with Clients.",
        }}},
    )
    run = await _run(engine, workspace)

    combined = plan["choices"]["combined_segmentations"]
    assert combined["value"] == ["ABC-XYZ", "ABC-FSN"]
    assert combined["source"] == "Analyst"
    assert _by_item(run, "abc_fsn_class") == {
        item: HAND_ABC[item] + HAND_FSN[item] for item in HAND_ABC
    }
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in run["class_summary"]["ABC-FSN"]["grid"].items()
    } == {
        "A": {"F": 1, "S": 1, "N": 0},
        "B": {"F": 1, "S": 0, "N": 0},
        "C": {"F": 1, "S": 1, "N": 2},
    }
    folder = Path(workspace) / "runs" / run["run"]
    workbook = openpyxl.load_workbook(folder / "classes.xlsx", read_only=True)
    header = next(workbook.worksheets[0].iter_rows(values_only=True))
    workbook.close()
    assert header[-2:] == ("ABC-XYZ combined class", "ABC-FSN combined class")


async def test_a_combined_segmentation_of_three_methods_nests_its_grid(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-XYZ-FSN"], "reasoning": REASON,
        }}},
    )

    run = await _run(engine, workspace)

    assert _by_item(run, "abc_xyz_fsn_class") == {
        item: HAND_ABC[item] + HAND_XYZ[item] + HAND_FSN[item] for item in HAND_ABC
    }
    grid = run["class_summary"]["ABC-XYZ-FSN"]["grid"]
    assert grid["C"]["Z"]["N"] == {"class": "CZN", "items": 2, "item_share": 0.285714}
    assert grid["A"]["X"]["F"]["items"] == 1


async def test_the_analyst_changes_xyz_and_fsn_cut_offs_and_the_run_uses_them(
    engine: Engine, tmp_path: Path
) -> None:
    # With X up to 0.4, ALTERNATING (CV 0.5) becomes Y; with Y up to 0.9, FORTNIGHTLY
    # (CV 1) becomes Z. With F from 60%, FORTNIGHTLY (13 of 26 weeks, 50%) becomes S.
    workspace = await _small_hand_checked(engine, tmp_path)

    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {
            "XYZ": {"parameters": {"xyz.cut_offs": {"value": {"X": 0.4, "Y": 0.9},
                                                    "reasoning": REASON}}},
            "FSN": {"parameters": {"fsn.cut_offs": {"value": {"F": 60}, "reasoning": REASON}}},
        }},
    )
    run = await _run(engine, workspace)

    assert _by_item(run, "xyz_class") == {**HAND_XYZ, "ALTERNATING": "Y", "FORTNIGHTLY": "Z"}
    assert _by_item(run, "fsn_class") == {**HAND_FSN, "FORTNIGHTLY": "S"}


async def test_a_monthly_demand_period_counts_whole_months_back_from_the_latest_movement(
    engine: Engine, tmp_path: Path
) -> None:
    # The latest Movement is 2025-12-31, so the 52-week Look-back Window starts 2025-01-02.
    # Months counted back from 2025-12-31 are the calendar months December to February;
    # January is not whole inside the window and is left out, so there are 11 months.
    # STEADY is picked 30 on the 15th of every month: CV 0, X. LATE is picked only in
    # December: CV sqrt(11 / 1 - 1) = sqrt(10) = 3.162278, Z. The picks on 2025-01-15
    # fall in the part-month left out.
    movements = "".join(
        f"2025-{month:02d}-15,ACME,STEADY,PICK,30\n" for month in range(1, 13)
    ) + "2025-12-20,ACME,LATE,PICK,40\n2025-12-31,ACME,LATE,RCV,5\n2025-01-01,ACME,LATE,RCV,5\n"
    workspace = await _hand_made(engine, tmp_path, movements)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"XYZ": {"parameters": {"xyz.demand_period": {
            "value": "month", "reasoning": "Clients plan their stock monthly.",
        }}}}},
    )

    run = await _run(engine, workspace)

    assert run["class_summary"]["XYZ"]["demand_periods"] == {
        "period": "month", "count": 11, "start": "2025-02-01", "end": "2025-12-31",
    }
    assert _by_item(run, "xyz_class") == {"STEADY": "X", "LATE": "Z"}
    assert _by_item(run, "xyz_cv") == {"STEADY": "0", "LATE": "3.162278"}


# --- Changes the plan rejects ------------------------------------------------------------

@pytest.mark.parametrize(("method", "key", "value", "problem"), [
    ("XYZ", "xyz.cut_offs", {"X": 1.0, "Y": 0.5}, "Y (0.5) must be above X (1.0)"),
    ("XYZ", "xyz.cut_offs", {"X": 0, "Y": 1.0}, "X (0) must be above 0"),
    ("XYZ", "xyz.cut_offs", {"X": 0.5}, "needs a Cut-off for X and for Y"),
    ("XYZ", "xyz.demand_period", "day", "'day' is not supported. Supported: week, month."),
    ("XYZ", "xyz.look_back_weeks", 0, "must be a whole number of weeks"),
    ("FSN", "fsn.cut_offs", {"F": 0}, "F (0) must be above 0"),
    ("FSN", "fsn.cut_offs", {"F": 101}, "F (101) must be at most 100"),
    ("FSN", "fsn.cut_offs", {"F": 50, "S": 10}, "needs a Cut-off for F"),
])
async def test_xyz_and_fsn_parameters_that_cannot_be_used_are_rejected(
    engine: Engine, tmp_path: Path, method: str, key: str, value: Any, problem: str
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {method: {"parameters": {key: {"value": value, "reasoning": REASON}}}}},
    )

    assert f"{method} parameter {key}" in error
    assert problem in error
    assert _plan_file(workspace).read_text(encoding="utf-8") == before


@pytest.mark.parametrize(("value", "problem"), [
    (["ABC-ZZZ"], "'ABC-ZZZ' names ZZZ, which is not a Segmentation Method. Methods: ABC, XYZ, VED, FSN, HML."),
    (["ABC"], "'ABC' must combine two or more different Segmentation Methods"),
    (["ABC-ABC"], "'ABC-ABC' must combine two or more different Segmentation Methods"),
    (["XYZ-ABC"], "'XYZ-ABC' must name its methods in the order ABC, XYZ, VED, FSN, HML: 'ABC-XYZ'."),
    (["FSN-VED"], "'FSN-VED' must name its methods in the order ABC, XYZ, VED, FSN, HML: 'VED-FSN'."),
    (["ABC-XYZ", "ABC-XYZ"], "names ABC-XYZ more than once"),
    ("ABC-XYZ", "must be a list of Combined Segmentations, such as [ABC-XYZ]"),
])
async def test_combined_segmentations_that_cannot_be_produced_are_rejected(
    engine: Engine, tmp_path: Path, value: Any, problem: str
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {"value": value, "reasoning": REASON}}},
    )

    assert "combined_segmentations" in error
    assert problem in error
    assert _plan_file(workspace).read_text(encoding="utf-8") == before


async def test_leaving_out_a_method_a_combined_segmentation_needs_is_rejected(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    before = _plan_file(workspace).read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"XYZ": {"included": False, "reasoning": "Demand is not planned."}}},
    )
    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={
            "methods": {"XYZ": {"included": False, "reasoning": "Demand is not planned."}},
            "choices": {"combined_segmentations": {"value": [], "reasoning": "No XYZ."}},
        },
    )

    assert "Combined Segmentation ABC-XYZ needs XYZ, which the plan leaves out" in error
    assert plan["methods"]["XYZ"]["included"] is False
    assert plan["choices"]["combined_segmentations"]["value"] == []
    assert before != _plan_file(workspace).read_text(encoding="utf-8")


async def test_a_plan_edited_by_hand_to_combine_a_left_out_method_is_refused_before_a_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    plan = _yaml(_plan_file(workspace))
    plan["methods"]["FSN"].update(included=False, reasoning="Not needed.")
    plan["choices"]["combined_segmentations"]["value"] = ["ABC-XYZ", "XYZ-FSN"]
    _plan_file(workspace).write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    error = await engine.call_error("confirm_segmentation_plan", workspace=workspace)

    assert "Combined Segmentation XYZ-FSN needs FSN, which the plan leaves out" in error
