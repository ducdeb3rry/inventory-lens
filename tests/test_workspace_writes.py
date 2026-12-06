"""Workspace files are written safely (#87): atomically, and under a write lock the engine and
the Weekly Check share, so that two processes updating one Workspace never lose a write and a
reader never sees half a file.

These are unit tests of the Workspace and its lock, with real processes where two programs
must share the lock; a lock held by another process is told apart from a stale one by killing
that process. No test sleeps: a held lock is waited for through a short timeout.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml

from inventory_lens import workspace_files
from inventory_lens.errors import EngineError
from inventory_lens.workspace import Workspace

WRITER = textwrap.dedent("""
    import sys
    from inventory_lens.workspace import Workspace
    workspace, prefix, count = Workspace.existing(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    for number in range(count):
        workspace.record_data_update_measurement(f"{prefix}{number}", {"record": {"n": number}})
""")

HOLDER = textwrap.dedent("""
    import sys
    from inventory_lens.workspace import Workspace
    with Workspace.existing(sys.argv[1]).locked():
        print("held", flush=True)
        sys.stdin.read()
""")


def _workspace(tmp_path: Path, lock_timeout: float | None = None) -> Workspace:
    created = Workspace.create(str(tmp_path / "inventory-lens"))
    return Workspace(created.root, lock_timeout=lock_timeout)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _holding(root: Path) -> subprocess.Popen[str]:
    """A process that holds the Workspace's write lock until its input is closed."""
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(root)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, text=True)
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == "held"
    return holder


def _release(holder: subprocess.Popen[str]) -> None:
    assert holder.stdin is not None
    holder.stdin.close()
    holder.wait(timeout=30)
    assert holder.stdout is not None
    holder.stdout.close()


@contextmanager
def _held_by_another_process(root: Path) -> Iterator[subprocess.Popen[str]]:
    holder = _holding(root)
    try:
        yield holder
    finally:
        if holder.poll() is None:
            _release(holder)


# --- atomic writes -------------------------------------------------------------------------


def test_a_write_that_fails_while_serializing_leaves_the_old_file_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = _workspace(tmp_path)
    before = sorted(path.name for path in workspace.root.iterdir())
    old = _text(workspace.root / "workspace.yaml")

    def fails(*arguments: Any, **keywords: Any) -> str:
        raise RuntimeError("the disk went away")

    monkeypatch.setattr(yaml, "safe_dump", fails)
    with pytest.raises(RuntimeError, match="the disk went away"):
        workspace.set_weekly_check({"export_folder": "x"})

    assert _text(workspace.root / "workspace.yaml") == old
    assert sorted(path.name for path in workspace.root.iterdir()) == before


def test_a_write_that_fails_half_way_leaves_the_old_file_and_no_partial_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = _workspace(tmp_path)
    before = sorted(path.name for path in workspace.root.iterdir())
    old = _text(workspace.root / "workspace.yaml")
    real = os.fsync

    def crash(descriptor: int) -> None:
        # The new contents are on disk in the temporary file; the process dies before it
        # replaces the target.
        real(descriptor)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", crash)
    with pytest.raises(KeyboardInterrupt):
        workspace.set_weekly_check({"export_folder": "x"})
    monkeypatch.undo()

    assert _text(workspace.root / "workspace.yaml") == old
    assert sorted(path.name for path in workspace.root.iterdir()) == before


def test_a_write_replaces_the_file_whole_and_keeps_its_name(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    workspace.set_weekly_check({"export_folder": "x"})

    state = yaml.safe_load(_text(workspace.root / "workspace.yaml"))
    assert state["weekly_check"] == {"export_folder": "x"}
    assert sorted(path.name for path in workspace.root.iterdir()) == [
        workspace_files.LOCK_FILE, "data_sources.yaml", "workspace.yaml"]


def test_a_target_another_program_holds_open_is_tried_again_briefly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = _workspace(tmp_path)
    real = os.replace
    refusals: list[Any] = []

    def replace(source: Any, target: Any) -> None:
        if len(refusals) < 2:  # Windows: a virus scanner or reader has the file open
            refusals.append(target)
            raise PermissionError(13, "Access is denied")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(workspace_files, "REPLACE_RETRY", 0.0)

    workspace.set_weekly_check({"export_folder": "x"})

    assert len(refusals) == 2
    assert yaml.safe_load(_text(workspace.root / "workspace.yaml"))["weekly_check"]


def test_a_target_that_stays_locked_is_refused_plainly_and_left_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = _workspace(tmp_path)
    old = _text(workspace.root / "workspace.yaml")

    def replace(source: Any, target: Any) -> None:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(workspace_files, "REPLACE_RETRY", 0.0)
    with pytest.raises(EngineError, match="workspace.yaml.*open in another program"):
        workspace.set_weekly_check({"export_folder": "x"})
    monkeypatch.undo()

    assert _text(workspace.root / "workspace.yaml") == old
    assert sorted(path.name for path in workspace.root.iterdir()) == [
        workspace_files.LOCK_FILE, "data_sources.yaml", "workspace.yaml"]


# --- the write lock --------------------------------------------------------------------------


def test_two_threads_updating_different_data_sources_both_survive(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    threads, failures = [], []

    def write(prefix: str) -> None:
        try:
            # Each thread has its own Workspace, as each tool call of the engine has.
            mine = Workspace.existing(str(workspace.root))
            for number in range(25):
                mine.record_data_update_measurement(f"{prefix}{number}", {"record": {}})
        except BaseException as error:  # reported below, with the assertion
            failures.append(error)

    for prefix in "abcd":
        threads.append(threading.Thread(target=write, args=(prefix,)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert failures == []
    assert sorted(workspace.data_update_measurements()) == sorted(
        f"{prefix}{number}" for prefix in "abcd" for number in range(25))


def test_two_processes_updating_different_data_sources_both_survive(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(workspace.root), prefix, "40"])
               for prefix in ("engine", "check")]
    codes = [writer.wait(timeout=120) for writer in writers]

    assert codes == [0, 0]
    assert sorted(workspace.data_update_measurements()) == sorted(
        f"{prefix}{number}" for prefix in ("engine", "check") for number in range(40))


def test_a_lock_held_by_another_process_refuses_a_writer_after_the_timeout(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path, lock_timeout=0.2)
    old = _text(workspace.root / "workspace.yaml")

    with _held_by_another_process(workspace.root):
        with pytest.raises(EngineError, match="busy, try again"):
            workspace.set_weekly_check({"export_folder": "x"})

    assert _text(workspace.root / "workspace.yaml") == old
    workspace.set_weekly_check({"export_folder": "x"})  # the lock was let go
    assert "weekly_check" in yaml.safe_load(_text(workspace.root / "workspace.yaml"))


def test_a_writer_waits_for_a_lock_that_is_let_go_in_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = _workspace(tmp_path, lock_timeout=60)
    holder = _holding(workspace.root)
    waited: list[float] = []

    def pause(seconds: float) -> None:
        # The writer found the lock held and is about to wait: the other process lets go.
        waited.append(seconds)
        assert "weekly_check" not in yaml.safe_load(_text(workspace.root / "workspace.yaml"))
        if holder.poll() is None:
            _release(holder)

    monkeypatch.setattr(workspace_files, "_pause", pause)

    workspace.set_weekly_check({"export_folder": "x"})

    assert waited
    assert yaml.safe_load(_text(workspace.root / "workspace.yaml"))["weekly_check"]


def test_a_lock_held_by_a_process_that_died_is_recovered(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, lock_timeout=60)
    holder = _holding(workspace.root)
    holder.kill()  # no chance to let go of anything
    holder.wait(timeout=30)
    assert holder.stdout is not None and holder.stdin is not None
    holder.stdout.close()
    holder.stdin.close()
    assert (workspace.root / workspace_files.LOCK_FILE).exists()  # left behind

    workspace.set_weekly_check({"export_folder": "x"})

    assert yaml.safe_load(_text(workspace.root / "workspace.yaml"))["weekly_check"]


def test_a_lock_file_left_behind_with_anything_in_it_is_no_lock(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, lock_timeout=0.2)
    (workspace.root / workspace_files.LOCK_FILE).write_text("12345 from an older engine")

    workspace.set_weekly_check({"export_folder": "x"})

    assert yaml.safe_load(_text(workspace.root / "workspace.yaml"))["weekly_check"]


def test_a_step_that_writes_several_files_holds_the_lock_once_through_all_of_them(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path, lock_timeout=0.2)

    with workspace.locked():
        with workspace.locked():  # a method that calls another does not wait for itself
            workspace.record_data_update_measurement("movements", {"record": {}})
        workspace.set_weekly_check({"export_folder": "x"})

    assert list(workspace.data_update_measurements()) == ["movements"]


def test_a_failing_step_lets_go_of_the_lock(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, lock_timeout=0.2)

    with pytest.raises(ValueError):
        with workspace.locked():
            raise ValueError("a step failed")

    with _held_by_another_process(workspace.root) as holder:
        assert holder.poll() is None
