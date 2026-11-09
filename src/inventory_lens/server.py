"""The Inventory Lens MCP server: the deterministic engine's tool interface."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from inventory_lens import data_sources, field_mapping, profiler
from inventory_lens.canonical_model import ITEM_IDENTITY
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
        the Data Source is within the supported scale; when it is not, its `report` must be
        shown to the Analyst. Items can only be counted once a confirmed Field Mapping
        says which columns identify them: until then `items_checked` is false and the
        Item limit has not been checked. All figures are computed deterministically by
        the engine; report them as returned."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        result = profiler.profile(opened.data_source(name), _item_identity(opened, name))
        opened.record_profile(result)
        return result

    @tool
    def suggest_field_mapping(workspace: str) -> dict[str, Any]:
        """Heuristic first guesses for the Field Mapping, for every registered Data Source:
        `likely_part` (item_master, movements, stock_snapshots or locations) and, per
        Canonical Model field, candidate columns, best first, with the `basis` for each
        (a header synonym in English or Vietnamese, the column's values, or its type). A
        movement_type candidate lists its movement codes with row counts and the Movement
        Type each code suggests. Refine these into a proposal and check it with
        validate_field_mapping."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        return field_mapping.suggest(opened.data_sources())

    @tool
    def validate_field_mapping(workspace: str, mapping: dict[str, Any]) -> dict[str, Any]:
        """Check a proposed Field Mapping against the data and return the evidence.

        `mapping` maps parts of the Canonical Model to Data Sources, for example
        {"item_master": {"data_source": "items", "columns": {"client": "Owner",
        "item_code": "SKU"}}, "movements": {"data_source": "moves", "columns": {"date":
        ..., "client": ..., "item_code": ..., "quantity": ..., "movement_type": ...},
        "movement_types": {"PICK": "pick", "RCV": "receipt"}}}. Movements are required;
        item_master, stock_snapshots and locations are optional. Movement Types are
        receipt, pick, internal_move, adjustment and return. A part with a text date
        column may give its `date_format` (strptime, such as "%m/%d/%Y") when the Analyst
        settles an ambiguous reading; otherwise the best-fitting format is used and
        reported.

        The evidence is computed deterministically; report it as returned. Nothing is
        stored in the Data Landscape until the Analyst confirms with
        confirm_field_mapping."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        # Whatever was validated before is superseded, even if this proposal is refused.
        opened.discard_field_mapping_proposal()
        parts = field_mapping.parse(mapping)
        records = {part.data_source: opened.data_source(part.data_source) for part in parts}
        validated = {"field_mapping": mapping, **field_mapping.validate(parts, records)}
        opened.record_field_mapping_proposal(validated)
        return validated

    @tool
    def confirm_field_mapping(workspace: str) -> dict[str, Any]:
        """Store the most recently validated Field Mapping in the Data Landscape. Call this
        only after showing the Analyst the evidence from validate_field_mapping and getting
        their explicit agreement. To correct the mapping, validate the corrected one first.
        Refused if a Data Source it uses has changed since it was validated."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        proposal = opened.field_mapping_proposal()
        changed = [
            name
            for name, fingerprint in proposal["data_sources"].items()
            if data_sources.has_changed(opened.data_source(name), fingerprint)
        ]
        if changed:
            raise EngineError(
                f"{', '.join(changed)} changed since the Field Mapping was validated. "
                "Validate it again and show the Analyst the new evidence before confirming."
            )
        confirmed = opened.confirm_field_mapping(proposal)
        # Now that Items can be identified, check every mapped Data Source against the
        # supported number of Items.
        scales = {}
        for name in proposal["data_sources"]:
            profile = profiler.profile(opened.data_source(name), _item_identity(opened, name))
            opened.record_profile(profile)
            scales[name] = profile["scale"]
        return {
            "field_mapping": confirmed["mapping"],
            "confirmed_at": confirmed["confirmed_at"],
            "scale": scales,
        }

    return server


def _item_identity(workspace: Workspace, name: str) -> tuple[str, str] | None:
    """The Client and item code columns of Data Source `name` in the confirmed Field
    Mapping, preferring the Item Master's when it supplies several parts."""
    confirmed = workspace.data_landscape().get("field_mapping")
    if confirmed is None:
        return None
    mapping = confirmed["mapping"]
    for part in sorted(mapping, key=lambda part: part != "item_master"):
        columns = mapping[part].get("columns", {})
        if mapping[part]["data_source"] == name and set(ITEM_IDENTITY) <= set(columns):
            client, item_code = (columns[field] for field in ITEM_IDENTITY)
            return client, item_code
    return None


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
