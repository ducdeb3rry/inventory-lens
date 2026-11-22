"""The eval report: a score per organization and per criterion, with every failed check."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from headless_eval.grader import CRITERIA, RESUME, OrganizationScore


@dataclass(frozen=True)
class RunOutcome:
    """How one organization's conversation ended, beside its score."""

    organization: str
    ended: str  # "plan confirmed", "Analyst ended", "turn cap", "time cap" or "error: ..."
    analyst_turns: int
    seconds: float
    transcript: str
    score: OrganizationScore
    plugin_seconds: tuple[float, ...] = ()  # each plugin turn
    analyst_seconds: tuple[float, ...] = ()  # each simulated Analyst call


def as_dict(outcomes: Sequence[RunOutcome], settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "settings": settings,
        "organizations": [
            {
                "organization": o.organization,
                "ended": o.ended,
                "analyst_turns": o.analyst_turns,
                "seconds": round(o.seconds, 1),
                "plugin_seconds_per_turn": _stats(o.plugin_seconds),
                "analyst_seconds_per_call": _stats(o.analyst_seconds),
                "transcript": o.transcript,
                "overall": round(o.score.overall, 3),
                "criteria": {name: round(value, 3) for name, value in o.score.scores.items()},
                "checks": [
                    {"criterion": c.criterion, "check": c.name, "passed": c.passed,
                     "detail": c.detail}
                    for c in o.score.checks
                ],
            }
            for o in outcomes
        ],
        "mean": {
            name: round(sum(o.score.scores[name] for o in graded) / len(graded), 3)
            for name in _criteria(outcomes)
            for graded in [[o for o in outcomes if name in o.score.scores]]
        } if outcomes else {},
    }


def as_markdown(outcomes: Sequence[RunOutcome], settings: dict[str, Any]) -> str:
    criteria = _criteria(outcomes)
    header = ["Organization", "Ended", "Turns", "Minutes", "Plugin s/turn", "Analyst s/call",
              *(_title(c) for c in criteria), "Overall"]
    lines = [
        "# Headless Interview eval",
        "",
        *(f"- {key}: `{value}`" for key, value in settings.items()),
        "",
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for o in outcomes:
        cells = [o.organization, o.ended, str(o.analyst_turns), f"{o.seconds / 60:.1f}",
                 _brief(o.plugin_seconds), _brief(o.analyst_seconds),
                 *(_percent(o.score.scores[c]) if c in o.score.scores else "-" for c in criteria),
                 _percent(o.score.overall)]
        lines.append("| " + " | ".join(cells) + " |")
    if len(outcomes) > 1:
        means = [sum(o.score.scores[c] for o in graded) / len(graded) for c in criteria
                 for graded in [[o for o in outcomes if c in o.score.scores]]]
        overall = sum(o.score.overall for o in outcomes) / len(outcomes)
        minutes = sum(o.seconds for o in outcomes) / 60
        lines.append(f"| **Mean** | | | {minutes:.1f} total | | | " + " | ".join(_percent(m) for m in means)
                     + f" | {_percent(overall)} |")
    for o in outcomes:
        lines += ["", f"## {o.organization}", "", f"Transcript: `{o.transcript}`", ""]
        failures = o.score.failures
        if not failures:
            lines.append("Every check passed.")
        for check in failures:
            lines.append(f"- FAILED [{_title(check.criterion)}] {check.name}: {check.detail}")
    return "\n".join(lines) + "\n"


def _criteria(outcomes: Sequence[RunOutcome]) -> tuple[str, ...]:
    """Every criterion, with resuming only when a scenario that resumes was graded."""
    resumed = any(RESUME in o.score.scores for o in outcomes)
    return (*CRITERIA, RESUME) if resumed else CRITERIA


def _stats(values: tuple[float, ...]) -> dict[str, float]:
    if not values:
        return {}
    return {"count": len(values), "mean": round(sum(values) / len(values), 1),
            "max": round(max(values), 1), "total": round(sum(values), 1)}


def _brief(values: tuple[float, ...]) -> str:
    """Mean and max seconds, such as "12 (max 40)"."""
    if not values:
        return "-"
    return f"{sum(values) / len(values):.0f} (max {max(values):.0f})"


def _title(criterion: str) -> str:
    return {
        "interview_topics": "Interview Topics",
        "discrepancies": "Discrepancies",
        "confirmations": "Confirmations",
        "segmentation_plan": "Segmentation Plan",
        RESUME: "Resume",
    }[criterion]


def _percent(value: float) -> str:
    return f"{value * 100:.0f}%"
