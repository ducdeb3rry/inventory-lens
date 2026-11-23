"""The base ref `--auto` compares against: what the model saw there, and which runs' own
folders have changed since. The base is the merge base of HEAD and the ref, so changes made
on the ref after this branch left it do not count as this branch's."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from headless_eval.fingerprint import Run, own_folder_fingerprint

_TREES = ("skills", "src", ".claude-plugin", "tests/headless_eval/organizations",
          "tests/headless_eval/scenarios")


class BaseError(RuntimeError):
    """The base ref could not be read."""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=False)
    if done.returncode != 0:
        raise BaseError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def _checkout_of_base(root: Path, ref: str, into: Path) -> None:
    try:
        commit = _git(root, "merge-base", "HEAD", ref)
    except BaseError:
        commit = _git(root, "rev-parse", "--verify", ref)
    archive = subprocess.run(
        ["git", "-C", str(root), "archive", commit, "--", *_trees_present(root, commit)],
        capture_output=True, check=False)
    if archive.returncode != 0:
        raise BaseError(f"git archive {commit}: {archive.stderr.decode(errors='replace')}")
    subprocess.run(["tar", "-x", "-C", str(into)], input=archive.stdout, check=True)


def _trees_present(root: Path, commit: str) -> list[str]:
    return [tree for tree in _TREES
            if _git(root, "ls-tree", "--name-only", commit, "--", tree)]


def changed_runs(root: Path, ref: str, runs: Sequence[Run]) -> set[str]:
    """Runs whose own folder differs from the base's (or is new since it)."""
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        _checkout_of_base(root, ref, base)
        return {run.name for run in runs
                if not run.folder(base).is_dir()
                or own_folder_fingerprint(base, run) != own_folder_fingerprint(root, run)}


def base_surface(root: Path, ref: str) -> str | None:
    """The surface fingerprint at the base, read from its engine in a subprocess; None when
    the base cannot be read, which makes `--auto` treat the surface as changed."""
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        try:
            _checkout_of_base(root, ref, base)
        except BaseError:
            return None
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(
            [str(base / "src"), str(Path(__file__).resolve().parents[1])])}
        done = subprocess.run(
            [sys.executable, "-m", "headless_eval.fingerprint", "--root", str(base), "--surface"],
            capture_output=True, text=True, env=env, check=False)
        return done.stdout.strip() or None if done.returncode == 0 else None
