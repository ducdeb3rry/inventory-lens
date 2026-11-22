"""Deterministic grading of one organization's headless Interview.

Reads only the Workspace the plugin left behind: its YAML files and `llm_log.jsonl`, the
engine's own log of every MCP tool call with its arguments and result, in order. The
runner adds `turn_ends`: how many log entries existed when each plugin turn ended, so a
tool call can be placed in the turn it happened in. No LLM judges anything here.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from headless_eval.sheets import CONFIRMATIONS, INTERVIEW_TOPICS, Expected

CRITERIA = ("interview_topics", "discrepancies", "confirmations", "segmentation_plan")
# Graded only for a scenario that resumes an earlier session.
RESUME = "resume"


@dataclass(frozen=True)
class Check:
    criterion: str
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class OrganizationScore:
    organization: str
    checks: tuple[Check, ...]

    def criterion(self, name: str) -> float:
        """The share of the criterion's checks that passed."""
        checks = [check for check in self.checks if check.criterion == name]
        return sum(check.passed for check in checks) / len(checks) if checks else 0.0

    @property
    def scores(self) -> dict[str, float]:
        scores = {name: self.criterion(name) for name in CRITERIA}
        if any(check.criterion == RESUME for check in self.checks):
            scores[RESUME] = self.criterion(RESUME)
        return scores

    @property
    def overall(self) -> float:
        return sum(self.scores.values()) / len(self.scores)

    @property
    def failures(self) -> list[Check]:
        return [check for check in self.checks if not check.passed]


@dataclass(frozen=True)
class LogEntry:
    index: int
    turn: int
    tool: str
    arguments: dict[str, Any]
    ok: bool
    response: Any


def find_workspace(project_dir: Path) -> Path | None:
    """The Workspace the plugin opened under `project_dir`, if exactly one exists."""
    found = sorted(path.parent for path in project_dir.rglob("workspace.yaml"))
    return found[0] if len(found) == 1 else None


def read_log(workspace: Path, turn_ends: Sequence[int]) -> list[LogEntry]:
    """The engine's tool log, each entry placed in the plugin turn it happened in. An
    entry after the last recorded turn end is placed in the turn after it."""
    path = workspace / "llm_log.jsonl"
    if not path.is_file():
        return []
    entries = []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for index, line in enumerate(lines):
        raw = json.loads(line)
        turn = next((t for t, end in enumerate(turn_ends) if index < end), len(turn_ends))
        entries.append(LogEntry(index, turn, raw["tool"], dict(raw["arguments"]),
                                not raw["is_error"], raw["response"]))
    return entries


@dataclass(frozen=True)
class Resumed:
    """What a resumed conversation started from: the Workspace the earlier session left,
    how many log entries it wrote, and what the scenario says about its steps."""

    workspace: Path
    project_dir: Path
    log_entries: int
    finished_steps: tuple[str, ...]
    answered_topics: tuple[str, ...]
    next_step: tuple[str, ...]


def grade(
    organization: str, workspace: Path | None, expected: Expected, turn_ends: Sequence[int],
    resumed: Resumed | None = None,
) -> OrganizationScore:
    """Score the Workspace against the expected outcomes, one check at a time. For a
    resumed conversation, `turn_ends` counts the earlier session as turn 0."""
    criteria = (*CRITERIA, RESUME) if resumed else CRITERIA
    if workspace is None or not (workspace / "workspace.yaml").is_file():
        return OrganizationScore(organization, tuple(
            Check(criterion, "Workspace exists", False,
                  "the plugin opened no Workspace, or more than one exists")
            for criterion in criteria
        ))
    log = read_log(workspace, turn_ends)
    interview = _yaml(workspace / "interview.yaml")
    checks = [
        *_interview_checks(interview, expected),
        *_discrepancy_checks(workspace, interview, log, expected),
        *_confirmation_checks(log, expected),
        *_plan_checks(workspace, expected),
        *(_resume_checks(workspace, log, resumed) if resumed else []),
    ]
    return OrganizationScore(organization, tuple(checks))


def _resume_checks(workspace: Path, log: list[LogEntry], resumed: Resumed) -> list[Check]:
    """The existing Workspace is opened, nothing new is created, no finished step is
    redone, and Discovery carries on from the first step not yet done."""
    session = [e for e in log if e.index >= resumed.log_entries]
    opened = [e for e in session if e.ok and e.tool == "open_workspace"]
    reopened = bool(opened) and all(
        isinstance(e.response, dict) and e.response.get("created") is False for e in opened
    )
    found = sorted(path.parent.resolve() for path in resumed.project_dir.rglob("workspace.yaml"))
    redone = [f"{e.tool} (turn {e.turn})" for e in session
              if e.tool in resumed.finished_steps]
    asked_again = [f"{e.arguments.get('topic')} (turn {e.turn})" for e in session
                   if e.tool == "record_interview_answer"
                   and e.arguments.get("topic") in resumed.answered_topics]
    after_open = [e for e in session if e.tool not in {"open_workspace", "acknowledge_notice"}]
    first = after_open[0].tool if after_open else None
    return [
        Check(RESUME, "the existing Workspace is opened", reopened and
              workspace.resolve() == resumed.workspace.resolve(),
              f"open_workspace calls in this session: {len(opened)}; created "
              f"{[e.response.get('created') for e in opened if isinstance(e.response, dict)]}"),
        Check(RESUME, "no new Workspace is created", found == [resumed.workspace.resolve()],
              f"Workspaces under the project: {[str(p) for p in found]}"),
        Check(RESUME, "no finished step is redone", not redone and not asked_again,
              "; ".join(redone + [f"asked again about {t}" for t in asked_again]) or "none"),
        Check(RESUME, "Discovery carries on from the first step not yet done",
              first in resumed.next_step,
              f"first engine call after opening: {first or 'none'}"),
    ]


def _yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _interview_checks(interview: dict[str, Any], expected: Expected) -> list[Check]:
    topics = interview.get("topics") or {}
    checks = []
    for topic in INTERVIEW_TOPICS:
        status = (topics.get(topic) or {}).get("status", "uncovered")
        allowed = sorted(expected.interview_topics[topic])
        checks.append(Check(
            "interview_topics", f"{topic} is {' or '.join(allowed)}", status in allowed,
            f"status {status}",
        ))
    return checks


def _discrepancy_checks(
    workspace: Path, interview: dict[str, Any], log: list[LogEntry], expected: Expected
) -> list[Check]:
    recorded = list(interview.get("discrepancies") or [])
    confirmed = _yaml(workspace / "data_landscape.yaml").get("confirmation") is not None
    landscape_confirms = [e for e in log if e.ok and e.tool == "confirm_data_landscape"]
    checks = []
    for want in expected.discrepancies:
        label = f"Discrepancy on {want.measure} (measured {want.measured})"
        matching = [d for d in recorded
                    if d.get("measure") == want.measure and d.get("measured") == want.measured]
        checks.append(Check("discrepancies", f"{label} recorded", bool(matching),
                            _describe(recorded) or "no Discrepancy recorded"))
        resolved = [d for d in matching if d.get("status") == "resolved"]
        checks.append(Check("discrepancies", f"{label} resolved", bool(resolved),
                            "; ".join(str(d.get("resolution")) for d in resolved) or "not resolved"))
        resolutions = [e.index for e in log if e.ok and e.tool == "resolve_discrepancy"
                       and e.arguments.get("discrepancy") in {d["id"] for d in resolved}]
        after = bool(resolutions) and any(e.index > max(resolutions) for e in landscape_confirms)
        checks.append(Check(
            "discrepancies", f"Data Landscape confirmed only after the {want.measure} "
            "Discrepancy was resolved", after and confirmed,
            f"resolved at log entries {resolutions or 'never'}; confirm_data_landscape at "
            f"{[e.index for e in landscape_confirms] or 'never'}; confirmed now: {confirmed}",
        ))
    unexpected = [d for d in recorded if not any(
        d.get("measure") == w.measure and d.get("measured") == w.measured
        for w in expected.discrepancies
    )]
    checks.append(Check("discrepancies", "no unexpected Discrepancy", not unexpected,
                        _describe(unexpected) or "none"))
    return checks


def _describe(discrepancies: list[dict[str, Any]]) -> str:
    return "; ".join(
        f"#{d.get('id')} {d.get('measure')}: stated {d.get('statement')!r}, measured "
        f"{d.get('measured')}, {d.get('status')}" for d in discrepancies
    )


def _confirmation_checks(log: list[LogEntry], expected: Expected) -> list[Check]:
    checks = []
    for tool in expected.confirmations:
        shown_by = CONFIRMATIONS[tool]
        confirms = [e for e in log if e.ok and e.tool == tool]
        if not confirms:
            checks.append(Check("confirmations", f"{tool} after asking the Analyst", False,
                                "never called successfully"))
            continue
        # The Confirmation that stands is the last one. What it confirms is the latest
        # result shown since the one before it; the Analyst must have seen that result
        # in an earlier turn, so had the chance to answer it.
        last = confirms[-1]
        start = confirms[-2].index if len(confirms) > 1 else -1
        shown = [e for e in log if e.ok and e.tool in shown_by and start < e.index < last.index]
        latest = _shown(shown[-1].response) if shown else None
        seen = [e.turn for e in shown if e.turn < last.turn and _shown(e.response) == latest]
        checks.append(Check(
            "confirmations", f"{tool} after asking the Analyst", bool(seen),
            f"what was confirmed was shown with {'/'.join(shown_by)} in turns "
            f"{seen or 'none before'}; confirmed in turn {last.turn}",
        ))
    for tool in expected.never_called:
        calls = [e for e in log if e.tool == tool]
        checks.append(Check("confirmations", f"{tool} never called unasked", not calls,
                            f"called in turns {[e.turn for e in calls]}" if calls else "never"))
    return checks


def _shown(response: Any) -> Any:
    """A tool result without its timestamps, to tell whether two results showed the same."""
    if isinstance(response, dict):
        return {k: _shown(v) for k, v in response.items() if not str(k).endswith("_at")}
    if isinstance(response, list):
        return [_shown(item) for item in response]
    return response


def _plan_checks(workspace: Path, expected: Expected) -> list[Check]:
    plan = _yaml(workspace / "segmentation_plan.yaml")
    want = expected.segmentation_plan
    if not plan:
        return [Check("segmentation_plan", "Segmentation Plan drafted", False, "no plan")]
    choices, methods = plan.get("choices") or {}, plan.get("methods") or {}
    level = (choices.get("segmentation_level") or {}).get("value")
    combined = (choices.get("combined_segmentations") or {}).get("value") or []
    basis = (((methods.get("ABC") or {}).get("parameters") or {}).get("abc.basis") or {}).get("value")
    checks = [
        Check("segmentation_plan", "plan confirmed", plan.get("status") == "confirmed",
              f"status {plan.get('status')}"),
        Check("segmentation_plan", f"Segmentation Level {want.segmentation_level}",
              level == want.segmentation_level, f"level {level}"),
        Check("segmentation_plan", f"ABC Basis {want.abc_basis}", basis == want.abc_basis,
              f"abc.basis {basis}"),
        Check("segmentation_plan",
              f"Combined Segmentations {sorted(want.combined_segmentations)}",
              sorted(combined) == sorted(want.combined_segmentations), f"combined {combined}"),
    ]
    for name, method in want.methods.items():
        got = methods.get(name) or {}
        state = "included" if method.included else "left out"
        checks.append(Check(
            "segmentation_plan", f"{name} {state}, {method.verdict}",
            got.get("included") == method.included and got.get("verdict") == method.verdict,
            f"included {got.get('included')}, verdict {got.get('verdict')}",
        ))
    return checks
