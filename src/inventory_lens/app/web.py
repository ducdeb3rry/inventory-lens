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

from inventory_lens import reading
from inventory_lens import server as engine
from inventory_lens.app import settings as app_settings
from inventory_lens.app import shortcut, strings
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
    """What one launch of the app holds: its token and port, the Analyst's settings, and
    the Workspace open in it. `pick_folder` shows a folder dialog when there is a window."""

    token: str
    port: int
    version: str
    settings: app_settings.Settings
    start_folder: str
    settings_path: Path | None = None
    workspace: str | None = None
    pick_folder: Callable[[str], str | None] | None = None
    on_quit: Callable[[], None] | None = field(default=None, repr=False)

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


Handler = Callable[[AppState, dict[str, Any]], dict[str, Any]]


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


def _open(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
    path = str(body.get("workspace") or "").strip()
    try:
        opened = _workspace(path) if path else None
    except LookupError:
        opened = None
    if opened is None:
        return {"error": "not_a_workspace", "path": path}
    state.workspace = opened["workspace"]
    return {"workspace": opened}


def _close(state: AppState, _: dict[str, Any]) -> dict[str, Any]:
    state.workspace = None
    return {"workspace": None}


def _create(state: AppState, body: dict[str, Any]) -> dict[str, Any]:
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
        state.workspace = str(existing.root)
        return {"workspace": engine.found_workspace(existing), "created": False}
    try:
        created = Workspace.create(path, organization)
    except NestedWorkspaceError as error:
        return {"error": "nested", "path": str(error.existing)}
    state.workspace = str(created.root)
    return {"workspace": engine.found_workspace(created), "created": True}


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
    """The Workspace as find_workspaces lists it, its status as open_workspace gives it, and
    its Segmentation Runs."""
    return {"workspace": _workspace(workspace), "status": reading.workspace(workspace),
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
                return JSONResponse(await run_in_threadpool(handler, state, body))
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
