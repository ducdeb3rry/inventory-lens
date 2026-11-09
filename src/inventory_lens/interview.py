"""Interview Topics: what the Interview must cover before Discovery can be complete.

The Interview record is plain data, kept in the Workspace:
{"topics": {<topic>: {"status": ..., "answers": [...], "reason": ...}}, "target_kpis": [...]}.
A topic with no entry is uncovered. These functions return a new record; they never
change the one they are given.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from inventory_lens.errors import EngineError

UNCOVERED = "uncovered"
COVERED = "covered"
INFERRED_FROM_DATA = "inferred_from_data"
NOT_APPLICABLE = "not_applicable"

TARGET_KPIS = "target_kpis"
_TARGET_KPI_KEYS = ("name", "target")


@dataclass(frozen=True)
class Topic:
    title: str
    asks_about: str
    # Only facts about the warehouse can be read from its data; what the Analyst wants
    # can only be asked.
    can_be_inferred_from_data: bool


TOPICS = {
    "objectives": Topic(
        "Objectives",
        "What the Analyst wants segmentation to achieve, such as slotting, cycle counting, "
        "labour or space.",
        False,
    ),
    "operating_model": Topic(
        "Operating model",
        "How the warehouse works: how many Clients it serves, its sites and locations, and "
        "its order profiles.",
        True,
    ),
    TARGET_KPIS: Topic(
        "Target KPIs",
        "The Target KPIs the Analyst cares about, such as pick productivity, inventory "
        "accuracy or space utilization, with any target they have. Target KPIs are captured, "
        "not computed.",
        False,
    ),
    "client_service_commitments": Topic(
        "Client service commitments",
        "Service commitments to Clients, such as SLAs, that make some Items more critical "
        "than others. They shape VED.",
        False,
    ),
    "preferences": Topic(
        "Preferences",
        "How the Analyst prefers Items to be classed, such as the Segmentation Level, the "
        "ABC Basis or the number of classes.",
        False,
    ),
}


class InterviewError(EngineError):
    """An Interview answer or status the engine cannot record, phrased for the Analyst."""


def record_answer(
    record: dict[str, Any],
    topic: str,
    answer: str,
    target_kpis: list[dict[str, Any]] | None,
    at: str,
) -> dict[str, Any]:
    """Add `answer` to `topic` and mark it covered. The target_kpis topic also takes the
    full list of Target KPIs, which replaces any recorded before."""
    _require_topic(topic)
    answer = _required_text(answer, "The answer")
    kpis = None
    if topic == TARGET_KPIS:
        kpis = _target_kpis(target_kpis)
    elif target_kpis is not None:
        raise InterviewError(
            f"Target KPIs belong to the {TARGET_KPIS} topic, not {topic}. Record them with "
            f"topic {TARGET_KPIS!r}."
        )
    updated = copy.deepcopy(record)
    entry = updated.setdefault("topics", {}).setdefault(topic, {})
    entry["status"] = COVERED
    entry.pop("reason", None)
    entry.pop("marked_at", None)
    entry.setdefault("answers", []).append({"answer": answer, "recorded_at": at})
    if kpis is not None:
        updated[TARGET_KPIS] = kpis
    return updated


def set_status(
    record: dict[str, Any],
    topic: str,
    status: str,
    reason: str,
    at: str,
    *,
    require_current_data: Callable[[], object],
) -> dict[str, Any]:
    """Mark `topic` not applicable or inferred from data, with the reason. Inferring from
    data calls `require_current_data`, which refuses unless the data has been mapped and
    is unchanged since. A target_kpis topic marked this way keeps no Target KPIs."""
    _require_topic(topic)
    if status == COVERED:
        raise InterviewError(
            "A topic is covered by recording the Analyst's answer with record_interview_answer."
        )
    if status not in (NOT_APPLICABLE, INFERRED_FROM_DATA):
        raise InterviewError(
            f"Unknown status {status!r}. Use {NOT_APPLICABLE!r} or {INFERRED_FROM_DATA!r}."
        )
    reason = _required_text(reason, "The reason")
    if status == INFERRED_FROM_DATA:
        if not TOPICS[topic].can_be_inferred_from_data:
            raise InterviewError(
                f"{topic} cannot be inferred from data: it is about what the Analyst wants. "
                "Ask the Analyst, or mark it not applicable if they say it does not apply."
            )
        require_current_data()
    updated = copy.deepcopy(record)
    entry = updated.setdefault("topics", {}).setdefault(topic, {})
    entry.update({"status": status, "reason": reason, "marked_at": at})
    if topic == TARGET_KPIS:
        updated.pop(TARGET_KPIS, None)
    return updated


def require_complete(record: dict[str, Any]) -> None:
    """Refuse, naming them, while any topic is uncovered."""
    missing = uncovered(record)
    if missing:
        raise InterviewError(
            "Discovery cannot be completed while Interview Topics are uncovered: "
            f"{', '.join(missing)}. Ask the Analyst about each, or mark it not applicable "
            "if they say it does not apply."
        )


def uncovered(record: dict[str, Any]) -> list[str]:
    """The topics, in Interview order, that are neither covered, inferred from data nor
    not applicable."""
    return [topic for topic in TOPICS if _status(record, topic) == UNCOVERED]


def progress(record: dict[str, Any]) -> dict[str, Any]:
    """Every topic with what it asks about, its status, answers and reason, plus the
    Target KPIs and the topics still uncovered."""
    topics = []
    for name, topic in TOPICS.items():
        entry = record.get("topics", {}).get(name, {})
        topics.append({
            "topic": name,
            "title": topic.title,
            "asks_about": topic.asks_about,
            "can_be_inferred_from_data": topic.can_be_inferred_from_data,
            "status": _status(record, name),
            "answers": list(entry.get("answers", [])),
            "reason": entry.get("reason"),
        })
    return {
        "topics": topics,
        "target_kpis": list(record.get(TARGET_KPIS, [])),
        "uncovered": uncovered(record),
    }


def _status(record: dict[str, Any], topic: str) -> str:
    return str(record.get("topics", {}).get(topic, {}).get("status", UNCOVERED))


def _require_topic(topic: str) -> None:
    if topic not in TOPICS:
        raise InterviewError(
            f"Unknown Interview Topic {topic!r}. The topics are: {', '.join(TOPICS)}."
        )


def _required_text(value: str, what: str) -> str:
    if not value.strip():
        raise InterviewError(f"{what} is empty. Give it in English.")
    return value.strip()


def _target_kpis(given: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not given:
        raise InterviewError(
            f"The {TARGET_KPIS} topic needs at least one Target KPI in target_kpis, each "
            'like {"name": "pick productivity", "target": "120 lines per hour"}. If no '
            "Target KPI matters to the Analyst, mark the topic not applicable instead."
        )
    kpis: list[dict[str, Any]] = []
    for kpi in given:
        unknown = sorted(set(kpi) - set(_TARGET_KPI_KEYS))
        if unknown:
            raise InterviewError(
                f"A Target KPI has unknown keys: {', '.join(unknown)}. Use only "
                f"{' and '.join(_TARGET_KPI_KEYS)}."
            )
        name = kpi.get("name")
        if not isinstance(name, str) or not name.strip():
            raise InterviewError("Every Target KPI needs a name, in English.")
        target = kpi.get("target")
        if target is not None and not isinstance(target, str):
            raise InterviewError(
                f"The target of {name.strip()!r} must be text, such as \"99.5%\"."
            )
        if name.strip().casefold() in {kpi["name"].casefold() for kpi in kpis}:
            raise InterviewError(f"The Target KPI {name.strip()!r} is given twice.")
        kpis.append({"name": name.strip(), "target": target.strip() if target else None})
    return kpis
