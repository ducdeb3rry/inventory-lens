"""The desktop notification the Weekly Check shows when new measurements are waiting.

On Windows it is a toast shown by Windows PowerShell 5.1, which ships with every Windows 10
and 11 and reaches the toast API (WinRT) directly: nothing to install, and nothing added to
the engine's dependencies on the systems that never show it. The toast is shown under
PowerShell's own application ID, so it needs no registration. Its text is handed to the
script in environment variables and escaped there, never written into the script.

When the desktop app is available (`inventory_lens.app_launch`), the toast also opens it on
the Workspace: clicking the toast, or its "Open in Inventory Lens" button, starts the
shortcut whose path it is given, by a "protocol" activation of that path. Without one, the
toast opens nothing, as it always has.

A notification that cannot be shown raises; the Weekly Check records why and carries on.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

TITLE_VARIABLE = "INVENTORY_LENS_NOTIFICATION_TITLE"
BODY_VARIABLE = "INVENTORY_LENS_NOTIFICATION_BODY"
OPENS_VARIABLE = "INVENTORY_LENS_NOTIFICATION_OPENS"
OPEN_BUTTON = "Open in Inventory Lens"
# Windows PowerShell's application ID, under which a script may show a toast.
APP_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"

SCRIPT = f"""$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:{TITLE_VARIABLE})
$body = [System.Security.SecurityElement]::Escape($env:{BODY_VARIABLE})
$launch = ''
$actions = ''
if ($env:{OPENS_VARIABLE}) {{
  $opens = [System.Security.SecurityElement]::Escape($env:{OPENS_VARIABLE})
  $launch = " activationType=`"protocol`" launch=`"$opens`""
  $actions = "<actions><action content=`"{OPEN_BUTTON}`" activationType=`"protocol`" arguments=`"$opens`" /></actions>"
}}
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast$launch><visual><binding template=`"ToastGeneric`"><text>$title</text><text>$body</text></binding></visual>$actions</toast>")
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast)
"""


class NotificationError(Exception):
    """The notification could not be shown."""


class NotShown(NotificationError):
    """There is no desktop notification on this system."""


def on_windows() -> bool:
    return sys.platform == "win32"


def run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, env=env, capture_output=True, text=True, errors="replace",
                          check=False, timeout=60)


def notify(title: str, body: str, opens: Path | None = None) -> None:
    """Show the Analyst a desktop notification, or raise NotificationError saying why it
    could not be shown. Clicking it starts the shortcut at `opens`, when given."""
    if not on_windows():
        raise NotShown("desktop notifications are shown on Windows only")
    encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
    argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    env = {**os.environ, TITLE_VARIABLE: title, BODY_VARIABLE: body}
    env.pop(OPENS_VARIABLE, None)
    if opens is not None:
        env[OPENS_VARIABLE] = str(opens)
    try:
        result = run(argv, env)
    except (OSError, subprocess.SubprocessError) as error:
        raise NotificationError(str(error)) from error
    if result.returncode != 0:
        raise NotificationError((result.stderr or result.stdout).strip()
                                or f"PowerShell exited with {result.returncode}")
