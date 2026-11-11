"""VED from Criticality Rules: the Analyst's Criticality Rules are stored and applied
deterministically, the LLM's proposals wait for the Analyst's Confirmation, every VED class
records its source, and VED gets a Feasibility Verdict and joins Combined Segmentations,
driven through the engine's tools against Synthetic Organizations."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace, complete_discovery, new_session
from synthetic import generate
from test_segmentation import _hand_made

pytestmark = pytest.mark.anyio

MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category", "handling_attributes": "handling"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}

ANSWER = (
    "MEDILINK's contract promises same-day dispatch of every medical Item: a missing one "
    "stops a hospital ward."
)
MEDICAL_IS_VITAL = {
    "condition": {"client": "MEDILINK", "category": "Medical"},
    "ved_class": "V",
    "commitment": "MEDILINK: same-day dispatch of medical Items.",
}

# Items the rule above does not cover, with the class the LLM proposes for each.
PROPOSALS = [
    {"client": "MEDILINK", "item_code": "GLOVES-M", "ved_class": "E",
     "basis": "Gloves are consumables used on the ward every day."},
    {"client": "HOMEWARE", "item_code": "BLEACH-5L", "ved_class": "D",
     "basis": "A household cleaner."},
    {"client": "HOMEWARE", "item_code": "KETTLE", "ved_class": "D",
     "basis": "A household appliance."},
    {"client": "HOMEWARE", "item_code": "CANDLE", "ved_class": "D", "basis": "Home decor."},
    {"client": "HOMEWARE", "item_code": "VASE", "ved_class": "D", "basis": "Home decor."},
]


async def _mapped(engine: Engine, tmp_path: Path, mapping: dict[str, Any] = MAPPING) -> str:
    """A Workspace over the criticality-rules organization with its Field Mapping
    confirmed, as the Interview starts."""
    organization = generate("criticality-rules", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


def _stored(workspace: str) -> dict[str, Any]:
    data = yaml.safe_load((Path(workspace) / "interview.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _ved(feasibility: dict[str, Any]) -> dict[str, Any]:
    (ved,) = [verdict for verdict in feasibility["verdicts"] if verdict["method"] == "VED"]
    return dict(ved)


def _items(group: dict[str, Any]) -> set[tuple[str, str]]:
    return {(item["client"], item["item_code"]) for item in group["listed"]}


def _confirmation(proposal: dict[str, Any], **changes: str) -> dict[str, str]:
    return {"client": proposal["client"], "item_code": proposal["item_code"],
            "ved_class": changes.get("ved_class", proposal["ved_class"])}


# --- Criticality Rules ---------------------------------------------------------------------

async def test_criticality_rules_are_stored_in_the_workspace_and_cover_the_topic(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)

    recorded = await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER,
        rules=[MEDICAL_IS_VITAL],
    )

    # INSULIN-PEN, SYRINGE-5ML and OXYGEN-2L are MEDILINK's Medical Items.
    assert recorded["criticality_rules"] == [{"rule": 1, **MEDICAL_IS_VITAL, "items": 3}]
    topic = {t["topic"]: t for t in recorded["interview"]["topics"]}["client_service_commitments"]
    assert topic["status"] == "covered"
    assert topic["answers"][-1]["answer"] == ANSWER
    stored = _stored(workspace)
    assert stored["criticality_rules"] == [MEDICAL_IS_VITAL]
    assert stored["topics"]["client_service_commitments"]["status"] == "covered"
    assert recorded["interview"]["criticality_rules"] == [MEDICAL_IS_VITAL]


async def test_criticality_rules_are_applied_deterministically(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER,
        rules=[MEDICAL_IS_VITAL],
    )

    first = await engine.call("summarize_ved_classes", workspace=workspace)
    async with new_session() as later:
        second = await later.call("summarize_ved_classes", workspace=workspace)

    assert first == second
    assert first["items"] == 8
    confirmed = first["confirmed"]
    assert confirmed["count"] == 3
    assert confirmed["by_source"] == {"rule": 3, "Analyst label": 0, "proposal": 0}
    assert confirmed["by_class"] == {"V": 3, "E": 0, "D": 0}
    assert {(i["item_code"], i["ved_class"], i["source"], i["rule"])
            for i in confirmed["listed"]} == {
        ("INSULIN-PEN", "V", "rule", 1), ("SYRINGE-5ML", "V", "rule", 1),
        ("OXYGEN-2L", "V", "rule", 1),
    }
    assert first["to_propose"]["count"] == 5
    assert _items(first["to_propose"]) == {(p["client"], p["item_code"]) for p in PROPOSALS}


async def test_a_more_specific_rule_wins_and_rules_that_disagree_leave_the_item_to_the_analyst(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)

    summary = await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[
            {"condition": {"client": "medilink "}, "ved_class": "E",
             "commitment": "Every MEDILINK Item ships within 24 hours."},
            MEDICAL_IS_VITAL,
            {"condition": {"category": "Cleaning"}, "ved_class": "D",
             "commitment": "Cleaning products carry no service commitment."},
            {"condition": {"client": "HOMEWARE"}, "ved_class": "E",
             "commitment": "HOMEWARE's Items ship within 48 hours."},
        ],
    )

    # Rule 1's Client is matched ignoring case and surrounding blanks.
    by_item = {i["item_code"]: (i["ved_class"], i["rule"]) for i in summary["confirmed"]["listed"]}
    # Rule 2 names rule 1's Client and a category too, so it is more specific and wins.
    assert by_item["INSULIN-PEN"] == ("V", 2)
    assert by_item["GLOVES-M"] == ("E", 1)
    assert by_item["KETTLE"] == ("E", 4)
    # BLEACH-5L is HOMEWARE's (rule 4, E) and Cleaning (rule 3, D): neither rule is more
    # specific, so it has no class until the Analyst labels it or changes a rule.
    assert summary["conflicting_rules"]["count"] == 1
    (conflict,) = summary["conflicting_rules"]["listed"]
    assert (conflict["item_code"], conflict["rules"], conflict["classes"]) == (
        "BLEACH-5L", [3, 4], ["D", "E"],
    )
    assert summary["confirmed"]["count"] == 7
    error = await engine.call_error(
        "propose_ved_classes", workspace=workspace, proposals=[PROPOSALS[1]],
    )
    assert "BLEACH-5L" in error and "Criticality Rules 3 and 4" in error

    labelled = await engine.call(
        "confirm_ved_classes", workspace=workspace,
        confirmations=[{"client": "HOMEWARE", "item_code": "BLEACH-5L", "ved_class": "D"}],
    )

    assert labelled["conflicting_rules"]["count"] == 0
    assert labelled["confirmed"]["count"] == 8
    assert labelled["confirmed"]["by_source"] == {"rule": 7, "Analyst label": 1, "proposal": 0}


@pytest.mark.parametrize(("rule", "problem"), [
    ({**MEDICAL_IS_VITAL, "ved_class": "X"}, "'X' is not a VED class. VED classes: V, E, D."),
    ({**MEDICAL_IS_VITAL, "commitment": " "}, "commitment"),
    ({**MEDICAL_IS_VITAL, "condition": {}}, "needs a condition"),
    ({**MEDICAL_IS_VITAL, "condition": {"description": "insulin"}},
     "'description' cannot be a condition. Conditions: client, category."),
    ({**MEDICAL_IS_VITAL, "condition": {"client": 7}}, "client must be text"),
    ({**MEDICAL_IS_VITAL, "priority": 1}, "'priority'"),
])
async def test_criticality_rules_that_cannot_be_applied_are_refused(
    engine: Engine, tmp_path: Path, rule: dict[str, Any], problem: str
) -> None:
    workspace = await _mapped(engine, tmp_path)

    error = await engine.call_error(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[rule],
    )

    assert problem in error
    assert not (Path(workspace) / "interview.yaml").exists()


async def test_a_rule_on_category_needs_the_item_masters_category_mapped(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(engine, tmp_path, "2025-03-01,ACME,A1,PICK,5\n")

    error = await engine.call_error(
        "record_criticality_rules", workspace=workspace, answer=ANSWER,
        rules=[{**MEDICAL_IS_VITAL, "condition": {"category": "Medical"}}],
    )
    by_client = await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER,
        rules=[{**MEDICAL_IS_VITAL, "condition": {"client": "ACME"}}],
    )

    assert "category" in error and "Field Mapping" in error
    assert by_client["criticality_rules"][0]["items"] == 1


async def test_criticality_rules_need_a_confirmed_field_mapping(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    error = await engine.call_error(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )

    assert "Field Mapping" in error


async def test_marking_client_service_commitments_not_applicable_drops_the_rules(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )

    interview = await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="client_service_commitments",
        status="not_applicable", reason="The Analyst says no Client has commitments after all.",
    )
    summary = await engine.call("summarize_ved_classes", workspace=workspace)

    assert interview["criticality_rules"] == []
    assert "criticality_rules" not in _stored(workspace)
    assert summary["criticality_rules"] == []
    assert summary["confirmed"]["count"] == 0


# --- Handling Attributes ---------------------------------------------------------------------

async def test_a_rule_on_a_handling_attribute_is_refused(engine: Engine, tmp_path: Path) -> None:
    workspace = await _mapped(engine, tmp_path)

    error = await engine.call_error(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[{
            "condition": {"handling_attributes": "hazardous"}, "ved_class": "V",
            "commitment": "Hazardous Items are handled with care.",
        }],
    )

    assert "Handling Attribute" in error and "not criticality" in error
    assert not (Path(workspace) / "interview.yaml").exists()


async def test_handling_attributes_are_never_given_for_proposing_ved_classes(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )

    summary = await engine.call("summarize_ved_classes", workspace=workspace)

    listed = {item["item_code"]: item for item in summary["to_propose"]["listed"]}
    # BLEACH-5L is hazardous and VASE fragile: Items to propose a class for are described by
    # their description and category alone.
    assert listed["BLEACH-5L"] == {"client": "HOMEWARE", "item_code": "BLEACH-5L",
                                   "description": "Bleach, 5 l", "category": "Cleaning"}
    for item in listed.values():
        assert set(item) == {"client", "item_code", "description", "category"}
    assert "hazardous" not in str(summary) and "fragile" not in str(summary)
    # The Handling Attribute that OXYGEN-2L has does not make it Vital: rule 1 does.
    (oxygen,) = [i for i in summary["confirmed"]["listed"] if i["item_code"] == "OXYGEN-2L"]
    assert (oxygen["source"], oxygen["rule"]) == ("rule", 1)


# --- Proposals and the Analyst's Confirmation --------------------------------------------------

async def test_proposed_classes_are_stored_as_proposals_until_the_analyst_confirms_them(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )

    proposed = await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS)

    assert proposed["confirmed"]["count"] == 3
    assert proposed["to_propose"]["count"] == 0
    waiting = proposed["awaiting_confirmation"]
    assert waiting["count"] == 5
    (gloves,) = [i for i in waiting["listed"] if i["item_code"] == "GLOVES-M"]
    assert gloves == {
        "client": "MEDILINK", "item_code": "GLOVES-M", "description": "Nitrile gloves, size M",
        "category": "Consumables", "ved_class": "E",
        "basis": "Gloves are consumables used on the ward every day.",
    }
    stored = {(e["client"], e["item_code"]): e for e in _stored(workspace)["ved_classes"]}
    assert len(stored) == 5
    assert stored[("MEDILINK", "GLOVES-M")]["source"] == "proposal"
    assert stored[("MEDILINK", "GLOVES-M")]["status"] == "proposed"
    assert stored[("MEDILINK", "GLOVES-M")]["proposed_at"]


async def test_the_analyst_confirms_or_corrects_each_proposal_and_each_class_records_its_source(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS)

    confirmed = await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[
            *(_confirmation(p) for p in PROPOSALS if p["item_code"] != "KETTLE"),
            # The Analyst corrects the proposal: HOMEWARE promises kettles next day.
            {"client": "HOMEWARE", "item_code": "KETTLE", "ved_class": "E"},
        ],
    )

    assert confirmed["awaiting_confirmation"]["count"] == 0
    assert confirmed["confirmed"]["count"] == 8
    assert confirmed["confirmed"]["by_source"] == {"rule": 3, "Analyst label": 1, "proposal": 4}
    assert confirmed["confirmed"]["by_class"] == {"V": 3, "E": 2, "D": 3}
    listed = {i["item_code"]: i for i in confirmed["confirmed"]["listed"]}
    assert (listed["KETTLE"]["ved_class"], listed["KETTLE"]["source"]) == ("E", "Analyst label")
    assert listed["KETTLE"]["proposed_class"] == "D"
    assert (listed["GLOVES-M"]["ved_class"], listed["GLOVES-M"]["source"]) == ("E", "proposal")
    assert listed["INSULIN-PEN"]["source"] == "rule"
    stored = {e["item_code"]: e for e in _stored(workspace)["ved_classes"]}
    assert stored["KETTLE"]["source"] == "Analyst label"
    assert stored["KETTLE"]["ved_class"] == "E"
    assert stored["KETTLE"]["proposed_class"] == "D"
    assert stored["GLOVES-M"]["status"] == "confirmed" and stored["GLOVES-M"]["confirmed_at"]


async def test_the_analyst_may_label_any_item_and_the_label_wins_over_a_rule(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )

    labelled = await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[
            {"client": "MEDILINK", "item_code": "OXYGEN-2L", "ved_class": "E"},
            {"client": "HOMEWARE", "item_code": "VASE", "ved_class": "D"},
        ],
    )

    listed = {i["item_code"]: i for i in labelled["confirmed"]["listed"]}
    assert (listed["OXYGEN-2L"]["ved_class"], listed["OXYGEN-2L"]["source"]) == (
        "E", "Analyst label",
    )
    assert (listed["VASE"]["ved_class"], listed["VASE"]["source"]) == ("D", "Analyst label")
    assert labelled["confirmed"]["by_source"] == {"rule": 2, "Analyst label": 2, "proposal": 0}


@pytest.mark.parametrize(("proposal", "problem"), [
    ({**PROPOSALS[0], "item_code": "UNKNOWN"}, "MEDILINK UNKNOWN is not an Item"),
    ({**PROPOSALS[0], "item_code": "INSULIN-PEN"}, "Criticality Rule 1 already gives"),
    ({**PROPOSALS[0], "ved_class": "Vital"}, "'Vital' is not a VED class"),
    ({**PROPOSALS[0], "basis": ""}, "basis"),
    ({k: v for k, v in PROPOSALS[0].items() if k != "client"}, "client"),
])
async def test_proposals_that_cannot_be_stored_are_refused(
    engine: Engine, tmp_path: Path, proposal: dict[str, Any], problem: str
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )
    before = _stored(workspace)

    error = await engine.call_error(
        "propose_ved_classes", workspace=workspace, proposals=[PROPOSALS[1], proposal],
    )

    assert problem in error
    assert _stored(workspace) == before


async def test_a_class_the_analyst_confirmed_is_not_proposed_again(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS[:1])
    await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[_confirmation(PROPOSALS[0])],
    )

    error = await engine.call_error(
        "propose_ved_classes", workspace=workspace,
        proposals=[{**PROPOSALS[0], "ved_class": "V"}],
    )

    assert "already confirmed" in error


# --- Feasibility ---------------------------------------------------------------------------

async def test_ved_feasibility_reflects_how_many_items_have_confirmed_classes(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)

    before = _ved(await engine.call("check_feasibility", workspace=workspace))
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )
    ruled = _ved(await engine.call("check_feasibility", workspace=workspace))
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS)
    proposed = _ved(await engine.call("check_feasibility", workspace=workspace))
    await engine.call(
        "confirm_ved_classes", workspace=workspace,
        confirmations=[_confirmation(p) for p in PROPOSALS],
    )
    confirmed = _ved(await engine.call("check_feasibility", workspace=workspace))

    assert [r["requirement"] for r in confirmed["requirements"]] == ["confirmed_classes", "scale"]
    assert before["verdict"] == ruled["verdict"] == proposed["verdict"] == "infeasible"
    assert "0 of 8 Items have a VED class the Analyst confirmed" in before["reason"]
    assert "8 have no Criticality Rule, label or proposal" in before["reason"]
    assert "3 of 8 Items have a VED class the Analyst confirmed" in ruled["reason"]
    assert "3 by Criticality Rules" in ruled["reason"]
    # Proposals count only once the Analyst confirms them.
    assert "3 of 8 Items" in proposed["reason"]
    assert "5 proposals await the Analyst's Confirmation" in proposed["reason"]
    assert confirmed["verdict"] == "feasible"
    assert confirmed["reason"] is None
    detail = confirmed["requirements"][0]["detail"]
    assert "Every one of the 8 Items has a VED class the Analyst confirmed" in detail
    assert "3 by Criticality Rules" in detail and "5 by proposals" in detail


# --- ABC-VED -------------------------------------------------------------------------------

async def _classified(engine: Engine, tmp_path: Path) -> str:
    """Every Item's VED class confirmed: 3 by rule, 4 by proposal, KETTLE by the Analyst's
    label; then Discovery completed and the plan drafted."""
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[MEDICAL_IS_VITAL],
    )
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS)
    await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[
            *(_confirmation(p) for p in PROPOSALS if p["item_code"] != "KETTLE"),
            {"client": "HOMEWARE", "item_code": "KETTLE", "ved_class": "E"},
        ],
    )
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    for topic in ("objectives", "operating_model", "target_kpis", "preferences"):
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )
    await engine.call("complete_discovery", workspace=workspace)
    return workspace


# The hand calculation for the criticality-rules organization. Units picked over the 52
# weeks: INSULIN-PEN 40 x 52 = 2,080, SYRINGE-5ML 25 x 52 = 1,300, BLEACH-5L 780,
# GLOVES-M 520, KETTLE 260, OXYGEN-2L 6 x 13 = 78, CANDLE 3, VASE 0: 5,021 in all. Running
# shares are 41.4%, 67.3% | 82.8%, 93.2% | 98.4%, ...: INSULIN-PEN and SYRINGE-5ML are A;
# BLEACH-5L takes the total past 80% while A has Items, so it is B, as is GLOVES-M;
# KETTLE takes it past 95% while B has Items, so it is C, with every Item after it.
HAND_ABC = {"INSULIN-PEN": "A", "SYRINGE-5ML": "A", "BLEACH-5L": "B", "GLOVES-M": "B",
            "KETTLE": "C", "OXYGEN-2L": "C", "CANDLE": "C", "VASE": "C"}
# VED: rule 1 for MEDILINK's Medical Items; KETTLE by the Analyst's label; the rest as
# proposed and confirmed.
HAND_VED = {"INSULIN-PEN": "V", "SYRINGE-5ML": "V", "BLEACH-5L": "D", "GLOVES-M": "E",
            "KETTLE": "E", "OXYGEN-2L": "V", "CANDLE": "D", "VASE": "D"}
HAND_SOURCES = {"INSULIN-PEN": "rule", "SYRINGE-5ML": "rule", "BLEACH-5L": "proposal",
                "GLOVES-M": "proposal", "KETTLE": "Analyst label", "OXYGEN-2L": "rule",
                "CANDLE": "proposal", "VASE": "proposal"}


async def test_the_drafted_plan_includes_ved_once_every_item_has_a_confirmed_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _classified(engine, tmp_path)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert list(plan["methods"]) == ["ABC", "XYZ", "VED", "FSN", "HML"]
    ved = plan["methods"]["VED"]
    assert ved["included"] is True
    assert ved["verdict"] == "feasible"
    assert ved["parameters"] == {}


async def test_abc_ved_works_as_a_combined_segmentation(engine: Engine, tmp_path: Path) -> None:
    workspace = await _classified(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-XYZ", "ABC-VED"],
            "reasoning": "Fast, Vital Items go in the golden zone.",
        }}},
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        rows = {row["item_code"]: row for row in csv.DictReader(stream)}
    assert {item: row["abc_class"] for item, row in rows.items()} == HAND_ABC
    assert {item: row["ved_class"] for item, row in rows.items()} == HAND_VED
    assert {item: row["ved_source"] for item, row in rows.items()} == HAND_SOURCES
    assert {item: row["ved_rule"] for item, row in rows.items()} == {
        item: "1" if source == "rule" else "" for item, source in HAND_SOURCES.items()
    }
    assert {item: row["abc_ved_class"] for item, row in rows.items()} == {
        item: HAND_ABC[item] + HAND_VED[item] for item in HAND_ABC
    }
    summary = run["class_summary"]
    assert list(summary) == ["ABC", "XYZ", "VED", "FSN", "ABC-XYZ", "ABC-VED"]
    ved = summary["VED"]
    assert ved["verdict"] == "feasible"
    assert "look_back_window" not in ved
    assert [(c["class"], c["items"]) for c in ved["classes"]] == [("V", 3), ("E", 2), ("D", 3)]
    assert ved["sources"] == {"rule": 3, "Analyst label": 1, "proposal": 4}
    combined = summary["ABC-VED"]
    assert combined["methods"] == ["ABC", "VED"]
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in combined["grid"].items()
    } == {
        "A": {"V": 2, "E": 0, "D": 0},
        "B": {"V": 0, "E": 1, "D": 1},
        "C": {"V": 1, "E": 1, "D": 2},
    }


# ABC by Hits: every pick is an order line of its own, so INSULIN-PEN, SYRINGE-5ML, BLEACH-5L,
# GLOVES-M and KETTLE have 52 Hits each, OXYGEN-2L 13, CANDLE 1 and VASE none: 274 in all.
# Ties are ranked by Client and item code: BLEACH-5L, KETTLE, GLOVES-M and INSULIN-PEN make
# 75.9% (A); SYRINGE-5ML takes the total past 80% while A has Items (B); OXYGEN-2L takes it
# past 95% while B has an Item (C), with every Item after it.
HITS_ABC = {"BLEACH-5L": "A", "KETTLE": "A", "GLOVES-M": "A", "INSULIN-PEN": "A",
            "SYRINGE-5ML": "B", "OXYGEN-2L": "C", "CANDLE": "C", "VASE": "C"}


async def test_abc_ved_follows_the_plans_abc_basis(engine: Engine, tmp_path: Path) -> None:
    workspace = await _classified(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call(
        "update_segmentation_plan", workspace=workspace, changes={
            "methods": {"ABC": {"parameters": {"abc.basis": {
                "value": "hits", "reasoning": "Labour follows order lines, not units.",
            }}}},
            "choices": {"combined_segmentations": {
                "value": ["ABC-VED"], "reasoning": "Vital Items go in the golden zone.",
            }},
        },
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        rows = {row["item_code"]: row for row in csv.DictReader(stream)}
    assert {item: row["abc_class"] for item, row in rows.items()} == HITS_ABC
    assert {item: row["abc_ved_class"] for item, row in rows.items()} == {
        item: HITS_ABC[item] + HAND_VED[item] for item in HITS_ABC
    }
    assert run["class_summary"]["ABC"]["basis"] == "hits"
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in run["class_summary"]["ABC-VED"]["grid"].items()
    } == {
        "A": {"V": 1, "E": 2, "D": 1},
        "B": {"V": 1, "E": 0, "D": 0},
        "C": {"V": 1, "E": 0, "D": 2},
    }


async def test_the_discovery_report_gives_the_feasibility_verdict_of_ved_with_every_method(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _classified(engine, tmp_path)

    report = await engine.call("render_discovery_report", workspace=workspace)

    sections = {s["section"]: s["markdown"] for s in report["sections"]}
    headings = [line for line in sections["feasibility"].splitlines() if line.startswith("### ")]
    # The organization's Item Master has no unit price, so HML is Infeasible.
    assert headings == [
        "### ABC: Feasible", "### XYZ: Feasible", "### VED: Feasible", "### FSN: Feasible",
        "### HML: Infeasible",
    ]
    assert "Every one of the 8 Items has a VED class the Analyst confirmed" in sections[
        "feasibility"
    ]
    assert "**VED**" in sections["recommended_methods"]


async def test_a_run_is_refused_once_an_item_loses_its_confirmed_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _classified(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    # The Analyst narrows the rule: MEDILINK's Medical Items lose their class from it.
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer="Only insulin is critical.",
        rules=[{**MEDICAL_IS_VITAL, "condition": {"client": "MEDILINK", "category": "Insulin"}}],
    )
    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "VED is Infeasible" in error
    assert "5 of 8 Items have a VED class the Analyst confirmed" in error
    assert not (Path(workspace) / "runs").exists()


async def test_an_item_kept_out_of_abc_keeps_its_ved_class_but_has_no_abc_ved_class(
    engine: Engine, tmp_path: Path
) -> None:
    # The Movements run 2025-01-01 to 2025-12-31. NEW-B's first Movement is 2025-12-01, 30
    # days before the latest, under the 91 days of the New Cut-off: it is New, and kept
    # out of ABC, XYZ and FSN, but not out of VED. Rule 1 makes both of ACME's Items Vital.
    workspace = await _hand_made(
        engine, tmp_path,
        "2025-01-01,ACME,OLD-A,RCV,50\n2025-06-01,ACME,OLD-A,PICK,5\n"
        "2025-12-01,ACME,NEW-B,RCV,20\n2025-12-20,ACME,NEW-B,PICK,4\n"
        "2025-12-31,ACME,OLD-A,PICK,5\n",
    )
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER,
        rules=[{**MEDICAL_IS_VITAL, "condition": {"client": "ACME"}}],
    )
    plan = await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-VED"], "reasoning": "Vital Items go in the golden zone.",
        }}},
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    assert "VED" not in plan["lifecycle_classes"]["lifecycle.kept_out_of"]["value"]
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        rows = {row["item_code"]: row for row in csv.DictReader(stream)}
    new = rows["NEW-B"]
    assert (new["lifecycle_class"], new["abc_class"]) == ("New", "")
    assert (new["ved_class"], new["ved_source"], new["ved_rule"]) == ("V", "rule", "1")
    assert new["abc_ved_class"] == ""
    assert (rows["OLD-A"]["abc_ved_class"], rows["OLD-A"]["lifecycle_class"]) == ("AV", "")
    summary = run["class_summary"]
    assert summary["ABC"]["kept_out"] == {"New": 1, "Obsolete": 0}
    assert summary["VED"]["kept_out"] == {"New": 0, "Obsolete": 0}
    assert [(c["class"], c["items"]) for c in summary["VED"]["classes"]] == [
        ("V", 2), ("E", 0), ("D", 0),
    ]
    assert summary["ABC-VED"]["items"] == 1
    assert summary["ABC-VED"]["grid"]["A"]["V"]["items"] == 1


# --- VED under an Override --------------------------------------------------------------------

async def _discovered(engine: Engine, workspace: str) -> None:
    """Confirm the Data Landscape and complete Discovery, every other Interview Topic marked
    not applicable."""
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    for topic in ("objectives", "operating_model", "target_kpis", "preferences"):
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )
    await engine.call("complete_discovery", workspace=workspace)


OVERRIDE = "Slot the Items we know are Vital now; the rest can follow."


async def _overridden(engine: Engine, tmp_path: Path) -> str:
    """VED confirmed for 4 of the 8 Items and applied, with ABC-VED, under the Analyst's
    Override. Rule 1 makes MEDILINK's 3 Medical Items Vital; rules 2 and 3 disagree on
    GLOVES-M (E and D) and neither is narrower; BLEACH-5L's proposal is confirmed, KETTLE's
    awaits Confirmation, and CANDLE and VASE have nothing recorded."""
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_criticality_rules", workspace=workspace, answer=ANSWER, rules=[
            MEDICAL_IS_VITAL,
            {"condition": {"client": "MEDILINK"}, "ved_class": "E",
             "commitment": "Every MEDILINK Item ships within 24 hours."},
            {"condition": {"category": "Consumables"}, "ved_class": "D",
             "commitment": "Consumables carry no service commitment."},
        ],
    )
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS[1:3])
    await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[_confirmation(PROPOSALS[1])],
    )
    await _discovered(engine, workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


async def test_ved_runs_under_an_override_classing_only_the_items_with_a_confirmed_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _overridden(engine, tmp_path)
    feasibility = _ved(await engine.call("check_feasibility", workspace=workspace))

    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace, changes={
            "methods": {"VED": {"override": OVERRIDE}},
            "choices": {"combined_segmentations": {
                "value": ["ABC-XYZ", "ABC-VED"], "reasoning": "Vital Items go in the golden zone.",
            }},
        },
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)

    assert feasibility["verdict"] == "infeasible"
    assert "4 of 8 Items have a VED class the Analyst confirmed" in feasibility["reason"]
    ved = plan["methods"]["VED"]
    assert (ved["included"], ved["override"]["reason"]) == (True, OVERRIDE)
    with (Path(workspace) / "runs" / run["run"] / "classes.csv").open(newline="") as stream:
        rows = {row["item_code"]: row for row in csv.DictReader(stream)}
    classed = {"INSULIN-PEN": "V", "SYRINGE-5ML": "V", "OXYGEN-2L": "V", "BLEACH-5L": "D"}
    assert {item: row["ved_class"] for item, row in rows.items()} == {
        item: classed.get(item, "") for item in HAND_ABC
    }
    for item in ("GLOVES-M", "KETTLE", "CANDLE", "VASE"):
        assert rows[item]["ved_source"] == rows[item]["ved_rule"] == "", item
        assert rows[item]["abc_ved_class"] == "", item
        assert rows[item]["abc_class"] == HAND_ABC[item], item
    assert {item: rows[item]["abc_ved_class"] for item in classed} == {
        item: HAND_ABC[item] + ved_class for item, ved_class in classed.items()
    }
    summary = run["class_summary"]["VED"]
    assert summary["verdict"] == "infeasible"
    assert summary["override"]["reason"] == OVERRIDE
    assert summary["items"] == 4
    assert [(c["class"], c["items"]) for c in summary["classes"]] == [("V", 3), ("E", 0), ("D", 1)]
    assert summary["unclassed"] == {
        "items": 4, "awaiting_confirmation": 1, "conflicting_rules": 1, "nothing_recorded": 2,
    }
    combined = run["class_summary"]["ABC-VED"]
    assert combined["items"] == 4
    assert {
        row: {column: cell["items"] for column, cell in cells.items()}
        for row, cells in combined["grid"].items()
    } == {
        "A": {"V": 2, "E": 0, "D": 0},
        "B": {"V": 0, "E": 0, "D": 1},
        "C": {"V": 1, "E": 0, "D": 0},
    }
    runs = await engine.call("list_segmentation_runs", workspace=workspace)
    assert runs["runs"][-1]["overrides"] == {"VED": OVERRIDE}


async def test_the_override_of_ved_lapses_once_every_item_has_a_confirmed_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _overridden(engine, tmp_path)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"VED": {"override": OVERRIDE}}},
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    await engine.call(
        "confirm_ved_classes", workspace=workspace, confirmations=[
            {"client": "MEDILINK", "item_code": "GLOVES-M", "ved_class": "E"},
            _confirmation(PROPOSALS[2]),
            {"client": "HOMEWARE", "item_code": "CANDLE", "ved_class": "D"},
            {"client": "HOMEWARE", "item_code": "VASE", "ved_class": "D"},
        ],
    )
    run = await engine.call("run_segmentation", workspace=workspace)
    plan = await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-VED"], "reasoning": "Vital Items go in the golden zone.",
        }}},
    )

    ved = run["class_summary"]["VED"]
    assert ved["verdict"] == "feasible"
    assert "override" not in ved
    assert ved["items"] == 8
    assert ved["unclassed"] == {
        "items": 0, "awaiting_confirmation": 0, "conflicting_rules": 0, "nothing_recorded": 0,
    }
    runs = await engine.call("list_segmentation_runs", workspace=workspace)
    assert runs["runs"][-1]["overrides"] == {}
    assert plan["methods"]["VED"]["included"] is True
    assert plan["methods"]["VED"]["verdict"] == "feasible"
    assert "override" not in plan["methods"]["VED"]
