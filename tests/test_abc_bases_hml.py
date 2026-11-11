"""Alternative ABC Bases (Hits, cube moved and value) and HML, driven through the engine's
tools against Synthetic Organizations without order references and without prices."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate
from test_segmentation import _baseline, _mapped

pytestmark = pytest.mark.anyio

REASON = "Asked by the Analyst."

NO_REFS_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category", "length": "length", "width": "width",
                    "height": "height", "unit_price": "unit_price"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}

NO_PRICES_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref", "order_line": "order_line"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}

MAPPINGS = {"no-order-references": NO_REFS_MAPPING, "no-prices": NO_PRICES_MAPPING}


async def _registered(engine: Engine, tmp_path: Path, organization: str) -> str:
    """A Workspace over `organization` with its Field Mapping confirmed."""
    generated = generate(organization, tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in generated.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MAPPINGS[organization])
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


async def _organization(engine: Engine, tmp_path: Path, organization: str) -> str:
    """A Workspace over `organization`, Discovery complete, ready for recommendations."""
    generated = generate(organization, tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in generated.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, MAPPINGS[organization])
    return workspace


def _verdict(feasibility: dict[str, Any], method: str) -> dict[str, Any]:
    (found,) = [verdict for verdict in feasibility["verdicts"] if verdict["method"] == method]
    return dict(found)


def _statuses(verdict: dict[str, Any]) -> dict[str, str]:
    return {r["requirement"]: r["status"] for r in verdict["requirements"]}


def _details(verdict: dict[str, Any]) -> dict[str, str]:
    return {r["requirement"]: r["detail"] for r in verdict["requirements"]}


def _basis(basis: str, **inclusion: Any) -> dict[str, Any]:
    """Changes that set the ABC Basis to `basis`, with any inclusion changes to ABC."""
    return {"methods": {"ABC": {
        "parameters": {"abc.basis": {"value": basis, "reasoning": REASON}}, **inclusion,
    }}}


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    """Confirm the plan, run it, and add the classes file's rows to the result."""
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        run["rows"] = list(csv.DictReader(stream))
    return run


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --- ABC by Hits ---------------------------------------------------------------------------

async def test_abc_by_hits_counts_distinct_order_lines_as_worked_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: P2 is on 12 order lines, P3 on 5, P1 on 2 lines of one
    # order, and P4 on 1 order line picked in 3 Movements: 20 Hits from 22 pick Movements.
    # Running totals: 12 (60%) A | 17 (85%) crosses 80% with A not empty, so B; 19 (95%)
    # B | 20 (100%) crosses 95% with B not empty, so C. P5 has no picks: C.
    workspace = await _organization(engine, tmp_path, "no-prices")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call("update_segmentation_plan", workspace=workspace, changes=_basis("hits"))
    run = await _run(engine, workspace)

    assert plan["methods"]["ABC"]["verdict"] == "feasible"
    assert plan["methods"]["ABC"]["parameters"]["abc.basis"]["value"] == "hits"
    assert list(run["rows"][0])[:8] == [
        "client", "item_code", "lifecycle_class", "abc_rank", "hits", "share", "cumulative_share", "abc_class",
    ]
    assert [(r["item_code"], r["hits"], r["share"], r["cumulative_share"], r["abc_class"])
            for r in run["rows"]] == [
        ("P2", "12", "0.6", "0.6", "A"),
        ("P3", "5", "0.25", "0.85", "B"),
        ("P1", "2", "0.1", "0.95", "B"),
        ("P4", "1", "0.05", "1", "C"),
        ("P5", "0", "0", "1", "C"),
    ]
    summary = run["class_summary"]["ABC"]
    assert summary["basis"] == "hits"
    assert summary["total_hits"] == 20
    assert summary["classes"] == [
        {"class": "A", "items": 1, "item_share": 0.2, "hits": 12, "hits_share": 0.6},
        {"class": "B", "items": 2, "item_share": 0.4, "hits": 7, "hits_share": 0.35},
        {"class": "C", "items": 2, "item_share": 0.4, "hits": 1, "hits_share": 0.05},
    ]


async def test_abc_by_hits_is_feasible_when_every_pick_has_an_order_reference(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _organization(engine, tmp_path, "no-prices")
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes=_basis("hits"))

    report = await engine.call("render_discovery_report", workspace=workspace)
    plan = _yaml(Path(workspace) / "segmentation_plan.yaml")

    abc = plan["methods"]["ABC"]
    assert abc["included"] is True
    assert abc["reasoning"] == "Included: ABC is Feasible; every Method Requirement is met."
    # The Discovery Report keeps the verdict for the Defaults' ABC Basis, units picked.
    assert "### ABC: Feasible" in report["report"]


async def test_abc_by_hits_falls_back_to_pick_movements_with_a_caveat_without_order_references(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: no Movement has an order reference, so each pick Movement
    # counts as one Hit: N1 20, N4 15, N3 7, N6 5, N2 3, N5 none; 50 in all. Running
    # totals: 40%, 70% A | 84% crosses 80% with A not empty, so B; 94% B | 100% C.
    workspace = await _organization(engine, tmp_path, "no-order-references")
    drafted = await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call("update_segmentation_plan", workspace=workspace, changes=_basis("hits"))
    run = await _run(engine, workspace)

    assert drafted["methods"]["ABC"]["verdict"] == "feasible"
    abc = plan["methods"]["ABC"]
    assert abc["verdict"] == "feasible_with_caveats"
    assert abc["included"] is True
    assert abc["reasoning"].startswith("Included: ABC is Feasible with Caveats.")
    assert "no order reference" in abc["reasoning"]
    assert "each pick Movement counts as one Hit" in abc["reasoning"]
    assert [(r["item_code"], r["hits"], r["abc_class"]) for r in run["rows"]] == [
        ("N1", "20", "A"), ("N4", "15", "A"), ("N3", "7", "B"), ("N6", "5", "B"),
        ("N2", "3", "C"), ("N5", "0", "C"),
    ]
    # The run checks ABC again for the plan's ABC Basis, not the Defaults' units picked.
    assert run["class_summary"]["ABC"]["verdict"] == "feasible_with_caveats"
    assert run["class_summary"]["ABC"]["total_hits"] == 50


async def test_hits_count_each_pick_without_an_order_reference_as_one_hit(
    engine: Engine, tmp_path: Path
) -> None:
    # Hand-checkable: A1 has two picks of order SO-1 (one Hit) and one with no order
    # reference (one Hit): 2. A2 has one pick of SO-2 and two with no order reference: 3.
    # A3's only pick has a negative quantity and is not a Hit.
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text(
        "date,client,sku,type,qty,order\n"
        "2025-06-01,ACME,A1,PICK,5,SO-1\n"
        "2025-06-01,ACME,A1,PICK,2,SO-1\n"
        "2025-06-02,ACME,A1,PICK,1,\n"
        "2025-06-03,ACME,A2,PICK,1,SO-2\n"
        "2025-06-04,ACME,A2,PICK,1,\n"
        "2025-06-05,ACME,A2,PICK,1,\n"
        "2025-06-06,ACME,A3,PICK,-1,SO-3\n"
    )
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))
    await _mapped(engine, workspace, {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty", "order_ref": "order"},
        "movement_types": {"PICK": "pick"},
    }})
    await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call("update_segmentation_plan", workspace=workspace, changes=_basis("hits"))
    run = await _run(engine, workspace)

    abc = plan["methods"]["ABC"]
    assert abc["verdict"] == "feasible_with_caveats"
    assert "3 of the 7 pick Movements in the Look-back Window have no order reference" in (
        abc["reasoning"]
    )
    assert [(r["item_code"], r["hits"], r["abc_class"]) for r in run["rows"]] == [
        ("A2", "3", "A"), ("A1", "2", "B"), ("A3", "0", "C"),
    ]


# --- ABC by cube moved and by value ----------------------------------------------------------

async def test_abc_by_cube_moved_or_value_is_infeasible_without_dimensions_or_value_data(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _organization(engine, tmp_path, "no-prices")
    await engine.call("draft_segmentation_plan", workspace=workspace)
    before = (Path(workspace) / "segmentation_plan.yaml").read_text()

    cube = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes=_basis("cube_moved")
    )
    value = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes=_basis("value")
    )

    assert "ABC is Infeasible with this plan" in cube
    assert "length, width and height" in cube
    assert "ABC is Infeasible with this plan" in value
    assert "unit price or unit cost" in value
    assert "Clients would need to supply values" in value
    assert (Path(workspace) / "segmentation_plan.yaml").read_text() == before


async def test_an_infeasible_abc_basis_runs_only_with_the_analysts_override(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _organization(engine, tmp_path, "no-prices")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    overridden = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes=_basis("cube_moved", override="Dimensions arrive next month; class all as C."),
    )
    run = await _run(engine, workspace)
    back = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_basis("units_picked"),
    )

    abc = overridden["methods"]["ABC"]
    assert abc["verdict"] == "infeasible"
    assert "length, width and height" in abc["override"]["verdict_reason"]
    assert run["class_summary"]["ABC"]["verdict"] == "infeasible"
    assert run["class_summary"]["ABC"]["override"]["reason"] == (
        "Dimensions arrive next month; class all as C."
    )
    # No Item has a Cube, so none holds a share: every Item is C.
    assert {r["abc_class"] for r in run["rows"]} == {"C"}
    assert run["class_summary"]["ABC"]["total_cube_moved"] == 0
    # Back on units picked, ABC is Feasible again and the override no longer holds.
    assert back["methods"]["ABC"]["verdict"] == "feasible"
    assert "override" not in back["methods"]["ABC"]


async def test_abc_by_cube_moved_classes_items_as_worked_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec, units picked times Cube (cm3): N2 15 x 50,000 = 750,000;
    # N4 60 x 2,500 = 150,000; N1 200 x 400 = 80,000; N3 40 x 500 = 20,000; 1,000,000 in
    # all. N6 has no dimensions, N5 no picks. Running totals: 75% A | 90% crosses 80% with
    # A not empty, so B | 98% crosses 95% with B not empty, so C; the rest C.
    workspace = await _organization(engine, tmp_path, "no-order-references")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes=_basis("cube_moved"),
    )
    run = await _run(engine, workspace)

    abc = plan["methods"]["ABC"]
    assert abc["verdict"] == "feasible_with_caveats"
    assert "5 of the 50 pick Movements in the Look-back Window" in abc["reasoning"]
    assert list(run["rows"][0])[:10] == [
        "client", "item_code", "lifecycle_class", "abc_rank", "units_picked", "cube", "cube_moved", "share",
        "cumulative_share", "abc_class",
    ]
    assert [(r["item_code"], r["units_picked"], r["cube"], r["cube_moved"], r["share"],
             r["abc_class"]) for r in run["rows"]] == [
        ("N2", "15", "50000", "750000", "0.75", "A"),
        ("N4", "60", "2500", "150000", "0.15", "B"),
        ("N1", "200", "400", "80000", "0.08", "C"),
        ("N3", "40", "500", "20000", "0.02", "C"),
        ("N5", "0", "250000", "0", "0", "C"),
        ("N6", "20", "", "", "0", "C"),
    ]
    summary = run["class_summary"]["ABC"]
    assert summary["basis"] == "cube_moved"
    assert summary["total_cube_moved"] == 1000000
    assert [(c["class"], c["items"], c["cube_moved"], c["cube_moved_share"])
            for c in summary["classes"]] == [
        ("A", 1, 750000, 0.75), ("B", 1, 150000, 0.15), ("C", 4, 100000, 0.1),
    ]


async def test_abc_by_value_classes_items_as_worked_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec, units picked times unit price: N1 200 x 2.00 = 400; N4
    # 60 x 5.00 = 300; N2 15 x 12.00 = 180; N3 40 x 3.00 = 120; 1,000 in all. N6 has no
    # price, N5 no picks. Running totals: 40%, 70% A | 88% crosses 80% with A not empty,
    # so B | 100% crosses 95% with B not empty, so C; the rest C.
    workspace = await _organization(engine, tmp_path, "no-order-references")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    plan = await engine.call("update_segmentation_plan", workspace=workspace, changes=_basis("value"))
    run = await _run(engine, workspace)

    abc = plan["methods"]["ABC"]
    assert abc["verdict"] == "feasible_with_caveats"
    assert "5 of the 50 pick Movements in the Look-back Window" in abc["reasoning"]
    assert [(r["item_code"], r["unit_price"], r["value"], r["cumulative_share"], r["abc_class"])
            for r in run["rows"]] == [
        ("N1", "2", "400", "0.4", "A"),
        ("N4", "5", "300", "0.7", "A"),
        ("N2", "12", "180", "0.88", "B"),
        ("N3", "3", "120", "1", "C"),
        ("N5", "899.99", "0", "1", "C"),
        ("N6", "", "", "1", "C"),
    ]
    summary = run["class_summary"]["ABC"]
    assert summary["basis"] == "value"
    assert summary["total_value"] == 1000
    assert [(c["class"], c["items"], c["value"]) for c in summary["classes"]] == [
        ("A", 2, 700), ("B", 1, 180), ("C", 3, 120),
    ]


async def test_an_unsupported_abc_basis_is_rejected(engine: Engine, tmp_path: Path) -> None:
    workspace = await _organization(engine, tmp_path, "no-prices")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes=_basis("weight"),
    )

    assert "'weight' is not supported" in error
    assert "units_picked, hits, cube_moved, value" in error


# --- HML -------------------------------------------------------------------------------------

async def test_hml_is_infeasible_without_prices_and_says_clients_would_need_to_supply_values(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _organization(engine, tmp_path, "no-prices")

    feasibility = await engine.call("check_feasibility", workspace=workspace)
    plan = await engine.call("draft_segmentation_plan", workspace=workspace)
    report = await engine.call("render_discovery_report", workspace=workspace)

    assert [verdict["method"] for verdict in feasibility["verdicts"]] == [
        "ABC", "XYZ", "VED", "FSN", "HML",
    ]
    hml = _verdict(feasibility, "HML")
    assert hml["verdict"] == "infeasible"
    assert _statuses(hml) == {"unit_prices": "unmet", "scale": "met"}
    assert "unit price or unit cost" in hml["reason"]
    assert "Clients would need to supply values" in hml["reason"]
    assert plan["methods"]["HML"]["included"] is False
    assert plan["methods"]["HML"]["left_out_by"] == "Inventory Lens"
    assert "Clients would need to supply values" in plan["methods"]["HML"]["reasoning"]
    assert "### HML: Infeasible" in report["report"]


async def test_hml_classes_items_by_unit_price_as_worked_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: 5 Items have a unit price, N5 899.99, N2 12.00, N4 5.00,
    # N3 3.00 and N1 2.00. An Item is H when fewer than 10% of them (0.5 Items) are priced
    # above it, M when fewer than 30% (1.5 Items) are: N5 is H, N2 M, the rest L. N6 has
    # no price and is L.
    workspace = await _organization(engine, tmp_path, "no-order-references")

    feasibility = await engine.call("check_feasibility", workspace=workspace)
    plan = await engine.call("draft_segmentation_plan", workspace=workspace)
    run = await _run(engine, workspace)

    hml = _verdict(feasibility, "HML")
    assert hml["verdict"] == "feasible_with_caveats"
    assert "1 of the 6 Items has no unit price" in _details(hml)["unit_prices"]
    assert {key: entry["value"] for key, entry in plan["methods"]["HML"]["parameters"].items()} == {
        "hml.cut_offs": {"H": 10, "M": 30},
    }
    assert plan["methods"]["HML"]["included"] is True
    by_item = {r["item_code"]: r for r in run["rows"]}
    assert [(code, by_item[code]["hml_unit_price"], by_item[code]["hml_share_priced_above"],
             by_item[code]["hml_class"]) for code in ("N5", "N2", "N4", "N3", "N1", "N6")] == [
        ("N5", "899.99", "0", "H"),
        ("N2", "12", "0.2", "M"),
        ("N4", "5", "0.4", "L"),
        ("N3", "3", "0.6", "L"),
        ("N1", "2", "0.8", "L"),
        ("N6", "", "", "L"),
    ]
    summary = run["class_summary"]["HML"]
    assert summary["price_field"] == "unit_price"
    assert summary["items"] == 6
    assert summary["items_without_unit_price"] == 1
    assert "look_back_window" not in summary
    assert [(c["class"], c["items"]) for c in summary["classes"]] == [
        ("H", 1), ("M", 1), ("L", 4),
    ]


async def test_hml_uses_the_unit_cost_where_no_unit_price_is_mapped(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)

    hml = _verdict(await engine.call("check_feasibility", workspace=workspace), "HML")

    assert hml["verdict"] == "feasible"
    assert "unit cost" in _details(hml)["unit_prices"]
    assert "120 Items" in _details(hml)["unit_prices"]


async def test_hml_cut_offs_must_rise_from_h_to_m_below_100(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _organization(engine, tmp_path, "no-order-references")
    await engine.call("draft_segmentation_plan", workspace=workspace)

    error = await engine.call_error("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"HML": {"parameters": {
            "hml.cut_offs": {"value": {"H": 40, "M": 20}, "reasoning": REASON},
        }}},
    })

    assert "M (20) must be above H (40)" in error


# --- Measures --------------------------------------------------------------------------------

@pytest.mark.parametrize(("organization", "expected"), [
    ("no-order-references", {
        "picks_with_order_reference": 0, "items_with_dimensions": 83.33,
        "items_with_unit_price": 83.33,
    }),
    ("no-prices", {
        "picks_with_order_reference": 100, "items_with_dimensions": 0,
        "items_with_unit_price": 0,
    }),
])
async def test_the_data_landscape_summary_measures_order_references_dimensions_and_prices(
    engine: Engine, tmp_path: Path, organization: str, expected: dict[str, Any]
) -> None:
    workspace = await _registered(engine, tmp_path, organization)

    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    measured = {name: summary["measures"][name]["value"] for name in expected}
    assert measured == expected
    for name in expected:
        assert "percent" in summary["measures"][name]["description"]


@pytest.mark.parametrize(("organization", "measure", "statement", "measured"), [
    ("no-order-references", "picks_with_order_reference", "We always have order numbers.", 0),
    ("no-prices", "items_with_unit_price", "Every Item has a price.", 0),
])
async def test_a_discrepancy_can_be_recorded_against_order_references_and_prices(
    engine: Engine, tmp_path: Path, organization: str, measure: str, statement: str,
    measured: int,
) -> None:
    workspace = await _registered(engine, tmp_path, organization)
    await engine.call("summarize_data_landscape", workspace=workspace)

    recorded = await engine.call(
        "record_discrepancy", workspace=workspace, measure=measure, statement=statement,
    )

    assert recorded["discrepancy"]["measure"] == measure
    assert recorded["discrepancy"]["measured"] == measured


# --- Data Treatments on the ABC Bases ------------------------------------------------------

# Hand-checkable: A1's picks, each an order line of its own, are 4, 5, 6, 200, -5 and 5.
# Their positive quantities' median is 5, so 200 is an outlier (above 10 times it), and -5
# is a pick with a negative quantity. A2 has a pick of 10 and a return of 3, each with an
# order reference. Both Items are received on the first day, so neither is New.
TREATED = (
    "2025-01-10,ACME,A1,RCV,100,PO-1\n"
    "2025-01-10,ACME,A2,RCV,100,PO-2\n"
    "2025-02-01,ACME,A1,PICK,4,SO-1\n"
    "2025-03-01,ACME,A1,PICK,5,SO-2\n"
    "2025-04-01,ACME,A1,PICK,6,SO-3\n"
    "2025-05-01,ACME,A1,PICK,200,SO-4\n"
    "2025-06-01,ACME,A1,PICK,-5,SO-5\n"
    "2025-07-01,ACME,A1,PICK,5,SO-6\n"
    "2025-08-01,ACME,A2,RET,3,RMA-1\n"
    "2025-09-01,ACME,A2,PICK,10,SO-7\n"
)


@pytest.mark.parametrize(("treatment", "value", "hits"), [
    # The defaults: the outlier is capped but is still one order line picked; the pick of
    # -5 is netted against units picked but is not a Hit; returns are not demand.
    (None, None, {"A1": "5", "A2": "1"}),
    # The outlier left out is no Hit.
    ("outliers", "excluded", {"A1": "4", "A2": "1"}),
    # The pick of -5 counts as 5, so it is a Hit.
    ("negative_quantities", "absolute", {"A1": "6", "A2": "1"}),
    # Returns count as demand, so A2's return is a Hit too.
    ("returns", "counted_as_demand", {"A1": "5", "A2": "2"}),
])
async def test_data_treatments_apply_before_hits_are_counted(
    engine: Engine, tmp_path: Path, treatment: str | None, value: str | None,
    hits: dict[str, str],
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text("date,client,sku,type,qty,order\n" + TREATED)
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))
    await _mapped(engine, workspace, {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty", "order_ref": "order"},
        "movement_types": {"PICK": "pick", "RCV": "receipt", "RET": "return"},
    }})
    await engine.call("draft_segmentation_plan", workspace=workspace)
    changes = _basis("hits")
    if treatment is not None:
        changes["data_treatments"] = {treatment: {"value": value, "reasoning": REASON}}

    await engine.call("update_segmentation_plan", workspace=workspace, changes=changes)
    run = await _run(engine, workspace)

    assert {r["item_code"]: r["hits"] for r in run["rows"]} == hits


async def test_abc_by_value_says_a_movement_value_is_not_used_when_no_item_has_a_price(
    engine: Engine, tmp_path: Path
) -> None:
    # The Movements map a value, but the Item Master has no unit price or unit cost: ABC by
    # value, worked out from units picked times unit price, is Infeasible, and the verdict
    # says the Movement value is mapped but not used, rather than that there is no value.
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text(
        "date,client,sku,type,qty,amount\n"
        "2025-06-01,ACME,A1,PICK,5,50.00\n"
        "2025-06-02,ACME,A2,PICK,1,8.00\n"
    )
    (tmp_path / "items.csv").write_text("client,sku\nACME,A1\nACME,A2\n")
    for name in ("moves", "items"):
        await engine.call(
            "register_data_source", workspace=workspace, path=str(tmp_path / f"{name}.csv")
        )
    await _mapped(engine, workspace, {
        "item_master": {"data_source": "items", "columns": {"client": "client", "item_code": "sku"}},
        "movements": {
            "data_source": "moves",
            "columns": {"date": "date", "client": "client", "item_code": "sku",
                        "movement_type": "type", "quantity": "qty", "value": "amount"},
            "movement_types": {"PICK": "pick"},
        },
    })
    await engine.call("draft_segmentation_plan", workspace=workspace)

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace, changes=_basis("value"),
    )

    assert "ABC is Infeasible with this plan" in error
    assert (
        "The Movements map a value, but ABC by value is worked out from units picked times "
        "unit price, so it needs a unit price or unit cost in the Item Master; the "
        "Movements' value is not used."
    ) in error
