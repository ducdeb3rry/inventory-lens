"""The app's local web server: the page its window shows and the calls that page makes.

It listens on 127.0.0.1 only, on a port the system picks, so no other computer can reach it.
Each launch makes a new random token, which only the window knows: the page is served only
with the token in its address, and every call needs the token in a header and must come
from the page itself (its `Origin`). Anything else is refused with 403, whatever it asks
for, and nothing about the token is logged: the server writes no access log.

The page reads the Workspaces through the engine's modules directly, never through the MCP
tools, so nothing it shows is written to a Workspace's LLM log (only what is sent to an
LLM belongs there). Calls are POSTs: browsers send `Origin` with every POST, so a call
without one is not the page's.
"""

from __future__ import annotations

import hmac
import importlib.resources
import inspect
import json
import secrets
import socket
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from inventory_lens import reading, scheduling
from inventory_lens import server as engine
from inventory_lens.app import keys as key_store
from inventory_lens.app import providers
from inventory_lens.app import settings as app_settings
from inventory_lens.app import shortcut, strings
from inventory_lens.app.agent import Chat
from inventory_lens.app.engine_host import PAGE, EngineHost
from inventory_lens.errors import EngineError
from inventory_lens.workspace import NestedWorkspaceError, Workspace

HOST = "127.0.0.1"
TOKEN_HEADER = "x-inventory-lens-token"
TOKEN_PARAMETER = "token"
API_PREFIX = "/api/"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def bind() -> socket.socket:
    """A listening socket on 127.0.0.1, on a free port the system picks. On Windows no
    other program may then bind the same port (SO_EXCLUSIVEADDRUSE)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
    sock.bind((HOST, 0))
    sock.listen(64)
    return sock


def _same(given: str | None, token: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), token.encode())


def refusal(method: str, path: str, headers: Mapping[str, str], query_token: str | None,
            *, port: int, token: str) -> str | None:
    """Why a request is refused, or None when it is the app's own page or one of its calls.

    - `Host` must be 127.0.0.1 on this port, so a web page whose name is pointed at
      127.0.0.1 (DNS rebinding) is refused.
    - An `Origin`, when sent, must be this server's own.
    - The page (GET /) needs the token in its address.
    - A call (POST /api/...) needs an `Origin`, and the token in its header.
    Nothing else is served."""
    own = f"{HOST}:{port}"
    if headers.get("host") != own:
        return "host"
    origin = headers.get("origin")
    if origin is not None and origin != f"http://{own}":
        return "origin"
    if method == "GET" and path == "/":
        return None if _same(query_token, token) else "token"
    if method != "POST" or not path.startswith(API_PREFIX):
        return "not served"
    if origin is None:
        return "origin"
    if not _same(headers.get(TOKEN_HEADER), token):
        return "token"
    return None


class Guard:
    """ASGI middleware refusing, with 403, every request `refusal` refuses."""

    def __init__(self, app: ASGIApp, port: int, token: str) -> None:
        self.app, self.port, self.token = app, port, token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        request = Request(scope)
        if refusal(request.method, request.url.path, request.headers,
                   request.query_params.get(TOKEN_PARAMETER),
                   port=self.port, token=self.token) is not None:
            await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


@dataclass
class AppState:
    """What one launch of the app holds: its token and port, the Analyst's settings, their
    key file (unlocked once per launch), the Workspace open in it, the engine tool it runs
    as host for the page, and the chat. `pick_folder` shows a folder dialog when there is a
    window."""

    token: str
    port: int
    version: str
    settings: app_settings.Settings
    start_folder: str
    settings_path: Path | None = None
    workspace: str | None = None
    # What `--workspace` asked to open, and whether it was opened (main.py), or None.
    launch: dict[str, Any] | None = None
    pick_folder: Callable[[str], str | None] | None = None
    on_quit: Callable[[], None] | None = field(default=None, repr=False)
    keys: key_store.KeyStore | None = field(default=None, repr=False)
    host: EngineHost = field(default_factory=EngineHost, repr=False)
    chat: Chat | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.chat is None:
            # One dialog at a time, whether the page's own call or the chat's asked for it.
            self.chat = Chat(self.host.dialogs, self.version)
        if self.keys is None:
            folder = (self.settings_path.parent if self.settings_path is not None
                      else app_settings.folder())
            self.keys = key_store.KeyStore(folder / key_store.FILE_NAME)

    @property
    def key_store(self) -> key_store.KeyStore:
        assert self.keys is not None
        return self.keys

    @property
    def the_chat(self) -> Chat:
        assert self.chat is not None
        return self.chat

    @property
    def url(self) -> str:
        """The page's address, with the token: give it only to the window."""
        return f"http://{HOST}:{self.port}/?{TOKEN_PARAMETER}={self.token}"

    def save_settings(self) -> None:
        app_settings.save(self.settings, self.settings_path)


def _page(state: AppState) -> Response:
    nonce = secrets.token_urlsafe(16)
    template = importlib.resources.files("inventory_lens.app").joinpath("page.html")
    data = json.dumps({"strings": strings.TABLES, "languages": list(strings.LANGUAGES),
                       "columns": strings.COLUMNS})
    html = (template.read_text(encoding="utf-8")
            .replace("{{nonce}}", nonce)
            .replace("{{language}}", state.settings.language)
            .replace("{{data}}", data.replace("<", "\\u003c")))
    return HTMLResponse(html, headers={
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'"),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    })


def _workspace(path: str) -> dict[str, Any]:
    found = Workspace.find(path)
    if found is None:
        raise LookupError(path)
    return engine.found_workspace(found)


def _offer_shortcut(state: AppState) -> bool:
    return (shortcut.supported() and state.settings.shortcut is None
            and not shortcut.exists())


Handler = Callable[[AppState, dict[str, Any]], dict[str, Any] | Awaitable[dict[str, Any]]]


def _state(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    current = None
    if state.workspace is not None:
        try:
            current = _workspace(state.workspace)
        except LookupError:
            state.workspace = None
    return {
        "version": state.version,
        "language": state.settings.language,
        "folder": state.start_folder,
        "workspace": current,
        "can_pick_folder": state.pick_folder is not None,
        "shortcut": {"supported": shortcut.supported(), "offer": _offer_shortcut(state),
                     "exists": shortcut.supported() and shortcut.exists()},
        "providers": providers.listed(),
        "keys": _keys_state(state),
        "llm": _llm_state(state),
        "dialogs": state.host.dialogs.pending(),
        "launch": state.launch,
        "weekly_check_supported": scheduling.on_windows(),
    }


def _language(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    state.settings.language = strings.language(body.get("language"))
    state.save_settings()
    return {"language": state.settings.language}


def _find(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    folder = str(body.get("folder") or "").strip()
    root = Path(folder).expanduser()
    if not folder or not root.is_dir():
        return {"error": "no_folder", "folder": folder}
    found = engine.found_workspaces(folder)
    state.start_folder = found["folder"]
    state.settings.last_folder = found["folder"]
    state.save_settings()
    return {"folder": found["folder"], "workspaces": found["workspaces"],
            "suggested": str(Path(found["folder"]) / "inventory-lens")}


async def _leave(state: AppState, workspace: str | None) -> None:
    """Stop the chat of the Workspace open before, when another one (or none) is opened."""
    if workspace != state.workspace:
        await state.the_chat.reset()


async def _open(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    path = str(body.get("workspace") or "").strip()
    try:
        opened = _workspace(path) if path else None
    except LookupError:
        opened = None
    if opened is None:
        return {"error": "not_a_workspace", "path": path}
    await _leave(state, opened["workspace"])
    state.workspace = opened["workspace"]
    return {"workspace": opened, "llm": _llm_state(state)}


async def _close(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    await _leave(state, None)
    state.workspace = None
    return {"workspace": None}


async def _create(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """Create a Workspace: only ever called from the form where the Analyst asks for one,
    with the organization in their words (SKILL step 1)."""
    path = str(body.get("workspace") or "").strip()
    organization = str(body.get("organization") or "").strip()
    if not path:
        return {"error": "folder_missing"}
    if not organization:
        return {"error": "organization_missing"}
    existing = Workspace.find(path)
    if existing is not None:
        await _leave(state, str(existing.root))
        state.workspace = str(existing.root)
        return {"workspace": engine.found_workspace(existing), "created": False,
                "llm": _llm_state(state)}
    try:
        created = Workspace.create(path, organization)
    except NestedWorkspaceError as error:
        return {"error": "nested", "path": str(error.existing)}
    await _leave(state, str(created.root))
    state.workspace = str(created.root)
    return {"workspace": engine.found_workspace(created), "created": True,
            "llm": _llm_state(state)}


def _pick_folder(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    if state.pick_folder is None:
        return {"folder": None}
    return {"folder": state.pick_folder(str(body.get("folder") or state.start_folder))}


def _shortcut(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """The Analyst's answer to the offer of a Start-menu shortcut: created only on yes."""
    if not body.get("create"):
        state.settings.shortcut = app_settings.SHORTCUT_DECLINED
        state.save_settings()
        return {"created": False}
    try:
        shortcut.create()
    except (shortcut.ShortcutError, OSError) as error:
        return {"error": "shortcut_failed", "reason": str(error)}
    state.settings.shortcut = app_settings.SHORTCUT_CREATED
    state.save_settings()
    return {"created": True}


def _quit(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    if state.on_quit is not None:
        state.on_quit()
    return {"quitting": True}


# --- The Data tab: the open Workspace read through `inventory_lens.reading` -----------------
#
# Each call reads the Workspace open in the app and returns what the engine's matching tool
# returns, as the engine built it. Nothing here writes to the Workspace or its LLM log, and
# nothing confirms or changes anything (ADR-0006). A refusal reaches the page as the
# engine's own words, with `error` "generic".


def _text(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    return (str(value).strip() or None) if value is not None else None


def _page_number(body: dict[str, Any]) -> int | None:
    value = body.get("page")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _reading(handler: Callable[[str, dict[str, Any]], dict[str, Any]]) -> Handler:
    def read(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
        if state.workspace is None or Workspace.find(state.workspace) is None:
            state.workspace = None
            return {"error": "no_workspace"}
        return handler(state.workspace, body)
    return read


def _data(workspace: str, _: dict[str, Any]) -> dict[str, Any]:
    """The Workspace as find_workspaces lists it, its status as open_workspace gives it to
    this Workspace's engine (the one for its chosen vendor, if any: its notice names that
    vendor), and its Segmentation Runs."""
    opened = Workspace.find(workspace)
    chosen = providers.choice(opened.llm_choice) if opened is not None else None
    vendor = chosen[0].vendor if chosen is not None else None
    return {"workspace": _workspace(workspace), "status": reading.workspace(workspace, vendor),
            "runs": reading.segmentation_runs(workspace)["runs"]}


def _landscape(workspace: str, _: dict[str, Any]) -> dict[str, Any]:
    return {"landscape": reading.data_landscape_summary(workspace)}


def _run(workspace: str, body: dict[str, Any]) -> dict[str, Any]:
    return {"run": reading.segmentation_run(workspace, _text(body, "run"))}


def _items(workspace: str, body: dict[str, Any]) -> dict[str, Any]:
    given = body.get("classes")
    classes = ({str(key): str(value) for key, value in given.items() if value}
               if isinstance(given, dict) else None)
    return {"items": reading.items(
        workspace, _text(body, "run"), client=_text(body, "client"),
        item_code=_text(body, "item_code"), site=_text(body, "site"),
        classes=classes or None, lifecycle_class=_text(body, "lifecycle_class"),
        page=_page_number(body) or 1,
    )}


def _comparison(workspace: str, body: dict[str, Any]) -> dict[str, Any]:
    return {"comparison": reading.run_comparison(
        workspace, _text(body, "earlier"), _text(body, "later"),
        segmentation=_text(body, "segmentation"), from_class=_text(body, "from_class"),
        to_class=_text(body, "to_class"), change=_text(body, "change"),
        page=_page_number(body),
    )}

# --- The Weekly Check, shown, set and removed from the Data tab (issue #95) ----------------
#
# Showing reads what show_weekly_check returns, through `reading`. Setting and removing run
# the engine's own tools, set_weekly_check and remove_weekly_check, with the app as their
# host: each asks the Analyst in the engine's dialog, shown as a Confirm card, and only their
# accepting it changes anything (ADR-0006). The app never writes the schedule itself.


def _weekly_check(workspace: str, _: dict[str, Any]) -> dict[str, Any]:
    return {"weekly_check": reading.weekly_check(workspace)}


async def _page_call(state: AppState, opened: Workspace, tool: str,
                     arguments: dict[str, Any]) -> dict[str, Any]:
    """Run the engine's `tool` for the page, for the open Workspace's vendor (as its chat's
    engine is started), and return where it is: its dialog, or its end. Refused while the
    page's call for another tool is waiting on its dialog."""
    if state.host.running and state.host.tool != tool:
        return {"error": "engine_busy"}
    chosen = providers.choice(opened.llm_choice)
    return await state.host.run(tool, arguments, chosen[0].vendor if chosen else None)


async def _weekly_check_set(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the engine to set the open Workspace's Weekly Check, with the Export Folder, day
    and time the Analyst gave in the Data tab: set_weekly_check, whose dialog is a card."""
    opened = _open_workspace(state)
    if opened is None:
        return {"error": "no_workspace"}
    folder = _text(body, "export_folder")
    if folder is None:
        return {"error": "folder_missing"}
    arguments: dict[str, Any] = {"workspace": str(opened.root), "export_folder": folder}
    for key in ("day", "time"):
        value = _text(body, key)
        if value is not None:
            arguments[key] = value
    return await _page_call(state, opened, "set_weekly_check", arguments)


async def _weekly_check_remove(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    """Ask the engine to remove the open Workspace's Weekly Check: remove_weekly_check,
    whose dialog is a card."""
    opened = _open_workspace(state)
    if opened is None:
        return {"error": "no_workspace"}
    return await _page_call(state, opened, "remove_weekly_check",
                            {"workspace": str(opened.root)})


# --- API keys (keys.py): the page is only ever told whether each provider's key is set ---


def _keys_state(state: AppState) -> dict[str, Any]:
    store = state.key_store
    status: dict[str, bool] | None = None
    if store.unlocked:
        try:
            saved = store.status()
            status = {provider.id: saved.get(provider.id, False)
                      for provider in providers.PROVIDERS}
        except key_store.KeyStoreError:
            status = None
    return {"file": store.exists, "unlocked": status is not None, "set": status,
            "minimum": key_store.MINIMUM_PASSWORD_LENGTH}


def _keys_failure(error: key_store.KeyStoreError) -> dict[str, Any]:
    if isinstance(error, key_store.WrongPassword):
        return {"error": "wrong_password"}
    if isinstance(error, key_store.Locked):
        return {"error": "keys_locked"}
    return {"error": "keys_failed", "reason": str(error)}


def _keys_create(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    password = body.get("password")
    if not isinstance(password, str) or len(password) < key_store.MINIMUM_PASSWORD_LENGTH:
        return {"error": "password_short", "minimum": key_store.MINIMUM_PASSWORD_LENGTH}
    if body.get("repeat") != password:
        return {"error": "password_mismatch"}
    if state.key_store.exists:
        return {"error": "keys_exist", "keys": _keys_state(state)}
    try:
        state.key_store.create(password)
    except key_store.KeyStoreError as error:
        return _keys_failure(error)
    return {"keys": _keys_state(state)}


def _keys_unlock(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    password = body.get("password")
    if not isinstance(password, str) or not password:
        return {"error": "wrong_password"}
    try:
        state.key_store.unlock(password)
    except key_store.KeyStoreError as error:
        return _keys_failure(error)
    return {"keys": _keys_state(state), "llm": _llm_state(state)}


def _keys_set(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    chosen = providers.provider(body.get("provider"))
    key = body.get("key")
    if chosen is None:
        return {"error": "bad_request"}
    if not isinstance(key, str) or not key.strip():
        return {"error": "key_empty"}
    try:
        state.key_store.set(chosen.id, key)
    except key_store.KeyStoreError as error:
        return _keys_failure(error)
    return {"keys": _keys_state(state), "llm": _llm_state(state)}


def _keys_remove(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    chosen = providers.provider(body.get("provider"))
    if chosen is None:
        return {"error": "bad_request"}
    try:
        state.key_store.remove(chosen.id)
    except key_store.KeyStoreError as error:
        return _keys_failure(error)
    return {"keys": _keys_state(state), "llm": _llm_state(state)}


def _keys_lock(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    state.key_store.lock()
    return {"keys": _keys_state(state), "llm": _llm_state(state)}


def _keys_forget(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """Delete the key file, for an Analyst who forgot the password: only when they confirm
    in the page that every saved key is to be removed."""
    if body.get("confirm") is not True:
        return {"error": "bad_request"}
    state.key_store.remove_file()
    return {"keys": _keys_state(state), "llm": _llm_state(state)}


# --- the Workspace's LLM provider and model, and its notice ---------------------------------


def _open_workspace(state: AppState) -> Workspace | None:
    return Workspace.find(state.workspace) if state.workspace is not None else None


def _llm_state(state: AppState) -> dict[str, Any] | None:
    """The open Workspace's provider and model, whether its notice is acknowledged for that
    vendor, whether that provider's key is set (None while the key file is locked), and
    whether all three are done, which the chat needs."""
    opened = _open_workspace(state)
    if opened is None:
        return None
    chosen = providers.choice(opened.llm_choice)
    if chosen is None:
        return {"chosen": False, "provider": None, "model": None, "vendor": None,
                "status": None, "notice_acknowledged": False, "key_set": None,
                "ready": False}
    provider, model = chosen
    key_set: bool | None = None if state.key_store.exists else False
    if state.key_store.unlocked:
        try:
            key_set = state.key_store.status().get(provider.id, False)
        except key_store.KeyStoreError:
            key_set = None
    acknowledged = opened.notice_acknowledged_for(provider.vendor)
    return {"chosen": True, "provider": provider.id, "model": model.id,
            "vendor": provider.vendor, "status": provider.status,
            "notice_acknowledged": acknowledged, "key_set": key_set,
            "ready": acknowledged and key_set is True}


async def _llm(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """The Analyst's choice of provider and model for the open Workspace: only ever from the
    page, never from the engine's tools, so no LLM can change it. A new vendor means the
    notice is asked again, naming it."""
    opened = _open_workspace(state)
    if opened is None:
        return {"error": "no_workspace"}
    chosen = providers.provider(body.get("provider"))
    model = chosen.model(str(body.get("model"))) if chosen is not None else None
    if chosen is None or model is None:
        return {"error": "bad_request"}
    before = providers.choice(opened.llm_choice)
    if before is None or (before[0].id, before[1].id) != (chosen.id, model.id):
        # A session belongs to one provider and model: stop it; a new one starts.
        await state.the_chat.reset()
    opened.record_llm_choice(chosen.id, model.id)
    vendor_changed = before is not None and before[0].vendor != chosen.vendor
    return {"llm": _llm_state(state), "vendor_changed": vendor_changed}


async def _notice(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    """Ask for the notice naming the Workspace's vendor, in the engine's own dialog: the app
    calls the engine's acknowledge_notice as its host, and the page shows the dialog."""
    opened = _open_workspace(state)
    if opened is None:
        return {"error": "no_workspace"}
    chosen = providers.choice(opened.llm_choice)
    if chosen is None:
        return {"error": "no_provider"}
    if opened.notice_acknowledged_for(chosen[0].vendor):
        return {"llm": _llm_state(state)}
    step = await _page_call(state, opened, "acknowledge_notice",
                            {"workspace": str(opened.root)})
    return {**step, "llm": _llm_state(state)}


async def _dialog(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """The Analyst's answer, on a Confirm card in the page, to the engine's dialog `id`: for
    the page's own call (the notice), where that call is next; for the chat's, `answered`,
    and the chat goes on in its events. Each dialog is answered once: an id that is not open
    now is refused with `no_dialog`."""
    if state.host.running and state.host.dialogs.origin_of(body.get("id")) == PAGE:
        step = await state.host.answer(body.get("id"), body.get("action"),
                                       body.get("content"))
        return {**step, "llm": _llm_state(state)}
    refused = state.host.dialogs.answer(body.get("id"), body.get("action"),
                                        body.get("content"))
    if refused is not None:
        return {"error": refused, "llm": _llm_state(state)}
    return {"answered": True, "llm": _llm_state(state)}


# --- the chat (agent.py): the Workspace's model over the engine's tools ---------------------

# How long the page's call for new chat events waits for one before answering with none.
EVENTS_WAIT = 25.0


def _chat_choice(state: AppState) -> tuple[Workspace, providers.Provider,
                                           providers.Model] | None:
    opened = _open_workspace(state)
    chosen = providers.choice(opened.llm_choice) if opened is not None else None
    if opened is None or chosen is None:
        return None
    return opened, chosen[0], chosen[1]


def _chat_view(state: AppState) -> dict[str, Any]:
    found = _chat_choice(state)
    if found is None:
        return state.the_chat.view(None, None, None)
    opened, provider, model = found
    return state.the_chat.view(opened.root, provider.id, model.id)


async def _chat(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    """The open Workspace's chat, as the page draws it: its latest session with the chosen
    model (resumed from the Workspace), and where to follow its events."""
    return {"chat": _chat_view(state), "llm": _llm_state(state)}


async def _chat_send(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """The Analyst's message: the chat starts answering it, and the page follows."""
    text = str(body.get("text") or "").strip()
    found = _chat_choice(state)
    llm = _llm_state(state)
    if found is None or llm is None:
        return {"error": "no_workspace" if state.workspace is None else "not_ready",
                "llm": llm}
    if not text:
        return {"error": "message_empty"}
    if not llm["ready"]:
        return {"error": "keys_locked" if llm["key_set"] is None else "not_ready", "llm": llm}
    if state.the_chat.busy:
        return {"error": "chat_busy"}
    opened, provider, model = found
    try:
        key = state.key_store.get(provider.id)
    except key_store.KeyStoreError as error:
        return _keys_failure(error)
    if not key:
        return {"error": "not_ready", "llm": llm}
    await state.the_chat.send(opened.root, provider.id, provider.vendor, model.id,
                              model.litellm_model, key, text, state.settings.language)
    return {"chat": _chat_view(state)}


async def _chat_events(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    """The chat's events after `after`, waiting a while for one. `reset` when the chat the
    page follows (`feed`) is no longer the one held: the page draws the chat again."""
    chat = state.the_chat
    feed = chat.feed
    if body.get("feed") != feed.id:
        return {"reset": True}
    after = body.get("after")
    after = after if isinstance(after, int) and not isinstance(after, bool) else 0
    events = await feed.after(after, EVENTS_WAIT)
    if chat.feed is not feed:
        return {"reset": True}
    return {"events": events, "busy": chat.busy}


async def _chat_stop(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    await state.the_chat.stop()
    return {"stopped": True}


async def _chat_new(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    """A new session for the open Workspace; the one before stays in its `chat/` folder."""
    found = _chat_choice(state)
    if found is None:
        return {"error": "not_ready"}
    opened, provider, model = found
    await state.the_chat.new_session(opened.root, provider.id, model.id)
    return {"chat": _chat_view(state)}


CALLS: dict[str, Handler] = {
    "state": _state,
    "language": _language,
    "find": _find,
    "open": _open,
    "close": _close,
    "create": _create,
    "pick-folder": _pick_folder,
    "shortcut": _shortcut,
    "quit": _quit,
    "data": _reading(_data),
    "landscape": _reading(_landscape),
    "run": _reading(_run),
    "items": _reading(_items),
    "comparison": _reading(_comparison),
    "weekly-check": _reading(_weekly_check),
    "weekly-check-set": _weekly_check_set,
    "weekly-check-remove": _weekly_check_remove,
    "keys-create": _keys_create,
    "keys-unlock": _keys_unlock,
    "keys-set": _keys_set,
    "keys-remove": _keys_remove,
    "keys-lock": _keys_lock,
    "keys-forget": _keys_forget,
    "llm": _llm,
    "notice": _notice,
    "dialog": _dialog,
    "chat": _chat,
    "chat-send": _chat_send,
    "chat-events": _chat_events,
    "chat-stop": _chat_stop,
    "chat-new": _chat_new,
}


def create_app(state: AppState) -> ASGIApp:
    """The app's ASGI application, behind its Guard."""

    async def page(_: Request) -> Response:
        return _page(state)

    def call(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            try:
                body = await request.json() if await request.body() else {}
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return JSONResponse({"error": "bad_request"}, status_code=400)
            try:
                if inspect.iscoroutinefunction(handler):
                    answer = await handler(state, body)
                else:
                    answer = await run_in_threadpool(handler, state, body)
                return JSONResponse(answer)
            except EngineError as error:
                return JSONResponse({"error": "generic", "reason": str(error)})
        return endpoint

    routes = [Route("/", page, methods=["GET"])] + [
        Route(f"{API_PREFIX}{name}", call(handler), methods=["POST"])
        for name, handler in CALLS.items()
    ]
    return Guard(Starlette(routes=routes), state.port, state.token)


def server(state: AppState) -> uvicorn.Server:
    """A uvicorn server for the app. It writes no access log, so no address (with its
    token) is ever logged, and leaves the process's logging setup alone."""
    config = uvicorn.Config(create_app(state), log_config=None, log_level="warning",
                            access_log=False, lifespan="off", server_header=False)
    return uvicorn.Server(config)
