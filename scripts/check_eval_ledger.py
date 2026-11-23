#!/usr/bin/env python3
"""Release gate for the headless eval: every organization and scenario must have a ledger
pass for its current exact fingerprint, that is, it passed on the code being released.

Lists what is missing with the command that runs it, and exits 1. The package's own version
is not part of a fingerprint, so a release bump alone never fails this.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from headless_eval import ledger  # noqa: E402
from headless_eval.config import ANALYST_MODEL, PLUGIN_MODEL  # noqa: E402
from headless_eval.fingerprint import available_runs, exact_fingerprint  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--ledger", type=Path, default=None,
                        help="the ledger folder (default: the one under --root)")
    parser.add_argument("--plugin-model", default=PLUGIN_MODEL)
    parser.add_argument("--analyst-model", default=ANALYST_MODEL)
    options = parser.parse_args()
    directory = options.ledger or options.root / "tests" / "headless_eval" / "ledger"

    runs = available_runs(options.root)
    missing = [run.name for run in runs if not ledger.has_pass(
        directory, run.name,
        exact_fingerprint(options.root, run, options.plugin_model, options.analyst_model))]
    if missing:
        print(f"Eval ledger: {len(missing)} of {len(runs)} runs have no pass on the current "
              "code:\n  " + "\n  ".join(missing), file=sys.stderr)
        print("Run only the missing ones (it skips what already passed), then commit the "
              "ledger entries:\n  uv run python tests/run_headless_eval.py --all",
              file=sys.stderr)
        return 1
    print(f"Eval ledger: all {len(runs)} runs passed on the current code.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
