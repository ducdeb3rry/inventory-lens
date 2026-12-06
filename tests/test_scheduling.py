"""The Windows Task Scheduler call the Weekly Check is scheduled with, and the desktop
notification it shows, unit-tested without running either: the exact `schtasks` command
lines, the task's XML, and the PowerShell command of the toast."""

from __future__ import annotations

import base64
import json
import subprocess
import tomllib
import xml.etree.ElementTree as ElementTree
from datetime import date
from pathlib import Path

import pytest

from inventory_lens import notifications, scheduling

ROOT = Path(__file__).resolve().parents[1]
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
UVX = r"C:\Users\linh\.local\bin\uvx.exe"
WORKSPACE = Path(r"C:\Users\linh\Documents\Kho Linh\inventory-lens")
EXPORTS = Path(r"C:\Users\linh\Documents\WMS exports")


def _task(day: str = "monday", time: str = "08:00") -> ElementTree.Element:
    xml = scheduling.task_xml(
        scheduling.task_name(WORKSPACE), WORKSPACE, EXPORTS, scheduling.schedule(day, time),
        scheduling.command(WORKSPACE, "0.4.0", UVX), today=date(2026, 12, 4))
    assert xml.startswith('<?xml version="1.0" encoding="UTF-16"?>')
    return ElementTree.fromstring(xml.split("?>", 1)[1])


def _text(task: ElementTree.Element, path: str) -> str:
    found = task.find(path, NS)
    assert found is not None, path
    return found.text or ""


def test_the_task_runs_once_a_week_at_the_time_given_and_catches_up_at_the_next_start() -> None:
    task = _task("thursday", "17:45")

    assert _text(task, "t:Triggers/t:CalendarTrigger/t:StartBoundary") == "2026-12-04T17:45:00"
    week = task.find("t:Triggers/t:CalendarTrigger/t:ScheduleByWeek", NS)
    assert week is not None
    assert _text(week, "t:WeeksInterval") == "1"
    days = week.find("t:DaysOfWeek", NS)
    assert days is not None
    assert [child.tag.split("}")[1] for child in days] == ["Thursday"]
    assert _text(task, "t:Settings/t:StartWhenAvailable") == "true"
    assert _text(task, "t:Settings/t:DisallowStartIfOnBatteries") == "false"
    assert _text(task, "t:Settings/t:MultipleInstancesPolicy") == "IgnoreNew"
    # As the Analyst, only while they are logged on: no password is stored, and the
    # notification reaches their desktop.
    assert _text(task, "t:Principals/t:Principal/t:LogonType") == "InteractiveToken"
    assert _text(task, "t:Principals/t:Principal/t:RunLevel") == "LeastPrivilege"


def test_the_task_runs_the_weekly_check_command_at_the_plugins_pinned_version() -> None:
    task = _task()

    assert _text(task, "t:Actions/t:Exec/t:Command") == UVX
    assert _text(task, "t:Actions/t:Exec/t:Arguments") == (
        f'--from inventory-lens==0.4.0 inventory-lens-weekly-check "{WORKSPACE}"')
    assert str(EXPORTS) in _text(task, "t:RegistrationInfo/t:Description")


def test_the_command_pins_the_version_the_plugin_launches() -> None:
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    pin = next(arg for arg in manifest["mcpServers"]["inventory-lens"]["args"]
               if arg.startswith("inventory-lens=="))

    program, arguments = scheduling.command(WORKSPACE, scheduling.engine_version(), UVX)

    assert pin == f"inventory-lens=={version}"
    assert arguments[:3] == ["--from", pin, "inventory-lens-weekly-check"]
    assert arguments[3] == str(WORKSPACE)


def test_each_workspace_has_its_own_task_name() -> None:
    name = scheduling.task_name(WORKSPACE)
    other = scheduling.task_name(WORKSPACE.parent / "inventory-lens-2")

    assert name.startswith("\\Inventory Lens\\Weekly Check ")
    assert name != other
    assert name == scheduling.task_name(Path(str(WORKSPACE).upper()))  # Windows ignores case
    assert not any(char in name.split("\\")[-1] for char in '/:*?"<>|')


@pytest.mark.parametrize(("day", "time"), [("Someday", "08:00"), ("monday", "8"),
                                           ("monday", "24:00"), ("monday", "07:60")])
def test_a_schedule_is_a_day_of_the_week_and_a_time(day: str, time: str) -> None:
    with pytest.raises(scheduling.SchedulingError):
        scheduling.schedule(day, time)


def test_days_and_times_are_read_as_written() -> None:
    assert scheduling.schedule("Friday", "7:05") == scheduling.Schedule("friday", "07:05")


class Recorded:
    def __init__(self, returncode: int = 0, stderr: str = "") -> None:
        self.calls: list[list[str]] = []
        self.xml: list[str] = []
        self.returncode, self.stderr = returncode, stderr

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if "/XML" in argv and argv[1] == "/Create":
            self.xml.append(Path(argv[argv.index("/XML") + 1]).read_text(encoding="utf-16"))
        return subprocess.CompletedProcess(argv, self.returncode, "", self.stderr)


def test_creating_replacing_querying_and_deleting_are_these_schtasks_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = Recorded()
    monkeypatch.setattr(scheduling, "run", recorded)
    name = scheduling.task_name(WORKSPACE)

    scheduling.create(name, "<Task />")
    assert scheduling.exists(name)
    assert scheduling.delete(name)

    create, query, delete = recorded.calls
    assert create[:4] == ["schtasks", "/Create", "/TN", name]
    assert create[4] == "/XML" and create[6:] == ["/F"]  # /F replaces a task of that name
    assert not Path(create[5]).exists()  # the XML file is removed once registered
    assert recorded.xml == ["<Task />"]
    assert query == ["schtasks", "/Query", "/TN", name, "/XML"]
    assert delete == ["schtasks", "/Delete", "/TN", name, "/F"]


def test_a_task_scheduler_refusal_is_reported_with_its_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduling, "run", Recorded(1, "ERROR: Access is denied."))

    with pytest.raises(scheduling.SchedulingError, match="Access is denied"):
        scheduling.create(scheduling.task_name(WORKSPACE), "<Task />")
    assert not scheduling.exists("anything")
    assert not scheduling.delete("anything")


def test_the_notification_is_a_windows_powershell_toast_with_the_text_passed_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[list[str], dict[str, str]]] = []

    def run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        seen.append((argv, env))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(notifications, "on_windows", lambda: True)
    monkeypatch.setattr(notifications, "run", run)

    notifications.notify("Inventory Lens", 'Waiting: "movements" <2026> & more')

    ((argv, env),) = seen
    assert argv[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    script = base64.b64decode(argv[4]).decode("utf-16-le")
    assert "ToastNotificationManager" in script
    assert "SecurityElement]::Escape" in script
    # The text reaches the script as environment variables, never inside it.
    assert "movements" not in script
    assert env["INVENTORY_LENS_NOTIFICATION_TITLE"] == "Inventory Lens"
    assert env["INVENTORY_LENS_NOTIFICATION_BODY"] == 'Waiting: "movements" <2026> & more'


def test_a_failed_toast_or_another_system_raises_a_notification_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(notifications, "on_windows", lambda: True)
    monkeypatch.setattr(notifications, "run", lambda argv, env: subprocess.CompletedProcess(
        argv, 1, "", "Cannot find type [Windows.UI.Notifications.ToastNotificationManager]"))
    with pytest.raises(notifications.NotificationError, match="ToastNotificationManager"):
        notifications.notify("Inventory Lens", "text")

    monkeypatch.setattr(notifications, "on_windows", lambda: False)
    with pytest.raises(notifications.NotShown, match="Windows"):
        notifications.notify("Inventory Lens", "text")


def test_the_version_a_task_pins_is_read_back_from_its_command() -> None:
    program, arguments = scheduling.command(Path("C:/work/inventory-lens"), "0.3.2", "uvx")

    assert scheduling.pinned_version([program, *arguments]) == "0.3.2"


def test_a_command_that_pins_no_version_has_none_to_report() -> None:
    assert scheduling.pinned_version(["uvx", "inventory-lens-weekly-check", "C:/work"]) is None
    assert scheduling.pinned_version([]) is None
