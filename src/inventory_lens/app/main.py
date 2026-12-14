"""`inventory-lens-app`: the desktop app (ADR-0009). It serves its page on 127.0.0.1 and shows
it in a native window titled Inventory Lens, through pywebview (on Windows, WebView2). With
`--headless` it serves the page without a window until stopped, which is how the packaging
tests start it.

With `--workspace <folder>` it opens on that Workspace, as the Weekly Check's notification
starts it (issue #95). The folder is untrusted input: the app only opens an existing
Workspace at exactly that absolute path, and never creates one, confirms anything or changes
anything because of it. Any other folder is refused, and the app starts as it would without
one, saying so."""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import sys
import threading
from pathlib import Path

from inventory_lens.app import settings as app_settings
from inventory_lens.app import web
from inventory_lens.workspace import Workspace

INSTALL_HINT = (
    "Inventory Lens's window needs the app's extra parts. Start it with:\n"
    '  uvx --from "inventory-lens[app]=={version}" inventory-lens-app'
)


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="inventory-lens-app", description="Inventory Lens, in its own window.")
    parser.add_argument(
        "--folder", help="the folder to look for Workspaces in first (by default the folder "
        "looked in last time, else the current folder)")
    parser.add_argument(
        "--workspace", help="open the existing Workspace in this folder (an absolute path), "
        "as the Weekly Check's notification does; nothing is created or changed")
    parser.add_argument(
        "--headless", action="store_true",
        help="serve the app on 127.0.0.1 without opening a window, until stopped")
    parser.add_argument(
        "--launch-file", type=Path,
        help="with --headless: write the page's address, with its access token, to this "
        "file, readable only by you")
    arguments = parser.parse_args(argv)
    if arguments.launch_file is not None and not arguments.headless:
        parser.error("--launch-file goes with --headless")
    return arguments


def _start_folder(given: str | None, saved: str | None) -> str:
    for folder in (given, saved):
        if folder and Path(folder).expanduser().is_dir():
            return str(Path(folder).expanduser().resolve())
    return os.getcwd()


def workspace_at_launch(given: str | None) -> tuple[str | None, str | None]:
    """The Workspace `--workspace` names, as (its folder, None), or (None, the path refused)
    when it names none: the path must be absolute, and an existing Workspace must be in
    exactly that folder (not one above or below it). Nothing is created, read beyond
    whether the Workspace exists, or changed."""
    if given is None:
        return None, None
    refused = given[:1000]
    if not given.strip() or any(ord(character) < 32 for character in given):
        return None, refused
    try:
        if not Path(given).is_absolute():
            return None, refused
        found = Workspace.find(given)
    except (OSError, ValueError, RuntimeError):
        return None, refused
    if found is None:
        return None, refused
    return str(found.root), None


def app_state(arguments: argparse.Namespace, version: str, port: int,
              saved: app_settings.Settings) -> web.AppState:
    """The launch's state: a new token, the port, the Analyst's settings, the folder to look
    for Workspaces in, and the Workspace `--workspace` opens, if it names one."""
    workspace, refused = workspace_at_launch(arguments.workspace)
    folder = (str(Path(workspace).parent) if workspace is not None
              else _start_folder(arguments.folder, saved.last_folder))
    return web.AppState(
        token=web.new_token(), port=port, version=version, settings=saved,
        start_folder=folder, workspace=workspace,
        launch=None if arguments.workspace is None else
        {"workspace": workspace or refused, "opened": workspace is not None})


def _write_launch_file(path: Path, state: web.AppState) -> None:
    """The page's address for a headless launch, in a file only the Analyst can read, written
    whole so a reader never sees half of it."""
    partial = path.with_name(path.name + ".partial")
    handle = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(state.url)
    os.replace(partial, path)


def main(argv: list[str] | None = None) -> None:
    arguments = _arguments(argv)
    version = importlib.metadata.version("inventory-lens")
    saved = app_settings.load()
    sock = web.bind()
    state = app_state(arguments, version, sock.getsockname()[1], saved)
    server = web.server(state)

    if arguments.headless:
        def stop() -> None:
            server.should_exit = True

        state.on_quit = stop
        if arguments.launch_file is not None:
            _write_launch_file(arguments.launch_file, state)
        print(f"Inventory Lens is serving on http://{web.HOST}:{state.port}/ without a window. "
              "Stop it with Ctrl+C.", flush=True)
        server.run(sockets=[sock])
        return

    try:
        import webview
    except ImportError:
        sys.exit(INSTALL_HINT.format(version=version))

    window = webview.create_window(
        "Inventory Lens", state.url, width=1100, height=760, min_size=(720, 520))
    assert window is not None  # None only for a window created while another one closes

    def pick_folder(start: str) -> str | None:
        picked = window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
        return str(picked[0]) if picked else None

    state.pick_folder = pick_folder
    state.on_quit = window.destroy
    serving = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    serving.start()
    try:
        # On Windows, only WebView2: never the old Internet Explorer engine pywebview can
        # fall back to, which cannot run the page.
        webview.start(gui="edgechromium" if sys.platform == "win32" else None,
                      private_mode=True)
    finally:
        server.should_exit = True
        serving.join(timeout=10)


if __name__ == "__main__":
    main()
