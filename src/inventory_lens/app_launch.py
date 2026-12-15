"""How the Weekly Check's notification opens the desktop app on its Workspace (issue #95).

The app is available to the notification when the Analyst agreed to its Start-menu shortcut
(`Inventory Lens.lnk`, created by the app only on their yes) and the shortcut is still there,
running `uvx --from "inventory-lens[app]==<version>" inventory-lens-app` as the app wrote it.
The notification then opens that same app, at that same pinned version, with
`--workspace <the Workspace>` added: the Weekly Check writes a second shortcut, in the app's
settings folder, one per Workspace, and the toast opens it when the Analyst clicks it (a
"protocol" activation of the shortcut's path, which Windows starts as it starts any
shortcut). No URL protocol is registered, so no web page can start the app.

Without the Start-menu shortcut (an Analyst who uses only the plugin, or who declined the
shortcut), or when it no longer holds the command the app wrote (changed by hand), the
notification is shown as before: it opens nothing.

Shortcuts are read and written with Windows' own WScript.Shell through PowerShell, both of
which ship with every Windows, so no library is needed. Their values reach PowerShell as
environment variables, never inside the script, so no path can change what it does. The app
itself treats `--workspace` as untrusted: it only opens an existing Workspace at that path.

The engine and the plugin import this module; it imports nothing from the app.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PACKAGE = "inventory-lens"
EXTRA = "app"
COMMAND = "inventory-lens-app"
WORKSPACE_OPTION = "--workspace"
LINK_NAME = "Inventory Lens.lnk"
# Where the per-Workspace shortcuts live, in the app's settings folder.
SETTINGS_FOLDER = "Inventory Lens"
OPEN_FOLDER = "Open"
# WScript.Shell's window styles: 7 starts the program minimized, behind the app's window.
MINIMIZED = 7
# The programs a Start-menu shortcut the app wrote may start: uv's `uvx`.
LAUNCHERS = ("uvx", "uvx.exe")
# A version as `uv` pins it: digits and dots, with an optional pre- or post-release tail.
VERSION = re.compile(r"[0-9]+(\.[0-9]+)*([.-]?[A-Za-z0-9]+)*")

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
    """A shortcut that could not be read or written, with what Windows said."""


@dataclass(frozen=True)
class Shortcut:
    target: str
    arguments: str
    start_in: str
    window_style: int


def on_windows() -> bool:
    return sys.platform == "win32"


def roaming() -> Path:
    """The Analyst's roaming application-data folder (%APPDATA%)."""
    return Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))


def start_menu() -> Path:
    """The Analyst's own Start-menu Programs folder."""
    return roaming() / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def link_path() -> Path:
    """The app's Start-menu shortcut."""
    return start_menu() / LINK_NAME


def open_link(workspace: Path) -> Path:
    """The shortcut that opens the app on the Workspace at `workspace`, in the app's settings
    folder. Windows paths ignore case, so neither does its name."""
    digest = hashlib.sha256(str(workspace).lower().encode("utf-8")).hexdigest()[:10]
    return roaming() / SETTINGS_FOLDER / OPEN_FOLDER / f"Workspace {digest}.lnk"


def command(version: str, launcher: str, workspace: Path | None = None) -> tuple[str, list[str]]:
    """The program that starts the app at `version`, and its arguments: on the Workspace at
    `workspace`, when given."""
    arguments = ["--from", f"{PACKAGE}[{EXTRA}]=={version}", COMMAND]
    if workspace is not None:
        arguments += [WORKSPACE_OPTION, str(workspace)]
    return launcher, arguments


def pinned_version(shortcut: Shortcut) -> str | None:
    """The app version the Start-menu shortcut pins, when it holds exactly the command the
    app wrote (`uvx --from inventory-lens[app]==<version> inventory-lens-app`), else None."""
    if Path(shortcut.target.replace("\\", "/")).name.lower() not in LAUNCHERS:
        return None
    parts = shortcut.arguments.split()
    prefix = f"{PACKAGE}[{EXTRA}]=="
    if len(parts) != 3 or parts[0] != "--from" or parts[2] != COMMAND \
            or not parts[1].startswith(prefix):
        return None
    version = parts[1][len(prefix):]
    return version if VERSION.fullmatch(version) else None


def run(argv: list[str], values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run PowerShell with `values` added to its environment, and return what it said."""
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False,
                          timeout=60, env={**os.environ, **values})


def powershell(script: str, values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", script], values)


def read(link: Path) -> Shortcut:
    """The shortcut at `link`, as Windows reads it back."""
    result = powershell(READ_SCRIPT, {"INVENTORY_LENS_LINK": str(link)})
    if result.returncode != 0:
        raise ShortcutError((result.stderr or result.stdout).strip()
                            or f"exit code {result.returncode}")
    target, arguments, start_in, style = (result.stdout.splitlines() + ["", "", "", "0"])[:4]
    try:
        window_style = int(style or 0)
    except ValueError:
        window_style = 0
    return Shortcut(target, arguments, start_in, window_style)


def write(link: Path, program: str, arguments: list[str]) -> Path:
    """Create (or replace) the shortcut at `link`, starting `program` with `arguments`
    minimized, in the Analyst's home folder, and return where it is."""
    link.parent.mkdir(parents=True, exist_ok=True)
    result = powershell(CREATE_SCRIPT, {
        "INVENTORY_LENS_LINK": str(link),
        "INVENTORY_LENS_TARGET": program,
        "INVENTORY_LENS_ARGUMENTS": subprocess.list2cmdline(arguments),
        "INVENTORY_LENS_START_IN": str(Path.home()),
    })
    if result.returncode != 0:
        raise ShortcutError((result.stderr or result.stdout).strip()
                            or f"exit code {result.returncode}")
    return link


@dataclass(frozen=True)
class Opening:
    """What the notification opens: the shortcut starting the app on the Workspace (None when
    it opens nothing), and why not, when it does not."""

    link: Path | None
    reason: str | None = None


def prepare(workspace: Path, start_menu_link: Path | None = None) -> Opening:
    """The shortcut that opens the app on the Workspace at `workspace`, written now from the
    Start-menu shortcut the Analyst agreed to; or why there is none, and the notification
    then opens nothing. Never raises: a notification is shown either way."""
    if not on_windows():
        return Opening(None, "the app is opened from a notification on Windows only")
    agreed = start_menu_link or link_path()
    if not agreed.is_file():
        return Opening(None, "the app's Start-menu shortcut is not there")
    try:
        shortcut = read(agreed)
        version = pinned_version(shortcut)
        if version is None:
            return Opening(None, "the app's Start-menu shortcut does not hold the command "
                                 "the app wrote")
        program, arguments = command(version, shortcut.target, workspace)
        return Opening(write(open_link(workspace), program, arguments))
    except (ShortcutError, OSError, subprocess.SubprocessError) as error:
        return Opening(None, f"the shortcut opening the app could not be written: {error}")
