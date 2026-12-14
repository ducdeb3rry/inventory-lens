"""A real Windows shortcut for the app, created, read back and deleted once; the shortcut the
Weekly Check's notification opens the app on a Workspace with, written from it; and that
notification's toast, as Windows' toast API reads it.

Run only where INVENTORY_LENS_REAL_SHORTCUT is set, on Windows: the Windows job of
.github/workflows/platforms.yml sets it. It writes the shortcut in a temporary folder, not
the runner's Start menu. Everywhere else it is skipped, so Seam 1 never runs PowerShell.
"""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from inventory_lens import app_launch, notifications, scheduling
from inventory_lens.app import shortcut

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not os.environ.get("INVENTORY_LENS_REAL_SHORTCUT"),
    reason="creates a real shortcut: Windows, in the platforms workflow only",
)


def test_a_real_shortcut_is_created_read_back_and_deleted(tmp_path: Path) -> None:
    link = tmp_path / "Start Menu" / "Programs" / shortcut.LINK_NAME
    assert not shortcut.exists(link)
    try:
        assert shortcut.create(link, version="0.5.0") == link
        shortcut.create(link, version="0.5.0")  # creating it again replaces it
        assert shortcut.exists(link)

        written = shortcut.read(link)
        assert Path(written.target) == Path(scheduling.uvx())
        assert written.arguments == "--from inventory-lens[app]==0.5.0 inventory-lens-app"
        assert Path(written.start_in) == Path.home()
        assert written.window_style == shortcut.MINIMIZED
    finally:
        link.unlink(missing_ok=True)
    assert not shortcut.exists(link)


def test_a_real_shortcut_opening_the_app_on_a_workspace_is_written_from_the_start_menu_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Weekly Check's notification opens the app through this shortcut (issue #95): the
    Start-menu shortcut's command, read back from Windows, with the Workspace added."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    link = app_launch.link_path()
    workspace = tmp_path / "Linh Tran" / "inventory-lens"
    shortcut.create(link, version="0.5.0")

    opening = app_launch.prepare(workspace)

    assert opening.reason is None
    assert opening.link == app_launch.open_link(workspace) and opening.link.is_file()
    written = app_launch.read(opening.link)
    assert Path(written.target) == Path(scheduling.uvx())
    assert written.arguments == (
        f'--from inventory-lens[app]==0.5.0 inventory-lens-app --workspace "{workspace}"')
    assert written.window_style == app_launch.MINIMIZED

    link.unlink()  # without the Start-menu shortcut, nothing opens
    assert app_launch.prepare(workspace).link is None


def test_windows_reads_the_toast_that_opens_the_shortcut(tmp_path: Path) -> None:
    """The toast's XML, with its launch and its button, as Windows' toast API reads it; the
    toast is built but not shown."""
    opens = tmp_path / "Open" / "Workspace 0123456789.lnk"
    script = notifications.SCRIPT.rsplit("\n", 2)[0] + "\n$xml.GetXml()\n"
    assert ".Show(" not in script
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=120, check=False,
        env={**os.environ, notifications.TITLE_VARIABLE: "Inventory Lens: new data waiting",
             notifications.BODY_VARIABLE: 'Measured "movements.csv" & <more>',
             notifications.OPENS_VARIABLE: str(opens)})
    assert result.returncode == 0, result.stderr
    toast = ElementTree.fromstring(result.stdout.strip())
    assert toast.get("activationType") == "protocol"
    assert toast.get("launch") == str(opens)
    action = toast.find("actions/action")
    assert action is not None
    assert action.get("activationType") == "protocol"
    assert action.get("arguments") == str(opens)
    assert action.get("content") == notifications.OPEN_BUTTON
    texts = [text.text for text in toast.iter("text")]
    assert texts == ["Inventory Lens: new data waiting", 'Measured "movements.csv" & <more>']
