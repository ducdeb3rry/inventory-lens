"""The desktop app's local server (ADR-0009): reachable only from this computer, and only by
the app's own page, with the launch's token; and how it finds, opens and creates Workspaces.

The server is started for real, on 127.0.0.1 in a thread, and spoken to over HTTP, so these
tests check what the window would get, and what any other program on the computer would."""

from __future__ import annotations

import http.client
import json
import logging
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from inventory_lens import scheduling
from inventory_lens import server as engine
from inventory_lens.app import main as app_main
from inventory_lens.app import settings as app_settings
from inventory_lens.app import shortcut, web
from inventory_lens.workspace import Workspace

UVX = r"C:\Users\analyst\.local\bin\uvx.exe"


@dataclass
class Running:
    state: web.AppState
    tmp: Path

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.state.port}"

    def request(self, method: str, path: str, body: Any = None,
                headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
        connection = http.client.HTTPConnection("127.0.0.1", self.state.port, timeout=10)
        try:
            payload = None if body is None else json.dumps(body)
            connection.request(method, path, body=payload, headers=headers or {})
            response = connection.getresponse()
            return (response.status, {k.lower(): v for k, v in response.getheaders()},
                    response.read().decode())
        finally:
            connection.close()

    def call(self, name: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """A call as the page makes it: a POST from its own Origin, with the token."""
        status, _, text = self.request(
            "POST", f"/api/{name}", body or {},
            {"Origin": self.origin, web.TOKEN_HEADER: self.state.token,
             "Content-Type": "application/json"})
        assert status == 200, text
        answer: dict[str, Any] = json.loads(text)
        return answer


@pytest.fixture
def app(tmp_path: Path) -> Iterator[Running]:
    sock = web.bind()
    state = web.AppState(
        token=web.new_token(), port=sock.getsockname()[1], version="9.9.9",
        settings=app_settings.Settings(language="en"), start_folder=str(tmp_path),
        settings_path=tmp_path / "settings" / "settings.json")
    server = web.server(state)
    state.on_quit = lambda: setattr(server, "should_exit", True)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "the app's server did not start"
        time.sleep(0.02)
    try:
        yield Running(state, tmp_path)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


# --- Who may reach it ------------------------------------------------------------------


def test_it_listens_on_127_0_0_1_only_on_a_port_the_system_picked() -> None:
    first, second = web.bind(), web.bind()
    try:
        assert first.getsockname()[0] == "127.0.0.1"
        assert first.getsockname()[1] != second.getsockname()[1]
        assert first.getsockname()[1] > 0
    finally:
        first.close()
        second.close()


def _outward_address() -> str | None:
    """This computer's address on its network, if it has one."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        address: str = probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()
    return None if address.startswith("127.") or address == "0.0.0.0" else address


def test_it_cannot_be_reached_through_the_computers_network_address(app: Running) -> None:
    address = _outward_address()
    if address is None:
        pytest.skip("this computer has no network address other than loopback")
    with pytest.raises(OSError):
        socket.create_connection((address, app.state.port), timeout=2).close()


def test_the_page_is_served_with_the_token_and_refused_without_it(app: Running) -> None:
    status, headers, page = app.request("GET", f"/?token={app.state.token}")
    assert status == 200
    assert "<title>Inventory Lens</title>" in page
    assert "default-src 'none'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"

    for path in ("/", "/?token=", f"/?token={app.state.token[:-1]}x", "/?token=wrong"):
        status, _, body = app.request("GET", path)
        assert status == 403, path
        assert body == "Forbidden"
        assert "Inventory Lens" not in body


def test_a_call_needs_the_pages_own_origin_and_the_token(app: Running) -> None:
    own = {"Origin": app.origin, web.TOKEN_HEADER: app.state.token}
    assert app.request("POST", "/api/state", {}, own)[0] == 200

    refused: dict[str, dict[str, str]] = {
        "no Origin": {web.TOKEN_HEADER: app.state.token},
        "another site": {"Origin": "https://example.com", web.TOKEN_HEADER: app.state.token},
        "another port": {"Origin": f"http://127.0.0.1:{app.state.port + 1}",
                         web.TOKEN_HEADER: app.state.token},
        "localhost by name": {"Origin": f"http://localhost:{app.state.port}",
                              web.TOKEN_HEADER: app.state.token},
        "opaque origin": {"Origin": "null", web.TOKEN_HEADER: app.state.token},
        "no token": {"Origin": app.origin},
        "wrong token": {"Origin": app.origin, web.TOKEN_HEADER: "wrong"},
        "token in the address instead": {"Origin": app.origin},
    }
    for case, headers in refused.items():
        path = ("/api/state?token=" + app.state.token if case.startswith("token in")
                else "/api/state")
        status, _, body = app.request("POST", path, {}, headers)
        assert (status, body) == (403, "Forbidden"), case


def test_a_web_page_pointed_at_127_0_0_1_by_its_name_is_refused(app: Running) -> None:
    """DNS rebinding: a site whose name resolves to 127.0.0.1 sends its own name as Host."""
    rebound = f"rebind.example:{app.state.port}"
    status, _, _ = app.request("GET", f"/?token={app.state.token}", headers={"Host": rebound})
    assert status == 403
    status, _, _ = app.request("POST", "/api/state", {}, {
        "Host": rebound, "Origin": f"http://{rebound}", web.TOKEN_HEADER: app.state.token})
    assert status == 403


def test_nothing_but_the_page_and_its_calls_is_served(app: Running) -> None:
    own = {"Origin": app.origin, web.TOKEN_HEADER: app.state.token}
    assert app.request("GET", "/api/state", headers=own)[0] == 403
    assert app.request("POST", f"/?token={app.state.token}", {}, own)[0] == 403
    assert app.request("GET", f"/favicon.ico?token={app.state.token}")[0] == 403
    assert app.request("POST", "/api/no-such-call", {}, own)[0] == 404
    assert app.request("PUT", "/api/state", {}, own)[0] == 403


@pytest.mark.parametrize("method,path,headers,query,refused", [
    ("GET", "/", {"host": "127.0.0.1:5000"}, "T", None),
    ("GET", "/", {"host": "127.0.0.1:5000", "origin": "http://127.0.0.1:5000"}, "T", None),
    ("GET", "/", {"host": "127.0.0.1:5000"}, None, "token"),
    ("GET", "/", {"host": "localhost:5000"}, "T", "host"),
    ("GET", "/", {}, "T", "host"),
    ("GET", "/", {"host": "127.0.0.1:5000", "origin": "http://evil.example"}, "T", "origin"),
    ("POST", "/api/state", {"host": "127.0.0.1:5000", "origin": "http://127.0.0.1:5000",
                            web.TOKEN_HEADER: "T"}, None, None),
    ("POST", "/api/state", {"host": "127.0.0.1:5000", web.TOKEN_HEADER: "T"}, None, "origin"),
    ("POST", "/api/state", {"host": "127.0.0.1:5000", "origin": "http://127.0.0.1:5000"},
     "T", "token"),
    ("GET", "/api/state", {"host": "127.0.0.1:5000", "origin": "http://127.0.0.1:5000",
                           web.TOKEN_HEADER: "T"}, "T", "not served"),
])
def test_the_refusal_rules(method: str, path: str, headers: dict[str, str], query: str | None,
                           refused: str | None) -> None:
    assert web.refusal(method, path, headers, query, port=5000, token="T") == refused


def test_the_token_is_never_logged_or_printed(
    app: Running, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    app.request("GET", f"/?token={app.state.token}")
    app.request("GET", "/?token=wrong")
    app.call("state")
    app.request("POST", "/api/state", {}, {"Origin": "https://example.com"})
    captured = capfd.readouterr()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for text in (captured.out, captured.err, logged):
        assert app.state.token not in text


def test_each_launch_has_its_own_token() -> None:
    assert len({web.new_token() for _ in range(20)}) == 20
    assert len(web.new_token()) >= 40


def test_a_headless_launch_writes_the_address_only_to_its_launch_file(tmp_path: Path) -> None:
    state = web.AppState(token="secret-token", port=5000, version="9.9.9",
                         settings=app_settings.Settings(language="en"),
                         start_folder=str(tmp_path))
    launch = tmp_path / "launch.txt"
    app_main._write_launch_file(launch, state)
    assert launch.read_text() == "http://127.0.0.1:5000/?token=secret-token"
    assert not (tmp_path / "launch.txt.partial").exists()
    with pytest.raises(SystemExit):
        app_main._arguments(["--launch-file", str(launch)])


# --- Finding, opening and creating Workspaces ---------------------------------------------


def _files(folder: Path) -> set[str]:
    return {str(path.relative_to(folder)) for path in folder.rglob("*")}


def test_it_lists_the_workspaces_find_workspaces_lists(app: Running) -> None:
    project = app.tmp / "project"
    Workspace.create(str(project / "acme"), "Acme 3PL")
    Workspace.create(str(project / "globex"), "Globex")

    found = app.call("find", {"folder": str(project)})

    assert found["workspaces"] == engine.found_workspaces(str(project))["workspaces"]
    assert [entry["organization"] for entry in found["workspaces"]] == ["Acme 3PL", "Globex"]
    assert all(entry["step_reached"] for entry in found["workspaces"])
    assert found["suggested"] == str((project / "inventory-lens").resolve())


def test_looking_and_opening_create_nothing_and_log_nothing(app: Running) -> None:
    project = app.tmp / "project"
    (project / "exports").mkdir(parents=True)
    before = _files(project)

    assert app.call("find", {"folder": str(project)})["workspaces"] == []
    assert app.call("open", {"workspace": str(project / "inventory-lens")}) == {
        "error": "not_a_workspace", "path": str(project / "inventory-lens")}
    assert app.call("open", {"workspace": str(project)})["error"] == "not_a_workspace"
    assert app.call("find", {"folder": str(project / "missing")})["error"] == "no_folder"
    assert _files(project) == before

    workspace = Workspace.create(str(project / "inventory-lens"), "Acme 3PL").root
    opened = app.call("open", {"workspace": str(workspace)})
    assert opened["workspace"]["organization"] == "Acme 3PL"
    assert app.call("state")["workspace"]["workspace"] == str(workspace)
    assert not (workspace / "llm_log.jsonl").exists()
    assert app.call("close") == {"workspace": None}
    assert app.call("state")["workspace"] is None


def test_a_workspace_is_created_only_when_asked_with_its_organization(app: Running) -> None:
    project = app.tmp / "project"
    project.mkdir()
    target = str(project / "inventory-lens")

    assert app.call("create", {"workspace": target}) == {"error": "organization_missing"}
    assert app.call("create", {"organization": "Acme"}) == {"error": "folder_missing"}
    assert _files(project) == set()

    created = app.call("create", {"workspace": target, "organization": "Acme 3PL"})
    assert created["created"] is True
    assert created["workspace"]["organization"] == "Acme 3PL"
    assert Workspace.find(target) is not None
    assert app.call("state")["workspace"]["workspace"] == str(Path(target).resolve())

    again = app.call("create", {"workspace": target, "organization": "Someone else"})
    assert again["created"] is False
    assert again["workspace"]["organization"] == "Acme 3PL"


def test_a_workspace_is_never_created_inside_or_around_another(app: Running) -> None:
    project = app.tmp / "project"
    existing = Workspace.create(str(project / "inventory-lens"), "Acme 3PL").root

    around = app.call("create", {"workspace": str(project), "organization": "Globex"})
    inside = app.call("create", {"workspace": str(existing / "sub"), "organization": "Globex"})

    assert around == {"error": "nested", "path": str(existing)}
    assert inside == {"error": "nested", "path": str(existing)}
    assert not (existing / "sub").exists()


def test_the_folder_dialog_is_offered_only_with_a_window(app: Running) -> None:
    assert app.call("state")["can_pick_folder"] is False
    assert app.call("pick-folder") == {"folder": None}
    asked: list[str] = []

    def pick(start: str) -> str:
        asked.append(start)
        return str(app.tmp)

    app.state.pick_folder = pick
    assert app.call("state")["can_pick_folder"] is True
    assert app.call("pick-folder", {"folder": "/somewhere"}) == {"folder": str(app.tmp)}
    assert asked == ["/somewhere"]


# --- Language and settings ------------------------------------------------------------------


def test_the_language_is_switched_and_remembered(app: Running) -> None:
    assert app.call("state")["language"] == "en"
    assert app.call("language", {"language": "vi"}) == {"language": "vi"}
    assert app.call("state")["language"] == "vi"
    assert app_settings.load(app.state.settings_path).language == "vi"
    assert app.call("language", {"language": "fr"}) == {"language": "en"}

    status, _, page = app.request("GET", f"/?token={app.state.token}")
    assert status == 200 and '<html lang="en">' in page


def test_the_folder_looked_in_is_remembered(app: Running) -> None:
    app.call("find", {"folder": str(app.tmp)})
    assert app_settings.load(app.state.settings_path).last_folder == str(app.tmp.resolve())


def test_unreadable_settings_fall_back_to_the_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_settings, "system_language", lambda: "en")
    path = tmp_path / "settings.json"
    assert app_settings.load(path) == app_settings.Settings(language="en")
    path.write_text("{not json")
    assert app_settings.load(path) == app_settings.Settings(language="en")
    path.write_text(json.dumps({"language": "xx", "last_folder": 3, "shortcut": "maybe"}))
    assert app_settings.load(path) == app_settings.Settings(language="en")
    monkeypatch.setattr(app_settings, "system_language", lambda: "vi")
    assert app_settings.load(tmp_path / "none.json").language == "vi"


# --- The Start-menu shortcut ----------------------------------------------------------------


@dataclass
class PowerShell:
    calls: list[tuple[list[str], dict[str, str]]]
    returncode: int = 0
    said: str = ""

    def __call__(self, argv: list[str], values: dict[str, str]) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, values))
        return subprocess.CompletedProcess(argv, self.returncode, "", self.said)


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> PowerShell:
    powershell = PowerShell([])
    monkeypatch.setattr(shortcut, "on_windows", lambda: True)
    monkeypatch.setattr(shortcut, "run", powershell)
    monkeypatch.setattr(scheduling, "uvx", lambda: UVX)
    monkeypatch.setattr(scheduling, "engine_version", lambda: "0.5.0")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    return powershell


def test_no_shortcut_is_offered_or_created_off_windows(
    app: Running, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shortcut, "on_windows", lambda: False)
    assert app.call("state")["shortcut"] == {"supported": False, "offer": False, "exists": False}
    assert app.call("shortcut", {"create": True})["error"] == "shortcut_failed"


def test_the_shortcut_is_offered_once_and_not_created_when_declined(
    app: Running, windows: PowerShell,
) -> None:
    assert app.call("state")["shortcut"]["offer"] is True
    assert app.call("shortcut", {"create": False}) == {"created": False}
    assert windows.calls == []
    assert app.call("state")["shortcut"]["offer"] is False
    assert app_settings.load(app.state.settings_path).shortcut == "declined"


def test_the_shortcut_is_created_when_the_analyst_agrees(
    app: Running, windows: PowerShell, tmp_path: Path,
) -> None:
    assert app.call("shortcut", {"create": True}) == {"created": True}

    (argv, values), = windows.calls
    assert argv[0] == "powershell" and argv[-1] == shortcut.CREATE_SCRIPT
    assert values == {
        "INVENTORY_LENS_LINK": str(tmp_path / "AppData" / "Roaming" / "Microsoft" / "Windows"
                                   / "Start Menu" / "Programs" / "Inventory Lens.lnk"),
        "INVENTORY_LENS_TARGET": UVX,
        "INVENTORY_LENS_ARGUMENTS": "--from inventory-lens[app]==0.5.0 inventory-lens-app",
        "INVENTORY_LENS_START_IN": str(Path.home()),
    }
    # The values reach PowerShell only through its environment, never inside the script.
    assert UVX not in shortcut.CREATE_SCRIPT
    assert app.call("state")["shortcut"]["offer"] is False
    assert app_settings.load(app.state.settings_path).shortcut == "created"


def test_a_shortcut_windows_refuses_is_reported_and_can_be_tried_again(
    app: Running, windows: PowerShell,
) -> None:
    windows.returncode, windows.said = 1, "Access is denied."
    assert app.call("shortcut", {"create": True}) == {
        "error": "shortcut_failed", "reason": "Access is denied."}
    assert app.call("state")["shortcut"]["offer"] is True


def test_no_shortcut_is_offered_when_one_is_already_there(
    app: Running, windows: PowerShell,
) -> None:
    shortcut.link_path().parent.mkdir(parents=True)
    shortcut.link_path().write_bytes(b"")
    assert app.call("state")["shortcut"] == {"supported": True, "offer": False, "exists": True}
