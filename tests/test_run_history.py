"""Run history and Stale Plans: listing past Segmentation Runs, and refusing a run on a
Segmentation Plan whose Data Sources changed since it was drafted."""

from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl
import pytest
import yaml

from conftest import Engine, acknowledged_workspace, new_session
from test_segmentation import DEFAULTS_VERSION, HAND_ITEMS, HAND_MOVEMENTS, _hand_made, _mapped

pytestmark = pytest.mark.anyio


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


async def _confirmed_hand_plan(engine: Engine, tmp_path: Path) -> str:
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS, items=HAND_ITEMS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return workspace


def _runs(workspace: str) -> list[str]:
    runs = Path(workspace) / "runs"
    return sorted(path.name for path in runs.iterdir()) if runs.exists() else []


# --- Run history --------------------------------------------------------------------


async def test_no_runs_are_listed_before_the_first_segmentation_run(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)

    listed = await engine.call("list_segmentation_runs", workspace=workspace)

    assert listed == {"runs": []}


async def test_runs_are_listed_with_their_date_plan_summary_and_defaults_version(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    first = await engine.call("run_segmentation", workspace=workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 70, "B": 90}, "reasoning": "The Analyst wants a smaller A class.",
        }}}},
    })
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    second = await engine.call("run_segmentation", workspace=workspace)

    # A later host session sees the same history.
    async with new_session() as later:
        listed = (await later.call("list_segmentation_runs", workspace=workspace))["runs"]

    assert [run["run"] for run in listed] == [first["run"], second["run"]] == ["0001", "0002"]
    for run in listed:
        frozen = _yaml(Path(workspace) / "runs" / run["run"] / "run.yaml")
        assert run["ran_at"] == frozen["ran_at"]
        datetime.fromisoformat(run["ran_at"])
        assert run["defaults_version"] == DEFAULTS_VERSION
        assert run["folder"] == str(Path(workspace).resolve() / "runs" / run["run"])
    assert listed[0]["ran_at"] <= listed[1]["ran_at"]
    # Each run is summarized from the plan it used, not the plan as it is now.
    summaries = [run["plan_summary"] for run in listed]
    assert [s["methods"]["ABC"]["parameters"]["abc.cut_offs"] for s in summaries] == [
        {"A": 80, "B": 95}, {"A": 70, "B": 90},
    ]
    for summary in summaries:
        assert summary["choices"]["segmentation_level"] == "items_warehouse_wide"
        assert summary["choices"]["demand.movement_types"] == ["pick"]
        assert summary["methods"]["ABC"]["included"] is True
        assert summary["methods"]["ABC"]["verdict"] == "feasible"
        assert summary["methods"]["ABC"]["parameters"]["abc.basis"] == "units_picked"
        # A summary gives values only; the reasoning stays in the plan.
        assert "reasoning" not in yaml.safe_dump(summary)


async def test_the_plan_summary_gives_the_verdict_and_the_analysts_override(
    engine: Engine, tmp_path: Path
) -> None:
    # Picks recorded as negative quantities make ABC Infeasible; the Analyst overrides it.
    workspace = await _hand_made(
        engine, tmp_path, "2025-06-01,ACME,A1,PICK,-5\n2025-06-02,ACME,A2,PICK,-3\n"
    )
    await engine.call("draft_segmentation_plan", workspace=workspace)
    drafted = _yaml(Path(workspace) / "segmentation_plan.yaml")
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"included": True, "override": "Negative picks are our returns."}},
    })
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)

    (run,) = (await engine.call("list_segmentation_runs", workspace=workspace))["runs"]

    assert drafted["methods"]["ABC"]["included"] is False
    assert run["plan_summary"]["methods"]["ABC"]["verdict"] == "infeasible"
    assert run["plan_summary"]["methods"]["ABC"]["override"] == "Negative picks are our returns."
    assert run["overrides"] == {"ABC": "Negative picks are our returns."}


# --- Stale Plans --------------------------------------------------------------------


async def _make_stale(tmp_path: Path) -> None:
    """Add a pick to the Movements file behind the hand-made plan, for A6, which has moved
    since 2025-08-01 (a first Movement on 2025-12-31 would make an Item New, and keep it
    out of ABC)."""
    with (tmp_path / "moves.csv").open("a", encoding="utf-8") as stream:
        stream.write("2025-12-31,ACME,A6,PICK,40\n")


async def test_a_run_on_a_stale_plan_is_refused_with_the_reason_and_profiling_offered(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    await engine.call("run_segmentation", workspace=workspace)
    await _make_stale(tmp_path)

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "Stale Plan" in error
    assert "moves changed since the Segmentation Plan was drafted" in error
    assert "items changed" not in error
    assert "profile_data_source" in error
    assert "draft_segmentation_plan" in error
    assert _runs(workspace) == ["0001"]


async def test_staleness_is_by_fingerprint_so_rewriting_the_same_content_is_not_a_change(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    moves = tmp_path / "moves.csv"
    moves.write_bytes(moves.read_bytes())

    run = await engine.call("run_segmentation", workspace=workspace)

    assert run["run"] == "0001"


async def test_a_data_source_whose_file_is_gone_makes_the_plan_stale(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    (tmp_path / "items.csv").unlink()

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "Stale Plan" in error
    assert "items changed since the Segmentation Plan was drafted" in error
    assert _runs(workspace) == []


async def test_a_stale_plan_cannot_be_confirmed_or_changed_either(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _hand_made(engine, tmp_path, HAND_MOVEMENTS, items=HAND_ITEMS)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await _make_stale(tmp_path)

    confirming = await engine.call_error("confirm_segmentation_plan", workspace=workspace)
    changing = await engine.call_error("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.cut_offs": {
            "value": {"A": 70, "B": 90}, "reasoning": "Smaller A class.",
        }}}},
    })

    for error in (confirming, changing):
        assert "Stale Plan" in error
        assert "moves changed since the Segmentation Plan was drafted" in error


async def test_the_refusal_holds_until_profiling_is_done_again_and_a_new_plan_drafted(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    stale_plan = _yaml(Path(workspace) / "segmentation_plan.yaml")
    await _make_stale(tmp_path)

    # Registering and profiling the changed file again does not make the old plan current.
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))
    await engine.call("profile_data_source", workspace=workspace, name="moves")
    still_stale = await engine.call_error("run_segmentation", workspace=workspace)
    # Nor does confirming the Field Mapping and completing Discovery again without a new plan.
    mapping = _yaml(Path(workspace) / "data_landscape.yaml")["field_mapping"]["mapping"]
    await _mapped(engine, workspace, mapping)
    without_new_plan = await engine.call_error("run_segmentation", workspace=workspace)
    # A plan drafted from the fresh round of Profiling runs.
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)

    assert "Stale Plan" in still_stale
    assert "Stale Plan" in without_new_plan
    fresh = _yaml(Path(workspace) / "runs" / run["run"] / "run.yaml")
    assert fresh["data_sources"]["moves"] != stale_plan["data_sources"]["moves"]
    assert fresh["data_sources"]["items"] == stale_plan["data_sources"]["items"]
    assert run["class_summary"]["ABC"]["total_units_picked"] == 140


async def test_open_workspace_reports_a_stale_plan_with_the_changed_data_sources(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    async with new_session() as later:
        before = (await later.call("open_workspace", workspace=workspace))["segmentation_plan"]
    await _make_stale(tmp_path)
    async with new_session() as later:
        after = (await later.call("open_workspace", workspace=workspace))["segmentation_plan"]

    assert before["stale"] is False
    assert before["changed_data_sources"] == []
    assert after["status"] == "confirmed"
    assert after["stale"] is True
    assert after["changed_data_sources"] == ["moves"]


async def test_runs_made_before_the_plan_went_stale_are_still_listed(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _confirmed_hand_plan(engine, tmp_path)
    await engine.call("run_segmentation", workspace=workspace)
    await _make_stale(tmp_path)

    listed = (await engine.call("list_segmentation_runs", workspace=workspace))["runs"]

    assert [run["run"] for run in listed] == ["0001"]


async def test_a_sheet_dropped_from_its_workbook_makes_the_plan_stale(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    book = tmp_path / "book.xlsx"
    workbook = openpyxl.Workbook()
    moves = workbook.active
    assert moves is not None
    moves.title = "moves"
    moves.append(["date", "client", "sku", "type", "qty"])
    for line in HAND_MOVEMENTS.splitlines():
        date, client, sku, kind, qty = line.split(",")
        moves.append([date, client, sku, kind, int(qty)])
    workbook.create_sheet("notes").append(["note"])
    workbook.save(book)
    await engine.call("register_data_source", workspace=workspace, path=str(book))
    await _mapped(engine, workspace, {"movements": {
        "data_source": "book.moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    }})
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    del workbook["moves"]
    workbook.save(book)
    await engine.call("register_data_source", workspace=workspace, path=str(book))

    error = await engine.call_error("run_segmentation", workspace=workspace)
    async with new_session() as later:
        reopened = (await later.call("open_workspace", workspace=workspace))["segmentation_plan"]

    assert "Stale Plan" in error
    assert "book.moves changed since the Segmentation Plan was drafted" in error
    assert reopened["stale"] is True
    assert reopened["changed_data_sources"] == ["book.moves"]
