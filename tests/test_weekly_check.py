"""The Weekly Check (ADR-0008): an Export Folder per Workspace, set through the engine's
dialog (ADR-0006) with a weekly Windows scheduled task, and a command that only measures.

Setting, changing or removing the Export Folder and its schedule is a Workspace change: only
an accepted dialog does it, and a host without dialogs is refused. The scheduled task runs
`inventory-lens-weekly-check <workspace>`, the Weekly Check's own entry point, which these
tests call in process: it measures each newer export in the Export Folder as a Data Update
waiting for the Analyst's Confirmation, records what it did, notifies the Analyst, and changes
nothing else. Windows Task Scheduler and the desktop notification are replaced here by
recorders; the real scheduled task is created and deleted by the Windows job of
.github/workflows/platforms.yml (tests/test_scheduled_task_windows.py).
"""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, accept, cancel, decline, new_session
from inventory_lens import data_sources, notifications, scheduling, workspace_files
from inventory_lens.weekly_check import SETTLING_WINDOW
from inventory_lens.weekly_check import main as weekly_check
from synthetic import generate_later_export
from test_append_data_sources import _appended_mapping, _halves, _mapped
from test_confirmation import _baseline
from test_workspace_writes import _held_by_another_process

pytestmark = pytest.mark.anyio

UVX = r"C:\Users\linh\.local\bin\uvx.exe"


@dataclass
class TaskScheduler:
    """Windows Task Scheduler as `schtasks` answers: each call, and each task's XML."""

    calls: list[list[str]] = field(default_factory=list)
    tasks: dict[str, str] = field(default_factory=dict)
    refuse: str | None = None

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if self.refuse is not None:
            return subprocess.CompletedProcess(argv, 1, "", self.refuse)
        name = argv[argv.index("/TN") + 1]
        if argv[1] == "/Create":
            xml = Path(argv[argv.index("/XML") + 1]).read_text(encoding="utf-16")
            self.tasks[name] = xml
            return subprocess.CompletedProcess(argv, 0, "SUCCESS: created.", "")
        if name not in self.tasks:
            return subprocess.CompletedProcess(
                argv, 1, "", "ERROR: The system cannot find the file specified.")
        if argv[1] == "/Delete":
            del self.tasks[name]
            return subprocess.CompletedProcess(argv, 0, "SUCCESS: deleted.", "")
        return subprocess.CompletedProcess(argv, 0, self.tasks[name], "")


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> TaskScheduler:
    """A Windows computer whose Task Scheduler is recorded instead of used."""
    scheduler = TaskScheduler()
    monkeypatch.setattr(scheduling, "on_windows", lambda: True)
    monkeypatch.setattr(scheduling, "run", scheduler)
    monkeypatch.setattr(scheduling, "uvx", lambda: UVX)
    return scheduler


@pytest.fixture
def not_windows(monkeypatch: pytest.MonkeyPatch) -> TaskScheduler:
    scheduler = TaskScheduler()
    monkeypatch.setattr(scheduling, "on_windows", lambda: False)
    monkeypatch.setattr(scheduling, "run", scheduler)
    return scheduler


@dataclass
class Notifier:
    shown: list[tuple[str, str]] = field(default_factory=list)
    # The shortcut each notification opens when clicked, if any (the desktop app, #95).
    opens: list[Path | None] = field(default_factory=list)
    fails: bool = False

    def __call__(self, title: str, body: str, opens: Path | None = None) -> None:
        if self.fails:
            raise notifications.NotificationError("the toast could not be shown")
        self.shown.append((title, body))
        self.opens.append(opens)


@pytest.fixture
def notifier(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Notifier:
    """The desktop notification, recorded instead of shown. The Analyst's application-data
    folder, where the app's shortcuts are, is an empty one of the test's own."""
    recorder = Notifier()
    monkeypatch.setattr(notifications, "notify", recorder)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    return recorder


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _files(workspace: str) -> dict[str, bytes]:
    """Everything the Workspace holds but its LLM log, which records every call, and its
    write lock, which is no data."""
    root = Path(workspace)
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and path.name not in ("llm_log.jsonl", workspace_files.LOCK_FILE)}


def _exports(tmp_path: Path) -> Path:
    folder = tmp_path / "exports"
    folder.mkdir(exist_ok=True)
    return folder


async def _with_weekly_check(engine: Engine, tmp_path: Path) -> tuple[str, Path]:
    """clean-baseline-3pl with its Field Mapping confirmed and its Weekly Check set."""
    workspace = await _baseline(engine, tmp_path)
    exports = _exports(tmp_path)
    await engine.call("set_weekly_check", workspace=workspace, export_folder=str(exports))
    return workspace, exports


SETTLED = 3600.0  # an hour, well outside the window in which a file may still be written


def _modified(path: Path, seconds_ago: float) -> Path:
    """`path` as if the mail rule last wrote to it `seconds_ago` seconds ago."""
    then = time.time() - seconds_ago
    os.utime(path, (then, then))
    return path


def _write_export(path: Path, text: str, seconds_ago: float = SETTLED) -> Path:
    path.write_text(text, encoding="utf-8")
    return _modified(path, seconds_ago)


def _save_attachment(
    export: Path, exports: Path, name: str | None = None, seconds_ago: float = SETTLED,
) -> Path:
    """The mail rule saving an attachment into the Export Folder, `seconds_ago` seconds ago:
    by default long enough ago for the Weekly Check to take it as written."""
    return _modified(Path(shutil.copy(export, exports / (name or export.name))), seconds_ago)


# --- setting the Export Folder and its schedule ------------------------------------------


async def test_setting_the_weekly_check_records_the_export_folder_and_schedules_the_task(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)
    exports = _exports(tmp_path)
    shown = len(engine.dialogs)

    result = await engine.call("set_weekly_check", workspace=workspace,
                               export_folder=str(exports), day="friday", time="16:30")

    (dialog,) = engine.dialogs[shown:]
    assert str(exports.resolve()) in dialog.message
    assert "Friday at 16:30" in dialog.message
    assert "changes nothing in the Workspace" in dialog.message
    assert result["confirmed_via"] == "elicitation"
    assert result["export_folder"] == str(exports.resolve())
    assert (result["day"], result["time"]) == ("friday", "16:30")
    (create,) = windows.calls
    assert create[:2] == ["schtasks", "/Create"]
    assert result["scheduled_task"] in windows.tasks
    xml = windows.tasks[result["scheduled_task"]]
    assert "<Friday />" in xml and "T16:30:00</StartBoundary>" in xml
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
    assert "inventory-lens-weekly-check" in xml and str(Path(workspace).resolve()) in xml
    recorded = _yaml(Path(workspace) / "workspace.yaml")["weekly_check"]
    assert recorded["export_folder"] == str(exports.resolve())
    assert recorded["confirmed_via"] == "elicitation"
    opened = await engine.call("open_workspace", workspace=workspace)
    assert opened["weekly_check"]["export_folder"] == str(exports.resolve())
    assert opened["weekly_check"]["day"] == "friday"
    assert opened["weekly_check"]["last_check"] is None


async def test_the_default_schedule_is_monday_morning(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)

    result = await engine.call("set_weekly_check", workspace=workspace,
                               export_folder=str(_exports(tmp_path)))

    assert (result["day"], result["time"]) == ("monday", "08:00")


@pytest.mark.parametrize("answer", [decline, cancel, lambda: accept(confirm=False)],
                         ids=["decline", "cancel", "accept-unticked"])
async def test_setting_the_weekly_check_is_refused_without_an_accepted_dialog(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, answer: Callable[[], Any]
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)
    engine.answer_dialogs(answer())

    refusal = await engine.call_error("set_weekly_check", workspace=workspace,
                                      export_folder=str(_exports(tmp_path)))

    assert "Analyst" in refusal and "nothing changed" in refusal.lower()
    assert _files(workspace) == before
    assert windows.calls == []


async def test_a_host_without_dialogs_cannot_set_the_weekly_check(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)

    async with new_session(elicitation=False) as host:
        refusal = await host.call_error("set_weekly_check", workspace=workspace,
                                        export_folder=str(_exports(tmp_path)))

    assert "dialog" in refusal and "never" in refusal
    assert _files(workspace) == before
    assert windows.calls == []


async def test_scheduling_is_refused_plainly_on_anything_but_windows(
    engine: Engine, tmp_path: Path, not_windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)
    shown = len(engine.dialogs)

    refusal = await engine.call_error("set_weekly_check", workspace=workspace,
                                      export_folder=str(_exports(tmp_path)))

    assert "Windows" in refusal
    assert "nothing changed" in refusal.lower()
    assert engine.dialogs[shown:] == []
    assert _files(workspace) == before
    assert not_windows.calls == []


async def test_the_export_folder_is_never_the_workspace_folder_and_must_exist(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)
    shown = len(engine.dialogs)

    itself = await engine.call_error("set_weekly_check", workspace=workspace,
                                     export_folder=workspace)
    inside = await engine.call_error("set_weekly_check", workspace=workspace,
                                     export_folder=str(Path(workspace) / "proposals"))
    missing = await engine.call_error("set_weekly_check", workspace=workspace,
                                      export_folder=str(tmp_path / "no-such-folder"))
    day = await engine.call_error("set_weekly_check", workspace=workspace,
                                  export_folder=str(_exports(tmp_path)), day="someday")
    time = await engine.call_error("set_weekly_check", workspace=workspace,
                                   export_folder=str(_exports(tmp_path)), time="25:00")

    assert "Workspace folder" in itself and "Workspace folder" in inside
    assert "no folder" in missing.lower()
    assert "monday" in day and "HH:MM" in time
    assert engine.dialogs[shown:] == []
    assert windows.calls == []


async def test_the_weekly_check_needs_a_confirmed_field_mapping(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)

    refusal = await engine.call_error("set_weekly_check", workspace=workspace,
                                      export_folder=str(_exports(tmp_path)))

    assert "Field Mapping" in refusal
    assert windows.calls == []


async def test_a_busy_workspace_refuses_setting_the_weekly_check_before_touching_the_task(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)
    monkeypatch.setattr(workspace_files, "LOCK_TIMEOUT", 0.2)

    with _held_by_another_process(Path(workspace)):
        refusal = await engine.call_error("set_weekly_check", workspace=workspace,
                                          export_folder=str(_exports(tmp_path)))

    assert "busy, try again" in refusal and "Nothing changed" in refusal
    assert _files(workspace) == before
    assert windows.calls == [] and windows.tasks == {}
    await engine.call("set_weekly_check", workspace=workspace,
                      export_folder=str(_exports(tmp_path)))


async def test_a_task_scheduler_refusal_records_nothing(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)
    windows.refuse = "ERROR: Access is denied."

    refusal = await engine.call_error("set_weekly_check", workspace=workspace,
                                      export_folder=str(_exports(tmp_path)))

    assert "Access is denied" in refusal
    assert _files(workspace) == before


async def test_changing_the_weekly_check_replaces_the_task_and_says_what_it_replaces(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    other = tmp_path / "other-exports"
    other.mkdir()

    changed = await engine.call("set_weekly_check", workspace=workspace,
                                export_folder=str(other), day="tuesday")

    assert "replaces the Weekly Check" in engine.dialogs[-1].message
    assert str(exports.resolve()) in engine.dialogs[-1].message
    assert list(windows.tasks) == [changed["scheduled_task"]]
    assert "<Tuesday />" in windows.tasks[changed["scheduled_task"]]
    assert _yaml(Path(workspace) / "workspace.yaml")["weekly_check"]["export_folder"] == \
        str(other.resolve())


async def test_showing_the_weekly_check_says_whether_the_task_exists(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    shown = len(engine.dialogs)

    found = await engine.call("show_weekly_check", workspace=workspace)
    windows.tasks.clear()
    lost = await engine.call("show_weekly_check", workspace=workspace)

    assert found["weekly_check"]["export_folder"] == str(exports.resolve())
    assert found["scheduled_task_found"] is True
    assert lost["scheduled_task_found"] is False
    assert engine.dialogs[shown:] == []


async def test_removing_the_weekly_check_needs_the_dialog_and_deletes_the_task(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    before = _files(workspace)
    engine.answer_dialogs(decline())

    await engine.call_error("remove_weekly_check", workspace=workspace)
    assert _files(workspace) == before and windows.tasks

    removed = await engine.call("remove_weekly_check", workspace=workspace)

    assert "remove the Weekly Check" in engine.dialogs[-1].message
    assert str(exports.resolve()) in engine.dialogs[-1].message
    assert removed["confirmed_via"] == "elicitation"
    assert windows.tasks == {}
    assert windows.calls[-1][:2] == ["schtasks", "/Delete"]
    assert "weekly_check" not in _yaml(Path(workspace) / "workspace.yaml")
    assert (await engine.call("open_workspace", workspace=workspace))["weekly_check"] is None
    assert "No Export Folder" in await engine.call_error("remove_weekly_check",
                                                         workspace=workspace)


# --- the engine version the scheduled task runs ----------------------------------------------


def _running_version() -> str:
    return importlib.metadata.version("inventory-lens")


async def _set_by_another_version(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str,
) -> tuple[str, Path]:
    """A Workspace whose Weekly Check was set while the plugin ran engine `version`."""
    workspace = await _baseline(engine, tmp_path)
    exports = _exports(tmp_path)
    with monkeypatch.context() as earlier:
        earlier.setattr(scheduling, "engine_version", lambda: version)
        await engine.call("set_weekly_check", workspace=workspace, export_folder=str(exports),
                          day="friday", time="16:30")
    return workspace, exports


async def test_a_weekly_check_pinned_to_another_engine_version_is_reported_by_every_tool(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, _ = await _set_by_another_version(engine, tmp_path, monkeypatch, "0.0.9")
    running = _running_version()
    assert running != "0.0.9"
    shown = len(engine.dialogs)
    before = _files(workspace)

    opened = (await engine.call("open_workspace", workspace=workspace))["weekly_check"]
    shown_check = (await engine.call("show_weekly_check", workspace=workspace))["weekly_check"]
    (found,) = (await engine.call("find_workspaces", folder=str(tmp_path)))["workspaces"]

    for weekly in (opened, shown_check, found["weekly_check"]):
        assert weekly["engine_version_differs"] is True
        assert weekly["recorded_version"] == "0.0.9"
        assert weekly["running_version"] == running
    assert f"runs engine 0.0.9, this is {running}" in found["step_reached"]
    # Only reported: nothing is changed, and nothing is asked of the Analyst.
    assert _files(workspace) == before
    assert engine.dialogs[shown:] == []
    # Nothing is created or deleted in Task Scheduler: only the one Create, then queries.
    assert [call[1] for call in windows.calls if call[1] != "/Query"] == ["/Create"]


async def test_a_weekly_check_set_by_the_running_engine_reports_no_difference(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace, _ = await _with_weekly_check(engine, tmp_path)

    opened = (await engine.call("open_workspace", workspace=workspace))["weekly_check"]
    shown = (await engine.call("show_weekly_check", workspace=workspace))["weekly_check"]
    (found,) = (await engine.call("find_workspaces", folder=str(tmp_path)))["workspaces"]

    for weekly in (opened, shown, found["weekly_check"]):
        assert weekly["engine_version_differs"] is False
        assert weekly["recorded_version"] == weekly["running_version"] == _running_version()
    assert "runs engine" not in found["step_reached"]


async def test_a_workspace_without_a_weekly_check_reports_no_version_difference(
    engine: Engine, tmp_path: Path, windows: TaskScheduler
) -> None:
    workspace = await _baseline(engine, tmp_path)

    opened = await engine.call("open_workspace", workspace=workspace)
    shown = await engine.call("show_weekly_check", workspace=workspace)
    (found,) = (await engine.call("find_workspaces", folder=str(tmp_path)))["workspaces"]

    assert opened["weekly_check"] is None and shown["weekly_check"] is None
    assert found["weekly_check"] is None
    assert "runs engine" not in found["step_reached"]


async def test_setting_the_weekly_check_again_with_the_dialog_pins_the_running_version(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, exports = await _set_by_another_version(engine, tmp_path, monkeypatch, "0.0.9")
    shown = len(engine.dialogs)

    again = await engine.call("set_weekly_check", workspace=workspace,
                              export_folder=str(exports), day="friday", time="16:30")

    assert len(engine.dialogs) == shown + 1  # the Analyst's own Confirmation
    assert f"inventory-lens=={_running_version()}" in again["command"]
    weekly = (await engine.call("open_workspace", workspace=workspace))["weekly_check"]
    assert weekly["engine_version_differs"] is False
    assert weekly["recorded_version"] == _running_version()


# --- the Weekly Check command -----------------------------------------------------------------


async def test_the_weekly_check_measures_a_newer_export_as_a_replacing_data_update(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    newer = generate_later_export("clean-baseline-3pl-newer", tmp_path / "newer", seed=1)
    _save_attachment(newer.data_sources["movements"], exports, "movements_2026_06.csv")
    before = _files(workspace)

    assert weekly_check([workspace]) == 0

    after = _files(workspace)
    changed = {name for name in after if after[name] != before.get(name)}
    assert changed == {"proposals/data_updates.yaml", "weekly_check.yaml"}
    opened = await engine.call("open_workspace", workspace=workspace)
    (waiting,) = opened["data_updates_waiting"]
    assert waiting["data_source"] == "movements"
    assert waiting["measured_by"] == "weekly_check"
    assert waiting["new"]["path"] == str((exports / "movements_2026_06.csv").resolve())
    # The same measurements measure_data_update gives for that file.
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements",
                                 path=str(exports / "movements_2026_06.csv"))
    assert {key: waiting[key] for key in measured} == measured
    assert waiting["parts"]["movements"]["dates"]["relation"] == "overlapping"
    assert waiting["if_appended"]["possible"] is True
    last = opened["weekly_check"]["last_check"]
    assert last["outcome"] == "measured"
    (entry,) = last["files"]
    assert entry["file"] == "movements_2026_06.csv"
    assert entry["outcome"] == "measured" and entry["data_sources"] == ["movements"]
    (title, body) = notifier.shown[0]
    assert "Inventory Lens" in title
    assert "movements_2026_06.csv" in body and str(Path(workspace).resolve()) in body


async def test_the_weekly_checks_measurement_is_confirmed_through_the_dialog_as_measured(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    weekly_check([workspace])
    opened = await engine.call("open_workspace", workspace=workspace)
    (waiting,) = opened["data_updates_waiting"]
    appending = waiting["if_appended"]["parts"]["movements"]
    assert (appending["new"]["first"], appending["new"]["last"]) == ("2026-01-01", "2026-01-31")
    assert appending["overlap"]["days"] == 0
    engine.answer_dialogs(decline())
    await engine.call_error("confirm_data_update", workspace=workspace,
                            data_source="movements", how="append")

    appended = await engine.call("confirm_data_update", workspace=workspace,
                                 data_source="movements", how="append")

    assert "2026-01-01 to 2026-01-31" in engine.dialogs[-1].message
    assert appended["data_source"] == "movements_2026_01"
    assert appended["confirmed_via"] == "elicitation"
    assert (await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"] == []


async def test_a_file_measured_against_several_data_sources_stops_waiting_once_used(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    items, first, second = _halves(tmp_path)
    workspace = await _mapped(engine, tmp_path, [items, first, second],
                              _appended_mapping("movements_h1", "movements_h2"))
    exports = _exports(tmp_path)
    await engine.call("set_weekly_check", workspace=workspace, export_folder=str(exports))
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)

    weekly_check([workspace])
    opened = await engine.call("open_workspace", workspace=workspace)
    await engine.call("confirm_data_update", workspace=workspace, data_source="movements_h2",
                      how="append")

    assert sorted(w["data_source"] for w in opened["data_updates_waiting"]) == [
        "movements_h1", "movements_h2"]
    assert (await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"] == []


async def test_a_file_matching_no_data_source_is_recorded_as_unmatched(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    _write_export(exports / "invoice.csv", "invoice,amount\nINV-1,10\n")
    before = _files(workspace)

    weekly_check([workspace])

    after = _files(workspace)
    assert {name for name in after if after[name] != before.get(name)} == {"weekly_check.yaml"}
    opened = await engine.call("open_workspace", workspace=workspace)
    assert opened["data_updates_waiting"] == []
    (entry,) = opened["weekly_check"]["last_check"]["files"]
    assert entry["outcome"] == "unmatched"
    assert entry["columns"] == ["invoice", "amount"]
    assert opened["weekly_check"]["last_check"]["outcome"] == "nothing_measured"
    assert notifier.shown == []


async def test_nothing_is_measured_twice(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    _write_export(exports / "invoice.csv", "invoice,amount\nINV-1,10\n")
    weekly_check([workspace])
    measured = (Path(workspace) / "proposals" / "data_updates.yaml").read_bytes()
    # The Analyst saves the same attachment again under another name, and the export the
    # Workspace already reads lands in the folder too: neither is new.
    _save_attachment(month.data_sources["movements"], exports, "movements_2026_01 (1).csv")
    registered = {source["name"]: source["path"] for source in
                  _yaml(Path(workspace) / "data_sources.yaml")["data_sources"]}
    _save_attachment(Path(registered["movements"]), exports, "movements_2025.csv")

    weekly_check([workspace])

    assert (Path(workspace) / "proposals" / "data_updates.yaml").read_bytes() == measured
    checks = _yaml(Path(workspace) / "weekly_check.yaml")["checks"]
    assert len(checks) == 2
    assert checks[-1]["outcome"] == "nothing_new" and checks[-1]["files"] == []
    assert len(notifier.shown) == 1


# --- an export the mail rule is still writing -----------------------------------------------


async def test_a_file_still_being_written_is_skipped_and_looked_at_again_next_time(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    saved = _save_attachment(month.data_sources["movements"], exports, seconds_ago=60)
    before = _files(workspace)

    assert weekly_check([workspace]) == 0

    after = _files(workspace)
    assert {name for name in after if after[name] != before.get(name)} == {"weekly_check.yaml"}
    opened = await engine.call("open_workspace", workspace=workspace)
    assert opened["data_updates_waiting"] == []
    last = opened["weekly_check"]["last_check"]
    assert last["outcome"] == "nothing_measured"
    (entry,) = last["files"]
    assert entry["file"] == saved.name and entry["outcome"] == "not_measured"
    assert "still being written" in entry["reason"]
    assert "fingerprint" not in entry  # the half-written contents were never read
    assert notifier.shown == []
    # The mail rule has finished: the same file, now older than the window, is measured.
    _modified(saved, SETTLED)

    assert weekly_check([workspace]) == 0

    opened = await engine.call("open_workspace", workspace=workspace)
    (waiting,) = opened["data_updates_waiting"]
    assert Path(waiting["new"]["path"]).name == saved.name
    (entry,) = opened["weekly_check"]["last_check"]["files"]
    assert entry["outcome"] == "measured"
    assert len(notifier.shown) == 1


async def test_files_outside_the_window_are_measured_while_one_inside_it_waits(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    first, second = _weekly_movements(tmp_path)
    _save_attachment(first, exports)
    _save_attachment(second, exports, seconds_ago=SETTLING_WINDOW / 2)

    weekly_check([workspace])

    checks = _yaml(Path(workspace) / "weekly_check.yaml")["checks"]
    outcomes = {entry["file"]: entry["outcome"] for entry in checks[-1]["files"]}
    assert outcomes == {"movements_2026_01_a.csv": "measured",
                        "movements_2026_01_b.csv": "not_measured"}
    (waiting,) = (await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"]
    assert Path(waiting["new"]["path"]).name == "movements_2026_01_a.csv"
    assert len(notifier.shown) == 1 and "movements_2026_01_a.csv" in notifier.shown[0][1]
    assert "movements_2026_01_b.csv" not in notifier.shown[0][1]


def test_the_settling_window_is_five_minutes() -> None:
    assert SETTLING_WINDOW == 5 * 60


@pytest.mark.parametrize(("seconds_ago", "skipped"), [
    (SETTLING_WINDOW - 5, True), (SETTLING_WINDOW + 5, False), (-120.0, True)],
    ids=["just-inside", "just-outside", "dated-in-the-future"])
async def test_a_file_modified_within_five_minutes_before_the_check_started_is_skipped(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    seconds_ago: float, skipped: bool
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports, seconds_ago=seconds_ago)

    weekly_check([workspace])

    (entry,) = _yaml(Path(workspace) / "weekly_check.yaml")["checks"][-1]["files"]
    assert entry["outcome"] == ("not_measured" if skipped else "measured")


async def test_a_file_that_cannot_be_read_is_still_looked_at_again_next_time(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    real = data_sources.fingerprint

    def locked_by_the_mail_rule(path: Path) -> str:
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(data_sources, "fingerprint", locked_by_the_mail_rule)
    weekly_check([workspace])
    monkeypatch.setattr(data_sources, "fingerprint", real)

    assert _yaml(Path(workspace) / "weekly_check.yaml")["checks"][-1]["files"] == []
    weekly_check([workspace])
    assert len((await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"]) == 1


async def test_a_workspace_without_an_export_folder_is_skipped(
    engine: Engine, tmp_path: Path, notifier: Notifier, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = await _baseline(engine, tmp_path)
    before = _files(workspace)

    assert weekly_check([workspace]) == 0

    assert _files(workspace) == before
    assert "no Export Folder" in capsys.readouterr().out
    assert notifier.shown == []


async def test_the_weekly_check_runs_without_windows(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    monkeypatch.setattr(scheduling, "on_windows", lambda: False)
    monkeypatch.setattr(notifications, "on_windows", lambda: False)

    assert weekly_check([workspace]) == 0

    check = _yaml(Path(workspace) / "weekly_check.yaml")["checks"][-1]
    assert check["outcome"] == "measured"
    assert check["notification"].startswith("not shown")


async def test_a_workspace_that_stays_busy_stops_the_weekly_check_plainly(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    before = _files(workspace)
    monkeypatch.setattr(workspace_files, "LOCK_TIMEOUT", 0.2)

    with _held_by_another_process(Path(workspace)):
        assert weekly_check([workspace]) == 1

    assert "busy, try again" in capsys.readouterr().err
    assert _files(workspace) == before
    assert notifier.shown == []
    # The file was never recorded as seen: the next check measures it.
    assert weekly_check([workspace]) == 0
    assert len(notifier.shown) == 1


async def test_a_failed_notification_never_fails_the_weekly_check(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    notifier.fails = True

    assert weekly_check([workspace]) == 0

    check = _yaml(Path(workspace) / "weekly_check.yaml")["checks"][-1]
    assert check["outcome"] == "measured"
    assert check["notification"].startswith("failed")
    assert "the toast could not be shown" in check["notification"]


async def test_find_workspaces_says_what_waits(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    weekly_check([workspace])

    (found,) = (await engine.call("find_workspaces", folder=str(tmp_path)))["workspaces"]

    assert found["weekly_check"]["export_folder"] == str(exports.resolve())
    assert found["weekly_check"]["last_checked_at"]
    assert found["data_updates_waiting"] == [{
        "data_source": "movements", "file": "movements_2026_01.csv",
        "measured_by": "weekly_check",
        "measured_at": found["data_updates_waiting"][0]["measured_at"]}]
    assert "measured by the Weekly Check, waiting for Confirmation" in found["step_reached"]


def _weekly_movements(tmp_path: Path) -> tuple[Path, Path]:
    """January 2026's Movements of clean-baseline-3pl as two weekly-ish exports: the 1st to
    the 15th, and the 16th to the 31st."""
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    header, *rows = month.data_sources["movements"].read_text(encoding="utf-8").splitlines()
    first = tmp_path / "weeks" / "movements_2026_01_a.csv"
    second = tmp_path / "weeks" / "movements_2026_01_b.csv"
    first.parent.mkdir()
    first.write_text("\n".join([header, *(r for r in rows if r < "2026-01-16")]) + "\n",
                     encoding="utf-8")
    second.write_text("\n".join([header, *(r for r in rows if r >= "2026-01-16")]) + "\n",
                      encoding="utf-8")
    return first, second


async def test_every_new_export_not_yet_confirmed_is_reported_with_its_dates(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    first, second = _weekly_movements(tmp_path)
    _save_attachment(first, exports)
    weekly_check([workspace])
    one = await engine.call("open_workspace", workspace=workspace)
    # The Analyst skips a week: the next export arrives before anything is confirmed.
    _save_attachment(second, exports)

    weekly_check([workspace])

    checks = _yaml(Path(workspace) / "weekly_check.yaml")["checks"]
    assert [[found["file"] for found in check["files"]] for check in checks] == [
        ["movements_2026_01_a.csv"], ["movements_2026_01_b.csv"]]
    assert [found["dates"] for check in checks for found in check["files"]] == [
        {"first": "2026-01-01", "last": "2026-01-15"},
        {"first": "2026-01-16", "last": "2026-01-31"}]
    (only,) = one["new_exports_not_confirmed"]
    assert only["more_than_one"] is False
    opened = await engine.call("open_workspace", workspace=workspace)
    (exports_of,) = opened["new_exports_not_confirmed"]
    assert exports_of["data_source"] == "movements"
    assert exports_of["more_than_one"] is True
    assert [(f["file"], f["first"], f["last"], f["waiting"]) for f in exports_of["files"]] == [
        ("movements_2026_01_a.csv", "2026-01-01", "2026-01-15", False),
        ("movements_2026_01_b.csv", "2026-01-16", "2026-01-31", True)]
    (waiting,) = opened["data_updates_waiting"]
    assert Path(waiting["new"]["path"]).name == "movements_2026_01_b.csv"
    (found,) = (await engine.call("find_workspaces", folder=str(tmp_path)))["workspaces"]
    assert found["new_exports_not_confirmed"] == opened["new_exports_not_confirmed"]
    assert "2 new exports for movements not yet confirmed" in found["step_reached"]
    # Taken oldest first: once the older one is appended, only the newer one is left.
    await engine.call("measure_data_update", workspace=workspace, data_source="movements",
                      path=str(exports / "movements_2026_01_a.csv"))
    await engine.call("confirm_data_update", workspace=workspace, data_source="movements",
                      how="append")
    (left,) = (await engine.call("open_workspace", workspace=workspace))[
        "new_exports_not_confirmed"]
    assert [f["file"] for f in left["files"]] == ["movements_2026_01_b.csv"]
    assert left["more_than_one"] is False


async def test_the_weekly_checks_measurement_reports_a_missing_week_as_a_gap(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    header, *rows = month.data_sources["movements"].read_text(encoding="utf-8").splitlines()
    # The export of the week of 2026-01-01 never reached the Export Folder.
    late = tmp_path / "late" / "movements_2026_01_09.csv"
    late.parent.mkdir()
    late.write_text("\n".join([header, *(r for r in rows if r >= "2026-01-09")]) + "\n",
                    encoding="utf-8")
    _save_attachment(late, exports)

    weekly_check([workspace])

    opened = await engine.call("open_workspace", workspace=workspace)
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements", path=str(exports / late.name))
    (waiting,) = opened["data_updates_waiting"]
    part = waiting["if_appended"]["parts"]["movements"]
    assert part["current"] == [
        {"data_source": "movements", "first": "2025-01-01", "last": "2025-12-31"}]
    assert part["gap"] == {"first": "2026-01-01", "last": "2026-01-08", "days": 8}
    assert part["longest_gap_in_current_data_days"] == 0
    # The same measurement the Analyst's own measure_data_update gives.
    assert waiting["if_appended"] == measured["if_appended"]


async def test_the_weekly_checks_measurement_of_the_next_export_has_no_gap(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)

    weekly_check([workspace])

    (waiting,) = (await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"]
    part = waiting["if_appended"]["parts"]["movements"]
    assert "gap" not in part
    assert part["longest_gap_in_current_data_days"] == 0


# --- the number of columns, as the engine counts them ----------------------------------------


async def test_a_profile_gives_the_number_of_columns_of_a_csv_and_of_a_sheet(
    engine: Engine, tmp_path: Path
) -> None:
    import openpyxl

    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)
    csv = tmp_path / "moves.csv"
    csv.write_text("date,client,item,qty\n2026-01-01,A,X,1\n", encoding="utf-8")
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "items"
    sheet.append(["client", "item", "description"])
    sheet.append(["A", "X", "Kettle"])
    book.save(tmp_path / "master.xlsx")
    await engine.call("register_data_source", workspace=workspace, path=str(csv))
    await engine.call("register_data_source", workspace=workspace,
                      path=str(tmp_path / "master.xlsx"))

    moves = await engine.call("profile_data_source", workspace=workspace, name="moves")
    items = await engine.call("profile_data_source", workspace=workspace,
                              name="master.items")

    assert moves["column_count"] == len(moves["columns"]) == 4
    assert items["column_count"] == len(items["columns"]) == 3


async def test_a_data_updates_measurement_gives_each_files_number_of_columns(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier
) -> None:
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    month = generate_later_export("clean-baseline-3pl-next-month", tmp_path / "month", seed=1)
    _save_attachment(month.data_sources["movements"], exports)
    weekly_check([workspace])

    (waiting,) = (await engine.call("open_workspace", workspace=workspace))[
        "data_updates_waiting"]
    measured = await engine.call("measure_data_update", workspace=workspace,
                                 data_source="movements",
                                 path=str(exports / "movements_2026_01.csv"))

    for result in (waiting, measured):
        assert result["columns"]["count_in_current"] == 7
        assert result["columns"]["count_in_new"] == 7
