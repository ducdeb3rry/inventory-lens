"""Segmentation Levels: Items warehouse-wide (with the Class Summary broken down by Client),
Items within each Client, and Stocking Points, driven through the engine's tools against
the multi-site Synthetic Organization, whose classes at every level are worked out by
hand below."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate
from test_segmentation import _mapped
from test_xyz_fsn_combined import _run

pytestmark = pytest.mark.anyio

REASON = "Asked by the Analyst."
WAREHOUSE_WIDE, WITHIN_EACH_CLIENT, STOCKING_POINTS = (
    "items_warehouse_wide", "items_within_each_client", "stocking_points",
)

MULTI_SITE_MAPPING: dict[str, Any] = {
    "item_master": {"data_source": "item_master",
                    "columns": {"client": "client", "item_code": "item_code"}},
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "site": "warehouse", "location": "bin_location"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}


async def _multi_site(
    engine: Engine, tmp_path: Path, mapping: dict[str, Any] = MULTI_SITE_MAPPING
) -> str:
    organization = generate("multi-site", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, mapping)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


async def _at_level(engine: Engine, workspace: str, level: str, **changes: Any) -> dict[str, Any]:
    return await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"segmentation_level": {"value": level, "reasoning": REASON}},
                 **changes},
    )


def _by_item(run: dict[str, Any], column: str) -> dict[str, str]:
    return {row["item_code"]: row[column] for row in run["rows"]}


def _by_stocking_point(run: dict[str, Any], column: str) -> dict[tuple[str, str], str]:
    return {(row["item_code"], row["site"]): row[column] for row in run["rows"]}


def _counts(entry: dict[str, Any], unit: str = "items") -> list[tuple[str, int]]:
    return [(c["class"], c[unit]) for c in entry["classes"]]


def _keys(value: Any) -> set[str]:
    """Every key anywhere in `value`."""
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in _keys(item)}
    return set()


# The hand calculation, for the multi-site organization. As for the small-hand-checked
# one, week w ends 7w days before 2025-12-30, the 52-week Look-back Window is exactly weeks
# 0 to 51, and FSN's 26 weeks are weeks 0 to 25. Cut-offs are the Defaults': ABC A to 80%
# and B to 95% of cumulative units picked, an Item taking the total past a Cut-off going
# one class down unless its class is empty; XYZ X up to a CV of 0.5 and Y up to 1; FSN F
# from 50% of weeks picked.
#
# Units picked in the 52 weeks, Item by Item and Stocking Point by Stocking Point:
#                  SGN     HAN    Item
#   ACME A-FAST    2,080   60     2,140   (40 every week at SGN; 10 in weeks 0-5 at HAN)
#   ACME A-MID     520     -      520     (20 in the 26 even weeks)
#   ACME A-LOOSE   -       -      50      (one pick in week 30 that names no site)
#   BOREAL B-BIG   5,200   -      5,200   (at HAN: 100 every week, and a receipt)
#   BOREAL B-SPLIT 780     780    1,560   (30 a week: SGN in even weeks, HAN in odd ones)
#   BOREAL B-MID   -       624    624     (12 every week at HAN)
#   BOREAL B-SMALL 104     -      104     (2 every week at SGN)
#   BOREAL B-NEVER -       -      0       (in the Item Master, never moved)
#
# Lifecycle Classes: A-FAST is first moved at HAN in week 5, 35 days before the latest
# Movement, under the 91 days of the New Cut-off, so the Stocking Point A-FAST at HAN is
# New and kept out of every method. No Item is New warehouse-wide: A-FAST's first
# Movement is in week 51, at SGN.
#
# ABC, Items warehouse-wide (total 10,198): B-BIG 51.0% A, A-FAST 72.0% A, B-SPLIT takes
# the total to 87.3%, past 80% while A has Items: B. B-MID 93.4% B. A-MID takes it to
# 98.5%, past 95% while B has Items: C, with every Item after it.
WAREHOUSE_WIDE_ABC = {"B-BIG": "A", "A-FAST": "A", "B-SPLIT": "B", "B-MID": "B",
                      "A-MID": "C", "B-SMALL": "C", "A-LOOSE": "C", "B-NEVER": "C"}
# ABC, Items within each Client. ACME (total 2,710): A-FAST 79.0% A; A-MID takes the total
# to 98.2%, past 80% while A has an Item: B; A-LOOSE C. BOREAL (total 7,488): B-BIG 69.4%
# A; B-SPLIT 90.3% past 80%: B; B-MID 98.6% past 95%: C; B-SMALL and B-NEVER C.
WITHIN_EACH_CLIENT_ABC = {"A-FAST": "A", "A-MID": "B", "A-LOOSE": "C", "B-BIG": "A",
                          "B-SPLIT": "B", "B-MID": "C", "B-SMALL": "C", "B-NEVER": "C"}
# XYZ and FSN do not compare Items with each other, so Items get the same classes
# warehouse-wide and within each Client. XYZ: B-BIG, B-MID and B-SMALL are picked the same
# every week (CV 0), and so is B-SPLIT across its two sites: X. A-FAST is picked 50 in 6
# weeks and 40 in 46: CV sqrt(52 x 88,600 - 2,140^2) / 2,140 = 0.078, X. A-MID is picked
# in 26 of 52 weeks: CV sqrt(52/26 - 1) = 1, Y. A-LOOSE in 1 of 52: CV 7.1, Z. B-NEVER has
# no demand: Z. FSN: every Item is picked in at least 13 of the last 26 weeks (F), except
# A-LOOSE, picked in week 30, and B-NEVER: N.
ITEM_XYZ = {"B-BIG": "X", "A-FAST": "X", "B-SPLIT": "X", "B-MID": "X", "A-MID": "Y",
            "B-SMALL": "X", "A-LOOSE": "Z", "B-NEVER": "Z"}
ITEM_FSN = {"B-BIG": "F", "A-FAST": "F", "B-SPLIT": "F", "B-MID": "F", "A-MID": "F",
            "B-SMALL": "F", "A-LOOSE": "N", "B-NEVER": "N"}
# Stocking Points: one for each Item at each site where it has a Movement. A-LOOSE's only
# pick names no site, and B-NEVER has no Movement, so neither has a Stocking Point.
# ABC ranks each site's Stocking Points against each other. SGN (total 3,484): A-FAST
# 59.7% A; B-SPLIT 82.1%, past 80%: B; A-MID 97.0%, past 95%: C; B-SMALL C. HAN (total
# 6,604, without A-FAST, which is New there): B-BIG 78.7% A; B-SPLIT 90.6% past 80%: B;
# B-MID C. XYZ: B-SPLIT is picked at each site in 26 of 52 weeks: CV 1, Y; A-MID likewise
# Y; the others are picked the same every week: X. FSN: B-SPLIT is picked at each site in
# 13 of the last 26 weeks, 50%: F, like every other Stocking Point.
STOCKING_POINT_ABC = {
    ("A-FAST", "SGN"): "A", ("B-SPLIT", "SGN"): "B", ("A-MID", "SGN"): "C",
    ("B-SMALL", "SGN"): "C", ("B-BIG", "HAN"): "A", ("B-SPLIT", "HAN"): "B",
    ("B-MID", "HAN"): "C", ("A-FAST", "HAN"): "",
}
STOCKING_POINT_XYZ = {
    ("A-FAST", "SGN"): "X", ("B-SPLIT", "SGN"): "Y", ("A-MID", "SGN"): "Y",
    ("B-SMALL", "SGN"): "X", ("B-BIG", "HAN"): "X", ("B-SPLIT", "HAN"): "Y",
    ("B-MID", "HAN"): "X", ("A-FAST", "HAN"): "",
}
STOCKING_POINT_FSN = {
    point: "" if point == ("A-FAST", "HAN") else "F" for point in STOCKING_POINT_ABC
}


# --- The site in the Field Mapping -------------------------------------------------------

async def test_the_site_column_is_suggested_as_the_site_and_the_bin_column_as_the_location(
    engine: Engine, tmp_path: Path
) -> None:
    organization = generate("multi-site", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    (movements,) = [s for s in suggestion["data_sources"] if s["name"] == "movements"]
    candidates = movements["candidates"]
    assert movements["likely_part"] == "movements"
    assert [c["column"] for c in candidates["site"]] == ["warehouse"]
    assert [c["column"] for c in candidates["location"]] == ["bin_location"]


@pytest.mark.parametrize("header", ["Kho", "Mã kho", "Site", "DC", "Store code"])
async def test_site_headers_are_recognized_in_english_and_vietnamese(
    engine: Engine, tmp_path: Path, header: str
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    path = tmp_path / "moves.csv"
    path.write_text(f"date,client,sku,type,qty,{header},bin\n2025-03-01,ACME,A1,PICK,5,S1,A-01\n",
                    encoding="utf-8")
    await engine.call("register_data_source", workspace=workspace, path=str(path))

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    candidates = suggestion["data_sources"][0]["candidates"]
    assert [c["column"] for c in candidates["site"]] == [header]
    assert [c["column"] for c in candidates["location"]] == ["bin"]


# --- Choosing the level in the plan -------------------------------------------------------

async def test_the_drafted_plan_classes_items_warehouse_wide_and_explains_the_other_levels(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)

    plan = yaml.safe_load((Path(workspace) / "segmentation_plan.yaml").read_text("utf-8"))

    level = plan["choices"]["segmentation_level"]
    assert level["value"] == WAREHOUSE_WIDE
    # The reasoning tells the Analyst what each level does, and how Lifecycle Classes are
    # given at the Stocking Point level.
    for words in ("within each Client", "Stocking Point", "Site", "Lifecycle Class"):
        assert words in level["reasoning"], words


@pytest.mark.parametrize("level", [WAREHOUSE_WIDE, WITHIN_EACH_CLIENT, STOCKING_POINTS])
async def test_the_analyst_chooses_each_segmentation_level(
    engine: Engine, tmp_path: Path, level: str
) -> None:
    workspace = await _multi_site(engine, tmp_path)

    plan = await _at_level(engine, workspace, level)

    assert plan["choices"]["segmentation_level"] == {
        "value": level, "reasoning": REASON, "source": "Analyst",
        "changed_at": plan["choices"]["segmentation_level"]["changed_at"],
    }
    # HML and VED are left out: there are no unit prices and no VED classes.
    assert {name: method["included"] for name, method in plan["methods"].items()} == {
        "ABC": True, "XYZ": True, "FSN": True, "HML": False, "VED": False,
    }


# --- Items warehouse-wide, with the per-Client breakdown -----------------------------------

async def test_items_warehouse_wide_are_classed_as_worked_out_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)

    run = await _run(engine, workspace)

    assert list(run["rows"][0])[:3] == ["client", "item_code", "lifecycle_class"]
    assert _by_item(run, "abc_class") == WAREHOUSE_WIDE_ABC
    assert _by_item(run, "xyz_class") == ITEM_XYZ
    assert _by_item(run, "fsn_class") == ITEM_FSN
    assert _by_item(run, "abc_xyz_class") == {
        item: WAREHOUSE_WIDE_ABC[item] + ITEM_XYZ[item] for item in WAREHOUSE_WIDE_ABC
    }
    assert _by_item(run, "lifecycle_class") == {item: "" for item in WAREHOUSE_WIDE_ABC}
    # Picks at every site, and those that name none, count for the Item.
    assert _by_item(run, "units_picked")["A-FAST"] == "2140"
    assert _by_item(run, "units_picked")["A-LOOSE"] == "50"
    abc = run["class_summary"]["ABC"]
    assert abc["segmentation_level"] == WAREHOUSE_WIDE
    assert abc["items"] == 8
    assert _counts(abc) == [("A", 2), ("B", 2), ("C", 4)]


async def test_the_warehouse_wide_class_summary_breaks_each_class_down_by_client(
    engine: Engine, tmp_path: Path
) -> None:
    # ACME has 3 Items: A-FAST is A, A-MID and A-LOOSE are C. BOREAL has 5: B-BIG is A,
    # B-SPLIT and B-MID are B, B-SMALL and B-NEVER are C. Each class gives a Client's
    # Items in it, their share of the Client's own Items, and the Client's share of all
    # Items in the class.
    workspace = await _multi_site(engine, tmp_path)

    run = await _run(engine, workspace)

    summary = run["class_summary"]
    assert summary["ABC"]["by_client"] == {
        "ACME": {"items": 3, "classes": [
            {"class": "A", "items": 1, "share_of_client_items": 0.333333,
             "client_share_of_class": 0.5},
            {"class": "B", "items": 0, "share_of_client_items": 0,
             "client_share_of_class": 0},
            {"class": "C", "items": 2, "share_of_client_items": 0.666667,
             "client_share_of_class": 0.5},
        ]},
        "BOREAL": {"items": 5, "classes": [
            {"class": "A", "items": 1, "share_of_client_items": 0.2,
             "client_share_of_class": 0.5},
            {"class": "B", "items": 2, "share_of_client_items": 0.4,
             "client_share_of_class": 1},
            {"class": "C", "items": 2, "share_of_client_items": 0.4,
             "client_share_of_class": 0.5},
        ]},
    }
    # Every method has the breakdown: XYZ's 5 X Items are 1 of ACME's and 4 of BOREAL's.
    xyz = summary["XYZ"]["by_client"]
    assert [(c["class"], c["items"]) for c in xyz["ACME"]["classes"]] == [
        ("X", 1), ("Y", 1), ("Z", 1),
    ]
    assert xyz["BOREAL"]["classes"][0] == {
        "class": "X", "items": 4, "share_of_client_items": 0.8,
        "client_share_of_class": 0.8,
    }
    # So does each Combined Segmentation, cell by cell: of the 2 Items in AX, ACME has
    # A-FAST and BOREAL has B-BIG; ACME's 3 Items are AX, CY and CZ.
    combined = summary["ABC-XYZ"]["by_client"]
    assert combined["ACME"]["items"] == 3
    assert combined["ACME"]["grid"]["A"]["X"] == {
        "class": "AX", "items": 1, "share_of_client_items": 0.333333,
        "client_share_of_class": 0.5,
    }
    assert combined["BOREAL"]["grid"]["B"]["X"] == {
        "class": "BX", "items": 2, "share_of_client_items": 0.4,
        "client_share_of_class": 1,
    }
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in combined["ACME"]["grid"].items()
    } == {"A": {"X": 1, "Y": 0, "Z": 0}, "B": {"X": 0, "Y": 0, "Z": 0},
          "C": {"X": 0, "Y": 1, "Z": 1}}
    folder = Path(workspace) / "runs" / run["run"]
    assert yaml.safe_load((folder / "class_summary.yaml").read_text("utf-8")) == summary


# --- Items within each Client --------------------------------------------------------------

async def test_items_within_each_client_are_ranked_against_their_own_client_only(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, WITHIN_EACH_CLIENT)

    run = await _run(engine, workspace)

    assert list(run["rows"][0])[:3] == ["client", "item_code", "lifecycle_class"]
    assert _by_item(run, "abc_class") == WITHIN_EACH_CLIENT_ABC
    assert _by_item(run, "xyz_class") == ITEM_XYZ
    assert _by_item(run, "fsn_class") == ITEM_FSN
    assert _by_item(run, "abc_xyz_class") == {
        item: WITHIN_EACH_CLIENT_ABC[item] + ITEM_XYZ[item] for item in WITHIN_EACH_CLIENT_ABC
    }
    # Each Client's Items are ranked from 1, with shares of their own Client's units.
    assert _by_item(run, "abc_rank") == {
        "A-FAST": "1", "A-MID": "2", "A-LOOSE": "3",
        "B-BIG": "1", "B-SPLIT": "2", "B-MID": "3", "B-SMALL": "4", "B-NEVER": "5",
    }
    assert _by_item(run, "cumulative_share")["A-FAST"] == "0.789668"  # 2,140 / 2,710
    abc = run["class_summary"]["ABC"]
    assert abc["segmentation_level"] == WITHIN_EACH_CLIENT
    assert abc["items"] == 8
    assert _counts(abc) == [("A", 2), ("B", 2), ("C", 4)]
    assert list(abc["clients"]) == ["ACME", "BOREAL"]
    acme = abc["clients"]["ACME"]
    assert acme["items"] == 3
    assert acme["total_units_picked"] == 2710
    assert _counts(acme) == [("A", 1), ("B", 1), ("C", 1)]
    assert abc["clients"]["BOREAL"]["total_units_picked"] == 7488
    assert "by_client" not in abc
    combined = run["class_summary"]["ABC-XYZ"]
    assert combined["items"] == 8
    assert combined["clients"]["ACME"]["grid"]["B"]["Y"]["items"] == 1  # A-MID


# --- Stocking Points --------------------------------------------------------------------------

async def test_stocking_points_are_ranked_within_each_site_as_worked_out_by_hand(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, STOCKING_POINTS)

    run = await _run(engine, workspace)

    assert list(run["rows"][0])[:4] == ["client", "item_code", "site", "lifecycle_class"]
    assert _by_stocking_point(run, "abc_class") == STOCKING_POINT_ABC
    assert _by_stocking_point(run, "xyz_class") == STOCKING_POINT_XYZ
    assert _by_stocking_point(run, "fsn_class") == STOCKING_POINT_FSN
    assert _by_stocking_point(run, "abc_xyz_class") == {
        point: STOCKING_POINT_ABC[point] + STOCKING_POINT_XYZ[point]
        for point in STOCKING_POINT_ABC
    }
    # Lifecycle Classes are given per Stocking Point: A-FAST is New at HAN only.
    assert _by_stocking_point(run, "lifecycle_class") == {
        point: "New" if point == ("A-FAST", "HAN") else "" for point in STOCKING_POINT_ABC
    }
    assert _by_stocking_point(run, "units_picked")[("B-SPLIT", "HAN")] == "780"
    assert _by_stocking_point(run, "abc_rank")[("B-BIG", "HAN")] == "1"
    assert _by_stocking_point(run, "abc_rank")[("A-FAST", "SGN")] == "1"


async def test_the_stocking_point_class_summary_counts_stocking_points_site_by_site(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, STOCKING_POINTS)

    run = await _run(engine, workspace)

    summary = run["class_summary"]
    abc = summary["ABC"]
    assert abc["segmentation_level"] == STOCKING_POINTS
    assert abc["stocking_points"] == 7
    assert _counts(abc, "stocking_points") == [("A", 2), ("B", 2), ("C", 3)]
    assert abc["kept_out"] == {"New": 1, "Obsolete": 0}
    assert list(abc["sites"]) == ["HAN", "SGN"]
    sgn = abc["sites"]["SGN"]
    assert sgn["stocking_points"] == 4
    assert sgn["total_units_picked"] == 3484
    assert sgn["classes"][0] == {
        "class": "A", "stocking_points": 1, "stocking_point_share": 0.25,
        "units_picked": 2080, "units_share": 0.597015,
    }
    assert abc["sites"]["HAN"]["total_units_picked"] == 6604
    assert summary["XYZ"]["sites"]["HAN"]["stocking_points_without_demand"] == 0
    combined = summary["ABC-XYZ"]
    assert combined["stocking_points"] == 7
    assert combined["grid"]["B"]["Y"] == {
        "class": "BY", "stocking_points": 2, "stocking_point_share": 0.285714,
    }
    assert combined["sites"]["SGN"]["grid"]["C"]["Y"]["stocking_points"] == 1  # A-MID
    # What is classed is a Stocking Point, never called an Item.
    assert not {key for key in _keys(summary) if key.startswith("item")}
    # Class Policies are given per class, whatever the level.
    policies = run["class_policies"]
    assert {name: list(classes) for name, classes in policies["methods"].items()} == {
        "ABC": ["A", "B", "C"], "XYZ": ["X", "Y", "Z"], "FSN": ["F", "S", "N"],
    }
    assert list(policies["combined_segmentations"]["ABC-XYZ"])[0] == "AX"


async def test_stocking_points_have_a_caveat_for_picks_that_name_no_site(
    engine: Engine, tmp_path: Path
) -> None:
    # A-LOOSE's one pick names no site: 1 of the 293 picks.
    workspace = await _multi_site(engine, tmp_path)

    plan = await _at_level(engine, workspace, STOCKING_POINTS)
    run = await _run(engine, workspace)

    for name in ("ABC", "XYZ", "FSN"):
        method = plan["methods"][name]
        assert method["verdict"] == "feasible_with_caveats", name
        assert "1 of the 293 pick Movements name no Site" in method["reasoning"], name
        assert run["class_summary"][name]["verdict"] == "feasible_with_caveats"
    # Warehouse-wide, the site does not matter: every method is Feasible.
    feasibility = await engine.call("check_feasibility", workspace=workspace)
    assert {
        verdict["method"]: verdict["verdict"] for verdict in feasibility["verdicts"]
    } == {"ABC": "feasible", "XYZ": "feasible", "FSN": "feasible", "HML": "infeasible",
          "VED": "infeasible"}


async def test_lifecycle_classes_at_stocking_points_follow_the_plan(
    engine: Engine, tmp_path: Path
) -> None:
    # Kept in ABC, the New Stocking Point A-FAST at HAN (60 units) is ranked with HAN's
    # other Stocking Points (total 6,664): B-BIG 78.0% A, B-SPLIT 89.7% B, B-MID 99.1%,
    # past 95% while B has a Stocking Point: C, and A-FAST C.
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, STOCKING_POINTS, lifecycle_classes={
        "lifecycle.kept_out_of": {"value": ["XYZ", "FSN"], "reasoning": REASON},
    })

    run = await _run(engine, workspace)

    assert _by_stocking_point(run, "abc_class") == {**STOCKING_POINT_ABC, ("A-FAST", "HAN"): "C"}
    assert _by_stocking_point(run, "lifecycle_class")[("A-FAST", "HAN")] == "New"
    assert _by_stocking_point(run, "xyz_class")[("A-FAST", "HAN")] == ""
    assert run["class_summary"]["ABC"]["kept_out"] == {"New": 0, "Obsolete": 0}
    assert run["class_summary"]["XYZ"]["kept_out"] == {"New": 1, "Obsolete": 0}


# --- Stocking Points need a site --------------------------------------------------------------

def _without_site() -> dict[str, Any]:
    columns = dict(MULTI_SITE_MAPPING["movements"]["columns"])
    del columns["site"]
    return {**MULTI_SITE_MAPPING,
            "movements": {**MULTI_SITE_MAPPING["movements"], "columns": columns}}


async def test_stocking_points_are_refused_when_the_movements_name_no_site(
    engine: Engine, tmp_path: Path
) -> None:
    # The bin is mapped as the Movements' location, but no site is mapped.
    workspace = await _multi_site(engine, tmp_path, _without_site())
    plan_file = Path(workspace) / "segmentation_plan.yaml"
    before = plan_file.read_text(encoding="utf-8")

    error = await engine.call_error(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"segmentation_level": {"value": STOCKING_POINTS,
                                                    "reasoning": REASON}}},
    )

    assert "segmentation_level" in error
    assert "no Site" in error
    assert "A Location, such as a bin or slot, is not a Site" in error
    # Refused as a level, not as Infeasible methods to override.
    assert "override" not in error
    assert plan_file.read_text(encoding="utf-8") == before


async def test_a_plan_edited_by_hand_to_stocking_points_without_a_site_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _multi_site(engine, tmp_path, _without_site())
    plan_file = Path(workspace) / "segmentation_plan.yaml"
    plan = yaml.safe_load(plan_file.read_text(encoding="utf-8"))
    plan["choices"]["segmentation_level"]["value"] = STOCKING_POINTS
    plan_file.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")

    error = await engine.call_error("confirm_segmentation_plan", workspace=workspace)

    assert "segmentation_level" in error
    assert "no Site" in error


# --- Data Treatments at every level --------------------------------------------------------------

@pytest.mark.parametrize("level", [WAREHOUSE_WIDE, WITHIN_EACH_CLIENT, STOCKING_POINTS])
async def test_data_treatments_apply_at_every_level(
    engine: Engine, tmp_path: Path, level: str
) -> None:
    # ACME's X is picked 50 and then -30 (a reversal) at S1: 20 units netted, 50 with
    # negative quantities excluded.
    workspace = await acknowledged_workspace(engine, tmp_path)
    path = tmp_path / "moves.csv"
    path.write_text(
        "date,client,sku,site,type,qty\n"
        "2025-01-01,ACME,X,S1,PICK,50\n"
        "2025-06-01,ACME,X,S1,PICK,-30\n"
        "2025-06-01,BOREAL,Y,S2,PICK,40\n"
        "2025-12-30,ACME,X,S1,PICK,0\n"
    )
    await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku", "site": "site",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "pick"},
    }})
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await _at_level(engine, workspace, level, data_treatments={
        "negative_quantities": {"value": "excluded", "reasoning": REASON},
    })

    run = await _run(engine, workspace)

    (x,) = [row for row in run["rows"] if row["item_code"] == "X"]
    assert x["units_picked"] == "50"
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 2


# --- HML at every level ------------------------------------------------------------------------

# HML compares an Item's unit price with the other Items in the same scope: every Item
# warehouse-wide, the Items of the same Client, or the Stocking Points of the same Site,
# each Stocking Point priced at its Item's unit price. Of n Items with a price, H is those
# that fewer than 10% of the n are priced above, M fewer than 30%, L the rest.
#   ACME P1 100 (at S2), ACME P2 50 (at S1), BOREAL Q1 30 (at S1 and S2), BOREAL Q2 10 (S2).
#   Warehouse-wide, n = 4: P1 has 0 above, H; P2 has 1 (25%, under 30%), M;
#     Q1 has 2 (50%), L; Q2 has 3, L.
#   Within each Client, n = 2: P1 H, P2 1 of 2 above (50%), L; Q1 H, Q2 L.
#   Stocking Points: at S1, n = 2: P2 H, Q1 L. At S2, n = 3: P1 H, Q1 1 of 3 above (33%), L;
#     Q2 L.
HML_BY_LEVEL = {
    WAREHOUSE_WIDE: {("P1", ""): "H", ("P2", ""): "M", ("Q1", ""): "L", ("Q2", ""): "L"},
    WITHIN_EACH_CLIENT: {("P1", ""): "H", ("P2", ""): "L", ("Q1", ""): "H", ("Q2", ""): "L"},
    STOCKING_POINTS: {("P1", "S2"): "H", ("P2", "S1"): "H", ("Q1", "S1"): "L",
                      ("Q1", "S2"): "L", ("Q2", "S2"): "L"},
}


@pytest.mark.parametrize("level", [WAREHOUSE_WIDE, WITHIN_EACH_CLIENT, STOCKING_POINTS])
async def test_hml_compares_unit_prices_within_the_scope_of_each_level(
    engine: Engine, tmp_path: Path, level: str
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    moves, items = tmp_path / "moves.csv", tmp_path / "items.csv"
    stocked = [("ACME", "P1", "S2"), ("ACME", "P2", "S1"), ("BOREAL", "Q1", "S1"),
               ("BOREAL", "Q1", "S2"), ("BOREAL", "Q2", "S2")]
    moves.write_text("date,client,sku,site,type,qty\n" + "".join(
        f"{day},{client},{sku},{site},PICK,5\n"
        for client, sku, site in stocked for day in ("2025-01-01", "2025-12-30")
    ))
    items.write_text("client,sku,price\nACME,P1,100\nACME,P2,50\nBOREAL,Q1,30\nBOREAL,Q2,10\n")
    for path in (moves, items):
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await _mapped(engine, workspace, {
        "item_master": {"data_source": "items",
                        "columns": {"client": "client", "item_code": "sku",
                                    "unit_price": "price"}},
        "movements": {"data_source": "moves",
                      "columns": {"date": "date", "client": "client", "item_code": "sku",
                                  "site": "site", "movement_type": "type",
                                  "quantity": "qty"},
                      "movement_types": {"PICK": "pick"}},
    })
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await _at_level(engine, workspace, level)

    run = await _run(engine, workspace)

    assert {
        (row["item_code"], row.get("site", "")): row["hml_class"] for row in run["rows"]
    } == HML_BY_LEVEL[level]
    hml = run["class_summary"]["HML"]
    assert "look_back_window" not in hml
    assert hml["segmentation_level"] == level


# --- VED at every level ---------------------------------------------------------------------------

@pytest.mark.parametrize("level", [WAREHOUSE_WIDE, WITHIN_EACH_CLIENT, STOCKING_POINTS])
async def test_an_items_ved_class_reaches_each_of_its_stocking_points(
    engine: Engine, tmp_path: Path, level: str
) -> None:
    # One Criticality Rule makes every BOREAL Item Vital; nothing is recorded for ACME's,
    # so VED runs only under the Analyst's Override and ACME's Items stay unclassed. A
    # Stocking Point has its Item's VED class: B-SPLIT is Vital at SGN and at HAN.
    organization = generate("multi-site", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MULTI_SITE_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    await engine.call(
        "record_criticality_rules", workspace=workspace,
        answer="BOREAL's contract promises same-day dispatch of everything.",
        rules=[{"condition": {"client": "BOREAL"}, "ved_class": "V",
                "commitment": "BOREAL: same-day dispatch."}],
    )
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    for topic in ("objectives", "operating_model", "target_kpis", "preferences"):
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await _at_level(
        engine, workspace, level,
        methods={"VED": {"override": "Class BOREAL's Items now; ACME's can follow."}},
        choices={
            "segmentation_level": {"value": level, "reasoning": REASON},
            "combined_segmentations": {"value": ["ABC-XYZ", "ABC-VED"], "reasoning": REASON},
        },
    )

    run = await _run(engine, workspace)

    # ABC-VED's joint class is the ABC class at the level followed by the VED class; an
    # Item, or Stocking Point, with no VED class has none.
    summary = run["class_summary"]
    if level == STOCKING_POINTS:
        assert _by_stocking_point(run, "ved_class") == {
            point: "V" if point[0].startswith("B-") else "" for point in STOCKING_POINT_ABC
        }
        assert _by_stocking_point(run, "abc_ved_class") == {
            point: abc + "V" if point[0].startswith("B-") and abc else ""
            for point, abc in STOCKING_POINT_ABC.items()
        }
        assert summary["VED"]["stocking_points"] == 5
        assert sum(site["stocking_points"] for site in summary["VED"]["sites"].values()) == 5
        # At HAN: B-BIG is AV, B-SPLIT BV and B-MID CV.
        han = summary["ABC-VED"]["sites"]["HAN"]["grid"]
        assert [han[abc]["V"]["stocking_points"] for abc in "ABC"] == [1, 1, 1]
    else:
        abc = WAREHOUSE_WIDE_ABC if level == WAREHOUSE_WIDE else WITHIN_EACH_CLIENT_ABC
        assert _by_item(run, "ved_class") == {
            item: "V" if item.startswith("B-") else "" for item in WAREHOUSE_WIDE_ABC
        }
        assert _by_item(run, "abc_ved_class") == {
            item: abc[item] + "V" if item.startswith("B-") else "" for item in abc
        }
        assert summary["VED"]["items"] == 5
        assert summary["ABC-VED"]["items"] == 5


# --- Class Policies at every level -----------------------------------------------------------------

@pytest.mark.parametrize("level", [WITHIN_EACH_CLIENT, STOCKING_POINTS])
async def test_class_policies_are_given_and_rendered_at_every_level(
    engine: Engine, tmp_path: Path, level: str
) -> None:
    workspace = await _multi_site(engine, tmp_path)
    await _at_level(engine, workspace, level)

    run = await _run(engine, workspace)
    rendered = await engine.call("render_class_policies", workspace=workspace, run=run["run"])

    # A Class Policy for every class of each method and every ABC-XYZ cell, whatever the
    # level, and one for each Lifecycle Class that reads right for a Stocking Point too.
    policies = run["class_policies"]
    assert {name: list(classes) for name, classes in policies["methods"].items()} == {
        "ABC": ["A", "B", "C"], "XYZ": ["X", "Y", "Z"], "FSN": ["F", "S", "N"],
    }
    assert len(policies["combined_segmentations"]["ABC-XYZ"]) == 9
    assert policies["lifecycle_classes"]["New"]["applies_to"].startswith(
        "Items (or Stocking Points) with the Lifecycle Class New"
    )
    folder = Path(workspace) / "runs" / run["run"]
    assert yaml.safe_load((folder / "class_policies.yaml").read_text("utf-8")) == policies
    assert Path(rendered["path"]) == folder / "class_policies.md"
    assert (folder / "class_policies.md").read_text("utf-8") == rendered["markdown"]
    assert "ABC A" in rendered["markdown"] and "ABC-XYZ" in rendered["markdown"]
