"""Discrepancies and Confirmation of the Data Landscape, driven through the short-history
Synthetic Organization: the Analyst states three years of history, the files hold 153
days (2025-08-01..2025-12-31)."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import INTERVIEW_TOPICS, Engine, acknowledged_workspace
from synthetic import generate

pytestmark = pytest.mark.anyio

MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref", "order_line": "order_line"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}

THREE_YEARS = "The WMS export holds three years of history."


async def _short_history(engine: Engine, tmp_path: Path) -> str:
    organization = generate("short-history", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


async def _interviewed(engine: Engine, workspace: str) -> None:
    for topic in INTERVIEW_TOPICS:
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _abc(feasibility: dict[str, Any]) -> dict[str, Any]:
    (abc,) = [verdict for verdict in feasibility["verdicts"] if verdict["method"] == "ABC"]
    return dict(abc)


async def test_the_data_landscape_summary_gives_what_was_measured(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)

    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    measures = {name: measure["value"] for name, measure in summary["measures"].items()}
    assert measures == {
        "movements": 1650,
        "pick_movements": 1500,
        "earliest_date": "2025-08-01",
        "latest_date": "2025-12-31",
        "history_days": 153,
        "clients": 3,
        "items": 60,
        "unmapped_movements": 0,
        "unreadable_picks": 0,
        # A tidy export: no data issue, and too little history for an Obsolete Item.
        "returns": 0,
        "negative_quantities": 0,
        "outliers": 0,
        "internal_moves": 0,
        "adjustments": 0,
        "new_items": 0,
        "obsolete_items": 0,
        # Every pick has an order reference; the mapping maps no dimensions or prices.
        "picks_with_order_reference": 100,
        "items_with_dimensions": 0,
        "items_with_unit_price": 0,
    }
    assert all(measure["description"] for measure in summary["measures"].values())
    assert summary["parts"]["movements"] == {
        "data_source": "movements",
        "rows": 1650,
        "fields": ["date", "client", "item_code", "movement_type", "quantity", "order_ref",
                   "order_line"],
    }
    assert summary["confirmed"] is False
    assert summary["discrepancies"] == []


async def test_a_discrepancy_records_the_statement_and_the_value_the_engine_measured(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)

    recorded = await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )

    discrepancy = recorded["discrepancy"]
    assert discrepancy["id"] == 1
    assert discrepancy["measure"] == "history_days"
    assert discrepancy["statement"] == THREE_YEARS
    assert discrepancy["measured"] == 153
    assert discrepancy["status"] == "open"
    assert discrepancy["resolution"] is None
    stored = _yaml(Path(workspace) / "interview.yaml")["discrepancies"]
    assert [(d["measure"], d["statement"], d["measured"], d["status"]) for d in stored] == [
        ("history_days", THREE_YEARS, 153, "open"),
    ]


async def test_resolving_a_discrepancy_records_the_resolution(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )

    resolved = await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=1,
        resolution="The Analyst checked: the WMS purges Movements after five months. "
                   "153 days is right.",
    )

    assert resolved["discrepancy"]["status"] == "resolved"
    stored = _yaml(Path(workspace) / "interview.yaml")["discrepancies"][0]
    assert stored["status"] == "resolved"
    assert stored["resolution"].startswith("The Analyst checked")
    assert stored["measured"] == 153
    assert stored["resolved_at"]


async def test_feasibility_uses_the_measured_history_whatever_was_stated(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    before = _abc(await engine.call("check_feasibility", workspace=workspace))
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )
    await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=1,
        resolution="The Analyst still believes three years exist in another system.",
    )

    after = _abc(await engine.call("check_feasibility", workspace=workspace))

    assert after == before
    assert after["measured"]["history_days"] == 153
    (history,) = [r for r in after["requirements"] if r["requirement"] == "history"]
    assert history["status"] == "caveat"
    assert "153 days" in history["detail"]


async def test_unknown_measures_empty_statements_and_unknown_discrepancies_are_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)

    unknown = await engine.call_error(
        "record_discrepancy", workspace=workspace, measure="years", statement=THREE_YEARS,
    )
    empty = await engine.call_error(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=" ",
    )
    missing = await engine.call_error(
        "resolve_discrepancy", workspace=workspace, discrepancy=7, resolution="Checked.",
    )

    assert "'years'" in unknown and "history_days" in unknown
    assert "statement" in empty
    assert "7" in missing


async def test_the_data_landscape_cannot_be_confirmed_while_a_discrepancy_is_open(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )
    await engine.call("summarize_data_landscape", workspace=workspace)

    error = await engine.call_error("confirm_data_landscape", workspace=workspace)

    assert "Discrepancy 1" in error
    assert "history_days" in error
    assert "confirmation" not in _yaml(Path(workspace) / "data_landscape.yaml")


async def test_the_data_landscape_is_confirmed_from_the_summary_the_analyst_saw(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    unseen = await engine.call_error("confirm_data_landscape", workspace=workspace)
    summary = await engine.call("summarize_data_landscape", workspace=workspace)

    confirmed = await engine.call("confirm_data_landscape", workspace=workspace)

    assert "summarize_data_landscape" in unseen
    assert confirmed["confirmed_at"]
    landscape = _yaml(Path(workspace) / "data_landscape.yaml")
    assert landscape["confirmation"]["measures"] == summary["measures"]
    assert landscape["confirmation"]["confirmed_at"] == confirmed["confirmed_at"]
    reopened = await engine.call("open_workspace", workspace=workspace)
    assert reopened["data_landscape_confirmed"] is True
    assert (await engine.call("summarize_data_landscape", workspace=workspace))["confirmed"]


async def test_the_summary_cannot_be_confirmed_after_its_data_changed(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await engine.call("summarize_data_landscape", workspace=workspace)
    with (tmp_path / "data" / "movements.csv").open("a") as movements:
        movements.write("2026-01-05,ACME,ACM-0001,PICK,1,SO-999999,1\n")

    error = await engine.call_error("confirm_data_landscape", workspace=workspace)

    assert "movements changed" in error


async def test_a_new_discrepancy_or_field_mapping_withdraws_the_confirmation_and_completion(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await _interviewed(engine, workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)

    await engine.call(
        "record_discrepancy", workspace=workspace, measure="clients", statement="We have 4 Clients.",
    )
    after_discrepancy = await engine.call("open_workspace", workspace=workspace)
    await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=1,
        resolution="The fourth Client has not shipped yet; 3 is right.",
    )
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    after_mapping = await engine.call("open_workspace", workspace=workspace)

    for state in (after_discrepancy, after_mapping):
        assert state["data_landscape_confirmed"] is False
        assert state["discovery_complete"] is False


async def test_discovery_cannot_be_completed_before_the_data_landscape_is_confirmed(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await _interviewed(engine, workspace)

    error = await engine.call_error("complete_discovery", workspace=workspace)

    assert "Data Landscape" in error


async def test_recommendations_require_a_completed_discovery(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)

    drafting = await engine.call_error("draft_segmentation_plan", workspace=workspace)

    assert "Discovery" in drafting
    assert not (Path(workspace) / "segmentation_plan.yaml").exists()


async def test_the_short_history_organization_goes_from_discrepancy_to_a_plan(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await _interviewed(engine, workspace)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )
    await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=1,
        resolution="The WMS purges Movements after five months; the measured 153 days stand.",
    )
    summary = await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)

    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    assert summary["discrepancies"][0]["status"] == "resolved"
    assert plan["methods"]["ABC"]["included"] is True
    assert plan["methods"]["ABC"]["verdict"] == "feasible_with_caveats"


async def test_a_run_is_refused_once_a_new_discrepancy_withdraws_the_confirmation(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await _interviewed(engine, workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "Discovery is not complete" in error
    assert not (Path(workspace) / "runs").exists()


async def test_reopening_reports_the_confirmation_withdrawn_once_the_data_changed(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _short_history(engine, tmp_path)
    await _interviewed(engine, workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    with (tmp_path / "data" / "movements.csv").open("a") as movements:
        movements.write("2026-01-05,ACME,ACM-0001,PICK,1,SO-999999,1\n")

    reopened = await engine.call("open_workspace", workspace=workspace)

    assert reopened["data_landscape_confirmed"] is False
    assert reopened["discovery_complete"] is False
