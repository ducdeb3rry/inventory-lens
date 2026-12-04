"""Interview Topics: what the Interview must cover before Discovery can be complete.

The Interview record is kept in the Workspace's interview.yaml and read here as a
`Record`: each Interview Topic's status, answers and reason, the Target KPIs, the
Criticality Rules and VED classes (see `criticality`), and the Discrepancies, which the
`discrepancies` module records. A topic with no entry is uncovered. These functions return
a new record; they never change the one they are given.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from inventory_lens.criticality import Criticality, Rule, without_rules
from inventory_lens.errors import EngineError, required_text

UNCOVERED = "uncovered"
COVERED = "covered"
INFERRED_FROM_DATA = "inferred_from_data"
NOT_APPLICABLE = "not_applicable"

TARGET_KPIS = "target_kpis"
CLIENT_SERVICE_COMMITMENTS = "client_service_commitments"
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
    CLIENT_SERVICE_COMMITMENTS: Topic(
        "Client service commitments",
        "Service commitments to Clients, such as SLAs, that make some Items more critical "
        "than others. They are recorded as Criticality Rules, which shape VED.",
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


# --- the Interview record ------------------------------------------------------------------

@dataclass(frozen=True)
class Answer:
    answer: str
    recorded_at: str


@dataclass(frozen=True)
class TopicEntry:
    status: str  # COVERED, INFERRED_FROM_DATA or NOT_APPLICABLE
    answers: tuple[Answer, ...] = ()
    reason: str | None = None  # why it was marked, for a status other than covered
    marked_at: str | None = None
    confirmed_via: str | None = None  # how the Analyst confirmed an inference from data

    def as_dict(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"status": self.status}
        if self.answers:
            entry["answers"] = [answer.__dict__ for answer in self.answers]
        if self.reason is not None:
            entry["reason"] = self.reason
            entry["marked_at"] = self.marked_at
        if self.confirmed_via is not None:
            entry["confirmed_via"] = self.confirmed_via
        return entry


@dataclass(frozen=True)
class TargetKpi:
    name: str
    target: str | None


@dataclass(frozen=True)
class Record:
    topics: Mapping[str, TopicEntry] = field(default_factory=dict)
    target_kpis: tuple[TargetKpi, ...] = ()
    criticality: Criticality = Criticality()
    discrepancies: tuple[dict[str, Any], ...] = ()  # as the discrepancies module keeps them

    @classmethod
    def read(cls, data: dict[str, Any]) -> Record:
        """The record as interview.yaml holds it."""
        return cls(
            topics={
                str(name): TopicEntry(
                    status=str(entry["status"]),
                    answers=tuple(
                        Answer(str(a["answer"]), str(a["recorded_at"]))
                        for a in entry.get("answers", [])
                    ),
                    reason=entry.get("reason"),
                    marked_at=entry.get("marked_at"),
                    confirmed_via=entry.get("confirmed_via"),
                )
                for name, entry in data.get("topics", {}).items()
            },
            target_kpis=tuple(
                TargetKpi(str(kpi["name"]), kpi.get("target"))
                for kpi in data.get(TARGET_KPIS, [])
            ),
            criticality=Criticality.read(data),
            discrepancies=tuple(dict(d) for d in data.get("discrepancies", [])),
        )

    def as_dict(self) -> dict[str, Any]:
        """The record as interview.yaml keeps it: a section that is empty is left out."""
        data: dict[str, Any] = {}
        if self.topics:
            data["topics"] = {name: entry.as_dict() for name, entry in self.topics.items()}
        if self.target_kpis:
            data[TARGET_KPIS] = [kpi.__dict__ for kpi in self.target_kpis]
        data.update(self.criticality.as_dict())
        if self.discrepancies:
            data["discrepancies"] = [dict(d) for d in self.discrepancies]
        return data

    def status(self, topic: str) -> str:
        entry = self.topics.get(topic)
        return entry.status if entry is not None else UNCOVERED

    def _with_topic(self, topic: str, entry: TopicEntry) -> Record:
        return replace(self, topics={**self.topics, topic: entry})


# --- recording -----------------------------------------------------------------------------

def record_answer(
    record: Record,
    topic: str,
    answer: str,
    target_kpis: list[dict[str, Any]] | None,
    at: str,
) -> Record:
    """Add `answer` to `topic` and mark it covered. The target_kpis topic also takes the
    full list of Target KPIs, which replaces any recorded before."""
    _require_topic(topic)
    answer = required_text(answer, "The answer")
    kpis = None
    if topic == TARGET_KPIS:
        kpis = _target_kpis(target_kpis)
    elif target_kpis is not None:
        raise InterviewError(
            f"Target KPIs belong to the {TARGET_KPIS} topic, not {topic}. Record them with "
            f"topic {TARGET_KPIS!r}."
        )
    updated = _covered(record, topic, answer, at)
    return replace(updated, target_kpis=kpis) if kpis is not None else updated


def record_criticality_rules(
    record: Record, answer: str, rules: tuple[Rule, ...], at: str,
    confirmed_via: str | None = None,
) -> Record:
    """Add `answer` to the client_service_commitments topic, mark it covered, and replace
    the Criticality Rules with `rules`, which capture it, recording when and how the
    Analyst confirmed them."""
    answer = required_text(answer, "The answer")
    updated = _covered(record, CLIENT_SERVICE_COMMITMENTS, answer, at)
    confirmation = ({"confirmed_at": at, "confirmed_via": confirmed_via}
                    if confirmed_via is not None else None)
    return replace(updated, criticality=replace(
        updated.criticality, rules=rules, rules_confirmation=confirmation))


def with_criticality(record: Record, criticality: Criticality) -> Record:
    return replace(record, criticality=criticality)


def _covered(record: Record, topic: str, answer: str, at: str) -> Record:
    entry = record.topics.get(topic)
    answers = entry.answers if entry is not None else ()
    return record._with_topic(topic, TopicEntry(COVERED, (*answers, Answer(answer, at))))


def set_status(
    record: Record,
    topic: str,
    status: str,
    reason: str,
    at: str,
    *,
    require_current_data: Callable[[], object],
    confirmed_via: str | None = None,
) -> Record:
    """Mark `topic` not applicable or inferred from data, with the reason. Inferring from
    data calls `require_current_data`, which refuses unless the data has been mapped and
    is unchanged since. A target_kpis topic marked this way keeps no Target KPIs, and a
    client_service_commitments topic no Criticality Rules."""
    _require_topic(topic)
    if status == COVERED:
        raise InterviewError(
            "A topic is covered by recording the Analyst's answer with record_interview_answer."
        )
    if status not in (NOT_APPLICABLE, INFERRED_FROM_DATA):
        raise InterviewError(
            f"Unknown status {status!r}. Use {NOT_APPLICABLE!r} or {INFERRED_FROM_DATA!r}."
        )
    reason = required_text(reason, "The reason")
    if status == INFERRED_FROM_DATA:
        if not TOPICS[topic].can_be_inferred_from_data:
            raise InterviewError(
                f"{topic} cannot be inferred from data: it is about what the Analyst wants. "
                "Ask the Analyst, or mark it not applicable if they say it does not apply."
            )
        require_current_data()
    entry = record.topics.get(topic)
    answers = entry.answers if entry is not None else ()
    updated = record._with_topic(topic, TopicEntry(status, answers, reason, at, confirmed_via))
    if topic == TARGET_KPIS:
        updated = replace(updated, target_kpis=())
    if topic == CLIENT_SERVICE_COMMITMENTS:
        updated = replace(updated, criticality=without_rules(updated.criticality))
    return updated


def require_complete(record: Record) -> None:
    """Refuse, naming them, while any topic is uncovered."""
    missing = uncovered(record)
    if missing:
        raise InterviewError(
            "Discovery cannot be completed while Interview Topics are uncovered: "
            f"{', '.join(missing)}. Ask the Analyst about each, or mark it not applicable "
            "if they say it does not apply."
        )


def uncovered(record: Record) -> list[str]:
    """The topics, in Interview order, that are neither covered, inferred from data nor
    not applicable."""
    return [topic for topic in TOPICS if record.status(topic) == UNCOVERED]


def progress(record: Record) -> dict[str, Any]:
    """Every topic with what it asks about, its status, answers and reason, plus the
    Target KPIs, the Criticality Rules and the topics still uncovered."""
    topics = []
    for name, topic in TOPICS.items():
        entry = record.topics.get(name)
        topics.append({
            "topic": name,
            "title": topic.title,
            "asks_about": topic.asks_about,
            "can_be_inferred_from_data": topic.can_be_inferred_from_data,
            "status": record.status(name),
            "answers": [answer.__dict__ for answer in entry.answers] if entry else [],
            "reason": entry.reason if entry else None,
        })
    return {
        "topics": topics,
        "target_kpis": [kpi.__dict__ for kpi in record.target_kpis],
        "criticality_rules": [rule.as_dict() for rule in record.criticality.rules],
        "uncovered": uncovered(record),
    }


def _require_topic(topic: str) -> None:
    if topic not in TOPICS:
        raise InterviewError(
            f"Unknown Interview Topic {topic!r}. The topics are: {', '.join(TOPICS)}."
        )


def _target_kpis(given: list[dict[str, Any]] | None) -> tuple[TargetKpi, ...]:
    if not given:
        raise InterviewError(
            f"The {TARGET_KPIS} topic needs at least one Target KPI in target_kpis, each "
            'like {"name": "pick productivity", "target": "120 lines per hour"}. If no '
            "Target KPI matters to the Analyst, mark the topic not applicable instead."
        )
    kpis: list[TargetKpi] = []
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
        if name.strip().casefold() in {kpi.name.casefold() for kpi in kpis}:
            raise InterviewError(f"The Target KPI {name.strip()!r} is given twice.")
        kpis.append(TargetKpi(name.strip(), target.strip() if target else None))
    return tuple(kpis)
