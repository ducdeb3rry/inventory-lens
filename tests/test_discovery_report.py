"""The Discovery Report, driven through the short-history Synthetic Organization: the
Analyst stated three years of history, the files hold 153 days, and the Analyst resolved
the Discrepancy before confirming the Data Landscape."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import INTERVIEW_TOPICS, Engine, acknowledged_workspace, new_session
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
PURGED = "The WMS purges Movements after five months; the measured 153 days stand."
NARRATIVE = "Five months of picks are enough to rank Items, but not to see a whole season."

DETERMINISTIC = (
    "basis", "data_landscape", "data_quality", "discrepancies", "feasibility",
    "recommended_methods",
)


async def _mapped(engine: Engine, tmp_path: Path) -> str:
    organization = generate("short-history", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    for topic in INTERVIEW_TOPICS:
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )
    return workspace


async def _confirm_and_complete(engine: Engine, workspace: str) -> None:
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)


async def _discovered(engine: Engine, tmp_path: Path) -> str:
    """Discovery completed after the Analyst resolved the history Discrepancy."""
    workspace = await _mapped(engine, tmp_path)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="history_days", statement=THREE_YEARS,
    )
    await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=1, resolution=PURGED,
    )
    await _confirm_and_complete(engine, workspace)
    return workspace


def _sections(report: dict[str, Any], kind: str) -> dict[str, str]:
    return {
        section["section"]: section["markdown"]
        for section in report["sections"] if section["kind"] == kind
    }


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


async def test_the_report_is_written_to_the_workspace_in_markdown(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)

    report = await engine.call("render_discovery_report", workspace=workspace)

    path = Path(report["path"])
    assert path == Path(workspace) / "discovery_report.md"
    assert path.read_text(encoding="utf-8") == report["report"]
    assert report["report"].startswith("# Discovery Report\n")
    assert [s["section"] for s in report["sections"] if s["kind"] == "deterministic"] == list(
        DETERMINISTIC
    )
    for section in report["sections"]:
        assert section["markdown"] in report["report"]


async def test_rendering_twice_gives_identical_deterministic_sections(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    first = await engine.call("render_discovery_report", workspace=workspace)
    await engine.call(
        "record_report_narrative", workspace=workspace, section="feasibility",
        narrative=NARRATIVE,
    )

    second = await engine.call("render_discovery_report", workspace=workspace)
    async with new_session() as later:
        third = await later.call("render_discovery_report", workspace=workspace)

    assert _sections(second, "deterministic") == _sections(first, "deterministic")
    assert third["report"] == second["report"]


async def test_the_report_gives_the_confirmed_data_landscape_and_how_discrepancies_were_resolved(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    feasibility = await engine.call("check_feasibility", workspace=workspace)

    report = _sections(
        await engine.call("render_discovery_report", workspace=workspace), "deterministic"
    )

    assert f"Defaults version: {feasibility['defaults_version']}" in report["basis"]
    landscape = _yaml(Path(workspace) / "data_landscape.yaml")["confirmation"]
    assert landscape["confirmed_at"] in report["data_landscape"]
    assert "| history_days | 153 |" in report["data_landscape"]
    assert "| items | 60 |" in report["data_landscape"]
    assert "| movements | movements | 1,650 |" in report["data_landscape"]
    assert "| movement_date |" in report["data_quality"]
    assert "PICK" in report["data_quality"]
    discrepancies = report["discrepancies"]
    assert THREE_YEARS in discrepancies
    assert "Measured: 153" in discrepancies
    assert PURGED in discrepancies
    assert "Resolved" in discrepancies


async def test_every_methods_feasibility_verdict_and_recommendation_is_listed(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    feasibility = await engine.call("check_feasibility", workspace=workspace)
    plan = await engine.call("draft_segmentation_plan", workspace=workspace)

    report = _sections(
        await engine.call("render_discovery_report", workspace=workspace), "deterministic"
    )

    labels = {"feasible": "Feasible", "feasible_with_caveats": "Feasible with Caveats",
              "infeasible": "Infeasible"}
    for verdict in feasibility["verdicts"]:
        heading = f"### {verdict['method']}: {labels[verdict['verdict']]}"
        assert heading in report["feasibility"], heading
        for requirement in verdict["requirements"]:
            assert requirement["detail"] in report["feasibility"]
        for caveat in verdict["caveats"]:
            assert caveat in report["feasibility"]
    headings = [line for line in report["feasibility"].splitlines() if line.startswith("### ")]
    assert len(headings) == len(feasibility["verdicts"])
    for name, entry in plan["methods"].items():
        assert f"**{name}**" in report["recommended_methods"]
        assert entry["reasoning"] in report["recommended_methods"]
    combined = plan["choices"]["combined_segmentations"]
    for name in combined["value"]:
        assert f"**{name}**" in report["recommended_methods"]
    assert combined["reasoning"] in report["recommended_methods"]


async def test_the_llm_narrative_is_stored_separately_and_rendered_only_in_labelled_sections(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)

    recorded = await engine.call(
        "record_report_narrative", workspace=workspace, section="feasibility",
        narrative=NARRATIVE,
    )
    report = await engine.call("render_discovery_report", workspace=workspace)

    assert recorded["sections"] == ["feasibility"]
    stored = _yaml(Path(workspace) / "discovery_report_narrative.yaml")
    assert stored["narrative"]["feasibility"]["narrative"] == NARRATIVE
    assert all(NARRATIVE not in text for text in _sections(report, "deterministic").values())
    (narrative,) = [s for s in report["sections"] if s["kind"] == "narrative"]
    assert narrative["section"] == "feasibility"
    assert "written by the LLM" in narrative["markdown"].splitlines()[0]
    assert NARRATIVE in narrative["markdown"]
    assert report["report"].count(NARRATIVE) == 1
    feasibility = _sections(report, "deterministic")["feasibility"]
    assert report["report"].index(feasibility) < report["report"].index(narrative["markdown"])


async def test_an_overview_narrative_comes_first_and_a_new_one_replaces_the_old(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    await engine.call(
        "record_report_narrative", workspace=workspace, section="overview",
        narrative="An earlier overview.",
    )

    await engine.call(
        "record_report_narrative", workspace=workspace, section="overview",
        narrative=NARRATIVE,
    )
    report = await engine.call("render_discovery_report", workspace=workspace)

    assert report["sections"][0]["section"] == "overview"
    assert report["sections"][0]["kind"] == "narrative"
    assert "An earlier overview." not in report["report"]
    assert NARRATIVE in report["sections"][0]["markdown"]


async def test_a_narrative_written_before_its_section_changed_is_marked(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    await engine.call(
        "record_report_narrative", workspace=workspace, section="discrepancies",
        narrative=NARRATIVE,
    )
    before = await engine.call("render_discovery_report", workspace=workspace)
    await engine.call(
        "record_discrepancy", workspace=workspace, measure="clients",
        statement="We have 4 Clients.",
    )
    await engine.call(
        "resolve_discrepancy", workspace=workspace, discrepancy=2,
        resolution="The fourth Client has not shipped yet; 3 is right.",
    )
    await _confirm_and_complete(engine, workspace)

    after = await engine.call("render_discovery_report", workspace=workspace)

    def narrative(report: dict[str, Any]) -> str:
        return _sections(report, "narrative")["discrepancies"]

    assert "earlier version" not in narrative(before)
    assert "earlier version" in narrative(after)
    assert NARRATIVE in narrative(after)


async def test_unknown_narrative_sections_and_empty_narratives_are_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)

    unknown = await engine.call_error(
        "record_report_narrative", workspace=workspace, section="advice", narrative=NARRATIVE,
    )
    empty = await engine.call_error(
        "record_report_narrative", workspace=workspace, section="overview", narrative=" ",
    )

    assert "'advice'" in unknown and "feasibility" in unknown
    assert "narrative" in empty.lower()
    assert not (Path(workspace) / "discovery_report_narrative.yaml").exists()


async def test_the_report_is_refused_until_discovery_is_complete(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped(engine, tmp_path)

    rendering = await engine.call_error("render_discovery_report", workspace=workspace)
    narrating = await engine.call_error(
        "record_report_narrative", workspace=workspace, section="overview", narrative=NARRATIVE,
    )

    assert "Discovery is not complete" in rendering
    assert "Discovery is not complete" in narrating
    assert not (Path(workspace) / "discovery_report.md").exists()


async def test_the_report_is_refused_once_the_confirmed_data_landscape_no_longer_holds(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _discovered(engine, tmp_path)
    await engine.call("render_discovery_report", workspace=workspace)
    rendered = (Path(workspace) / "discovery_report.md").read_text(encoding="utf-8")
    with (tmp_path / "data" / "movements.csv").open("a") as movements:
        movements.write("2026-01-05,ACME,ACM-0001,PICK,1,SO-999999,1\n")

    error = await engine.call_error("render_discovery_report", workspace=workspace)

    assert "movements changed" in error
    # The report rendered while the Confirmation held is left as it was, not re-rendered.
    assert (Path(workspace) / "discovery_report.md").read_text(encoding="utf-8") == rendered
