"""A real Windows scheduled task for the Weekly Check, created, read back and deleted once.

Run only where INVENTORY_LENS_REAL_SCHEDULED_TASK is set, on Windows: the Windows job of
.github/workflows/platforms.yml sets it. Everywhere else it is skipped, so Seam 1 never
touches the computer's Task Scheduler.
"""

from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from inventory_lens import scheduling

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not os.environ.get("INVENTORY_LENS_REAL_SCHEDULED_TASK"),
    reason="creates a real scheduled task: Windows, in the platforms workflow only",
)

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def test_a_real_weekly_check_task_is_created_read_back_and_deleted(tmp_path: Path) -> None:
    workspace, exports = tmp_path / "inventory-lens", tmp_path / "exports"
    workspace.mkdir()
    exports.mkdir()
    name = scheduling.task_name(workspace)
    program, arguments = scheduling.command(workspace, scheduling.engine_version(),
                                            scheduling.uvx())
    xml = scheduling.task_xml(name, workspace, exports, scheduling.schedule("wednesday", "06:15"),
                              (program, arguments))
    assert not scheduling.exists(name)
    try:
        scheduling.create(name, xml)
        scheduling.create(name, xml)  # setting it again replaces it

        result = scheduling.run(["schtasks", "/Query", "/TN", name, "/XML"])
        assert result.returncode == 0, result.stderr
        task = ElementTree.fromstring(result.stdout.strip().split("?>", 1)[-1])
        trigger = task.find("t:Triggers/t:CalendarTrigger", NS)
        assert trigger is not None
        assert trigger.find("t:ScheduleByWeek/t:DaysOfWeek/t:Wednesday", NS) is not None
        start = trigger.find("t:StartBoundary", NS)
        assert start is not None and (start.text or "").endswith("T06:15:00")
        assert task.findtext("t:Settings/t:StartWhenAvailable", namespaces=NS) == "true"
        assert task.findtext("t:Actions/t:Exec/t:Command", namespaces=NS) == program
        assert "inventory-lens-weekly-check" in (
            task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS) or "")
    finally:
        deleted = scheduling.delete(name)
    assert deleted
    assert not scheduling.exists(name)
