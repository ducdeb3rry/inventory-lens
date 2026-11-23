"""Which runs to execute: never what cannot have changed, only what a change can affect.

The release gate stays "every organization and scenario passed on the code being released"
(`scripts/check_eval_ledger.py`); this module only decides what a worker runs meanwhile.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from headless_eval.config import SENTINELS
from headless_eval.fingerprint import Run

__all__ = ["SENTINELS", "Selection", "select_all", "select_auto"]

_LEDGER = "already passed on this exact fingerprint (ledger)"


@dataclass
class Selection:
    run: list[Run] = field(default_factory=list)
    skipped: list[tuple[Run, str]] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)  # why each selected run runs

    def describe(self) -> str:
        lines = [f"Selected {len(self.run)} run(s):"]
        lines += [f"  run   {r.name}: {self.reasons.get(r.name, '')}" for r in self.run]
        lines += [f"  skip  {r.name}: {why}" for r, why in self.skipped]
        return "\n".join(lines)


def select_auto(runs: Sequence[Run], *, passed: Collection[str], surface_changed: bool,
                own_changed: Collection[str]) -> Selection:
    """`passed` holds the runs with a ledger pass on their current exact fingerprint."""
    chosen = Selection()
    for run in runs:
        if run.name in passed:
            chosen.skipped.append((run, _LEDGER))
        elif run.name in own_changed:
            chosen.run.append(run)
            chosen.reasons[run.name] = "its own files changed"
        elif surface_changed and run.name in SENTINELS:
            chosen.run.append(run)
            chosen.reasons[run.name] = "sentinel; what the model sees changed"
        elif surface_changed:
            chosen.skipped.append((run, "not a sentinel and its own files are unchanged"))
        else:
            chosen.skipped.append((run, "what the model sees and its own files are unchanged "
                                        "from the base (the engine is deterministic; Seam 1 "
                                        "covers it)"))
    return chosen


def select_all(runs: Sequence[Run], *, passed: Collection[str], force: bool) -> Selection:
    chosen = Selection()
    for run in runs:
        if run.name in passed and not force:
            chosen.skipped.append((run, _LEDGER))
        else:
            chosen.run.append(run)
            chosen.reasons[run.name] = "forced" if force else "no ledger pass on its fingerprint"
    return chosen
