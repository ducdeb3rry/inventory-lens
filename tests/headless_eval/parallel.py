"""Running a selection's runs side by side, `--jobs` at a time.

Each run is independent (its own folders, Claude session and simulated Analyst), so runs
may share only what is read-only or safe to share: the one wheel and plugin copy built
before the first run, and uv's own locked cache. This module decides when runs start and
stop and in what order they are reported; what a run does is the caller's `attempt`.
"""

from __future__ import annotations

import argparse
import sys
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from headless_eval.fingerprint import Run
from headless_eval.grader import OrganizationScore
from headless_eval.limits import USAGE_LIMIT, classify
from headless_eval.report import RunOutcome

MAX_JOBS = 4

Say = Callable[[str], None]


def jobs_argument(text: str) -> int:
    """argparse type for --jobs: a whole number from 1 to MAX_JOBS."""
    try:
        jobs = int(text)
    except ValueError:
        jobs = 0
    if not 1 <= jobs <= MAX_JOBS:
        raise argparse.ArgumentTypeError(f"--jobs must be a whole number from 1 to {MAX_JOBS}")
    return jobs


def attempt_folder(run_dir: Path, run: Run, number: int) -> Path:
    """The folder of one attempt, holding its project, home, temporary files and logs."""
    return run_dir / (run.name if number == 1 else f"{run.name}-retry")


def limit_hit(outcome: RunOutcome) -> bool:
    """Whether the run ended on a usage limit rather than on anything it did."""
    return (outcome.ended.startswith("error: plugin:")
            and classify(outcome.ended) == USAGE_LIMIT)


@dataclass
class Result:
    run: Run
    outcomes: list[RunOutcome]  # the first attempt, then the retry if there was one


@dataclass
class Batch:
    results: list[Result] = field(default_factory=list)  # in selection order
    not_started: list[Run] = field(default_factory=list)  # in selection order

    @property
    def outcomes(self) -> list[RunOutcome]:
        return [outcome for result in self.results for outcome in result.outcomes]

    @property
    def limit_hit(self) -> bool:
        return any(limit_hit(outcome) for outcome in self.outcomes)


def evaluate(
    runs: Sequence[Run], *, jobs: int, build: Callable[[], object],
    attempt: Callable[[Run, int, Say], RunOutcome],
    record: Callable[[Run, list[RunOutcome]], None], say: Say,
) -> Batch:
    """Build what the runs share once, then run each of `runs`, up to `jobs` at a time,
    starting them in order.

    A failed run is retried once, to tell flakiness from a regression. `record` is called
    (one call at a time) for a run that passed, never for one a usage limit cut off. After
    a usage limit no further run starts, and a retry is not attempted; runs already
    running finish. Results come back in the order of `runs`, not of completion."""
    build()
    stop = threading.Event()
    locks = threading.Lock()

    def line(run: Run, text: str) -> None:
        with locks:
            say(f"[{run.name}] {text}")

    def guarded(run: Run, number: int) -> RunOutcome:
        """One attempt; a crash outside the run's own handling is that run's failure, so
        the other runs still finish and the report is still written."""
        try:
            return attempt(run, number, lambda text: line(run, text))
        except Exception as error:
            ended = f"error: harness: {type(error).__name__}: {error}"[:300]
            line(run, ended)
            return RunOutcome(run.name, ended, 0, 0.0, "", OrganizationScore(run.name, ()),
                              attempt=number)

    def work(run: Run) -> Result | None:
        if stop.is_set():
            return None
        outcomes = [guarded(run, 1)]
        if limit_hit(outcomes[0]):
            stop.set()
            line(run, "usage limit reached; no new runs will start")
            return Result(run, outcomes)
        if outcomes[0].score.overall < 1.0 and stop.is_set():
            line(run, "failed; retry skipped because of the usage limit")
            return Result(run, outcomes)
        if outcomes[0].score.overall < 1.0:
            line(run, "failed; retrying once to tell flakiness from a regression")
            outcomes.append(guarded(run, 2))
            line(run, f"first attempt {outcomes[0].score.overall:.0%}, retry "
                      f"{outcomes[1].score.overall:.0%}")
        final = outcomes[-1]
        if limit_hit(final):
            stop.set()
            line(run, "usage limit reached; no new runs will start")
        elif final.score.overall >= 1.0:
            with locks:  # one ledger write at a time
                record(run, outcomes)
            line(run, "passed; recorded in the ledger")
        return Result(run, outcomes)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        finished = list(pool.map(work, runs))
    batch = Batch()
    for run, result in zip(runs, finished, strict=True):
        if result is None:
            batch.not_started.append(run)
        else:
            batch.results.append(result)
    return batch


def print_line(text: str) -> None:
    """One whole line to stderr, so lines from several runs never interleave mid-line."""
    sys.stderr.write(text + "\n")
    sys.stderr.flush()
