"""The Weekly Check's schedule: one Windows Task Scheduler task per Workspace (ADR-0008).

The task runs `inventory-lens-weekly-check <workspace>` once a week at the day and time the
Analyst confirmed, through `uvx` at the same pinned version the plugin launches the engine
with, so the Weekly Check measures exactly as the engine the Analyst confirms with does. It
runs as the Analyst, only while they are logged on (no password is stored, and the
notification reaches their desktop), and catches up at the next start when the computer was
off at that time (`StartWhenAvailable`).

The task is registered with `schtasks /Create /XML`: only the task's XML can say
`StartWhenAvailable`, and `schtasks` ships with every Windows. Scheduling is refused on any
other system; the Weekly Check command itself runs anywhere.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from inventory_lens.errors import EngineError

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DEFAULT_DAY, DEFAULT_TIME = "monday", "08:00"
COMMAND = "inventory-lens-weekly-check"
PACKAGE = "inventory-lens"
FOLDER = "\\Inventory Lens\\"
# How long one Weekly Check may run before Task Scheduler stops it.
TIME_LIMIT = "PT1H"


class SchedulingError(EngineError):
    """A schedule that cannot be set, phrased for the Analyst."""


@dataclass(frozen=True)
class Schedule:
    """Once a week: the day, and the time of day as HH:MM, in the computer's local time."""

    day: str
    time: str


def on_windows() -> bool:
    return sys.platform == "win32"


def require_windows(what: str) -> None:
    if not on_windows():
        raise SchedulingError(
            f"{what} needs Windows: the Weekly Check is scheduled with Windows Task "
            "Scheduler, and this computer runs another system. Nothing changed. Tell the "
            "Analyst plainly that the Weekly Check can only be scheduled on Windows."
        )


def schedule(day: str, time: str) -> Schedule:
    """The schedule `day` and `time` give, refused unless `day` is a day of the week and
    `time` a time of day (HH:MM, 24-hour)."""
    weekday = day.strip().lower()
    if weekday not in DAYS:
        raise SchedulingError(
            f"`day` {day!r} is not a day of the week: give one of {', '.join(DAYS)}.")
    found = re.fullmatch(r"(\d{1,2}):(\d{2})", time.strip())
    if found is None or int(found[1]) > 23 or int(found[2]) > 59:
        raise SchedulingError(
            f"`time` {time!r} is not a time of day: give it as HH:MM, 24-hour, such as "
            f"{DEFAULT_TIME!r} or '16:30'.")
    return Schedule(weekday, f"{int(found[1]):02d}:{found[2]}")


def engine_version() -> str:
    """The engine's own version: the one the plugin pins and launches."""
    return importlib.metadata.version(PACKAGE)


def pinned_version(run: list[str]) -> str | None:
    """The engine version a recorded task command pins (`inventory-lens==<version>`), or
    None when it pins none."""
    prefix = f"{PACKAGE}=="
    return next((argument[len(prefix):] for argument in run if argument.startswith(prefix)),
                None)


def uvx() -> str:
    """`uvx`, which the plugin launches the engine with, by its full path where it is found,
    so the task does not depend on the PATH it starts with."""
    return shutil.which("uvx") or "uvx"


def command(workspace: Path, version: str, launcher: str) -> tuple[str, list[str]]:
    """The program the task runs and its arguments: the Weekly Check of `workspace`, at
    the engine version `version`."""
    return launcher, ["--from", f"{PACKAGE}=={version}", COMMAND, str(workspace)]


def task_name(workspace: Path) -> str:
    """The task of the Workspace at `workspace`, in Task Scheduler's Inventory Lens folder.
    Windows paths ignore case, so neither does the name."""
    digest = hashlib.sha256(str(workspace).lower().encode("utf-8")).hexdigest()[:10]
    return f"{FOLDER}Weekly Check {digest}"


def task_xml(
    name: str, workspace: Path, export_folder: Path, when: Schedule,
    run: tuple[str, list[str]], today: date | None = None,
) -> str:
    """The task's definition, as Task Scheduler reads it with `schtasks /Create /XML`."""
    program, arguments = run
    start = f"{(today or date.today()).isoformat()}T{when.time}:00"
    description = (
        f"Inventory Lens Weekly Check of the Workspace at {workspace}: measures newer exports "
        f"in its Export Folder, {export_folder}, as Data Updates waiting for the Analyst's "
        "Confirmation, and notifies them. It changes nothing else in the Workspace."
    )
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>Inventory Lens</Author>
    <Description>{escape(description)}</Description>
    <URI>{escape(name)}</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <{when.day.capitalize()} />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>{TIME_LIMIT}</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(subprocess.list2cmdline(arguments))}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a Task Scheduler command and return what it said."""
    return subprocess.run(argv, capture_output=True, text=True, errors="replace",
                          check=False, timeout=60)


def create(name: str, xml: str) -> None:
    """Register the task `name` from `xml`, replacing any task of that name."""
    handle, path = tempfile.mkstemp(suffix=".xml", prefix="inventory-lens-task-")
    try:
        with os.fdopen(handle, "w", encoding="utf-16") as stream:
            stream.write(xml)
        result = run(["schtasks", "/Create", "/TN", name, "/XML", path, "/F"])
    finally:
        Path(path).unlink(missing_ok=True)
    if result.returncode != 0:
        said = (result.stderr or result.stdout).strip()
        raise SchedulingError(
            f"Windows Task Scheduler refused to create the Weekly Check's task {name}: "
            f"{said} Nothing changed in the Workspace."
        )


def exists(name: str) -> bool:
    return run(["schtasks", "/Query", "/TN", name, "/XML"]).returncode == 0


def delete(name: str) -> bool:
    """Delete the task `name`: False when there was none to delete."""
    return run(["schtasks", "/Delete", "/TN", name, "/F"]).returncode == 0
