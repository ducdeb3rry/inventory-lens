"""Running the headless eval's runs side by side (`--jobs`): isolation, ordering, retrying
transient errors and stopping at a usage limit. Nothing here calls a model."""

import io
from email.message import Message
import json
import subprocess
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

import headless_eval.analyst as analyst_module
import headless_eval.plugin as plugin_module
from headless_eval.analyst import AnalystError, SimulatedAnalyst
from headless_eval.fingerprint import Run
from headless_eval.grader import Check, OrganizationScore
from headless_eval.limits import TRANSIENT, USAGE_LIMIT, classify
from headless_eval.parallel import attempt_folder, evaluate, jobs_argument
from headless_eval.plugin import ClaudeCode, TurnResult, Usage
from headless_eval.report import RunOutcome
from headless_eval import runner
from headless_eval.runner import Caps, make_plugin

CAPS = Caps(max_analyst_turns=1, max_agent_turns=1, timeout_seconds=60)


def _outcome(name: str, overall: float, ended: str = "plan confirmed",
             attempt: int = 1) -> RunOutcome:
    checks = (Check("interview_topics", "check", overall >= 1.0, ""),)
    score = OrganizationScore(name, checks, ("interview_topics",))
    return RunOutcome(name, ended, 1, 1.0, f"{name}/transcript.md", score, usage=Usage(1, 0.1),
                      attempt=attempt)


def test_jobs_are_between_one_and_four() -> None:
    assert [jobs_argument(text) for text in ("1", "2", "4")] == [1, 2, 4]
    for text in ("0", "5", "-1", "many"):
        with pytest.raises(Exception, match="jobs"):
            jobs_argument(text)


def test_each_run_and_retry_gets_its_own_folders(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "bundled_cli", lambda: str(tmp_path / "fake-claude"))
    runs = [Run("alpha", "organizations"), Run("beta", "scenarios")]
    folders = {attempt_folder(tmp_path, run, number) for run in runs for number in (1, 2)}
    assert len(folders) == 4

    shared = tmp_path / "plugin"
    plugins = []
    for folder in sorted(folders):
        folder.mkdir(parents=True)
        project = folder / "project"
        plugins.append(make_plugin(project, folder, "m", {"PATH": "/usr/bin", "TMPDIR": "/tmp"},
                                   "token", "/uv-cache", CAPS, shared))
    assert len({p.home for p in plugins}) == 4
    assert len({p.project_dir for p in plugins}) == 4
    assert len({p.env["TMPDIR"] for p in plugins}) == 4
    assert all(Path(p.env["TMPDIR"]).is_dir() and tmp_path in Path(p.env["TMPDIR"]).parents
               for p in plugins)
    assert {p.plugin_dir for p in plugins} == {shared}  # the one wheel, shared read-only
    assert {p.env["UV_CACHE_DIR"] for p in plugins} == {"/uv-cache"}  # uv locks its cache


def test_the_shared_plugin_is_built_once_whatever_the_jobs() -> None:
    builds: list[int] = []
    runs = [Run(name, "organizations") for name in "abc"]

    batch = evaluate(
        runs, jobs=3, build=lambda: builds.append(1),
        attempt=lambda run, number, say: _outcome(run.name, 1.0),
        record=lambda run, outcomes: None, say=lambda text: None)

    assert builds == [1]
    assert [r.run.name for r in batch.results] == ["a", "b", "c"]


def test_results_keep_the_selection_order_whatever_finishes_first() -> None:
    runs = [Run(name, "organizations") for name in ("slow", "medium", "fast")]
    delays = {"slow": 0.3, "medium": 0.15, "fast": 0.0}
    finished: list[str] = []

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        time.sleep(delays[run.name])
        finished.append(run.name)
        return _outcome(run.name, 1.0)

    batch = evaluate(runs, jobs=3, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: None, say=lambda text: None)

    assert finished == ["fast", "medium", "slow"]
    assert [o.organization for o in batch.outcomes] == ["slow", "medium", "fast"]


def test_a_failed_run_is_retried_once_and_a_pass_on_retry_is_recorded() -> None:
    recorded: list[tuple[str, list[RunOutcome]]] = []

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        return _outcome(run.name, 0.5 if number == 1 else 1.0, attempt=number)

    batch = evaluate([Run("a", "organizations")], jobs=1, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: recorded.append((run.name, outcomes)),
                     say=lambda text: None)

    assert [o.attempt for o in batch.outcomes] == [1, 2]
    assert [(name, len(outcomes)) for name, outcomes in recorded] == [("a", 2)]


def test_two_runs_never_record_into_the_same_ledger_file_at_once() -> None:
    inside = 0
    overlapped = False
    lock = threading.Lock()

    def record(run: Run, outcomes: list[RunOutcome]) -> None:
        nonlocal inside, overlapped
        with lock:
            inside += 1
            overlapped = overlapped or inside > 1
        time.sleep(0.05)
        with lock:
            inside -= 1

    runs = [Run(name, "organizations") for name in "ab"]
    evaluate(runs, jobs=2, build=lambda: None,
             attempt=lambda run, number, say: _outcome(run.name, 1.0),
             record=record, say=lambda text: None)

    assert not overlapped


def test_a_usage_limit_stops_new_runs_and_lists_them_as_not_started() -> None:
    runs = [Run(name, "organizations") for name in ("a", "b", "c", "d")]
    recorded: list[str] = []

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        if run.name == "a":
            return _outcome("a", 0.0, "error: plugin: Claude usage limit reached")
        return _outcome(run.name, 1.0)

    batch = evaluate(runs, jobs=1, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: recorded.append(run.name),
                     say=lambda text: None)

    assert [o.organization for o in batch.outcomes] == ["a"]  # not retried either
    assert [r.name for r in batch.not_started] == ["b", "c", "d"]
    assert batch.limit_hit
    assert recorded == []  # a run cut off by the limit is not a ledger entry or a failure


def test_a_usage_limit_lets_the_running_runs_finish() -> None:
    runs = [Run(name, "organizations") for name in ("a", "b", "c")]
    both_started = threading.Barrier(2)

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        if run.name in ("a", "b"):
            both_started.wait(timeout=5)
        if run.name == "a":
            return _outcome("a", 0.0, "error: plugin: usage limit reached")
        time.sleep(0.2)
        return _outcome(run.name, 1.0)

    batch = evaluate(runs, jobs=2, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: None, say=lambda text: None)

    assert [o.organization for o in batch.outcomes] == ["a", "b"]
    assert batch.outcomes[1].score.overall == 1.0
    assert [r.name for r in batch.not_started] == ["c"]


def test_a_crash_in_one_run_is_that_runs_failure_and_the_others_still_report() -> None:
    runs = [Run(name, "organizations") for name in ("a", "b", "c")]
    recorded: list[str] = []
    lines: list[str] = []

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        if run.name == "b":
            raise RuntimeError("the earlier session's profile_data_source failed")
        return _outcome(run.name, 1.0)

    batch = evaluate(runs, jobs=2, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: recorded.append(run.name), say=lines.append)

    assert [r.run.name for r in batch.results] == ["a", "b", "c"]
    crashed = [o for o in batch.outcomes if o.organization == "b"]
    assert [o.attempt for o in crashed] == [1, 2]  # retried once like any failure
    assert all(o.score.overall == 0.0 and "RuntimeError" in o.ended
               and "profile_data_source" in o.ended for o in crashed)
    assert sorted(recorded) == ["a", "c"]  # never recorded in the ledger
    assert not batch.limit_hit and batch.not_started == []


def test_a_retry_is_not_started_once_a_usage_limit_has_stopped_new_runs() -> None:
    runs = [Run("a", "organizations"), Run("b", "organizations")]
    both_started = threading.Barrier(2)
    attempts: list[tuple[str, int]] = []
    lines: list[str] = []

    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        attempts.append((run.name, number))
        both_started.wait(timeout=5)
        if run.name == "a":
            return _outcome("a", 0.0, "error: plugin: Claude usage limit reached")
        time.sleep(0.2)  # fails on its own, after the limit was hit
        return _outcome("b", 0.5)

    batch = evaluate(runs, jobs=2, build=lambda: None, attempt=attempt,
                     record=lambda run, outcomes: None, say=lines.append)

    assert sorted(attempts) == [("a", 1), ("b", 1)]
    assert [(o.organization, o.attempt) for o in batch.outcomes] == [("a", 1), ("b", 1)]
    assert any(line.startswith("[b]") and "retry skipped" in line and "usage limit" in line
               for line in lines)


def test_progress_lines_carry_the_run_name() -> None:
    lines: list[str] = []
    def attempt(run: Run, number: int, say: Any) -> RunOutcome:
        say("working")
        return _outcome(run.name, 1.0)

    evaluate([Run("alpha", "organizations"), Run("beta", "scenarios")], jobs=2,
             build=lambda: None, attempt=attempt, record=lambda run, outcomes: None,
             say=lines.append)

    assert sorted(line for line in lines if "working" in line) == [
        "[alpha] working", "[beta] working"]


# --- Rate limits ----------------------------------------------------------------------


def test_messages_are_told_apart_as_a_usage_limit_or_a_transient_error() -> None:
    assert classify("Claude AI usage limit reached|1700000000") == USAGE_LIMIT
    assert classify("5-hour limit reached ∙ resets 3pm") == USAGE_LIMIT
    assert classify('API Error: 429 {"type":"rate_limit_error"}') == TRANSIENT
    assert classify("API Error: 529 Overloaded") == TRANSIENT
    assert classify("Gemini returned 503: overloaded") == TRANSIENT
    assert classify("The segmentation plan is confirmed.") is None


def _claude(tmp_path: Path, replies: list[tuple[str, bool]], monkeypatch: pytest.MonkeyPatch,
            sleeps: list[float]) -> tuple[ClaudeCode, list[list[str]]]:
    commands: list[list[str]] = []
    queue = list(replies)

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        text, is_error = queue.pop(0)
        event = {"type": "result", "result": text, "is_error": is_error, "total_cost_usd": 0.1}
        return subprocess.CompletedProcess(command, 0, json.dumps(event) + "\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    monkeypatch.setattr(shutil, "which", lambda *a, **k: "claude")
    return ClaudeCode(project_dir=tmp_path, home=tmp_path, model="m", env={},
                      max_agent_turns=1), commands


def test_a_rate_limit_error_from_claude_backs_off_and_is_retried(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    claude, commands = _claude(tmp_path, [
        ('API Error: 429 {"type":"rate_limit_error"}', True), ("API Error: 529 Overloaded", True),
        ("Hello", False)], monkeypatch, sleeps)

    result = claude.send("hi", timeout=10_000)

    assert (result.reply, result.is_error) == ("Hello", False)
    assert len(commands) == 3
    assert len(sleeps) == 2 and 0 < max(sleeps) <= plugin_module.MAX_BACKOFF_SECONDS
    # The first turn never reached a session, so the retry starts its own.
    assert len({command[command.index("--session-id") + 1] for command in commands}) == 3


def test_each_turn_is_costed_by_its_increase_in_the_sessions_running_total(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    claude, _ = _claude(tmp_path, [("a", False), ("b", False), ("c", False)], monkeypatch, [])
    totals = iter([0.10, 0.25, 0.60])
    def cumulative(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        event = {"type": "result", "result": "ok", "is_error": False,
                 "total_cost_usd": next(totals)}
        return subprocess.CompletedProcess(command, 0, json.dumps(event) + "\n", "")

    monkeypatch.setattr(subprocess, "run", cumulative)
    costs = [claude.send("hi", timeout=10_000).usage.cost_usd for _ in range(3)]

    assert [round(cost, 4) for cost in costs] == [0.10, 0.15, 0.35]


def test_a_turn_without_a_result_leaves_the_sessions_running_total_as_it_was(
        tmp_path: Path) -> None:
    claude = ClaudeCode(project_dir=tmp_path, home=tmp_path, model="m", env={},
                        max_agent_turns=1)
    streams: list[list[dict[str, Any]]] = [
        [{"type": "result", "total_cost_usd": 0.10}], [{"type": "assistant"}],
        [{"type": "result", "total_cost_usd": 0.25}]]

    costs = [claude._costed(TurnResult("", False, stream, "")).usage.cost_usd
             for stream in streams]

    assert [round(cost, 4) for cost in costs] == [0.10, 0.0, 0.15]


def test_a_first_turn_retried_under_a_new_session_does_not_inherit_the_failed_total(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    claude, _ = _claude(tmp_path, [('API Error: 429 rate_limit_error', True), ("ok", False)],
                        monkeypatch, [])
    totals = iter([0.30, 0.20])

    def cumulative(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        total = next(totals)
        event = {"type": "result", "result": "ok" if total == 0.20 else
                 "API Error: 429 rate_limit_error", "is_error": total == 0.30,
                 "total_cost_usd": total}
        return subprocess.CompletedProcess(command, 0, json.dumps(event) + "\n", "")

    monkeypatch.setattr(subprocess, "run", cumulative)

    assert claude.send("hi", timeout=10_000).usage.cost_usd == 0.20


def test_a_rate_limit_that_never_clears_is_returned_as_an_error_after_a_bounded_wait(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    claude, commands = _claude(tmp_path, [("API Error: 429 rate_limit_error", True)] * 10,
                               monkeypatch, sleeps)

    result = claude.send("hi", timeout=10_000)

    assert result.is_error
    assert len(commands) == plugin_module.RETRIES + 1
    assert sum(sleeps) <= plugin_module.MAX_BACKOFF_SECONDS * plugin_module.RETRIES


def test_a_usage_limit_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    claude, commands = _claude(tmp_path, [("Claude AI usage limit reached", True)], monkeypatch,
                               sleeps)

    assert claude.send("hi", timeout=10_000).is_error
    assert len(commands) == 1 and sleeps == []


def test_a_rate_limit_error_from_the_analyst_is_retried_with_a_bounded_delay(
        monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    answers: list[Any] = [urllib.error.HTTPError("u", 429, "Too Many", Message(), io.BytesIO(b"{}")),
               urllib.error.HTTPError("u", 503, "Unavailable", Message(), io.BytesIO(b"{}")),
               {"candidates": [{"content": {"parts": [{"text": "Yes."}]}}]}]

    class Response:
        def __init__(self, data: dict[str, Any]) -> None:
            self.data = data

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(self.data).encode()

    def urlopen(request: object, timeout: float) -> Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    reply = SimulatedAnalyst("sheet", "hello", "model", "key").answer("Any questions?")

    assert reply == "Yes."
    assert len(sleeps) == 2 and max(sleeps) <= analyst_module.MAX_BACKOFF_SECONDS


def test_an_analyst_error_that_is_not_transient_is_not_retried(
        monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    calls: list[int] = []

    def urlopen(request: object, timeout: float) -> None:
        calls.append(1)
        raise urllib.error.HTTPError("u", 400, "Bad", Message(), io.BytesIO(b"{}"))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    with pytest.raises(AnalystError, match="400"):
        SimulatedAnalyst("sheet", "hello", "model", "key").answer("Any questions?")
    assert calls == [1] and sleeps == []
