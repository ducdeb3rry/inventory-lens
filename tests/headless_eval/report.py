"""The eval report: a score per organization and per criterion, with every failed check."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from headless_eval.grader import (
    ALL_CRITERIA, COMPARE, DATA_UPDATE, LOOK_UP, RESUME, OrganizationScore)
from headless_eval.plugin import Usage


@dataclass(frozen=True)
class RunOutcome:
    """How one organization's conversation ended, beside its score."""

    organization: str
    ended: str  # "plan confirmed", "question answered", "Analyst ended", "turn cap",
    # "time cap" or "error: ..."
    analyst_turns: int
    seconds: float
    transcript: str
    score: OrganizationScore
    plugin_seconds: tuple[float, ...] = ()  # each plugin turn
    analyst_seconds: tuple[float, ...] = ()  # each simulated Analyst call
    usage: Usage = Usage()  # the plugin turns' cost and tokens
    attempt: int = 1  # 2 for the automatic retry of a failed first attempt

    @property
    def label(self) -> str:
        return self.organization if self.attempt == 1 else f"{self.organization} (retry)"


def as_dict(outcomes: Sequence[RunOutcome], settings: dict[str, Any],
            not_started: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "settings": settings,
        "not_started": list(not_started),
        "organizations": [
            {
                "organization": o.organization,
                "attempt": o.attempt,
                "ended": o.ended,
                "analyst_turns": o.analyst_turns,
                "seconds": round(o.seconds, 1),
                "plugin_seconds_per_turn": _stats(o.plugin_seconds),
                "analyst_seconds_per_call": _stats(o.analyst_seconds),
                "usage": o.usage.as_dict(),
                "transcript": o.transcript,
                "dialogs": [answered.as_dict() for answered in o.score.dialogs],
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
        "usage_total": _total(outcomes).as_dict(),
    }


def as_markdown(outcomes: Sequence[RunOutcome], settings: dict[str, Any],
                not_started: Sequence[str] = ()) -> str:
    criteria = _criteria(outcomes)
    header = ["Organization", "Ended", "Turns", "Minutes", "Plugin s/turn", "Analyst s/call",
              "Plugin turns", "Cost (list $)", "Tokens in/out/cache",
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
        cells = [o.label, o.ended, str(o.analyst_turns), f"{o.seconds / 60:.1f}",
                 _brief(o.plugin_seconds), _brief(o.analyst_seconds), *_usage_cells(o.usage),
                 *(_percent(o.score.scores[c]) if c in o.score.scores else "-" for c in criteria),
                 _percent(o.score.overall)]
        lines.append("| " + " | ".join(cells) + " |")
    if len(outcomes) > 1:
        means = [sum(o.score.scores[c] for o in graded) / len(graded) for c in criteria
                 for graded in [[o for o in outcomes if c in o.score.scores]]]
        overall = sum(o.score.overall for o in outcomes) / len(outcomes)
        minutes = sum(o.seconds for o in outcomes) / 60
        total = _total(outcomes)
        lines.append(f"| **Mean** | | | {minutes:.1f} total | | | "
                     + " | ".join(_usage_cells(total)) + " | "
                     + " | ".join(_percent(m) for m in means) + f" | {_percent(overall)} |")
    elif outcomes:
        lines += ["", f"Usage: {_usage_cells(outcomes[0].usage)[0]} plugin turns, "
                  f"{_usage_cells(outcomes[0].usage)[1]} list-price equivalent."]
    if len(outcomes) > 1:
        lines += ["", f"Total usage: {total.plugin_turns} plugin turns, ${total.cost_usd:.2f} "
                  "list-price equivalent."]
    if not_started:
        lines += ["", "Not started (a usage limit was hit; none of these is a failure or in "
                  "the ledger): " + ", ".join(f"`{name}`" for name in not_started)]
    for o in outcomes:
        lines += ["", f"## {o.label}", "", f"Transcript: `{o.transcript}`", "",
                  f"Dialogs answered: {len(o.score.dialogs)}",
                  *(f"- {_first_line(a.dialog.message)} → {a.answer.describe()}"
                    for a in o.score.dialogs), ""]
        failures = o.score.failures
        if not failures:
            lines.append("Every check passed.")
        for check in failures:
            lines.append(f"- FAILED [{_title(check.criterion)}] {check.name}: {check.detail}")
    return "\n".join(lines) + "\n"


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _total(outcomes: Sequence[RunOutcome]) -> Usage:
    return sum((o.usage for o in outcomes), Usage())


def _usage_cells(usage: Usage) -> list[str]:
    return [str(usage.plugin_turns), f"${usage.cost_usd:.2f}",
            f"{usage.input_tokens:,} / {usage.output_tokens:,} / "
            f"{usage.cache_creation_tokens + usage.cache_read_tokens:,}"]


def _criteria(outcomes: Sequence[RunOutcome]) -> tuple[str, ...]:
    """Every criterion graded for some outcome, in report order."""
    graded = {name for o in outcomes for name in o.score.scores}
    return tuple(name for name in ALL_CRITERIA if name in graded)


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
        LOOK_UP: "Look-up",
        COMPARE: "Comparison",
        DATA_UPDATE: "Data Update",
        RESUME: "Resume",
    }[criterion]


def _percent(value: float) -> str:
    return f"{value * 100:.0f}%"
