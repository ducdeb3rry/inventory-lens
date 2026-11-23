import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest
import yaml

from conftest import Engine, acknowledged_workspace, complete_discovery
from synthetic import generate

pytestmark = pytest.mark.anyio

BASELINE_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category", "unit_cost": "unit_cost"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref", "order_line": "order_line"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}


async def _mapped(engine: Engine, workspace: str, mapping: dict[str, Any]) -> None:
    """Confirm `mapping` and complete Discovery, ready for recommendations."""
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)
    await complete_discovery(engine, workspace)


async def _baseline(engine: Engine, tmp_path: Path) -> str:
    organization = generate("clean-baseline-3pl", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, BASELINE_MAPPING)
    return workspace


async def _hand_made(
    engine: Engine, tmp_path: Path, movements: str, items: str | None = None,
    movement_types: dict[str, str] | None = None,
) -> str:
    """A Workspace over a hand-made Movements CSV (date,client,sku,type,qty) and,
    optionally, an Item Master CSV (client,sku,uom)."""
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text("date,client,sku,type,qty\n" + movements)
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))
    mapping: dict[str, Any] = {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": movement_types or {"PICK": "pick", "RCV": "receipt"},
    }}
    if items is not None:
        (tmp_path / "items.csv").write_text("client,sku,uom\n" + items)
        await engine.call(
            "register_data_source", workspace=workspace, path=str(tmp_path / "items.csv")
        )
        mapping["item_master"] = {
            "data_source": "items",
            "columns": {"client": "client", "item_code": "sku", "unit_of_measure": "uom"},
        }
    await _mapped(engine, workspace, mapping)
    return workspace


def _abc(feasibility: dict[str, Any]) -> dict[str, Any]:
    (abc,) = [verdict for verdict in feasibility["verdicts"] if verdict["method"] == "ABC"]
    return dict(abc)


async def test_abc_is_feasible_for_the_clean_baseline_with_every_requirement_met(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "feasible"
    assert [r["requirement"] for r in abc["requirements"]] == [
        "required_fields", "picks", "history", "readable_picks", "pick_quantities",
        "movement_types", "units_of_measure", "scale",
    ]
    assert {r["status"] for r in abc["requirements"]} == {"met"}
    # The organization's spec: 5,400 Hits over calendar 2025.
    assert abc["measured"]["pick_movements"] == 5400
    assert abc["measured"]["history_days"] == 365


async def test_abc_has_caveats_for_short_history_unreadable_picks_unmapped_codes_and_mixed_units(
    engine: Engine, tmp_path: Path
) -> None:
    # Hand-checkable: Movements run 2025-03-01..2025-04-09 (40 days); one of the 2 picks
    # has an unreadable quantity; MOVE has no Movement Type; Items use EA and CS.
    workspace = await _hand_made(
        engine, tmp_path,
        "2025-03-01,ACME,A1,PICK,5\n"
        "2025-03-10,ACME,A2,PICK,x\n"
        "2025-04-01,ACME,A1,RCV,10\n"
        "2025-04-09,ACME,A1,MOVE,2\n",
        items="ACME,A1,EA\nACME,A2,CS\n",
    )

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "feasible_with_caveats"
    assert {r["requirement"]: r["status"] for r in abc["requirements"]} == {
        "required_fields": "met",
        "picks": "met",
        "history": "caveat",
        "readable_picks": "caveat",
        "pick_quantities": "met",
        "movement_types": "caveat",
        "units_of_measure": "caveat",
        "scale": "met",
    }
    details = {r["requirement"]: r["detail"] for r in abc["requirements"]}
    assert "40 days" in details["history"]
    assert "1 of 2 pick Movements" in details["readable_picks"]
    assert "MOVE" in details["movement_types"]
    assert "CS, EA" in details["units_of_measure"]
    assert len(abc["caveats"]) == 4
    assert abc["reason"] is None


async def test_abc_is_infeasible_when_no_movement_code_is_mapped_to_pick(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n2025-03-02,ACME,A1,RCV,5\n",
        movement_types={"RCV": "receipt"},
    )

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "infeasible"
    assert "pick" in abc["reason"]
    assert {r["requirement"]: r["status"] for r in abc["requirements"]}["picks"] == "unmet"


async def test_abc_is_infeasible_above_the_supported_scale(
    engine: Engine, tmp_path: Path
) -> None:
    organization = generate("above-supported-scale", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, {
        "item_master": {"data_source": "item_master",
                        "columns": {"client": "client", "item_code": "item_code"}},
        "movements": {**BASELINE_MAPPING["movements"]},
    })

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "infeasible"
    # The organization's spec: 60,000 Items and 10,500,000 Movements.
    assert "60,000 Items" in abc["reason"]
    assert "10,500,000" in abc["reason"]


async def test_check_feasibility_needs_a_confirmed_field_mapping(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    error = await engine.call_error("check_feasibility", workspace=workspace)

    assert "Field Mapping" in error


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


DEFAULTS_VERSION = "1.4.1"  # the shipped Defaults; bump with base.yaml


async def test_the_drafted_plan_records_each_choice_with_its_reasoning_version_and_fingerprints(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert plan == _yaml(Path(workspace) / "segmentation_plan.yaml")
    assert plan["status"] == "draft"
    assert plan["defaults_version"] == DEFAULTS_VERSION
    registered = _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]
    assert plan["data_sources"] == {source["name"]: source["fingerprint"] for source in registered}
    assert plan["choices"]["segmentation_level"]["value"] == "items_warehouse_wide"
    assert plan["choices"]["demand.movement_types"]["value"] == ["pick"]
    abc = plan["methods"]["ABC"]
    assert abc["included"] is True
    assert abc["verdict"] == "feasible"
    assert {key: entry["value"] for key, entry in abc["parameters"].items()} == {
        "abc.basis": "units_picked",
        "abc.cut_off_rule": "cumulative_share",
        "abc.cut_offs": {"A": 80, "B": 95},
        "abc.boundary_item": "lower_class",
        "abc.look_back_weeks": 52,
    }
    for name, choice in [*plan["choices"].items(), *abc["parameters"].items(), ("ABC", abc)]:
        assert choice["reasoning"].strip(), name
    for name, choice in [*plan["choices"].items(), *abc["parameters"].items()]:
        assert choice["source"].strip(), name


async def test_an_infeasible_method_is_left_out_of_the_drafted_plan_with_the_reason(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n", movement_types={"PICK": "receipt"},
    )

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    abc = plan["methods"]["ABC"]
    assert abc["included"] is False
    assert abc["verdict"] == "infeasible"
    assert "pick" in abc["reasoning"]


async def test_a_segmentation_run_is_refused_without_a_confirmed_plan(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    no_plan = await engine.call_error("run_segmentation", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    draft = await engine.call_error("run_segmentation", workspace=workspace)

    assert "draft_segmentation_plan" in no_plan
    assert "confirm" in draft
    assert not (Path(workspace) / "runs").exists()


async def test_a_segmentation_run_is_refused_when_data_changed_since_the_plan(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    with (tmp_path / "data" / "movements.csv").open("a") as stream:
        stream.write("2025-12-31,ACME,ACM-0001,PICK,1,SO-999999,1\n")

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "movements" in error and "changed" in error
    assert not (Path(workspace) / "runs").exists()


async def test_a_plan_with_no_feasible_method_cannot_be_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(
        engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n", movement_types={"PICK": "receipt"},
    )
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "no Segmentation Method" in error


# Hand-checkable ABC. In the 52 weeks ending 2025-12-31 (from 2025-01-02), ACME picks
# A1 30 + 20 = 50, A2 25, A3 10, A4 8, A5 5 and A6 2 units: 100 in all. A1's receipt and
# A2's pick on 2025-01-01 (one day before the Look-back Window) do not count. A7 and BOREAL's A1
# are in the Item Master with no picks. Running totals: 50, 75 | 85, 93 | 98, 100, 100,
# 100, so A1 and A2 are A (<= 80%), A3 and A4 are B (<= 95%), and the rest are C.
HAND_MOVEMENTS = (
    "2025-01-01,ACME,A2,PICK,1000\n"
    "2025-02-01,ACME,A1,PICK,30\n"
    "2025-03-01,ACME,A1,RCV,500\n"
    "2025-04-01,ACME,A2,PICK,25\n"
    "2025-05-01,ACME,A3,PICK,10\n"
    "2025-06-01,ACME,A4,PICK,8\n"
    "2025-07-01,ACME,A5,PICK,5\n"
    "2025-08-01,ACME,A6,PICK,2\n"
    "2025-12-31,ACME,A1,PICK,20\n"
)
HAND_ITEMS = "".join(
    f"{client},{code},EA\n"
    for client, code in [("ACME", f"A{n}") for n in range(1, 8)] + [("BOREAL", "A1")]
)


async def _confirmed_hand_plan(engine: Engine, tmp_path: Path) -> str:
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS, items=HAND_ITEMS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return workspace


async def test_a_run_classes_items_by_units_picked_as_worked_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)

    run = await engine.call("run_segmentation", workspace=workspace)

    folder = Path(workspace) / "runs" / "0001"
    assert run["run"] == "0001"
    with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert [(r["client"], r["item_code"], r["units_picked"], r["abc_class"]) for r in rows] == [
        ("ACME", "A1", "50", "A"),
        ("ACME", "A2", "25", "A"),
        ("ACME", "A3", "10", "B"),
        ("ACME", "A4", "8", "B"),
        ("ACME", "A5", "5", "C"),
        ("ACME", "A6", "2", "C"),
        ("ACME", "A7", "0", "C"),
        ("BOREAL", "A1", "0", "C"),
    ]
    assert [r["cumulative_share"] for r in rows[:3]] == ["0.5", "0.75", "0.85"]
    summary = run["class_summary"]["ABC"]
    assert summary["total_units_picked"] == 100
    assert summary["look_back_window"] == {"start": "2025-01-02", "end": "2025-12-31"}
    assert summary["classes"] == [
        {"class": "A", "items": 2, "item_share": 0.25, "units_picked": 75, "units_share": 0.75},
        {"class": "B", "items": 2, "item_share": 0.25, "units_picked": 18, "units_share": 0.18},
        {"class": "C", "items": 4, "item_share": 0.5, "units_picked": 7, "units_share": 0.07},
    ]


async def test_a_run_writes_classes_as_csv_and_excel_a_class_summary_and_a_frozen_plan(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    confirmed_plan = _yaml(Path(workspace) / "segmentation_plan.yaml")

    first = await engine.call("run_segmentation", workspace=workspace)
    second = await engine.call("run_segmentation", workspace=workspace)

    runs = Path(workspace) / "runs"
    assert (first["run"], second["run"]) == ("0001", "0002")
    for folder in (runs / "0001", runs / "0002"):
        assert _yaml(folder / "plan.yaml") == confirmed_plan
        assert _yaml(folder / "class_summary.yaml") == first["class_summary"]
        with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
            csv_rows = [list(row) for row in csv.reader(stream)]
        workbook = openpyxl.load_workbook(folder / "classes.xlsx", read_only=True)
        excel_rows = [
            ["" if value is None else str(value) for value in row]
            for row in workbook.worksheets[0].iter_rows(values_only=True)
        ]
        workbook.close()
        # classes.xlsx has readable headers in the Output Language; classes.csv does not.
        assert excel_rows[0][:2] == ["Client", "Item code"]
        assert csv_rows[0][:2] == ["client", "item_code"]
        assert [row[:2] + row[-1:] for row in excel_rows[1:]] == [
            row[:2] + row[-1:] for row in csv_rows[1:]
        ]
    assert confirmed_plan["status"] == "confirmed"


async def test_the_clean_baseline_is_classed_as_worked_out_independently(
    engine: Engine, tmp_path: Path
) -> None:
    # Worked out once from the generated CSVs (seed 1) with a plain-Python script using
    # the csv module and exact fractions, not DuckDB or engine code: 67,572 units picked
    # from 2025-01-02 to 2025-12-31; A 59 Items / 53,768 units, B 38 / 10,356, C 23 / 3,448.
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    summary = run["class_summary"]["ABC"]
    assert summary["total_units_picked"] == 67572
    assert summary["look_back_window"] == {"start": "2025-01-02", "end": "2025-12-31"}
    assert [(c["class"], c["items"], c["units_picked"]) for c in summary["classes"]] == [
        ("A", 59, 53768), ("B", 38, 10356), ("C", 23, 3448),
    ]
    folder = Path(workspace) / "runs" / run["run"]
    with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    classes = {(r["client"], r["item_code"]): r["abc_class"] for r in rows}
    assert [(r["client"], r["item_code"], r["units_picked"]) for r in rows[:3]] == [
        ("BOREAL", "BOR-0023", "4850"), ("ACME", "ACM-0036", "3723"), ("CASCADE", "CAS-0001", "3298"),
    ]
    # The Items either side of each Cut-off.
    assert classes[("BOREAL", "BOR-0038")] == "A"
    assert classes[("ACME", "ACM-0020")] == "B"
    assert classes[("BOREAL", "BOR-0010")] == "B"
    assert classes[("ACME", "ACM-0038")] == "C"


async def _run_hand_made(engine: Engine, tmp_path: Path, movements: str) -> dict[str, Any]:
    workspace = await _hand_made(engine, tmp_path, movements)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        run["rows"] = list(csv.DictReader(stream))
    return run


def _classes(run: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["item_code"], row["abc_class"]) for row in run["rows"]]


@pytest.mark.parametrize(("units", "expected"), [
    # One Item with every pick: it alone crosses both Cut-offs, and A is never left empty.
    ({"X": 100}, [("X", "A")]),
    # 90 crosses 80% while A is still empty, so it stays A; 6 then crosses 95% while B is
    # still empty, so it stays B; 4 is C.
    ({"X": 90, "Y": 6, "Z": 4}, [("X", "A"), ("Y", "B"), ("Z", "C")]),
    # 70 is A; 26 takes the total from 70% to 96%, past both Cut-offs: one class down, B.
    ({"X": 70, "Y": 26, "Z": 4}, [("X", "A"), ("Y", "B"), ("Z", "C")]),
])
async def test_an_item_crossing_a_cut_off_goes_one_class_down_unless_that_class_is_empty(
    engine: Engine, tmp_path: Path, units: dict[str, int], expected: list[tuple[str, str]]
) -> None:
    movements = "".join(f"2025-06-01,ACME,{code},PICK,{qty}\n" for code, qty in units.items())

    run = await _run_hand_made(engine, tmp_path, movements)

    assert _classes(run) == expected


async def test_abc_is_infeasible_when_the_look_back_window_holds_no_picks(
    engine: Engine, tmp_path: Path
) -> None:
    # The only pick is on 2024-01-01; the 52 weeks ending 2025-06-01 hold only receipts.
    workspace = await _hand_made(
        engine, tmp_path, "2024-01-01,ACME,A1,PICK,5\n2025-06-01,ACME,A1,RCV,5\n"
    )

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "infeasible"
    assert "Look-back Window" in abc["reason"]


async def test_abc_is_infeasible_when_picks_are_recorded_as_negative_quantities(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(
        engine, tmp_path, "2025-06-01,ACME,A1,PICK,-5\n2025-06-02,ACME,A2,PICK,-3\n"
    )

    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert abc["verdict"] == "infeasible"
    assert "negative" in abc["reason"]


async def test_negative_picks_are_a_caveat_and_never_push_shares_past_100_percent(
    engine: Engine, tmp_path: Path
) -> None:
    # Hand-checkable: A1 nets 10 - 4 = 6, A2 nets 3 - 6 = -3. Only positive totals are
    # ranked: A1 holds 6 / 6 = 100%; A2, with a negative total, is C with no share.
    movements = (
        "2025-06-01,ACME,A1,PICK,10\n2025-06-02,ACME,A1,PICK,-4\n"
        "2025-06-03,ACME,A2,PICK,3\n2025-06-04,ACME,A2,PICK,-6\n"
    )
    workspace = await _hand_made(engine, tmp_path, movements)
    abc = _abc(await engine.call("check_feasibility", workspace=workspace))

    run = await _run_hand_made(engine, tmp_path / "run", movements)

    assert abc["verdict"] == "feasible_with_caveats"
    assert "2 pick Movements have negative quantities" in " ".join(abc["caveats"])
    assert [(r["item_code"], r["units_picked"], r["cumulative_share"], r["abc_class"])
            for r in run["rows"]] == [("A1", "6", "1", "A"), ("A2", "-3", "1", "C")]


async def test_a_run_is_refused_when_the_field_mapping_was_confirmed_again_after_the_plan(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    swapped = {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "receipt", "RCV": "pick"},
    }}
    await _mapped(engine, workspace, swapped)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "Field Mapping" in error
    assert not (Path(workspace) / "runs").exists()
