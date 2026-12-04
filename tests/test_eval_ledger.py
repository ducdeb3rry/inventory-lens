"""The eval's usage savers, offline: fingerprints, the ledger, which runs `--auto` selects,
the release check and the usage report. Nothing here calls a model."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from headless_eval import fingerprint, ledger, selection
from headless_eval.fingerprint import Run, Surface
from headless_eval.plugin import Usage, usage_of

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("plugin-model", "analyst-model")
ORG = Run("alpha", "organizations")
OTHER = Run("beta", "organizations")
SCENARIO = Run("gamma", "scenarios")
SURFACE = Surface("Use the tools.", {"open_workspace": ("Opens.", {"type": "object"})})


def _scrubbed_env() -> dict[str, str]:
    """A minimal environment (no API keys) that still starts Python and finds git."""
    if sys.platform != "win32":
        return {"PATH": "/usr/bin:/bin"}
    keep = ("PATH", "SYSTEMROOT", "SystemRoot")  # Windows needs these for sockets and DLLs
    return {k: os.environ[k] for k in keep if k in os.environ}


def make_tree(root: Path, version: str = "0.1.0") -> Path:
    def write(name: str, text: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))  # LF on every OS: the fingerprints are over bytes

    write("skills/discovery/SKILL.md", "Discover.\n")
    write("src/inventory_lens/engine.py", "x = 1\n")
    write("pyproject.toml", f'[project]\nname = "inventory-lens"\nversion = "{version}"\n'
          'dependencies = ["mcp>=2"]\n')
    write("uv.lock", f'[[package]]\nname = "inventory-lens"\nversion = "{version}"\n'
          '[[package]]\nname = "mcp"\nversion = "2.3"\n')
    write(".claude-plugin/plugin.json", json.dumps({
        "name": "inventory-lens", "version": version,
        "mcpServers": {"inventory-lens": {"args": ["--from", f"inventory-lens=={version}"]}},
    }))
    write("tests/headless_eval/runner.py", "harness = 1\n")
    write("tests/run_headless_eval.py", "cli = 1\n")
    write("tests/synthetic/__init__.py", "gen = 1\n")
    for run in (ORG, OTHER, SCENARIO):
        write(f"tests/headless_eval/{run.kind}/{run.name}/persona_sheet.md", f"{run.name}\n")
    return root


def exact(root: Path, run: Run = ORG, models: tuple[str, str] = MODELS) -> str:
    return fingerprint.exact_fingerprint(root, run, *models)


def surface(root: Path, shown: Surface = SURFACE) -> str:
    return fingerprint.surface_fingerprint(root, shown)


def test_fingerprints_are_stable_across_machines_and_line_endings(tmp_path: Path) -> None:
    one = make_tree(tmp_path / "one")
    two = make_tree(tmp_path / "deeper" / "elsewhere" / "two")
    assert exact(one) == exact(two)
    assert surface(one) == surface(two)
    skill = two / "skills/discovery/SKILL.md"
    skill.write_bytes(skill.read_bytes().replace(b"\n", b"\r\n"))
    assert exact(one) == exact(two)
    assert surface(one) == surface(two)


def test_a_version_bump_invalidates_nothing(tmp_path: Path) -> None:
    old = make_tree(tmp_path / "old", "0.1.0")
    new = make_tree(tmp_path / "new", "0.2.0")
    assert exact(old) == exact(new)
    assert surface(old) == surface(new)


def test_a_dependency_change_changes_the_exact_fingerprint(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    before = exact(root)
    lock = root / "uv.lock"
    lock.write_text(lock.read_text().replace("2.3", "2.4"))
    assert exact(root) != before
    before = exact(root)
    project = root / "pyproject.toml"
    project.write_text(project.read_text().replace("mcp>=2", "mcp>=3"))
    assert exact(root) != before


def test_the_models_are_part_of_the_exact_fingerprint(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    assert exact(root) != exact(root, models=("another", MODELS[1]))
    assert exact(root) != exact(root, models=(MODELS[0], "another"))


def test_editing_the_skill_changes_both_fingerprints(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    exact_before, surface_before = exact(root), surface(root)
    (root / "skills/discovery/SKILL.md").write_text("Discover differently.\n")
    assert exact(root) != exact_before
    assert surface(root) != surface_before


def test_an_internal_engine_change_changes_only_the_exact_fingerprint(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    exact_before, surface_before = exact(root), surface(root)
    (root / "src/inventory_lens/engine.py").write_text("x = 2\n")
    assert exact(root) != exact_before
    assert surface(root) == surface_before


def test_what_the_model_sees_changes_the_surface_fingerprint(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    before = surface(root)
    assert surface(root, Surface("Other.", SURFACE.tools)) != before
    assert surface(root, Surface(SURFACE.instructions,
                                 {"open_workspace": ("Opens it.", {"type": "object"})})) != before
    assert surface(root, Surface(SURFACE.instructions,
                                 {"open_workspace": ("Opens.", {"type": "array"})})) != before
    assert surface(root, Surface(SURFACE.instructions, {**SURFACE.tools, "new_tool": ("n", {})})) != before


def test_the_harness_changes_the_exact_fingerprint_not_the_surface(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    exact_before, surface_before = exact(root), surface(root)
    (root / "tests/headless_eval/runner.py").write_text("harness = 2\n")
    assert exact(root) != exact_before
    (root / "tests/run_headless_eval.py").write_text("cli = 2\n")
    assert surface(root) == surface_before


def test_an_organizations_files_affect_only_that_organization(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    before = {run.name: exact(root, run) for run in (ORG, OTHER, SCENARIO)}
    (root / "tests/headless_eval/organizations/alpha/persona_sheet.md").write_text("changed\n")
    after = {run.name: exact(root, run) for run in (ORG, OTHER, SCENARIO)}
    assert after["alpha"] != before["alpha"]
    assert after["beta"] == before["beta"]
    assert after["gamma"] == before["gamma"]
    assert surface(root) == surface(make_tree(tmp_path / "again"))


def test_the_ledger_appends_and_reads_back(tmp_path: Path) -> None:
    ledger.append(tmp_path, ledger.Entry("alpha", "f1", "s1", "abc", "2026-01-01", 1.0))
    ledger.append(tmp_path, ledger.Entry("alpha", "f2", "s1", "def", "2026-01-02", 1.0,
                                         retried=True, usage={"cost_usd": 3.0}))
    entries = ledger.read(tmp_path, "alpha")
    assert [e.fingerprint for e in entries] == ["f1", "f2"]
    assert entries[1].retried and entries[1].usage == {"cost_usd": 3.0}
    assert ledger.has_pass(tmp_path, "alpha", "f2")
    assert not ledger.has_pass(tmp_path, "alpha", "f3")
    assert not ledger.has_pass(tmp_path, "beta", "f1")


def test_only_a_full_score_is_recorded_as_a_pass(tmp_path: Path) -> None:
    ledger.append(tmp_path, ledger.Entry("alpha", "f1", "s1", "abc", "2026-01-01", 0.97))
    assert not ledger.has_pass(tmp_path, "alpha", "f1")


def test_the_ledger_keeps_both_sides_of_a_merge_conflict(tmp_path: Path) -> None:
    one = json.dumps(ledger.Entry("alpha", "f1", "s", "a", "d", 1.0).as_dict())
    two = json.dumps(ledger.Entry("alpha", "f2", "s", "b", "d", 1.0).as_dict())
    (tmp_path / "alpha.jsonl").write_text(
        f"<<<<<<< HEAD\n{one}\n=======\n{two}\n>>>>>>> branch\nnot json\n", encoding="utf-8")
    assert [e.fingerprint for e in ledger.read(tmp_path, "alpha")] == ["f1", "f2"]


def fingerprints(runs: list[Run], changed: set[str] | None = None) -> dict[str, str]:
    return {run.name: f"fp-{run.name}" for run in runs}


ALL = [Run("clean-baseline-3pl", "organizations"), Run("messy-data", "organizations"),
       Run("vietnamese-headers", "organizations"), Run("resume-mid-discovery", "scenarios"),
       Run("other-org", "organizations"), Run("short-history", "organizations")]
SENTINEL_NAMES = ["clean-baseline-3pl", "messy-data", "vietnamese-headers", "resume-mid-discovery"]


def select(*, passed: set[str] = frozenset(), surface_changed: bool = False,  # type: ignore[assignment]
           own_changed: set[str] = frozenset()) -> selection.Selection:  # type: ignore[assignment]
    return selection.select_auto(
        ALL, passed=set(passed), surface_changed=surface_changed, own_changed=set(own_changed))


def test_the_sentinels_are_one_config_list() -> None:
    assert list(selection.SENTINELS) == SENTINEL_NAMES


def test_nothing_changed_runs_nothing() -> None:
    chosen = select()
    assert chosen.run == []
    assert all("unchanged" in reason for _, reason in chosen.skipped)


def test_a_changed_surface_runs_the_sentinels() -> None:
    assert [r.name for r in select(surface_changed=True).run] == SENTINEL_NAMES


def test_a_changed_surface_adds_organizations_whose_own_files_changed() -> None:
    chosen = select(surface_changed=True, own_changed={"short-history"})
    assert [r.name for r in chosen.run] == [*SENTINEL_NAMES, "short-history"]


def test_own_files_alone_run_only_those_organizations() -> None:
    assert [r.name for r in select(own_changed={"other-org"}).run] == ["other-org"]


def test_a_run_with_a_ledger_pass_is_skipped_whatever_the_reason() -> None:
    chosen = select(surface_changed=True, passed={"messy-data", "short-history"},
                    own_changed={"short-history"})
    assert [r.name for r in chosen.run] == ["clean-baseline-3pl", "vietnamese-headers",
                                            "resume-mid-discovery"]
    reasons = dict((r.name, why) for r, why in chosen.skipped)
    assert "ledger" in reasons["messy-data"] and "ledger" in reasons["short-history"]


def test_every_skipped_run_says_why() -> None:
    chosen = select(surface_changed=True)
    assert {r.name for r, _ in chosen.skipped} == {"other-org", "short-history"}
    assert all(why for _, why in chosen.skipped)
    assert "other-org" in chosen.describe() and "clean-baseline-3pl" in chosen.describe()


def test_all_runs_only_what_is_missing_unless_forced() -> None:
    assert [r.name for r in selection.select_all(ALL, passed={"messy-data"}, force=False).run] \
        == [r.name for r in ALL if r.name != "messy-data"]
    assert len(selection.select_all(ALL, passed={"messy-data"}, force=True).run) == len(ALL)


def run_check(root: Path, ledger_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_eval_ledger.py"),
         "--root", str(root), "--ledger", str(ledger_dir), "--plugin-model", MODELS[0],
         "--analyst-model", MODELS[1]],
        capture_output=True, text=True, check=False)


def test_the_release_check_lists_what_is_missing_and_the_command(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "tree")
    ledger_dir = tmp_path / "ledger"
    ledger.append(ledger_dir, ledger.Entry("alpha", exact(root, ORG), "s", "c", "d", 1.0))
    result = run_check(root, ledger_dir)
    assert result.returncode == 1
    assert "beta" in result.stderr and "gamma" in result.stderr
    assert "alpha" not in result.stderr.replace("run_headless_eval", "")
    assert "tests/run_headless_eval.py --all" in result.stderr


def test_the_release_check_passes_when_every_run_has_a_pass(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "tree")
    ledger_dir = tmp_path / "ledger"
    for run in (ORG, OTHER, SCENARIO):
        ledger.append(ledger_dir, ledger.Entry(run.name, exact(root, run), "s", "c", "d", 1.0))
    assert run_check(root, ledger_dir).returncode == 0
    (root / "src/inventory_lens/engine.py").write_text("x = 3\n")
    assert run_check(root, ledger_dir).returncode == 1


def test_usage_comes_from_the_result_events_of_the_stream() -> None:
    stream: list[dict[str, Any]] = [
        {"type": "assistant", "message": {"content": []}},
        {"type": "result", "total_cost_usd": 0.5, "num_turns": 4, "usage": {
            "input_tokens": 10, "output_tokens": 20,
            "cache_creation_input_tokens": 30, "cache_read_input_tokens": 40}},
    ]
    usage = usage_of(stream)
    assert usage == Usage(plugin_turns=1, cost_usd=0.5, input_tokens=10, output_tokens=20,
                          cache_creation_tokens=30, cache_read_tokens=40)
    assert usage + usage == Usage(2, 1.0, 20, 40, 60, 80)
    assert usage_of([]) == Usage()


def _result(total: float, output: int = 5) -> dict[str, Any]:
    return {"type": "result", "total_cost_usd": total, "usage": {"output_tokens": output}}


def test_a_turn_costs_its_increase_over_the_sessions_previous_total() -> None:
    totals = [0.10, 0.25, 0.60]  # cumulative across `--resume`, as Claude Code reports it
    previous = [0.0, *totals[:-1]]
    turns = [usage_of([_result(total)], previous_cost=before)
             for total, before in zip(totals, previous, strict=True)]
    assert [round(turn.cost_usd, 4) for turn in turns] == [0.10, 0.15, 0.35]
    assert round(sum(turn.cost_usd for turn in turns), 4) == 0.60
    # Tokens are already per turn in the result's `usage`, so they are not differenced.
    assert sum(turn.output_tokens for turn in turns) == 15


def test_runs_changed_since_the_base_are_those_whose_own_folder_differs(tmp_path: Path) -> None:
    from headless_eval import base

    root = make_tree(tmp_path)
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                        *args], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "work")
    assert base.changed_runs(root, "main", [ORG, OTHER, SCENARIO]) == set()
    (root / "tests/headless_eval/organizations/beta/persona_sheet.md").write_text("changed\n")
    (root / "src/inventory_lens/engine.py").write_text("x = 9\n")
    assert base.changed_runs(root, "main", [ORG, OTHER, SCENARIO]) == {"beta"}
    new = Run("delta", "organizations")
    (root / "tests/headless_eval/organizations/delta").mkdir()
    (root / "tests/headless_eval/organizations/delta/persona_sheet.md").write_text("new\n")
    assert base.changed_runs(root, "main", [ORG, new]) == {"delta"}


def test_the_report_shows_usage_per_run_and_in_total_and_labels_the_retry() -> None:
    from headless_eval.grader import OrganizationScore
    from headless_eval.report import RunOutcome, as_dict, as_markdown

    score = OrganizationScore("alpha", ())
    first = RunOutcome("alpha", "turn cap", 3, 60.0, "t", score, usage=Usage(4, 1.5, 1, 2, 3, 4))
    second = RunOutcome("alpha", "plan confirmed", 3, 60.0, "t", score, attempt=2,
                        usage=Usage(5, 2.0, 1, 2, 3, 4))
    text = as_markdown([first, second], {})
    assert "alpha (retry)" in text and "$1.50" in text and "$2.00" in text
    assert "Total usage: 9 plugin turns, $3.50" in text
    data = as_dict([first, second], {})
    assert data["usage_total"]["cost_usd"] == 3.5
    assert [o["attempt"] for o in data["organizations"]] == [1, 2]


def test_dry_run_prints_the_selection_and_runs_nothing(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "run_headless_eval.py"), "--all", "--dry-run",
         "--ledger", str(tmp_path)],
        capture_output=True, text=True, check=False, env=_scrubbed_env())
    assert result.returncode == 0, result.stderr
    assert "run   clean-baseline-3pl" in result.stderr
    assert "resume-mid-discovery" in result.stderr


def test_the_release_wizard_runs_the_ledger_check() -> None:
    assert "scripts/check_eval_ledger.py" in (ROOT / "scripts" / "release-wizard.sh").read_text()


def test_the_real_release_check_runs_with_plain_python() -> None:
    result = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "check_eval_ledger.py")],
                            capture_output=True, text=True, check=False)
    assert result.returncode in (0, 1), result.stderr  # the ledger may not be complete yet


def test_only_git_tracked_files_count_towards_a_fingerprint(tmp_path: Path) -> None:
    root = make_tree(tmp_path)

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                        *args], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    before = (exact(root), surface(root), fingerprint.own_folder_fingerprint(root, ORG))
    for stray in ("tests/headless_eval/organizations/alpha/.DS_Store", "skills/discovery/x.swp",
                  "src/inventory_lens/notes.orig", "tests/synthetic/out.csv",
                  "tests/headless_eval/scratch.py"):
        (root / stray).write_text("untracked\n")
    assert (exact(root), surface(root), fingerprint.own_folder_fingerprint(root, ORG)) == before
    (root / "tests/headless_eval/organizations/alpha/persona_sheet.md").write_text("edited\n")
    assert exact(root) != before[0]
    assert exact(root, OTHER) == exact(make_tree(tmp_path / "plain"), OTHER)
