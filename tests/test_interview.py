from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace, new_session

pytestmark = pytest.mark.anyio

TOPICS = [
    "objectives", "operating_model", "target_kpis", "client_service_commitments", "preferences",
]


def _topics(interview: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {topic["topic"]: topic for topic in interview["topics"]}


def _stored(workspace: str) -> dict[str, Any]:
    data = yaml.safe_load((Path(workspace) / "interview.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


async def test_a_new_workspace_has_every_interview_topic_uncovered(
    engine: Engine, tmp_path: Path
) -> None:
    opened = await engine.call(
        "open_workspace", workspace=str(tmp_path / "inventory-lens"), create=True
    )

    interview = opened["interview"]
    assert [topic["topic"] for topic in interview["topics"]] == TOPICS
    assert {topic["status"] for topic in interview["topics"]} == {"uncovered"}
    assert all(topic["asks_about"] for topic in interview["topics"])
    assert interview["uncovered"] == TOPICS
    assert interview["target_kpis"] == []
    assert opened["discovery_complete"] is False


async def test_recording_an_answer_covers_its_topic_and_keeps_it_in_the_workspace(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    first = await engine.call(
        "record_interview_answer", workspace=workspace, topic="objectives",
        answer="Re-slot the fastest Items into the golden zone.",
    )
    second = await engine.call(
        "record_interview_answer", workspace=workspace, topic="objectives",
        answer="Also cut the time spent on cycle counting.",
    )

    assert _topics(first)["objectives"]["status"] == "covered"
    assert [a["answer"] for a in _topics(second)["objectives"]["answers"]] == [
        "Re-slot the fastest Items into the golden zone.",
        "Also cut the time spent on cycle counting.",
    ]
    assert "objectives" not in second["uncovered"]
    stored = _stored(workspace)["topics"]["objectives"]
    assert stored["status"] == "covered"
    assert [a["answer"] for a in stored["answers"]] == [
        "Re-slot the fastest Items into the golden zone.",
        "Also cut the time spent on cycle counting.",
    ]
    assert all(a["recorded_at"] for a in stored["answers"])


async def test_target_kpis_are_stored_with_their_answer(engine: Engine, tmp_path: Path) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    await engine.call(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity matters most, then inventory accuracy.",
        target_kpis=[{"name": "pick productivity", "target": "120 lines per hour"},
                     {"name": "inventory accuracy"}],
    )
    corrected = await engine.call(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Space utilization matters too.",
        target_kpis=[{"name": "pick productivity", "target": "120 lines per hour"},
                     {"name": "inventory accuracy", "target": "99.5%"},
                     {"name": "space utilization"}],
    )

    expected = [
        {"name": "pick productivity", "target": "120 lines per hour"},
        {"name": "inventory accuracy", "target": "99.5%"},
        {"name": "space utilization", "target": None},
    ]
    assert corrected["target_kpis"] == expected
    assert _topics(corrected)["target_kpis"]["status"] == "covered"
    assert _stored(workspace)["target_kpis"] == expected


async def test_the_target_kpis_topic_needs_at_least_one_target_kpi(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    missing = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.",
    )
    unnamed = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.", target_kpis=[{"name": " "}],
    )
    unknown_key = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.", target_kpis=[{"name": "pick productivity", "weight": 2}],
    )

    assert "at least one Target KPI" in missing
    assert "name" in unnamed
    assert "weight" in unknown_key
    assert not (Path(workspace) / "interview.yaml").exists()


async def test_target_kpis_are_refused_for_any_other_topic(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    error = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="objectives",
        answer="Slotting.", target_kpis=[{"name": "pick productivity"}],
    )

    assert "target_kpis" in error


async def test_an_unknown_topic_or_an_empty_answer_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    unknown = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="budget", answer="Small.",
    )
    empty = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="objectives", answer="  ",
    )

    assert "'budget'" in unknown
    assert all(topic in unknown for topic in TOPICS)
    assert "answer" in empty


async def test_the_analyst_can_mark_a_topic_not_applicable_with_a_reason(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    interview = await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="client_service_commitments",
        status="not_applicable", reason="No Client has service commitments on Items.",
    )
    no_reason = await engine.call_error(
        "set_interview_topic_status", workspace=workspace, topic="preferences",
        status="not_applicable", reason="",
    )

    topic = _topics(interview)["client_service_commitments"]
    assert topic["status"] == "not_applicable"
    assert topic["reason"] == "No Client has service commitments on Items."
    assert "client_service_commitments" not in interview["uncovered"]
    assert "reason" in no_reason
    stored = _stored(workspace)["topics"]["client_service_commitments"]
    assert stored["status"] == "not_applicable"
    assert stored["reason"] == "No Client has service commitments on Items."


async def test_covered_is_set_by_recording_an_answer_not_by_setting_a_status(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    error = await engine.call_error(
        "set_interview_topic_status", workspace=workspace, topic="objectives",
        status="covered", reason="We talked about it.",
    )

    assert "record_interview_answer" in error


async def test_answering_a_topic_marked_not_applicable_covers_it(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="preferences",
        status="not_applicable", reason="No preferences.",
    )

    interview = await engine.call(
        "record_interview_answer", workspace=workspace, topic="preferences",
        answer="Class Items within each Client after all.",
    )

    topic = _topics(interview)["preferences"]
    assert topic["status"] == "covered"
    assert topic["reason"] is None


async def _mapped_workspace(engine: Engine, tmp_path: Path) -> str:
    workspace = await acknowledged_workspace(engine, tmp_path)
    (tmp_path / "moves.csv").write_text(
        "date,client,sku,type,qty\n2025-03-01,ACME,A1,PICK,5\n2025-03-02,BETA,B1,PICK,2\n"
    )
    await engine.call("register_data_source", workspace=workspace, path=str(tmp_path / "moves.csv"))
    await engine.call("validate_field_mapping", workspace=workspace, mapping={"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "pick"},
    }})
    await engine.call("confirm_field_mapping", workspace=workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    return workspace


async def test_a_topic_the_data_answers_can_be_marked_inferred_from_data_once_mapped(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    too_early = await engine.call_error(
        "set_interview_topic_status", workspace=workspace, topic="operating_model",
        status="inferred_from_data", reason="Movements show 2 Clients.",
    )
    workspace = await _mapped_workspace(engine, tmp_path / "mapped")

    interview = await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="operating_model",
        status="inferred_from_data", reason="Movements show 2 Clients.",
    )

    assert "Field Mapping" in too_early
    topic = _topics(interview)["operating_model"]
    assert topic["status"] == "inferred_from_data"
    assert topic["reason"] == "Movements show 2 Clients."
    assert _stored(workspace)["topics"]["operating_model"]["status"] == "inferred_from_data"


async def test_what_the_analyst_wants_can_never_be_inferred_from_data(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_workspace(engine, tmp_path)

    for topic in ("objectives", "target_kpis", "preferences"):
        error = await engine.call_error(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="inferred_from_data", reason="The data shows it.",
        )
        assert "cannot be inferred from data" in error, topic


async def test_discovery_cannot_be_completed_while_any_topic_is_uncovered(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_workspace(engine, tmp_path)
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="objectives", answer="Slotting.",
    )
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="client_service_commitments",
        status="not_applicable", reason="No commitments.",
    )

    error = await engine.call_error("complete_discovery", workspace=workspace)

    assert "operating_model, target_kpis, preferences" in error
    assert "objectives" not in error
    assert "client_service_commitments" not in error
    reopened = await engine.call("open_workspace", workspace=workspace)
    assert reopened["discovery_complete"] is False


async def test_discovery_cannot_be_completed_without_a_confirmed_field_mapping(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    for topic in TOPICS:
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant here.",
        )

    error = await engine.call_error("complete_discovery", workspace=workspace)

    assert "Field Mapping" in error


async def test_discovery_is_completed_once_every_topic_is_covered_inferred_or_not_applicable(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_workspace(engine, tmp_path)
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="objectives", answer="Slotting.",
    )
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="operating_model",
        status="inferred_from_data", reason="Movements show 2 Clients.",
    )
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.", target_kpis=[{"name": "pick productivity"}],
    )
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="client_service_commitments",
        status="not_applicable", reason="No commitments.",
    )
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="preferences",
        answer="Keep the Defaults.",
    )

    completed = await engine.call("complete_discovery", workspace=workspace)

    assert completed["discovery_complete"] is True
    assert completed["completed_at"]
    assert completed["interview"]["uncovered"] == []
    state = yaml.safe_load((Path(workspace) / "workspace.yaml").read_text(encoding="utf-8"))
    assert state["discovery"]["complete"] is True


async def test_interview_progress_is_restored_when_the_workspace_is_reopened_in_a_new_session(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.", target_kpis=[{"name": "pick productivity"}],
    )
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="preferences",
        status="not_applicable", reason="No preferences.",
    )

    async with new_session() as later:
        reopened = await later.call("open_workspace", workspace=workspace)

    assert reopened["created"] is False
    topics = _topics(reopened["interview"])
    assert topics["target_kpis"]["status"] == "covered"
    assert topics["target_kpis"]["answers"][0]["answer"] == "Pick productivity."
    assert topics["preferences"]["status"] == "not_applicable"
    assert reopened["interview"]["target_kpis"] == [{"name": "pick productivity", "target": None}]
    assert reopened["interview"]["uncovered"] == [
        "objectives", "operating_model", "client_service_commitments",
    ]


async def test_the_interview_needs_the_notice_acknowledged(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)

    error = await engine.call_error(
        "record_interview_answer", workspace=workspace, topic="objectives", answer="Slotting.",
    )

    assert "notice" in error


async def test_marking_target_kpis_not_applicable_drops_the_target_kpis_recorded_before(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call(
        "record_interview_answer", workspace=workspace, topic="target_kpis",
        answer="Pick productivity.", target_kpis=[{"name": "pick productivity"}],
    )

    interview = await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="target_kpis",
        status="not_applicable", reason="The Analyst has no Target KPIs after all.",
    )

    assert interview["target_kpis"] == []
    assert _stored(workspace).get("target_kpis", []) == []


async def test_answering_a_topic_clears_what_marking_it_recorded(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call(
        "set_interview_topic_status", workspace=workspace, topic="preferences",
        status="not_applicable", reason="No preferences.",
    )

    await engine.call(
        "record_interview_answer", workspace=workspace, topic="preferences",
        answer="Keep the Defaults.",
    )

    assert set(_stored(workspace)["topics"]["preferences"]) == {"status", "answers"}


async def test_discovery_cannot_be_completed_or_inferred_from_data_that_changed_since_mapping(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _mapped_workspace(engine, tmp_path)
    for topic in TOPICS:
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant here.",
        )
    with (tmp_path / "moves.csv").open("a") as moves:
        moves.write("2025-03-03,ACME,A1,PICK,1\n")

    completing = await engine.call_error("complete_discovery", workspace=workspace)
    inferring = await engine.call_error(
        "set_interview_topic_status", workspace=workspace, topic="operating_model",
        status="inferred_from_data", reason="Movements show 2 Clients.",
    )

    assert "moves changed since the Field Mapping was confirmed" in completing
    assert "moves changed since the Field Mapping was confirmed" in inferring
