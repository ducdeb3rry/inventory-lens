"""Run the headless Interview eval (Seam 2). Opt-in: it spends real model usage.

    uv run python tests/run_headless_eval.py --org short-history
    uv run python tests/run_headless_eval.py --scenario resume-mid-discovery
    uv run python tests/run_headless_eval.py --all

`--all` runs every organization and every scenario. The plugin runs with this checkout's
engine, built as a wheel, not the version published on PyPI.

Needs INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN (from `claude setup-token`) and
INVENTORY_LENS_EVAL_GEMINI_API_KEY, and the `claude` CLI on PATH. Writes the report and
each organization's transcript and Workspace under --out.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from headless_eval import sheets
from headless_eval.analyst import SimulatedAnalyst, api_key
from headless_eval.plugin import default_uv_cache, oauth_token, plugin_from_checkout
from headless_eval.report import RunOutcome, as_dict, as_markdown
from headless_eval.runner import Caps, make_plugin, prepare_project, run_organization

# Pinned models. Each supported host and model combination must pass this eval
# (ADR-0002): run it again with --plugin-model for another one.
PLUGIN_MODEL = "claude-sonnet-5-5"
# The Analyst only role-plays from its Persona Sheet; the lite model answers in seconds.
ANALYST_MODEL = "gemini-3.5-flash-lite"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--org", action="append", choices=sheets.available(),
                       help="an organization to run; repeat for several")
    which.add_argument("--all", action="store_true",
                       help="every organization and scenario, one at a time")
    parser.add_argument("--scenario", action="append", default=[],
                        choices=sheets.available(sheets.SCENARIOS_DIR),
                        help="a scenario, such as resuming an earlier session; repeat for "
                             "several, alongside --org or alone")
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
    if not (args.all or args.org or args.scenario):
        parser.error("name --org, --scenario or --all")

    token, key = oauth_token(os.environ), api_key(os.environ)
    uv_cache = default_uv_cache(os.environ)
    caps = Caps(args.max_analyst_turns, args.max_agent_turns, args.timeout_minutes * 60)
    if args.all:
        runs = [(name, sheets.ORGANIZATIONS_DIR) for name in sheets.available()] + [
            (name, sheets.SCENARIOS_DIR) for name in sheets.available(sheets.SCENARIOS_DIR)]
    else:
        runs = [(name, sheets.ORGANIZATIONS_DIR) for name in args.org or []] + [
            (name, sheets.SCENARIOS_DIR) for name in args.scenario]
    run_dir = args.out.resolve() / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True)
    plugin_dir = plugin_from_checkout(run_dir)
    settings = {
        "plugin_model": args.plugin_model, "analyst_model": args.analyst_model,
        "max_analyst_turns": caps.max_analyst_turns, "max_agent_turns": caps.max_agent_turns,
        "timeout_minutes": args.timeout_minutes,
    }

    outcomes: list[RunOutcome] = []
    for organization, directory in runs:
        sheet = sheets.load(organization, directory)
        folder = run_dir / organization
        folder.mkdir(parents=True)
        project = prepare_project(sheet, folder)
        plugin = make_plugin(project, folder, args.plugin_model, os.environ, token, uv_cache,
                             caps, plugin_dir)
        analyst = SimulatedAnalyst(sheet.text, sheet.opening_message(project / "data"),
                                   args.analyst_model, key)
        print(f"{organization}: running", file=sys.stderr, flush=True)
        outcome = run_organization(sheet, folder, plugin, analyst, caps, project)
        outcomes.append(outcome)
        print(f"{organization}: {outcome.ended} after {outcome.analyst_turns} Analyst turns, "
              f"overall {outcome.score.overall:.0%}", file=sys.stderr, flush=True)
        _write_report(run_dir, outcomes, settings)
        if outcome.ended.startswith("error: plugin:") and "limit" in outcome.ended:
            print("Stopping: the plugin hit a usage limit. Re-run the rest with --org.",
                  file=sys.stderr, flush=True)
            break

    print((run_dir / "report.md").read_text(encoding="utf-8"))
    return 0


def _write_report(run_dir: Path, outcomes: list[RunOutcome], settings: dict[str, object]) -> None:
    (run_dir / "report.md").write_text(as_markdown(outcomes, settings), encoding="utf-8")
    (run_dir / "report.json").write_text(json.dumps(as_dict(outcomes, settings), indent=2),
                                         encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
