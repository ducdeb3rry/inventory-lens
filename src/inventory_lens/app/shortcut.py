"""The Start-menu shortcut that opens the app on Windows, created only once the Analyst agrees.

Like the Weekly Check's scheduled task, the shortcut starts the app through `uvx` at the
version running now, `uvx --from "inventory-lens[app]==<version>" inventory-lens-app`, so it
opens the same app the Analyst agreed from. It is written with Windows' own WScript.Shell
through PowerShell, both of which ship with every Windows, so no library is needed. uvx's
console window starts minimized, behind the app's window. On any other system no shortcut
is offered.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from inventory_lens import scheduling

LINK_NAME = "Inventory Lens.lnk"
COMMAND = "inventory-lens-app"
EXTRA = "app"
# WScript.Shell's window styles: 7 starts the program minimized.
MINIMIZED = 7

# The shortcut's values reach PowerShell as environment variables, never inside the script,
# so no path or version can change what the script does.
CREATE_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:INVENTORY_LENS_LINK); "
    "$link.TargetPath = $env:INVENTORY_LENS_TARGET; "
    "$link.Arguments = $env:INVENTORY_LENS_ARGUMENTS; "
    "$link.WorkingDirectory = $env:INVENTORY_LENS_START_IN; "
    "$link.Description = 'Inventory Lens'; "
    f"$link.WindowStyle = {MINIMIZED}; "
    "$link.Save()"
)
READ_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:INVENTORY_LENS_LINK); "
    "$link.TargetPath; $link.Arguments; $link.WorkingDirectory; $link.WindowStyle"
)


class ShortcutError(Exception):
    """A shortcut that could not be created, with what Windows said."""


@dataclass(frozen=True)
class Shortcut:
    target: str
    arguments: str
    start_in: str
    window_style: int


def on_windows() -> bool:
    return sys.platform == "win32"


def supported() -> bool:
    """Whether the app offers a Start-menu shortcut on this computer: on Windows only."""
    return on_windows()


def start_menu() -> Path:
    """The Analyst's own Start-menu Programs folder."""
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def link_path() -> Path:
    return start_menu() / LINK_NAME


def exists(link: Path | None = None) -> bool:
    return (link or link_path()).is_file()


def command(version: str, launcher: str) -> tuple[str, list[str]]:
    """The program the shortcut runs and its arguments: the app at `version`."""
    return launcher, ["--from", f"{scheduling.PACKAGE}[{EXTRA}]=={version}", COMMAND]


def run(argv: list[str], values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run PowerShell with `values` added to its environment, and return what it said."""
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False,
                          timeout=60, env={**os.environ, **values})


def _powershell(script: str, values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", script], values)


def create(link: Path | None = None, version: str | None = None,
           launcher: str | None = None) -> Path:
    """Create (or replace) the shortcut at `link`, by default in the Start menu, and return
    where it is. Call this only once the Analyst has agreed."""
    if not supported():
        raise ShortcutError("a Start-menu shortcut can only be created on Windows.")
    link = link or link_path()
    program, arguments = command(version or scheduling.engine_version(),
                                 launcher or scheduling.uvx())
    link.parent.mkdir(parents=True, exist_ok=True)
    result = _powershell(CREATE_SCRIPT, {
        "INVENTORY_LENS_LINK": str(link),
        "INVENTORY_LENS_TARGET": program,
        "INVENTORY_LENS_ARGUMENTS": subprocess.list2cmdline(arguments),
        "INVENTORY_LENS_START_IN": str(Path.home()),
    })
    if result.returncode != 0:
        said = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
        raise ShortcutError(said)
    return link


def read(link: Path) -> Shortcut:
    """The shortcut at `link`, as Windows reads it back."""
    result = _powershell(READ_SCRIPT, {"INVENTORY_LENS_LINK": str(link)})
    if result.returncode != 0:
        raise ShortcutError((result.stderr or result.stdout).strip())
    target, arguments, start_in, style = (result.stdout.splitlines() + ["", "", "", "0"])[:4]
    return Shortcut(target, arguments, start_in, int(style or 0))
