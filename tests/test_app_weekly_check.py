"""The desktop app and the Weekly Check together (issue #95).

- The Weekly Check's notification opens the app on its Workspace when the app is available
  (its Start-menu shortcut, which the Analyst agreed to, is there), through a shortcut that
  runs the same pinned command with `--workspace <the Workspace>`; otherwise it opens
  nothing, as for an Analyst who uses only the plugin. PowerShell is recorded, not run.
- `--workspace` is untrusted: the app only opens an existing Workspace at exactly that
  absolute path, and never creates one, confirms anything or changes anything because of it.
- Opened that way on a Workspace whose measurements wait, the app shows them in its Data tab
  (the app's server started for real, spoken to over HTTP).
- Setting, showing and removing the Weekly Check from the app go through the engine's own
  tools, whose dialogs are Confirm cards: only the Analyst's accepting one changes anything.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from conftest import Engine
from inventory_lens import app_launch, notifications, scheduling
from inventory_lens.app import main as app_main
from inventory_lens.app import settings as app_settings
from inventory_lens.app import web
from inventory_lens.app.engine_host import PAGE
from inventory_lens.weekly_check import main as weekly_check
from inventory_lens.workspace import Workspace
from synthetic import generate_later_export
from test_app_server import Running, app  # noqa: F401 - the running app, as a fixture
from test_confirmation import _baseline
from test_weekly_check import (  # noqa: F401 - the recorded Task Scheduler and toast, as fixtures
    UVX, Notifier, TaskScheduler, _exports, _files, _save_attachment, _with_weekly_check,
    notifier, windows,
)

VERSION = "0.5.0"
APP_ARGUMENTS = f"--from inventory-lens[app]=={VERSION} inventory-lens-app"


@dataclass
class PowerShell:
    """PowerShell, recorded: each script it was asked to run and the values it was given.
    Reading a shortcut answers with `shortcut`'s target and arguments."""

    shortcut: tuple[str, str] = (UVX, APP_ARGUMENTS)
    fails: bool = False
    calls: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def __call__(self, argv: list[str], values: dict[str, str]) -> subprocess.CompletedProcess[str]:
        assert argv[0] == "powershell"
        script = argv[-1]
        self.calls.append((script, values))
        if self.fails:
            return subprocess.CompletedProcess(argv, 1, "", "Access is denied.")
        if script == app_launch.READ_SCRIPT:
            target, arguments = self.shortcut
            return subprocess.CompletedProcess(argv, 0, f"{target}\n{arguments}\nC:\\Users\n7\n", "")
        assert script == app_launch.CREATE_SCRIPT
        return subprocess.CompletedProcess(argv, 0, "", "")

    @property
    def written(self) -> list[dict[str, str]]:
        """The values of each shortcut written."""
        return [values for script, values in self.calls if script == app_launch.CREATE_SCRIPT]


@pytest.fixture
def app_shortcut(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> PowerShell:
    """A Windows computer where the Analyst agreed to the app's Start-menu shortcut: the
    shortcut's file is in the Start menu of an application-data folder of the test's own,
    and PowerShell, which reads and writes shortcuts, is recorded."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setattr(app_launch, "on_windows", lambda: True)
    powershell = PowerShell()
    monkeypatch.setattr(app_launch, "run", powershell)
    link = app_launch.link_path()
    link.parent.mkdir(parents=True)
    link.write_bytes(b"a shortcut")
    return powershell


# --- the notification's launch argument (unit) ------------------------------------------------


def test_the_command_opening_the_app_on_a_workspace_adds_the_workspace_to_the_pinned_one() -> None:
    workspace = Path(r"C:\Users\Linh Tran\Documents\inventory-lens")
    program, arguments = app_launch.command(VERSION, UVX, workspace)
    assert program == UVX
    assert arguments == ["--from", f"inventory-lens[app]=={VERSION}", "inventory-lens-app",
                         "--workspace", str(workspace)]
    # The Start-menu shortcut's own command, without the Workspace.
    assert app_launch.command(VERSION, UVX) == (UVX, arguments[:3])
    # As the shortcut holds it: the folder is one argument, spaces and all.
    assert subprocess.list2cmdline(arguments).endswith(f'--workspace "{workspace}"')


def test_the_version_the_start_menu_shortcut_pins_is_read_only_from_the_command_the_app_wrote(
) -> None:
    def pinned(target: str, arguments: str) -> str | None:
        return app_launch.pinned_version(app_launch.Shortcut(target, arguments, "", 7))

    assert pinned(UVX, APP_ARGUMENTS) == VERSION
    assert pinned("/home/linh/.local/bin/uvx", "--from inventory-lens[app]==0.5.0rc1 "
                  "inventory-lens-app") == "0.5.0rc1"
    for target, arguments in [
        (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", APP_ARGUMENTS),
        (UVX, "--from inventory-lens==0.5.0 inventory-lens-mcp"),
        (UVX, APP_ARGUMENTS + " --workspace C:\\elsewhere"),
        (UVX, "--from inventory-lens[app]==0.5.0&calc inventory-lens-app"),
        (UVX, "--from inventory-lens[app]== inventory-lens-app"),
        (UVX, "--from other-package[app]==0.5.0 inventory-lens-app"),
        (UVX, ""),
    ]:
        assert pinned(target, arguments) is None, (target, arguments)


def test_with_the_apps_shortcut_the_notification_opens_a_shortcut_running_the_app_on_the_workspace(
    app_shortcut: PowerShell, tmp_path: Path
) -> None:
    workspace = tmp_path / "Linh Tran" / "inventory-lens"

    opening = app_launch.prepare(workspace)

    assert opening.link == app_launch.open_link(workspace)
    assert opening.link.parent == tmp_path / "AppData" / "Roaming" / "Inventory Lens" / "Open"
    read, write = app_shortcut.calls
    assert read == (app_launch.READ_SCRIPT, {"INVENTORY_LENS_LINK": str(app_launch.link_path())})
    (values,) = app_shortcut.written
    assert values["INVENTORY_LENS_LINK"] == str(opening.link)
    assert values["INVENTORY_LENS_TARGET"] == UVX  # the Start-menu shortcut's own program
    assert values["INVENTORY_LENS_ARGUMENTS"] == subprocess.list2cmdline(
        [*APP_ARGUMENTS.split(), "--workspace", str(workspace)])
    # Its values reach PowerShell apart from the script, which they cannot change.
    assert str(workspace) not in app_launch.CREATE_SCRIPT


def test_each_workspace_has_its_own_shortcut_and_case_does_not_matter(
    app_shortcut: PowerShell, tmp_path: Path
) -> None:
    first, second = tmp_path / "a" / "inventory-lens", tmp_path / "b" / "inventory-lens"
    assert app_launch.open_link(first) != app_launch.open_link(second)
    assert app_launch.open_link(Path(str(first).upper())) == app_launch.open_link(first)


@pytest.mark.parametrize("case", ["not_windows", "no_shortcut", "changed_shortcut",
                                  "powershell_fails"])
def test_without_the_apps_shortcut_the_notification_opens_nothing(
    app_shortcut: PowerShell, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    if case == "not_windows":
        monkeypatch.setattr(app_launch, "on_windows", lambda: False)
    elif case == "no_shortcut":  # only the plugin, or the shortcut was declined
        app_launch.link_path().unlink()
    elif case == "changed_shortcut":
        app_shortcut.shortcut = (UVX, "--from inventory-lens[app]==0.5.0 inventory-lens-app "
                                      "--folder C:\\elsewhere")
    else:
        app_shortcut.fails = True

    opening = app_launch.prepare(tmp_path / "inventory-lens")

    assert opening.link is None and opening.reason
    assert app_shortcut.written == []
    assert not (tmp_path / "AppData" / "Roaming" / "Inventory Lens").exists()


def test_the_toast_opens_the_shortcut_it_is_given_and_nothing_without_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shown: list[dict[str, str]] = []

    def run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        shown.append(env)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(notifications, "on_windows", lambda: True)
    monkeypatch.setattr(notifications, "run", run)
    # Not taken from the environment the Weekly Check was started in.
    monkeypatch.setenv(notifications.OPENS_VARIABLE, r"C:\elsewhere\program.lnk")
    link = tmp_path / "Open" / 'Workspace "1" & <2>.lnk'

    notifications.notify("Inventory Lens", "text")
    notifications.notify("Inventory Lens", "text", link)

    without, opening = shown
    assert notifications.OPENS_VARIABLE not in without
    assert opening[notifications.OPENS_VARIABLE] == str(link)
    script = notifications.SCRIPT
    # A protocol activation of the shortcut's path, on the toast and on its button, escaped
    # as XML in the script: no URL protocol is registered.
    assert 'activationType=`"protocol`" launch=`"$opens`"' in script
    assert f'<action content=`"{notifications.OPEN_BUTTON}`" activationType=`"protocol`" ' \
           'arguments=`"$opens`"' in script
    assert f"[System.Security.SecurityElement]::Escape($env:{notifications.OPENS_VARIABLE})" \
           in script
    assert str(link) not in script


# --- the Weekly Check's notification ---------------------------------------------------------


async def _measured(engine: Engine, tmp_path: Path) -> str:
    """A Workspace with its Weekly Check set and a newer export in its Export Folder."""
    workspace, exports = await _with_weekly_check(engine, tmp_path)
    newer = generate_later_export("clean-baseline-3pl-newer", tmp_path / "newer", seed=1)
    _save_attachment(newer.data_sources["movements"], exports, "movements_2026_06.csv")
    return workspace


@pytest.mark.anyio
async def test_the_weekly_checks_notification_opens_the_app_on_its_workspace(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    app_shortcut: PowerShell,
) -> None:
    workspace = await _measured(engine, tmp_path)

    assert weekly_check([workspace]) == 0

    root = Path(workspace).resolve()
    (opens,) = notifier.opens
    assert opens == app_launch.open_link(root)
    (values,) = app_shortcut.written
    assert values["INVENTORY_LENS_ARGUMENTS"].endswith(f"--workspace {root}")
    check = (await engine.call("show_weekly_check", workspace=workspace))["checks"][-1]
    assert check["notification"] == "shown"
    assert check["notification_opens_app"] is True
    assert "notification_opens_nothing" not in check


@pytest.mark.anyio
async def test_for_an_analyst_without_the_app_the_notification_is_as_before(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    app_shortcut: PowerShell,
) -> None:
    workspace = await _measured(engine, tmp_path)
    app_launch.link_path().unlink()  # only the plugin

    assert weekly_check([workspace]) == 0

    assert notifier.opens == [None]
    (title, body) = notifier.shown[0]
    assert title == "Inventory Lens: new data waiting"
    assert "Open it in Inventory Lens" in body
    assert app_shortcut.calls == []
    check = (await engine.call("show_weekly_check", workspace=workspace))["checks"][-1]
    assert check["notification"] == "shown"
    assert check["notification_opens_app"] is False
    assert "Start-menu shortcut" in check["notification_opens_nothing"]


# --- `--workspace` is untrusted --------------------------------------------------------------


@pytest.fixture
def a_workspace(tmp_path: Path) -> Path:
    created = Workspace.create(str(tmp_path / "project" / "inventory-lens"), "Mekong 3PL")
    (created.root / "chat").mkdir()  # a folder inside it
    return created.root


def test_the_app_opens_an_existing_workspace_at_exactly_that_path(a_workspace: Path) -> None:
    before = _files(str(a_workspace))
    assert app_main.workspace_at_launch(str(a_workspace)) == (str(a_workspace), None)
    assert app_main.workspace_at_launch(str(a_workspace) + "/") == (str(a_workspace), None)
    assert app_main.workspace_at_launch(None) == (None, None)
    assert _files(str(a_workspace)) == before


def _refused(given: str) -> None:
    assert app_main.workspace_at_launch(given) == (None, given[:1000]), given


def test_any_other_folder_is_refused_and_nothing_is_created_or_changed(
    a_workspace: Path, tmp_path: Path
) -> None:
    before = _files(str(a_workspace))
    missing = tmp_path / "no-such-folder" / "inventory-lens"
    empty = tmp_path / "empty"
    empty.mkdir()
    for given in [
        str(missing),                     # nothing there: never created
        str(empty),                       # a folder, but no Workspace
        str(a_workspace / "chat"),        # inside a Workspace
        str(a_workspace.parent),          # around one
        str(tmp_path),
        "inventory-lens",                 # not an absolute path
        "~/inventory-lens",
        "",
        "   ",
        f"{a_workspace}\x00",            # control characters
        f"{a_workspace}\n--headless",
        "inventory-lens://open?workspace=C:/x",
        "https://example.com/inventory-lens",
        "/" + "x" * 5000,
    ]:
        _refused(given)
    assert not missing.exists() and not missing.parent.exists()
    assert list(empty.iterdir()) == []
    assert _files(str(a_workspace)) == before


def test_the_app_starts_on_the_workspace_or_as_usual_saying_what_it_refused(
    a_workspace: Path, tmp_path: Path
) -> None:
    saved = app_settings.Settings(language="en", last_folder=str(tmp_path))

    opened = app_main.app_state(app_main._arguments(["--workspace", str(a_workspace)]),
                                VERSION, 5000, saved)
    assert opened.workspace == str(a_workspace)
    assert opened.start_folder == str(a_workspace.parent)
    assert opened.launch == {"workspace": str(a_workspace), "opened": True}

    missing = str(tmp_path / "nowhere")
    refused = app_main.app_state(app_main._arguments(["--workspace", missing]),
                                 VERSION, 5000, saved)
    assert refused.workspace is None
    assert refused.start_folder == str(tmp_path)
    assert refused.launch == {"workspace": missing, "opened": False}

    usual = app_main.app_state(app_main._arguments([]), VERSION, 5000, saved)
    assert (usual.workspace, usual.launch) == (None, None)


def test_the_page_starts_on_the_data_tab_or_says_what_was_refused() -> None:
    page = Path(web.__file__).with_name("page.html").read_text(encoding="utf-8")
    assert 'if (launch && launch.opened) selectTab("data");' in page
    assert 'say("workspace.launch_refused", {path: launch.workspace})' in page


# --- opened from the notification, with measurements waiting (Seam 1) ------------------------


def _launched(arguments: str) -> list[str]:
    """The app's own arguments in a shortcut's command line (after `inventory-lens-app`), as
    Windows splits them."""
    parts = _split(arguments)
    return parts[parts.index("inventory-lens-app") + 1:]


def _split(command_line: str) -> list[str]:
    """`subprocess.list2cmdline`'s quoting, undone: spaces split, quotes group."""
    parts: list[str] = []
    current, quoted, started = "", False, False
    for character in command_line:
        if character == '"':
            quoted, started = not quoted, True
        elif character == " " and not quoted:
            if started or current:
                parts.append(current)
            current, started = "", False
        else:
            current += character
    if started or current:
        parts.append(current)
    return parts


@pytest.mark.anyio
async def test_the_notification_opens_the_app_at_a_workspace_with_measurements_waiting(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, notifier: Notifier,
    app_shortcut: PowerShell,
) -> None:
    workspace = await _measured(engine, tmp_path)
    assert weekly_check([workspace]) == 0
    (values,) = app_shortcut.written
    before = _files(workspace)

    # What clicking the notification starts: the app, with the shortcut's arguments.
    arguments = app_main._arguments(_launched(values["INVENTORY_LENS_ARGUMENTS"]))
    state = app_main.app_state(arguments, VERSION, 0,
                               app_settings.Settings(language="en"))
    assert state.workspace == str(Path(workspace).resolve())

    sock = web.bind()
    state.port = sock.getsockname()[1]
    state.settings_path = tmp_path / "settings" / "settings.json"
    server = web.server(state)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "the app's server did not start"
        time.sleep(0.02)
    try:
        running = Running(state, tmp_path)
        shown = running.call("state")
        assert shown["workspace"]["workspace"] == state.workspace
        assert shown["launch"] == {"workspace": state.workspace, "opened": True}
        assert "measured by the Weekly Check, waiting for Confirmation" in \
            shown["workspace"]["step_reached"]
        data = running.call("data")
        (waiting,) = data["status"]["data_updates_waiting"]
        assert (waiting["data_source"], waiting["measured_by"]) == ("movements", "weekly_check")
        assert data["status"]["weekly_check"]["last_check"]["outcome"] == "measured"
        shown_check = running.call("weekly-check")["weekly_check"]
        assert shown_check["checks"][-1]["notification_opens_app"] is True
        assert shown["dialogs"] == []  # nothing is asked, let alone confirmed
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    assert _files(workspace) == before  # opening the app changed nothing


# --- setting, showing and removing it from the app --------------------------------------------


def _accept(app: Running, card: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    return app.call("dialog", {"id": card["id"], "action": "accept",
                               "content": {"confirm": True}})


@pytest.mark.anyio
async def test_the_weekly_check_is_set_and_removed_from_the_app_through_confirm_cards(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, app: Running  # noqa: F811
) -> None:
    workspace = await _baseline(engine, tmp_path)
    exports = _exports(tmp_path)
    app.call("open", {"workspace": workspace})
    assert app.call("state")["weekly_check_supported"] is True
    assert app.call("weekly-check")["weekly_check"]["weekly_check"] is None

    # Set: the engine's dialog, as a card where the Analyst asked; nothing until accepted.
    asked = app.call("weekly-check-set", {"export_folder": str(exports), "day": "friday",
                                          "time": "16:30"})
    card = asked["dialog"]
    assert (card["origin"], card["call"]) == (PAGE, "set_weekly_check")
    assert str(exports.resolve()) in card["message"] and "Friday at 16:30" in card["message"]
    assert app.call("state")["dialogs"] == [card]  # also under Pending Confirmations
    assert windows.tasks == {}
    assert Workspace.existing(workspace).weekly_check is None

    done = _accept(app, card)
    assert done["result"]["export_folder"] == str(exports.resolve())
    assert done["result"]["confirmed_via"] == "elicitation"
    (task,) = windows.tasks
    shown = app.call("weekly-check")["weekly_check"]
    assert shown["weekly_check"]["day"] == "friday"
    assert shown["scheduled_task_found"] is True
    assert app.call("data")["status"]["weekly_check"]["time"] == "16:30"

    # Remove: declined, nothing changes; accepted, it is removed.
    card = app.call("weekly-check-remove")["dialog"]
    assert card["call"] == "remove_weekly_check"
    declined = app.call("dialog", {"id": card["id"], "action": "decline", "content": {}})
    assert "error" in declined and "result" not in declined
    assert task in windows.tasks
    card = app.call("weekly-check-remove")["dialog"]
    unticked = app.call("dialog", {"id": card["id"], "action": "accept",
                                   "content": {"confirm": False}})
    assert "error" in unticked and task in windows.tasks
    card = app.call("weekly-check-remove")["dialog"]
    removed = _accept(app, card)
    assert removed["result"]["removed"]["scheduled_task"] == task
    assert windows.tasks == {}
    assert app.call("weekly-check")["weekly_check"]["weekly_check"] is None


@pytest.mark.anyio
async def test_a_declined_card_sets_nothing_and_the_engine_refuses_what_it_refuses(
    engine: Engine, tmp_path: Path, windows: TaskScheduler, app: Running  # noqa: F811
) -> None:
    workspace = await _baseline(engine, tmp_path)
    app.call("open", {"workspace": workspace})
    before = _files(workspace)

    card = app.call("weekly-check-set", {"export_folder": str(_exports(tmp_path))})["dialog"]
    cancelled = app.call("dialog", {"id": card["id"], "action": "cancel", "content": {}})
    assert "error" in cancelled
    assert app.call("weekly-check-set", {"export_folder": ""}) == {"error": "folder_missing"}
    # The engine's own refusal, before any card: the Export Folder is inside the Workspace.
    inside = app.call("weekly-check-set", {"export_folder": str(Path(workspace) / "exports")})
    assert "dialog" not in inside and "inside the Workspace folder" in inside["error"]
    assert windows.tasks == {} and app.call("state")["dialogs"] == []
    assert _files(workspace) == before


def test_nothing_is_set_without_an_open_workspace(app: Running) -> None:  # noqa: F811
    assert app.call("weekly-check-set", {"export_folder": "C:\\exports"}) == \
        {"error": "no_workspace"}
    assert app.call("weekly-check-remove") == {"error": "no_workspace"}
    assert app.call("weekly-check") == {"error": "no_workspace"}


def test_the_app_never_writes_the_schedule_itself() -> None:
    """Only the engine's set_weekly_check and remove_weekly_check touch Task Scheduler."""
    source = Path(web.__file__).read_text(encoding="utf-8")
    for call in ("scheduling.create", "scheduling.delete", "set_weekly_check(",
                 "remove_weekly_check(", "record_weekly_check", ".set_weekly_check"):
        assert call not in source, call
    assert '"set_weekly_check", arguments' in source
    assert '"remove_weekly_check",' in source


def test_on_another_system_the_page_is_told_it_cannot_be_set(
    app: Running, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(scheduling, "on_windows", lambda: False)
    assert app.call("state")["weekly_check_supported"] is False
