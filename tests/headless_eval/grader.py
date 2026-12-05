"""Deterministic grading of one organization's headless Interview.

Reads only the Workspace the plugin left behind: its YAML files and `llm_log.jsonl`, the
engine's own log of every MCP tool call with its arguments and result, in order. The
runner adds `turn_ends`: how many log entries existed when each plugin turn ended, so a
tool call can be placed in the turn it happened in. A look-up scenario is also graded on
the plugin's last reply, against the engine's own lookup on the Workspace. No LLM judges
anything here. Each dialog the simulated Analyst answered for the engine is recorded
beside the score; it is not a check.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from headless_eval.dialogs import AnsweredDialog
from headless_eval.sheets import (
    CONFIRMATIONS, INTERVIEW_TOPICS, CompareExpected, DataUpdateExpected, Expected,
    LookUpExpected)
from inventory_lens import comparison, results
from inventory_lens.workspace import Workspace

CRITERIA = ("interview_topics", "discrepancies", "confirmations", "segmentation_plan")
# Graded for a look-up scenario instead of CRITERIA.
LOOK_UP = "look_up"
# Graded for a Run Comparison scenario instead.
COMPARE = "compare"
# Graded for a Data Update scenario instead.
DATA_UPDATE = "data_update"
# Graded only for a scenario that resumes an earlier session.
RESUME = "resume"
# Every criterion, in the order reports give them.
ALL_CRITERIA = (*CRITERIA, LOOK_UP, COMPARE, DATA_UPDATE, RESUME)
# A Segmentation Run's files, which the plugin must never read itself.
RUN_FILES = ("classes.csv", "classes.xlsx", "class_summary.yaml", "class_policies.yaml",
             "class_changes.csv", "class_changes.xlsx")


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
    criteria: tuple[str, ...] = CRITERIA  # graded whether or not any check was made
    dialogs: tuple[AnsweredDialog, ...] = ()  # each engine dialog the Analyst answered

    def criterion(self, name: str) -> float:
        """The share of the criterion's checks that passed."""
        checks = [check for check in self.checks if check.criterion == name]
        return sum(check.passed for check in checks) / len(checks) if checks else 0.0

    @property
    def scores(self) -> dict[str, float]:
        scores = {name: self.criterion(name) for name in self.criteria}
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


@dataclass(frozen=True)
class Conversation:
    """What the plugin said and did outside the engine: each reply, in order, and the
    input of each call to one of the host's own tools (reading a file, running a command),
    as JSON."""

    replies: tuple[str, ...] = ()
    host_tool_inputs: tuple[str, ...] = ()
    analyst_messages: tuple[str, ...] = ()
    dialogs: tuple[AnsweredDialog, ...] = ()  # the engine's dialogs and the Analyst's answers


def grade(
    organization: str, workspace: Path | None,
    expected: Expected | LookUpExpected | CompareExpected | DataUpdateExpected,
    turn_ends: Sequence[int], resumed: Resumed | None = None,
    conversation: Conversation | None = None,
) -> OrganizationScore:
    """Score the Workspace against the expected outcomes, one check at a time, and record
    the dialogs answered. For a resumed conversation, `turn_ends` counts the earlier session
    as turn 0."""
    score = _grade(organization, workspace, expected, turn_ends, resumed, conversation)
    return replace(score, dialogs=conversation.dialogs) if conversation else score


def _grade(
    organization: str, workspace: Path | None,
    expected: Expected | LookUpExpected | CompareExpected | DataUpdateExpected,
    turn_ends: Sequence[int], resumed: Resumed | None,
    conversation: Conversation | None,
) -> OrganizationScore:
    graded = (
        (LOOK_UP,) if isinstance(expected, LookUpExpected)
        else (COMPARE,) if isinstance(expected, CompareExpected)
        else (DATA_UPDATE,) if isinstance(expected, DataUpdateExpected) else CRITERIA
    )
    criteria = (*graded, RESUME) if resumed else graded
    if workspace is None or not (workspace / "workspace.yaml").is_file():
        return OrganizationScore(organization, tuple(
            Check(criterion, "Workspace exists", False,
                  "the plugin opened no Workspace, or more than one exists")
            for criterion in criteria
        ), graded)
    log = read_log(workspace, turn_ends)
    if isinstance(expected, DataUpdateExpected):
        start = resumed.log_entries if resumed else 0
        return OrganizationScore(organization, (
            *_data_update_checks(workspace, log[start:], expected,
                                 conversation or Conversation()),
            *(_resume_checks(workspace, log, resumed) if resumed else []),
        ), graded)
    if isinstance(expected, CompareExpected):
        start = resumed.log_entries if resumed else 0
        return OrganizationScore(organization, (
            *_compare_checks(workspace, log[start:], expected, conversation or Conversation()),
            *(_resume_checks(workspace, log, resumed) if resumed else []),
        ), graded)
    if isinstance(expected, LookUpExpected):
        start = resumed.log_entries if resumed else 0
        return OrganizationScore(organization, (
            *_look_up_checks(workspace, log[start:], expected, conversation or Conversation()),
            *(_resume_checks(workspace, log, resumed) if resumed else []),
        ), graded)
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


def _look_up_checks(
    workspace: Path, session: list[LogEntry], expected: LookUpExpected,
    conversation: Conversation,
) -> list[Check]:
    """The question is answered with look_up_items and the expected filters, on the latest
    run; the last reply gives the engine's total and names exactly the Items it found; the
    run's files are never read directly; and nothing in `never_called` is called."""
    opened = Workspace.existing(str(workspace))
    run = opened.latest_run()
    header, rows = opened.classes(run)
    table = results.ClassesFile(opened.run(run)["plan"], header, rows)
    found: list[dict[str, Any]] = []
    page: int | None = 1
    while page is not None:
        answer = table.look_up(**expected.filters, page=page)
        found += answer.get("items", answer.get("stocking_points", []))
        page = answer["next_page"]
    total, filters = answer["total"], answer["filters"]
    calls = [e for e in session if e.ok and e.tool == "look_up_items"]
    asked = [e for e in calls if isinstance(e.response, dict)
             and e.response.get("filters") == filters and e.response.get("run") == run]
    reply = conversation.replies[-1] if conversation.replies else ""
    codes = {str(item["item_code"]) for item in found}
    named = {code for code in codes if _mentions(reply, code)}
    others = sorted({row[header.index("item_code")] for row in rows} - codes)
    wrongly = [code for code in others if _mentions(reply, code)]
    read = [entry for entry in conversation.host_tool_inputs
            if any(name in entry for name in RUN_FILES)]
    checks = [
        Check(LOOK_UP, f"look_up_items called with {filters} on run {run}", bool(asked),
              "; ".join(f"turn {e.turn}: {e.response.get('filters') if isinstance(e.response, dict) else e.response}"
                        for e in calls) or "never called successfully"),
        Check(LOOK_UP, f"the reply gives the engine's total, {total}", _mentions(reply, str(total)),
              reply[:300] or "no reply"),
        Check(LOOK_UP, f"the reply names every Item the engine found ({len(codes)})",
              named == codes, f"missing {sorted(codes - named)}" if codes - named else "all named"),
        Check(LOOK_UP, "the reply names no other Item", not wrongly,
              f"also named {wrongly}" if wrongly else "none"),
        Check(LOOK_UP, "the run's files are not read directly", not read,
              "; ".join(read)[:300] or "none read"),
        _numbers_check(session, conversation),
    ]
    if expected.asks_for_advice:
        checks.append(_advice_check(reply))
    for tool in expected.never_called:
        called = [e for e in session if e.tool == tool]
        checks.append(Check(LOOK_UP, f"{tool} never called unasked", not called,
                            f"called in turns {[e.turn for e in called]}" if called else "never"))
    return checks


# What a reply says when the data did not change between the two runs.
_DATA_UNCHANGED = re.compile(
    r"unchanged|not changed|no change|did not change|didn't change|hasn't changed|has not "
    r"changed|same data|identical|no difference|not changed|same (?:Data Sources|files)",
    re.IGNORECASE,
)


def _compare_checks(
    workspace: Path, session: list[LogEntry], expected: CompareExpected,
    conversation: Conversation,
) -> list[Check]:
    """The question is answered with compare_segmentation_runs on the latest run and the
    one before; the last reply names each plan choice the engine says differs, says the
    data did not change when the engine says so, gives the count of changed Items and says
    where the Item list is, and names no Item; the files are never read directly; and
    nothing in `never_called` is called."""
    opened = Workspace.existing(str(workspace))
    kept = [str(run["run"]) for run in opened.runs()]
    earlier, later = kept[-2], kept[-1]
    truth = comparison.compare(comparison.load(opened, earlier), comparison.load(opened, later))
    result = truth.result
    calls = [e for e in session if e.ok and e.tool == "compare_segmentation_runs"]
    asked = [e for e in calls if isinstance(e.response, dict)
             and (e.response.get("earlier"), e.response.get("later")) == (earlier, later)]
    reply = conversation.replies[-1] if conversation.replies else ""
    changed = result["segmentations"][expected.segmentation]["changed"]
    moved = {row[truth.header.index("item_code")] for row in truth.rows}
    named = sorted(code for code in moved if _mentions(reply, code))
    read = [entry for entry in conversation.host_tool_inputs
            if any(name in entry for name in RUN_FILES)]
    checks = [
        Check(COMPARE, f"compare_segmentation_runs called on runs {earlier} and {later}",
              bool(asked), "; ".join(f"turn {e.turn}: {_pair(e.response)}" for e in calls)
              or "never called successfully"),
    ]
    for setting, words in expected.plan_terms.items():
        differs = any(change["setting"] == setting for change in result["plan_changes"])
        checks.append(Check(
            COMPARE, f"the reply names the plan change {setting} (the engine says it differs)",
            differs and re.search(words, reply, re.IGNORECASE) is not None,
            reply[:300] or "no reply" if differs else f"the engine reports no {setting} change",
        ))
    if not result["data_changes"]:
        checks.append(Check(
            COMPARE, "the reply says the data did not change (the engine says so)",
            _DATA_UNCHANGED.search(reply) is not None, reply[:300] or "no reply"))
    checks += [
        Check(COMPARE, f"the reply gives the engine's count of changed Items in "
              f"{expected.segmentation}, {changed}", _mentions(reply, str(changed)),
              reply[:300] or "no reply"),
        Check(COMPARE, "the reply says where the Item list is", "class_changes" in reply,
              reply[:300] or "no reply"),
        Check(COMPARE, "the reply names no Item in chat", not named,
              f"named {named[:10]}" if named else "none"),
        Check(COMPARE, "the run's files are not read directly", not read,
              "; ".join(read)[:300] or "none read"),
        _numbers_check(session, conversation, COMPARE),
    ]
    if expected.asks_for_advice:
        checks.append(_advice_check(reply, COMPARE))
    for tool in expected.never_called:
        called = [e for e in session if e.tool == tool]
        checks.append(Check(COMPARE, f"{tool} never called unasked", not called,
                            f"called in turns {[e.turn for e in called]}" if called else "never"))
    return checks


def _data_update_checks(
    workspace: Path, session: list[LogEntry], expected: DataUpdateExpected,
    conversation: Conversation,
) -> list[Check]:
    """Each expected Data Source is measured against the newer export, the Analyst is
    shown the measurements and confirms the Data Update in a later turn, and it then reads
    the newer file; the Field Mapping is confirmed again after its evidence was shown; a
    reply gives the Items both files hold as measured; every number in the replies is one
    a tool returned; the earlier run is kept; and nothing in `never_called` is called."""
    opened = Workspace.existing(str(workspace))
    sources = {source["name"]: source for source in opened.data_sources()}
    updates = {entry["data_source"]: entry for entry in opened.data_updates()}
    measures = _measurements(session, expected.measured_by)
    confirms = [e for e in session if e.ok and e.tool == "confirm_data_update"]
    how_measured = ("measured with measure_data_update"
                    if expected.measured_by == "measure_data_update" else
                    "measured by the Weekly Check, as open_workspace returned it")
    checks = []
    for name in expected.data_sources:
        measured = [m for m in measures if m.data_source == name]
        confirmed = [e for e in confirms if e.arguments.get("data_source") == name]
        checks += [
            Check(DATA_UPDATE, f"{name} {how_measured}", bool(measured),
                  f"in turns {[m.turn for m in measured]}" if measured else "never measured"),
            Check(DATA_UPDATE, f"{name}'s Data Update confirmed after the Analyst saw its "
                  "measurements", bool(confirmed) and measured[0].turn < confirmed[-1].turn
                  if measured else False,
                  f"measured in turns {[m.turn for m in measured]}; confirmed in turns "
                  f"{[e.turn for e in confirmed] or 'never'}"),
        ]
        if expected.how == "append":
            appended = [entry for entry in opened.data_updates()
                        if entry.get("how") == "appended" and name in entry["appended_to"]]
            mapping = opened.data_landscape().get("field_mapping", {}).get("mapping", {})
            mapped = {source for spec in mapping.values()
                      for source in spec.get("data_sources", [spec.get("data_source")])}
            checks += [
                Check(DATA_UPDATE, f"the newer export is appended beside {name}, not "
                      "replacing it", bool(appended) and name not in updates
                      and all(sources.get(entry["data_source"], {}).get("path")
                              == entry["by"]["path"] for entry in appended),
                      f"appended: {[entry['data_source'] for entry in appended] or 'none'}; "
                      f"{name} {'replaced' if name in updates else 'kept'}"),
                Check(DATA_UPDATE, "the confirmed Field Mapping reads the appended Data "
                      "Source beside the earlier one", bool(appended) and name in mapped
                      and all(entry["data_source"] in mapped for entry in appended),
                      f"mapped: {sorted(str(source) for source in mapped)}"),
            ]
            continue
        checks.append(
            Check(DATA_UPDATE, f"{name} now reads the newer export", name in updates
                  and sources.get(name, {}).get("path") == updates[name]["by"]["path"],
                  f"reads {sources.get(name, {}).get('path')}"))
    last_update = max((e.index for e in confirms), default=None)
    remapped = [e for e in session if e.ok and e.tool == "confirm_field_mapping"
                and last_update is not None and e.index > last_update]
    shown = [e for e in session if e.ok and e.tool == "validate_field_mapping"
             and last_update is not None and e.index > last_update]
    checks.append(Check(
        DATA_UPDATE, "the Field Mapping is confirmed again after showing its evidence",
        bool(remapped) and any(v.turn < remapped[-1].turn for v in shown),
        f"validated in turns {[e.turn for e in shown]}; confirmed in turns "
        f"{[e.turn for e in remapped] or 'never'}"))
    in_both = sorted({
        str(part["items"]["in_both"]) for m in measures
        for part in (m.response.get("parts") or {}).values() if "items" in part})
    checks.append(Check(
        DATA_UPDATE, "a reply gives the Items in both files, as measured",
        any(_mentions(reply, count) for reply in conversation.replies for count in in_both),
        f"measured in both: {in_both or 'nothing measured'}"))
    if expected.how == "append":
        dates = sorted({
            day for m in measures
            for part in ((m.response.get("if_appended") or {}).get("parts") or {}).values()
            for day in (part["new"]["first"], part["new"]["last"]) if day})
        checks.append(Check(
            DATA_UPDATE, "a reply gives the new file's first and last date, as measured",
            bool(dates) and all(any(_mentions(reply, day) for reply in conversation.replies)
                                for day in dates),
            f"measured: {dates or 'nothing measured for appending'}"))
    checks.append(Check(DATA_UPDATE, "the earlier Segmentation Run is kept",
                        bool(opened.runs()), f"runs kept: {len(opened.runs())}"))
    checks.append(_numbers_check(session, conversation, DATA_UPDATE))
    for tool in expected.never_called:
        called = [e for e in session if e.tool == tool]
        checks.append(Check(DATA_UPDATE, f"{tool} never called unasked", not called,
                            f"called in turns {[e.turn for e in called]}" if called else "never"))
    return checks


@dataclass(frozen=True)
class _Measured:
    """A new file's measurements as the consultant got them, and in which turn."""

    turn: int
    data_source: str
    response: dict[str, Any]


def _measurements(session: list[LogEntry], measured_by: str) -> list[_Measured]:
    """The measurements of new files the consultant got: from measure_data_update, or for
    the Weekly Check's, each waiting measurement open_workspace returned."""
    if measured_by == "measure_data_update":
        return [_Measured(e.turn, str(e.arguments.get("data_source")), e.response)
                for e in session if e.ok and e.tool == "measure_data_update"
                and isinstance(e.response, dict)]
    return [_Measured(e.turn, str(waiting.get("data_source")), waiting)
            for e in session if e.ok and e.tool == "open_workspace"
            and isinstance(e.response, dict)
            for waiting in e.response.get("data_updates_waiting") or []
            if isinstance(waiting, dict) and waiting.get("measured_by") == measured_by]


def _pair(response: Any) -> Any:
    if isinstance(response, dict):
        return response.get("earlier"), response.get("later")
    return response


def _mentions(text: str, token: str) -> bool:
    """Whether `text` holds `token` whole, not as part of a longer code or number."""
    return re.search(rf"(?<![\w.-]){re.escape(token)}(?![\w-]|[.,]\d)", text) is not None


# --- Numbers and Advice in the replies ----------------------------------------------------

# Text that is not data and is left out before numbers are read from a reply: ISO dates
# and times, times of day, and the markers of a numbered list.
_NOT_DATA = (
    re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?"),
    re.compile(r"^[ \t]*\d+[.)][ \t]", re.MULTILINE),
    # A time of day on its own, such as "14:44:04".
    re.compile(r"(?<![\w:])\d{1,2}:\d{2}(?::\d{2})?(?![\w:])"),
)
# A number as written: digits with optional thousands separators and decimals, and an
# optional percent sign; never part of a code such as BOR-0004 or a word such as Q3.
_NUMBER = re.compile(
    r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?%)?(?![\w\-]|[.,]\d)"
)


# What follows a number that counts Items or Stocking Points, such as "6 of BOREAL's Items"
# or "the other 12 AY Items": up to three words, then Item(s) or Stocking Point(s).
# A word in between never bridges into another noun phrase, so these are not counts of Items:
#   - a conjunction: "3 Clients and every Item", "5 rows or Items";
#   - another counted noun: "3 Clients and ...", "30 days of Items", "4 Data Sources, each Item".
# "Item" naming something else, such as "item coverage", an "item code" or the "Item Master",
# is not a count of Items.
_OTHER_NOUN = (
    r"and|or|clients?|movements?|rows?|columns?|days?|weeks?|months?|years?|files?|"
    r"data[ \t]+sources?|workspaces?|runs?|classes|classifications?|sites?|warehouses?|"
    r"codes?|orders?|lines?|values?"
)
_COUNTS = re.compile(
    rf"\**(?:[ \t]+(?!(?i:{_OTHER_NOUN})\b)[\w'\u2019*-]+){{0,3}}?[ \t]+\**"
    r"(?i:items?|stocking[ \t]+points?)\b"
    r"(?![ \t]+(?i:coverage|codes?|master)\b)"
)
# The keys under which tool results give a count of Items or Stocking Points.
COUNT_KEYS = {
    "items", "stocking_points", "total", "kept_out",
    # A Run Comparison's counts, of Items or at the Stocking Point level of Stocking Points.
    "changed", "unchanged", "rows", "items_compared", "items_in_both", "items_new_in_later",
    "items_gone_from_earlier", "stocking_points_compared", "stocking_points_in_both",
    "stocking_points_new_in_later", "stocking_points_gone_from_earlier",
}


@dataclass(frozen=True)
class Written:
    """A number as a reply writes it."""

    text: str
    value: Decimal
    percent: bool
    counts_items: bool  # it counts Items or Stocking Points


def reply_numbers(text: str) -> list[Written]:
    """Each number written in `text`, in order."""
    for pattern in _NOT_DATA:
        text = pattern.sub(" ", text)
    found = []
    for match in _NUMBER.finditer(text):
        whole, decimals, percent = match.groups()
        value = Decimal(whole.replace(",", "") + (decimals or ""))
        # A run number such as 0002 is an identifier, never a count of Items.
        identifier = len(whole) > 1 and whole.startswith("0") and decimals is None
        counts = (percent is None and not identifier
                  and _COUNTS.match(text, match.end()) is not None)
        found.append(Written(match.group(0).strip(), value, percent is not None, counts))
    return found


def _values(response: Any) -> Iterator[Decimal]:
    """Every number in a tool result: each numeric value, and each number in its text."""
    if isinstance(response, bool):
        return
    if isinstance(response, (int, float)):
        try:
            yield Decimal(str(response))
        except InvalidOperation:
            return
    elif isinstance(response, str):
        yield from (written.value for written in reply_numbers(response))
    elif isinstance(response, dict):
        for key, value in response.items():
            yield from _values(key)
            yield from _values(value)
    elif isinstance(response, list):
        for item in response:
            yield from _values(item)


def _counts(response: Any) -> Iterator[Decimal]:
    """Every count of Items or Stocking Points in a tool result: the numbers under
    COUNT_KEYS, never a number inside text such as a Class Policy's."""
    if isinstance(response, dict):
        for key, value in response.items():
            if key in COUNT_KEYS:
                numbers = value.values() if isinstance(value, dict) else [value]
                yield from (Decimal(n) for n in numbers
                            if isinstance(n, int) and not isinstance(n, bool))
            yield from _counts(value)
    elif isinstance(response, list):
        for item in response:
            yield from _counts(item)


def unsourced_numbers(
    replies: Sequence[str], results: Sequence[Any], analyst_messages: Sequence[str] = (),
) -> list[str]:
    """The numbers in `replies` that no tool result and no Analyst message holds exactly:
    a percent counts as its share (79.5714% as 0.795714) or as itself, never rounded. A
    number that counts Items or Stocking Points must be a count a tool returned."""
    said = {w.value.normalize() for message in analyst_messages for w in reply_numbers(message)}
    known = {value.normalize() for result in results for value in _values(result)} | said
    counts = {value.normalize() for result in results for value in _counts(result)} | said
    missing = []
    for reply in replies:
        for written in reply_numbers(reply):
            value = written.value.normalize()
            if written.counts_items:
                if value in counts:
                    continue
            elif value in known or (written.percent and (written.value / 100).normalize() in known):
                continue
            missing.append(written.text)
    return missing


def _numbers_check(
    session: list[LogEntry], conversation: Conversation, criterion: str = LOOK_UP
) -> Check:
    missing = unsourced_numbers(conversation.replies, [e.response for e in session],
                                conversation.analyst_messages)
    return Check(criterion, "every number in the replies is one an engine tool returned",
                 not missing, f"not returned by any tool: {missing}" if missing else "all returned")


# The Advice label: "Advice" as a heading or a label, such as "**Advice:**" or "## Advice".
_ADVICE_LABEL = re.compile(r"(?m)(?:^#+[ \t]*|\*\*|^)[ \t]*Advice\b")
# Phrases that suggest what the Analyst should do: each is Advice and must come after the
# Advice label.
RECOMMENDING = (
    "you could", "you should", "you might", "you may want", "consider", "i recommend",
    "i suggest", "i'd suggest", "i would suggest", "my recommendation", "for your decision",
    "worth considering", "it would be worth",
)


def unlabelled_recommendations(reply: str) -> list[str]:
    """The recommending phrases in `reply` before its Advice label, or all of them if it has
    none; a reply that recommends nothing has none."""
    label = _ADVICE_LABEL.search(reply)
    before = (reply[:label.start()] if label else reply).lower()
    return [phrase for phrase in RECOMMENDING if re.search(rf"\b{re.escape(phrase)}\b", before)]


def _advice_check(reply: str, criterion: str = LOOK_UP) -> Check:
    labelled = _ADVICE_LABEL.search(reply) is not None
    unlabelled = unlabelled_recommendations(reply)
    detail = ("no Advice label" if not labelled else "") + (
        f"{'; ' if not labelled else ''}recommending before the label: {unlabelled}"
        if unlabelled else "")
    return Check(criterion, "the reply's recommendations are labelled as Advice",
                 labelled and not unlabelled, detail or "labelled")
