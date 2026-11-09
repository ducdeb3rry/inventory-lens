"""The Inventory Lens MCP server: the deterministic engine's tool interface."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from inventory_lens import data_sources, profiler
from inventory_lens.errors import EngineError
from inventory_lens.notice import NOTICE
from inventory_lens.workspace import Workspace


ToolFn = Callable[..., dict[str, Any]]


def create_server() -> MCPServer:
    server = MCPServer("inventory-lens")

    def tool(fn: ToolFn) -> ToolFn:
        """Register `fn` as an MCP tool. Engine errors reach the LLM as tool errors, and
        every response, success or error, is appended to the Workspace's LLM log."""

        @functools.wraps(fn)
        def wrapper(**arguments: Any) -> dict[str, Any]:
            given = {key: value for key, value in arguments.items() if value is not None}
            try:
                response = fn(**arguments)
            except EngineError as error:
                _log(fn.__name__, given, str(error), is_error=True)
                raise ToolError(str(error)) from error
            except Exception:
                # The host shows the LLM only a generic failure for unexpected errors.
                _log(fn.__name__, given, f"Error executing tool {fn.__name__}", is_error=True)
                raise
            _log(fn.__name__, given, response, is_error=False)
            return response

        server.tool()(wrapper)
        return wrapper

    @tool
    def open_workspace(workspace: str) -> dict[str, Any]:
        """Open the Workspace at `workspace`, creating its folder layout if it is new.

        Returns the one-time notice about what is sent to the LLM and whether the
        Analyst has acknowledged it.
        """
        opened, created = Workspace.open(workspace)
        return {
            "workspace": str(opened.root),
            "created": created,
            "notice": NOTICE,
            "notice_acknowledged": opened.notice_acknowledged,
        }

    @tool
    def acknowledge_notice(workspace: str) -> dict[str, Any]:
        """Record that the Analyst has read and accepted the notice about what is sent
        to the LLM. Call this only after showing the notice and getting the Analyst's
        explicit agreement."""
        opened = Workspace.existing(workspace)
        opened.acknowledge_notice()
        return {"workspace": str(opened.root), "notice_acknowledged": opened.notice_acknowledged}

    @tool
    def register_data_source(
        workspace: str, path: str, name: str | None = None
    ) -> dict[str, Any]:
        """Register a file as Data Sources in the Workspace and record their fingerprints.
        A CSV or Parquet file is one Data Source, named `name`; each sheet of an Excel
        workbook (.xlsx, .xlsm) is its own Data Source, named `<name>.<sheet>`. `name`
        defaults to the file name without its extension."""
        opened = Workspace.existing(workspace)
        records = data_sources.describe(path, name)
        opened.record_data_sources(records)
        return {"data_sources": records}

    @tool
    def profile_data_source(workspace: str, name: str) -> dict[str, Any]:
        """Profile a registered Data Source: row count, and for each column its inferred
        type, missing-value rate and (for date columns) date range. `scale` says whether
        the Data Source is within the supported row limit; when it is not, its `report`
        must be shown to the Analyst. The Item limit is not checked at Profiling
        (`items_checked` is false). All figures are computed deterministically by the
        engine; report them as returned."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        result = profiler.profile(opened.data_source(name))
        opened.record_profile(result)
        return result

    return server


def _log(
    tool: str, arguments: dict[str, Any], response: dict[str, Any] | str, *, is_error: bool
) -> None:
    # A response about a Workspace that does not exist yet has nowhere to be logged; it
    # carries only the path the LLM itself sent.
    workspace = Workspace.find(str(arguments["workspace"]))
    if workspace is not None:
        workspace.log_response(tool, arguments, response, is_error)


def main() -> None:
    create_server().run()
