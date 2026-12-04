"""Run the headless Interview eval (Seam 2). Opt-in: it spends real model usage.

    uv run python tests/run_headless_eval.py --org short-history
    uv run python tests/run_headless_eval.py --scenario resume-mid-discovery
    uv run python tests/run_headless_eval.py --auto        # what your change can affect
    uv run python tests/run_headless_eval.py --all         # what has no ledger pass yet

`--auto` (workers should use it) runs only what a change can affect: it skips runs that
already passed on their exact fingerprint (the ledger under tests/headless_eval/ledger/),
and runs the sentinels only when what the model sees changed from `--base` (default
origin/main), plus any organization or scenario whose own folder changed. `--all` covers
every organization and scenario that has no ledger pass yet; `--force` ignores the ledger.
`--org` and `--scenario` always run what they name. A selection is printed before anything
runs (`--dry-run` stops there). A failed run is retried once; both results are reported. Each
pass at 100% is appended to the ledger: commit it.

The plugin runs with this checkout's engine, built as a wheel, not the version published on
PyPI. `--driver` picks how it is driven: `agent-sdk`, through the Claude Agent SDK with the
CLI the SDK bundles, where the simulated Analyst answers the engine's dialogs; or
`claude-p`, headless `claude -p` with the `claude` CLI on PATH, which cannot answer them.

Needs INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN (from `claude setup-token`) and
INVENTORY_LENS_EVAL_GEMINI_API_KEY. Writes the report and each organization's transcript and
Workspace under --out.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from headless_eval import base, fingerprint, ledger, selection, sheets
from headless_eval.agent_sdk import AgentSdk, require_posix
from headless_eval.analyst import SimulatedAnalyst, api_key
from headless_eval.config import ANALYST_MODEL, PLUGIN_MODEL
from headless_eval.fingerprint import Run
from headless_eval.parallel import Say, attempt_folder, evaluate, jobs_argument, print_line
from headless_eval.plugin import PLUGIN_ROOT, PluginError, Usage, default_uv_cache, oauth_token, plugin_from_checkout
from headless_eval.report import RunOutcome, as_dict, as_markdown
from headless_eval.runner import (
    AGENT_SDK, DRIVERS, Caps, make_plugin, prepare_project, run_organization)

DEFAULT_BASE = "origin/main"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--org", action="append", choices=sheets.available(),
                       help="an organization to run; repeat for several")
    which.add_argument("--all", action="store_true",
                       help="every organization and scenario without a ledger pass, one at a "
                            "time")
    parser.add_argument("--auto", action="store_true",
                        help="run what a change from --base can affect; with --org or "
                             "--scenario, those run too")
    parser.add_argument("--base", default=DEFAULT_BASE,
                        help=f"the ref --auto compares with (default {DEFAULT_BASE})")
    parser.add_argument("--force", action="store_true",
                        help="with --all, run every run, ignoring the ledger (--org and --scenario "
                             "already do)")
    parser.add_argument("--jobs", type=jobs_argument, default=1, metavar="N",
                        help="runs to run side by side, 1 to 4 (default 1). The same usage "
                             "in a shorter time: it fills the 5-hour window faster")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the selection and stop, using no credentials or usage")
    parser.add_argument("--ledger", type=Path, default=ledger.LEDGER_DIR,
                        help="the ledger folder passes are recorded in and read from")
    parser.add_argument("--scenario", action="append", default=[],
                        choices=sheets.available(sheets.SCENARIOS_DIR),
                        help="a scenario, such as resuming an earlier session; repeat for "
                             "several, alongside --org or alone")
    parser.add_argument("--driver", choices=DRIVERS, default=AGENT_SDK,
                        help="how the plugin is driven: agent-sdk (the simulated Analyst "
                             "answers the engine's dialogs) or claude-p (default: %(default)s)")
    parser.add_argument("--plugin-model", default=os.environ.get(
        "INVENTORY_LENS_EVAL_PLUGIN_MODEL") or PLUGIN_MODEL)
    parser.add_argument("--analyst-model", default=os.environ.get(
        "INVENTORY_LENS_EVAL_ANALYST_MODEL") or ANALYST_MODEL)
    parser.add_argument("--max-analyst-turns", type=int, default=40,
                        help="Analyst messages per organization before stopping")
    parser.add_argument("--max-agent-turns", type=int, default=40,
                        help="agentic steps the plugin may take within one reply")
    parser.add_argument("--timeout-minutes", type=float, default=90,
                        help="wall-clock cap per organization")
    parser.add_argument("--out", type=Path, default=Path("eval-runs"))
    args = parser.parse_args(argv)
    if not (args.all or args.auto or args.org or args.scenario):
        parser.error("name --auto, --org, --scenario or --all")
    if args.all and args.auto:
        parser.error("--all and --auto are different selections; use one")
    if args.force and args.auto:
        parser.error("--force goes with --all, --org or --scenario")

    root = PLUGIN_ROOT
    named = [Run(name, "organizations") for name in args.org or []] + [
        Run(name, "scenarios") for name in args.scenario]
    exact = {run.name: fingerprint.exact_fingerprint(root, run, args.plugin_model,
                                                     args.analyst_model)
             for run in fingerprint.available_runs(root)}
    chosen = _select(args, root, exact, named)
    print(chosen.describe(), file=sys.stderr, flush=True)
    print(f"Jobs: {args.jobs}", file=sys.stderr, flush=True)
    if args.dry_run or not chosen.run:
        return 0

    if args.driver == AGENT_SDK:
        try:
            require_posix()
        except PluginError as error:
            parser.error(str(error))
    token, key = oauth_token(os.environ), api_key(os.environ)
    uv_cache = default_uv_cache(os.environ)
    caps = Caps(args.max_analyst_turns, args.max_agent_turns, args.timeout_minutes * 60)
    run_dir = args.out.resolve() / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True)
    settings: dict[str, object] = {
        "plugin_model": args.plugin_model, "analyst_model": args.analyst_model,
        "max_analyst_turns": caps.max_analyst_turns, "max_agent_turns": caps.max_agent_turns,
        "timeout_minutes": args.timeout_minutes, "jobs": args.jobs, "driver": args.driver,
    }
    surface = fingerprint.surface_fingerprint(root, fingerprint.read_surface())
    shared: dict[str, Path] = {}

    def build() -> None:
        # Once, before any run: every run shares this wheel and plugin copy read-only.
        shared["plugin"] = plugin_from_checkout(run_dir)

    def attempt(run: Run, number: int, say: Say) -> RunOutcome:
        sheet = sheets.load(run.name, sheets.ORGANIZATIONS_DIR if run.kind == "organizations"
                            else sheets.SCENARIOS_DIR)
        folder = attempt_folder(run_dir, run, number)
        folder.mkdir(parents=True)

        def note(text: str) -> None:
            say(text)
            with (folder / "run.log").open("a", encoding="utf-8") as log:
                log.write(text + "\n")

        project = prepare_project(sheet, folder)
        analyst = SimulatedAnalyst(sheet.text, sheet.opening_message(project / "data"),
                                   args.analyst_model, key)
        plugin = make_plugin(project, folder, args.plugin_model, os.environ, token, uv_cache,
                             caps, shared["plugin"], driver=args.driver,
                             answer_dialog=analyst.answer_dialog)
        note("running" if number == 1 else "running (retry)")
        try:
            outcome = replace(run_organization(sheet, folder, plugin, analyst, caps, project),
                              attempt=number)
        finally:
            if isinstance(plugin, AgentSdk):
                plugin.close()  # the launcher exists only for the run's lifetime
        note(f"{outcome.ended} after {outcome.analyst_turns} Analyst turns, "
             f"overall {outcome.score.overall:.0%}, {outcome.usage.plugin_turns} plugin turns, "
             f"{len(outcome.score.dialogs)} dialogs, ${outcome.usage.cost_usd:.2f}")
        return outcome

    def record(run: Run, outcomes: list[RunOutcome]) -> None:
        final = outcomes[-1]
        usage = sum((o.usage for o in outcomes), Usage())
        ledger.append(args.ledger, ledger.Entry(
            run=run.name, fingerprint=exact[run.name], surface=surface, commit=_commit(root),
            date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            overall=final.score.overall,
            scores={k: round(v, 3) for k, v in final.score.scores.items()},
            usage=usage.as_dict(), retried=len(outcomes) > 1, plugin_model=args.plugin_model,
            analyst_model=args.analyst_model, driver=args.driver))

    started = time.monotonic()
    batch = evaluate(chosen.run, jobs=args.jobs, build=build, attempt=attempt, record=record,
                     say=print_line)
    settings["wall_clock_minutes"] = round((time.monotonic() - started) / 60, 1)
    not_started = [run.name for run in batch.not_started]
    _write_report(run_dir, batch.outcomes, settings, not_started)
    if batch.limit_hit:
        print(f"Stopped: the plugin hit a usage limit. Not started: "
              f"{', '.join(not_started) or 'none'}. Re-run them with --auto.",
              file=sys.stderr, flush=True)
    print((run_dir / "report.md").read_text(encoding="utf-8"))
    print(f"Run folders: {run_dir}", file=sys.stderr, flush=True)
    return 0


def _select(args: argparse.Namespace, root: Path, exact: dict[str, str],
            named: list[Run]) -> selection.Selection:
    available = fingerprint.available_runs(root)
    passed = {run.name for run in available
              if ledger.has_pass(args.ledger, run.name, exact[run.name])}
    if args.all:
        return selection.select_all(available, passed=passed, force=args.force)
    if not args.auto:
        chosen = selection.Selection()
        for run in named:
            chosen.run.append(run)
            chosen.reasons[run.name] = "named on the command line"
        return chosen
    try:
        surface = fingerprint.surface_fingerprint(root, fingerprint.read_surface())
        at_base = base.base_surface(root, args.base)
        changed = base.changed_runs(root, args.base, available)
    except base.BaseError as error:
        print(f"Cannot compare with {args.base}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    chosen = selection.select_auto(available, passed=passed,
                                   surface_changed=surface != at_base, own_changed=changed)
    for run in named:  # named runs run whatever the ledger says
        chosen.skipped = [(r, why) for r, why in chosen.skipped if r.name != run.name]
        if run not in chosen.run:
            chosen.run.append(run)
        chosen.reasons[run.name] = "named on the command line"
    return chosen


def _commit(root: Path) -> str:
    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                              check=False)
        return done.stdout.strip()

    sha = git("rev-parse", "HEAD") or "unknown"
    return f"{sha}+dirty" if git("status", "--porcelain") else sha


def _write_report(run_dir: Path, outcomes: list[RunOutcome], settings: dict[str, object],
                  not_started: list[str]) -> None:
    (run_dir / "report.md").write_text(as_markdown(outcomes, settings, not_started),
                                       encoding="utf-8")
    (run_dir / "report.json").write_text(
        json.dumps(as_dict(outcomes, settings, not_started), indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
