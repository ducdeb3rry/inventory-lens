"""The app's own settings for the Analyst on this computer: the language of its screens, the
folder it last looked for Workspaces in, and whether they answered the offer of a Start-menu
shortcut. They are kept in one small JSON file in the Analyst's settings folder, never in a
Workspace, and hold no keys or data."""

from __future__ import annotations

import json
import locale
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from inventory_lens.app import strings

FILE_NAME = "settings.json"

# The Analyst's answer to the offer of a Start-menu shortcut.
SHORTCUT_CREATED = "created"
SHORTCUT_DECLINED = "declined"


@dataclass
class Settings:
    language: str
    last_folder: str | None = None
    shortcut: str | None = None


def folder() -> Path:
    """Where the settings file lives: the Analyst's application-settings folder."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Inventory Lens"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Inventory Lens"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "inventory-lens"


def system_language() -> str:
    """Vietnamese when the computer's language is Vietnamese, else English."""
    try:
        name = locale.getlocale()[0] or ""
    except ValueError:
        name = ""
    return "vi" if name.lower().startswith(("vi", "vietnamese")) else strings.DEFAULT_LANGUAGE


def load(path: Path | None = None) -> Settings:
    """The saved settings, or the defaults where there are none or the file is unreadable."""
    path = path or folder() / FILE_NAME
    try:
        saved: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    last_folder = saved.get("last_folder")
    shortcut = saved.get("shortcut")
    return Settings(
        language=strings.language(saved.get("language") or system_language()),
        last_folder=last_folder if isinstance(last_folder, str) else None,
        shortcut=shortcut if shortcut in (SHORTCUT_CREATED, SHORTCUT_DECLINED) else None,
    )


def save(settings: Settings, path: Path | None = None) -> None:
    """Write `settings`, replacing the file whole so it is never left half written."""
    path = path or folder() / FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    os.replace(partial, path)
