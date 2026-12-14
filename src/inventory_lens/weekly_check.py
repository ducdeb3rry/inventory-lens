"""The Weekly Check (ADR-0008): `inventory-lens-weekly-check <workspace>`.

Windows Task Scheduler runs it once a week for a Workspace whose Analyst set an Export
Folder. It looks in the Export Folder for files it has not seen, measures each against every
Data Source of the confirmed Field Mapping with the same columns, as measure_data_update
does (replacing, and for Movements and Stock Snapshots appending), and leaves each
measurement waiting for the Analyst's Confirmation. A file that matches no Data Source is
recorded as unmatched. It records what it did and when in `weekly_check.yaml`, each file
measured with its first and last date (never dropped from the record, also when a newer
file's measurement takes its place as the one waiting for a Data Source), then shows
the Analyst a desktop notification when something is waiting.

It runs no LLM. It never registers a file, confirms anything or runs a Segmentation Run,
and changes nothing in the Workspace but the measurements waiting
(`proposals/data_updates.yaml`) and its own record. A file is new when its contents (its
fingerprint) are neither those of a file the Weekly Check already looked at nor those of a
registered Data Source, so nothing is measured twice, also when the same attachment is
saved again under another name. A file modified within `SETTLING_WINDOW` before the check
started may still be being written by the mail rule: it is neither read nor measured, is
recorded as not measured and so is looked at again next time. A notification that cannot be shown never fails the
Weekly Check: why is recorded instead. When the Analyst has the desktop app (its Start-menu
shortcut), clicking the notification opens the app on this Workspace (`app_launch`); else it
opens nothing, as for an Analyst who uses only the plugin. It runs on any system; only
scheduling it needs Windows.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from inventory_lens import app_launch, data_sources, notifications
from inventory_lens.errors import EngineError
from inventory_lens.server import measure_export
from inventory_lens.workspace import Workspace, now

# What one Weekly Check found, as its record says.
MEASURED, NOTHING_MEASURED, NOTHING_NEW, SKIPPED = (
    "measured", "nothing_measured", "nothing_new", "skipped")
UNMATCHED, NOT_MEASURED = "unmatched", "not_measured"
# A file the mail rule saved to the Export Folder less than this many seconds before the check
# started may still be being written: it is not read or measured, and is looked at again next
# time. (Not a setting.)
SETTLING_WINDOW = 5 * 60


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="inventory-lens-weekly-check",
        description="Measure the newer exports in a Workspace's Export Folder as Data Updates "
                    "waiting for the Analyst's Confirmation. Changes nothing else.")
    parser.add_argument("workspace", help="the Workspace folder, such as .../inventory-lens")
    options = parser.parse_args(argv)
    workspace = Workspace.find(options.workspace)
    if workspace is None:
        print(f"No Workspace at {Path(options.workspace).expanduser().resolve()}: nothing "
              "was checked.", file=sys.stderr)
        return 1
    if workspace.weekly_check is None:
        print(f"The Workspace at {workspace.root} has no Export Folder: skipped, nothing "
              "changed.")
        return 0
    try:
        entry = check(workspace)
    except EngineError as error:  # such as a Workspace that stays busy: said plainly
        print(f"Weekly Check of {workspace.root} stopped: {error}", file=sys.stderr)
        return 1
    print(_summary(workspace, entry))
    return 0


def check(workspace: Workspace) -> dict[str, Any]:
    """Run the Weekly Check of `workspace`, whose Export Folder is set, and return what it
    recorded."""
    setting = workspace.weekly_check
    assert setting is not None
    folder = Path(setting["export_folder"])
    entry: dict[str, Any] = {"checked_at": now(), "export_folder": str(folder)}
    reason = _cannot_check(workspace, folder)
    if reason is not None:
        entry.update(outcome=SKIPPED, reason=reason, files=[])
        workspace.record_weekly_check_run(entry)
        return entry
    files = []
    seen = _seen(workspace)
    settled = time.time() - SETTLING_WINDOW
    for path in _exports(folder):
        if (still := _still_being_written(path, settled)) is not None:
            files.append(still)
            continue
        try:
            fingerprint = data_sources.fingerprint(path)
        except OSError:
            continue  # gone, or still being written: looked at again next week
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        files += _measure(workspace, path, fingerprint)
    measured = [found for found in files if found["outcome"] == MEASURED]
    entry.update(outcome=MEASURED if measured else NOTHING_MEASURED if files else NOTHING_NEW,
                 files=files)
    if measured:
        entry.update(_notify(workspace, measured))
    workspace.record_weekly_check_run(entry)
    return entry


def _still_being_written(path: Path, settled: float) -> dict[str, Any] | None:
    """The record of a file modified after `settled` (a time, in seconds since the epoch),
    which the mail rule may still be writing, or None. Such a file is not read, so no
    fingerprint is kept of it and it is not counted as seen."""
    try:
        modified = path.stat().st_mtime
    except OSError:
        return None  # gone: the fingerprint below fails the same way
    if modified <= settled:
        return None
    minutes = SETTLING_WINDOW // 60
    return {"file": path.name, "path": str(path.resolve()),
            "modified_at": datetime.fromtimestamp(modified, UTC).isoformat(timespec="seconds"),
            "outcome": NOT_MEASURED,
            "reason": f"still being written: it was modified less than {minutes} minutes "
                      "before the check started. It is looked at again next time."}


def _cannot_check(workspace: Workspace, folder: Path) -> str | None:
    if not folder.is_dir():
        return f"the Export Folder {folder} is not there"
    if workspace.data_landscape().get("field_mapping") is None:
        return "no Field Mapping is confirmed to measure through"
    return None


def _seen(workspace: Workspace) -> set[str]:
    """The fingerprints of what is not new: the files earlier Weekly Checks looked at (but
    those they could not measure, which are tried again) and the registered Data Sources'
    files."""
    seen = {str(found["fingerprint"]) for check in workspace.weekly_check_runs()
            for found in check.get("files") or [] if found.get("outcome") != NOT_MEASURED}
    return seen | {str(source["fingerprint"]) for source in workspace.data_sources()}


def _exports(folder: Path) -> list[Path]:
    """The files in the Export Folder (not in folders below it) that could be a Data Source,
    oldest first, so that the newest measurement of a Data Source is the one that waits."""
    found = [path for path in folder.iterdir()
             if path.is_file() and path.suffix.lower() in data_sources.SUPPORTED_FORMATS
             and not path.name.startswith((".", "~$"))]
    return sorted(found, key=lambda path: (path.stat().st_mtime, path.name))


def _measure(workspace: Workspace, path: Path, fingerprint: str) -> list[dict[str, Any]]:
    """Measure each Data Source the file at `path` holds (one per sheet of a workbook)."""
    about = {"file": path.name, "path": str(path.resolve()), "fingerprint": fingerprint,
             "modified_at": datetime.fromtimestamp(path.stat().st_mtime, UTC)
             .isoformat(timespec="seconds")}
    try:
        records = data_sources.describe(str(path))
    except Exception as error:
        return [{**about, "outcome": NOT_MEASURED, "reason": str(error)}]
    found = []
    for record in records:
        sheet = {"sheet": record["sheet"]} if "sheet" in record else {}
        try:
            measured, columns = measure_export(workspace, record)
        except Exception as error:  # one file never stops the others being measured
            found.append({**about, **sheet, "outcome": NOT_MEASURED, "reason": str(error)})
            continue
        if measured:
            dates = next((found for found in measured.values() if found), None)
            found.append({**about, **sheet, "outcome": MEASURED,
                          "data_sources": list(measured),
                          **({"dates": dates} if dates else {})})
        else:
            found.append({**about, **sheet, "outcome": UNMATCHED, "columns": columns})
    return found


def _notify(workspace: Workspace, measured: list[dict[str, Any]]) -> dict[str, Any]:
    """Notify the Analyst, and say how it went: `notification` (shown, not shown or failed,
    with why) and whether clicking it opens the desktop app on this Workspace
    (`notification_opens_app`, and when not, why: `notification_opens_nothing`)."""
    files = ", ".join(dict.fromkeys(found["file"] for found in measured))
    who = f" ({workspace.organization})" if workspace.organization else ""
    body = (f"The Weekly Check measured {files} for the Workspace at {workspace.root}{who}. "
            "Open it in Inventory Lens to look at the measurements and decide.")
    opening = app_launch.prepare(workspace.root)
    said: dict[str, Any] = {"notification_opens_app": opening.link is not None}
    if opening.link is None:
        said["notification_opens_nothing"] = opening.reason
    try:
        notifications.notify("Inventory Lens: new data waiting", body, opening.link)
    except notifications.NotShown as reason:
        return {"notification": f"not shown: {reason}", **said}
    except Exception as error:  # a failed notification never fails the Weekly Check
        return {"notification": f"failed: {error}", **said}
    return {"notification": "shown", **said}


def _summary(workspace: Workspace, entry: dict[str, Any]) -> str:
    said = f"Weekly Check of {workspace.root}: {entry['outcome']}"
    if entry.get("reason"):
        said += f" ({entry['reason']})"
    for found in entry["files"]:
        said += f"\n- {found['file']}: {found['outcome']}"
        if found.get("data_sources"):
            said += f" against {', '.join(found['data_sources'])}"
    if entry.get("notification"):
        said += f"\nNotification: {entry['notification']}"
    return said


if __name__ == "__main__":
    raise SystemExit(main())
