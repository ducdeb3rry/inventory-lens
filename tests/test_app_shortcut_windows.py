"""A real Windows shortcut for the app, created, read back and deleted once.

Run only where INVENTORY_LENS_REAL_SHORTCUT is set, on Windows: the Windows job of
.github/workflows/platforms.yml sets it. It writes the shortcut in a temporary folder, not
the runner's Start menu. Everywhere else it is skipped, so Seam 1 never runs PowerShell.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from inventory_lens import scheduling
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
