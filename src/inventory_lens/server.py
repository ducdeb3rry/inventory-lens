"""The Inventory Lens MCP server: the deterministic engine's tool interface."""

from __future__ import annotations

import copy
import functools
import importlib.metadata
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypeVar

from mcp.server.elicitation import ElicitationResult
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, Resolve

from inventory_lens import (
    comparison, comparison_workbook, confirmation, criticality, data_sources, data_updates,
    defaults, discrepancies, field_mapping, interview, landscape, notice,
    plans, policies, profiler, results, scheduling, segmentation,
)
from inventory_lens import report
from inventory_lens.canonical import ConfirmedMapping, sources
from inventory_lens.canonical_model import ITEM_IDENTITY
from inventory_lens.confirmation import VIA_DIALOG, Confirm
from inventory_lens.errors import EngineError
from inventory_lens.methods import REGISTRY
from inventory_lens import workspace as workspace_module
from inventory_lens.workspace import Workspace, now


ToolFn = Callable[..., dict[str, Any]]
DialogFn = TypeVar("DialogFn", bound=Callable[..., Any])

# The tool parameter the Analyst's answer to a dialog arrives in. It is filled by the
# engine's resolver from the host's answer, never from the LLM's arguments, and is not in
# the tool's input schema.
ANALYST = "analyst"

DEFAULT_LOCATION = "inventory-lens/ in the Analyst's project folder"
INSTRUCTIONS = (
    "Inventory Lens keeps an Analyst's work in a Workspace, by default the "
    "`inventory-lens/` folder in their project folder. When the Analyst comes back to "
    "continue, resume or look at past results, call find_workspaces with the project "
    "folder first and open the Workspace it finds; if there are several, ask which one. "
    "Never create a Workspace, and never redo a finished step, unless the Analyst asks. "
    "Follow the Inventory Lens Discovery instructions for the steps."
)


class EngineServer(MCPServer[Any]):
    """The engine's MCP server, for a host that sends tool results to `vendor` (None when
    the host gives none, as the Claude Code plugin does). `llm_log` says whether its
    responses go to an LLM, and so are appended to the Workspace's LLM log."""

    def __init__(self, vendor: str | None, llm_log: bool = True) -> None:
        super().__init__(
            "inventory-lens", instructions=INSTRUCTIONS,
            version=importlib.metadata.version("inventory-lens"),
        )
        self.vendor = vendor
        self.llm_log = llm_log


def create_server(vendor: str | None = None, *, llm_log: bool = True) -> MCPServer:
    """The engine's MCP server. A host that sends every tool result to one LLM vendor it
    knows, such as Inventory Lens's own app, gives that vendor's name: the one-time notice
    then names it, and is acknowledged for it (see notice.py). Without one, the engine is
    exactly the plugin's.

    Every response is appended to the Workspace's LLM log, the record of what was sent to
    the LLM. A host calling a tool on its own account, whose response goes to no LLM (the
    app asking for the notice from its setup card), passes `llm_log=False`, so the log holds
    only what an LLM was sent. The plugin never does."""
    server = EngineServer(vendor, llm_log)
    log = _log if llm_log else _no_log

    def tool(fn: ToolFn) -> ToolFn:
        """Register `fn` as an MCP tool. Engine errors reach the LLM as tool errors, and
        every response, success or error, is appended to the Workspace's LLM log."""

        @functools.wraps(fn)
        def wrapper(**arguments: Any) -> dict[str, Any]:
            given = {key: value for key, value in arguments.items()
                     if value is not None and key != ANALYST}
            try:
                with notice.serving(vendor):
                    response = fn(**arguments)
            except EngineError as error:
                log(fn.__name__, given, str(error), is_error=True)
                raise ToolError(str(error)) from error
            except Exception:
                # The host shows the LLM only a generic failure for unexpected errors.
                log(fn.__name__, given, f"Error executing tool {fn.__name__}", is_error=True)
                raise
            log(fn.__name__, given, response, is_error=False)
            return response

        server.tool()(wrapper)
        return wrapper

    @tool
    def find_workspaces(folder: str) -> dict[str, Any]:
        """Find the Analyst's existing Workspaces: call this first in every session,
        before open_workspace, with the Analyst's project folder (the working
        directory). A Workspace is usually the `inventory-lens/` folder in the project
        folder; there may be several, one per organization.

        Looks in `folder` and up to three levels of folders below it, and lists each
        Workspace with its `organization` (null when none was recorded), its
        `last_activity` (when the engine last answered a tool call on it), its registered
        `data_sources`, its `progress` and `step_reached`, such as "Discovery complete,
        Segmentation Plan confirmed, 2 Segmentation Runs", its `weekly_check` (null, or its
        `export_folder`, `last_checked_at` and `engine_version_differs` with the
        `recorded_version` and `running_version` as open_workspace gives them) and the `data_updates_waiting`: each new
        file measured and waiting for the Analyst's Confirmation, with the `data_source` it
        was measured against and `measured_by` (`weekly_check` or `measure_data_update`),
        and `new_exports_not_confirmed` as open_workspace gives it; open_workspace gives
        their measurements. Looking changes nothing."""
        return found_workspaces(folder)

    @tool
    def open_workspace(
        workspace: str, create: bool = False, organization: str | None = None,
    ) -> dict[str, Any]:
        """Open the existing Workspace at `workspace`: usually the `inventory-lens/`
        folder in the Analyst's project folder. Call find_workspaces first to see which
        Workspaces exist. Opening never creates one: a folder with no Workspace is
        refused, naming the Workspaces found near it.

        Set `create` to true only when the Analyst has asked for a new Workspace, with
        the `organization` it is for in their words. Creating is refused inside an
        existing Workspace or around one (in a folder that holds one, such as the project
        folder when `inventory-lens/` holds one), naming where it is: open that one, or
        ask the Analyst for another folder. Workspaces side by side, one per
        organization, are fine.

        Returns `created`, the `organization`, `other_workspaces` (the Workspaces next to
        this one, in the same folder, each as find_workspaces lists it), the one-time notice about what is sent to
        the LLM and whether the Analyst has acknowledged it, the Interview's progress so
        far (each Interview Topic with what it asks about, its status, answers and
        reason; the Target KPIs; the Criticality Rules; the topics still uncovered),
        every Discrepancy with how it was resolved, whether the Data Landscape is
        confirmed and whether Discovery is complete.

        `segmentation_plan` is null before a plan is drafted, and otherwise reports the
        plan file by the same checks run_segmentation makes:
        - status `draft`, with `edited_since_confirmation` false;
        - status `confirmed`, with `edited_since_confirmation`: true when anything the
          plan says, other than its status, was edited by hand since the Analyst
          confirmed it (comments and layout do not count); and `confirmation_recorded`:
          false when no Confirmation of it is recorded, because it was marked confirmed
          by hand or confirmed before Confirmations were recorded. In either case it must
          be confirmed again before any Segmentation Run;
        - for a draft or confirmed plan, `stale`: true when it is a Stale Plan, with
          `changed_data_sources` naming the Data Sources whose fingerprints no longer
          match the plan's. A Stale Plan cannot be confirmed, changed or run until a new
          plan is drafted from a fresh round of Profiling;
        - status `unreadable` (the file is not a plan) or `invalid` (it fails the plan's
          checks, such as an unknown status or Cut-offs that do not add up), with the
          `problem`, which names what to fix.

        `data_updates_waiting` lists each new file measured and waiting for the Analyst's
        Confirmation as a Data Update, by the Weekly Check or by measure_data_update: for
        each, the `data_source` it was measured against, `measured_by` (`weekly_check` or
        `measure_data_update`), `measured_at`, and the measurements exactly as
        measure_data_update returns them (`current`, `new`, `columns`, `parts`,
        `not_measured`, `field_mapping_reusable`, `if_appended`). Each can be confirmed with
        confirm_data_update as it is, once the Analyst agrees: there is no need to measure it
        again. A file measured against several Data Sources is listed once for each; once
        it updates one, it stops waiting for the others. Only one measurement waits per Data
        Source: the latest.

        `new_exports_not_confirmed` lists, per `data_source`, every new export the Weekly
        Check measured for it (or that waits for it) that is not yet part of the data, oldest
        first: each `file` with its `first` and `last` date, when it was `measured_at`, and
        whether it is the measurement `waiting`. `more_than_one` is true when there are
        several: then only the newest waits, and confirming it alone could leave the older
        one's days out. Tell the Analyst before proposing anything, and offer to take them
        oldest first: measure the oldest with measure_data_update, confirm it, then the next.

        `weekly_check` is null unless the Analyst set an Export Folder: then it gives the
        `export_folder`, the `day` and `time` it runs, its `scheduled_task`, when it was
        `confirmed_at`, the engine version its scheduled task runs (`recorded_version`),
        the version running now (`running_version`) and whether they differ
        (`engine_version_differs`: true means the task runs another version, and setting
        the Weekly Check again, with the Analyst's Confirmation, makes it run this one),
        and the `last_check`: when it ran (`checked_at`), its `outcome`
        (`measured`, `nothing_measured`, `nothing_new` or `skipped` with a `reason`), and
        each new file it found, with its `outcome` (`measured`, with the `data_sources` it
        was measured against; `unmatched`, with its `columns`, which match no Data Source's;
        or `not_measured`, with the `reason`).

        `data_update` is null unless a Data Update was confirmed since the plan was last
        confirmed. Then it says plainly what happened: the `data_sources` replaced or
        appended, each with `how` (`replaced`, with the file it `replaced` and the file it
        reads now, `by`; or `appended`, with the Data Sources it was `appended_to` and its
        file, `by`), what was `kept` (with
        `kept_note`), and `to_do_again`: each step, in order, with what it is and whether it
        is `done`. Carry on from the first step not done.
        """
        if create:
            opened = Workspace.find(workspace)
            created = opened is None
            if opened is None:
                opened = Workspace.create(workspace, organization)
        else:
            opened = _existing_or_nearby(workspace)
            created = False
        status = workspace_status(opened)
        return {"workspace": status["workspace"], "created": created, **status}

    @tool
    def acknowledge_notice(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_notice_dialog)],
    ) -> dict[str, Any]:
        """Ask the Analyst, in a dialog the engine shows them, to agree to the notice about
        what is sent to the LLM, and record it only if they accept. Call this after showing
        the notice and once the Analyst says they agree. Refused, with nothing recorded,
        when they decline the dialog or the host cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, NOTICE_WHAT)
        opened.acknowledge_notice(VIA_DIALOG, vendor)
        return {"workspace": str(opened.root), "notice_acknowledged": opened.notice_acknowledged,
                "confirmed_via": VIA_DIALOG}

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
        """Profile a registered Data Source: row count, `column_count` (the number of
        columns), and for each column its inferred
        type, missing-value rate and (for date columns) date range. `scale` says whether
        the Data Source is within the supported scale; when it is not, its `report` must be
        shown to the Analyst. Items can only be counted once a confirmed Field Mapping
        says which columns identify them: until then `items_checked` is false and the
        Item limit has not been checked. Likewise, once a confirmed Field Mapping says
        which Data Source holds the Movements and what their movement codes mean, its
        profile has `data_issues`: the returns, negative quantities, outliers, internal
        moves, adjustments, and New and Obsolete Items detected, each with its count and
        what it counts. All figures are computed deterministically by the engine; report
        them as returned."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        result = _profiled(opened, name)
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

        Movements and Stock Snapshots may be appended from several Data Sources, such as
        one export per month: give `data_sources`, a list, instead of `data_source`. Each
        must have every mapped column (the same columns for every field; a file with other
        columns is refused, not mapped on its own). They are read in the order they were
        registered, and the part's evidence lists them in that order, with `appended`:
        each Data Source's `rows`, `first` and `last` date and `rows_left_out`, the
        `overlaps` of any two sharing days (`days`, `first`, `last`, the `earlier_rows` and
        `later_rows` on those days and how many are `identical_rows`), and `rows_kept`.
        For days two of them share, the newer file (the one registered later) is kept,
        and only once the Analyst chose it: give `overlapping_days: "keep_newer_file"` in
        the part. Until then confirm_field_mapping is refused; both are never kept.

        The evidence is computed deterministically; report it as returned. Nothing is
        stored in the Data Landscape until the Analyst confirms with
        confirm_field_mapping."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        # Whatever was validated before is superseded, even if this proposal is refused.
        opened.discard_field_mapping_proposal()
        mapping = field_mapping.in_registered_order(
            mapping, [source["name"] for source in opened.data_sources()])
        parts = field_mapping.parse(mapping)
        records = {name: opened.data_source(name)
                   for part in parts for name in part.data_sources}
        validated = {"field_mapping": mapping, **field_mapping.validate(parts, records)}
        opened.record_field_mapping_proposal(validated)
        return validated

    @tool
    def confirm_field_mapping(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_field_mapping_dialog)],
    ) -> dict[str, Any]:
        """Ask the Analyst to confirm the most recently validated Field Mapping in a dialog
        the engine shows them, with the evidence from validate_field_mapping, and store it
        in the Data Landscape only if they accept. Call this after showing the Analyst the
        evidence and once they say it is right. To correct the mapping, validate the
        corrected one first. Refused if a Data Source it uses has changed since it was
        validated, and while appended Data Sources share days the Analyst has not chosen
        for (the refusal gives the measurements to show them); refused, with nothing
        changed, when the Analyst declines the dialog or the host cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, FIELD_MAPPING_WHAT)
        proposal = _field_mapping_to_confirm(opened)
        confirmed = opened.confirm_field_mapping(proposal, VIA_DIALOG)
        # Keep what each mapped Data Source holds now, so that a newer export can be
        # measured against it in a Data Update, even one written over the same file.
        mapping = _confirmed_mapping(opened)
        for name in proposal["data_sources"]:
            snapshot = data_updates.take(opened.data_source(name), _mapped_parts(mapping, name),
                                         taken_at=confirmed["confirmed_at"])
            opened.record_snapshot(name, *snapshot.stored(name))
        # Now that Items can be identified, check every mapped Data Source against the
        # supported number of Items.
        scales = {}
        for name in proposal["data_sources"]:
            profile = _profiled(opened, name)
            opened.record_profile(profile)
            scales[name] = profile["scale"]
        return {
            "field_mapping": confirmed["mapping"],
            "confirmed_at": confirmed["confirmed_at"],
            "confirmed_via": VIA_DIALOG,
            "scale": scales,
        }

    @tool
    def measure_data_update(
        workspace: str, data_source: str, path: str, sheet: str | None = None,
        columns: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Measure a new file the Analyst brings to this Workspace against the Data Source
        it might replace, `data_source`, through the confirmed Field Mapping: a Data
        Update. Call it before registering the file, for each new file, with the
        registered Data Source it would replace, also when the newer export was written
        over the Data Source's own file. Nothing in the Workspace changes.

        `sheet` picks a workbook's sheet (by default the sheet of the same name). When the
        new file's headers differ, `columns` may name its `client`, `item_code` and `date`
        columns, as you read its headers, so that they can be measured.

        The Data Source is measured as it was when its Field Mapping was confirmed, from
        the snapshot the Workspace kept then (`current.measured_from` says so).

        Returns `current` and `new` (path and rows), `columns` (`same`, the number of
        columns in each file as `count_in_current` and `count_in_new`, `only_in_current`,
        `only_in_new`, and `mapped_missing_from_new`: the columns the Field Mapping uses
        that the new file lacks), and for each part of the Canonical Model the Data Source
        supplies, in `parts`: `clients` and `items` (how many in each file, `in_both`,
        `only_in_current`, `only_in_new`, and the share in both of each file's; for
        Locations, `locations` likewise), and for Movements and Stock Snapshots `dates` (each file's `first` and `last` date, their
        `relation`: same, overlapping, newer or older, which file runs `later`,
        `days_in_both`, and `left_out_if_replaced`: the ranges of the current file's dates
        the new file does not cover, which replacing it leaves out of the data). `not_measured` says what could not be measured and why;
        `field_mapping_reusable` is true when every mapped column is in the new file.

        For Movements and Stock Snapshots, `if_appended` measures adding the new file
        beside the part's Data Sources instead of replacing `data_source`: `possible`
        (false with the `reason` for the Item Master or Locations, which are only replaced;
        for a file lacking a mapped column, since appended files share one Field Mapping;
        for a Data Source's own file written over; or when one of them changed since), the
        `data_sources` it would be appended to and, per part, each one's `first` and `last`
        date as `current`, the new file's as `new`, and the `overlap`: the `days` the new
        file shares with them and their `ranges`, the `rows_left_out` of theirs on those
        days, the `new_rows` there and how many look `identical_rows` (the same value in
        every mapped column). Appended, the new file is the newer file: added after them,
        its rows are kept for those days and theirs left out. When days are missing
        between the part's current last date and the new file's first date, `gap` gives
        them (`first`, `last` and `days`, the days strictly between the two dates); it is
        absent when the new file starts the day after, or overlaps. Beside it,
        `longest_gap_in_current_data_days` is the most days strictly between two
        consecutive dates the part's current data holds. The engine reports a gap as a
        fact and never judges it: Movements can skip days.

        The engine only measures. From these measurements, propose to the Analyst whether
        the file is a Data Update of this organization's data or another organization's,
        which belongs in a new Workspace of its own; only the Analyst decides. Refused
        before the Field Mapping is confirmed (register the file instead), and for a Data
        Source whose file was overwritten in place in a Workspace that keeps no snapshot
        of it (its Field Mapping was confirmed with version 0.2.0 or earlier)."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        current = opened.data_source(data_source)
        confirmed = _recorded_mapping(opened)
        parts = _mapped_parts(confirmed, data_source)
        baseline = _baseline(opened, confirmed, data_source, parts)
        new = _new_file(path, sheet, current)
        result, kept = _measured(opened, confirmed, data_source, parts, baseline, new, columns)
        opened.record_data_update_measurement(data_source, kept)
        return result

    @tool
    def confirm_data_update(
        workspace: str, data_source: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_data_update_dialog)],
        how: str = "replace", name: str | None = None, overlapping_days: str | None = None,
    ) -> dict[str, Any]:
        """Replace Data Source `data_source` with the new file last measured for it with
        measure_data_update: a Data Update of this Workspace. Call this after showing the
        Analyst the measurements, proposing that the file updates this organization's data,
        and once they agree: the engine then shows them a dialog with the measurements, and
        only their accepting it is the Confirmation. Declined, or on a host that cannot
        show it, nothing changes. The Data Source keeps its name and now reads the new
        file; the earlier file is left untouched.

        With `how` "append", the new file is instead added beside the Data Sources of
        Movements (or Stock Snapshots) that `data_source` belongs to, as measured in
        `if_appended`, under the Data Source name `name` (by default the file's name
        without its extension). It is the newer file: when it shares days with them, the
        Analyst chooses between keeping it for those days, `overlapping_days`
        "keep_newer_file", and cancelling, by not calling this; keeping both is refused.
        Refused while `if_appended` says it is not possible.

        Kept: the Interview answers and Interview Topic statuses, the Target KPIs, the
        Criticality Rules, the Discrepancies with their resolutions, the VED classes the
        Analyst confirmed for existing Items, the Output Language, and every Segmentation
        Run as it ran, readable and comparable. Withdrawn, to do again: Profiling of the
        new file, the Field Mapping's Confirmation (`field_mapping_to_validate` gives the
        earlier Field Mapping to validate again and show the Analyst when every column it
        uses is in the new file, otherwise null), VED classes for new Items, the Data
        Landscape's Confirmation, completing Discovery and the Segmentation Plan's
        Confirmation. `data_update` lists them, as open_workspace does.

        Refused when no new file was measured for the Data Source, or either file changed
        since it was measured."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, DATA_UPDATE_WHAT)
        measured, appending = _data_update_to_confirm(
            opened, data_source, how, name, overlapping_days)
        if appending is not None:
            return _append(opened, data_source, measured, appending)
        entry = opened.confirm_data_update(
            measured["record"], measured["current"], measured, VIA_DIALOG)
        reusable = _reusable_mapping(opened)
        return {
            "data_source": data_source,
            "how": "replaced",
            "confirmed_at": entry["confirmed_at"],
            "confirmed_via": VIA_DIALOG,
            "replaced": entry["replaced"],
            "by": entry["by"],
            "field_mapping_to_validate": reusable,
            "field_mapping_note": (
                "Every column the earlier Field Mapping uses is in the new data: validate "
                "it again with validate_field_mapping and show the Analyst the evidence "
                "before confirming." if reusable is not None else
                "The new data lacks columns the earlier Field Mapping uses: propose the Field "
                "Mapping again, starting from suggest_field_mapping."
            ),
            "data_update": _data_update(opened),
        }

    @tool
    def set_weekly_check(
        workspace: str, export_folder: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_weekly_check_dialog)],
        day: str = scheduling.DEFAULT_DAY, time: str = scheduling.DEFAULT_TIME,
    ) -> dict[str, Any]:
        """Set this Workspace's Weekly Check, once the Analyst agrees: its Export Folder,
        the folder their newer exports arrive in (such as one a mail rule saves attachments
        to), and the day and time it runs each week (by default Monday at 08:00, the
        computer's local time). The engine shows the Analyst a dialog with the folder, the
        schedule and the command the scheduled task runs; only their accepting it sets it.
        It then creates a Windows Task Scheduler task that runs the Weekly Check at that
        time, or at the next start if the computer was off. Setting it again replaces the
        Export Folder and the schedule.

        Each week the Weekly Check looks in the Export Folder for files it has not seen,
        measures each against every Data Source with the same columns, as
        measure_data_update does, and notifies the Analyst. Its measurements wait in
        open_workspace's `data_updates_waiting` for the Analyst's Confirmation. It runs no
        LLM, never registers a file, confirms anything or runs a Segmentation Run, and
        changes nothing else in the Workspace.

        Refused on anything other than Windows, before the Field Mapping is confirmed (it
        measures through it), for a folder that does not exist or is the Workspace folder
        or inside it, and, with nothing changed, when the Analyst declines the dialog or
        the host cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, WEEKLY_CHECK_WHAT)
        setting, xml = _weekly_check_to_set(opened, export_folder, day, time)
        with opened.locked():  # a busy Workspace refuses before the task is touched
            earlier = opened.weekly_check
            if earlier is not None and earlier["scheduled_task"] != setting["scheduled_task"]:
                scheduling.delete(earlier["scheduled_task"])
            scheduling.create(setting["scheduled_task"], xml)
            recorded = {**setting, "confirmed_at": now(), "confirmed_via": VIA_DIALOG}
            opened.set_weekly_check(recorded)
        return {"workspace": str(opened.root), **recorded}

    @tool
    def show_weekly_check(workspace: str) -> dict[str, Any]:
        """Show this Workspace's Weekly Check: `weekly_check` as open_workspace gives it
        (null when no Export Folder is set), whether its `scheduled_task_found` in Windows
        Task Scheduler on this computer (null when none is set or not on Windows), every
        Weekly Check so far in `checks`, oldest first, and the `data_updates_waiting`.
        Changes nothing."""
        return weekly_check_shown(Workspace.existing(workspace))

    @tool
    def remove_weekly_check(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_weekly_check_removal_dialog)],
    ) -> dict[str, Any]:
        """Remove this Workspace's Weekly Check, once the Analyst agrees: its Export Folder
        is forgotten and its Windows scheduled task deleted. The engine shows the Analyst a
        dialog; only their accepting it removes it. Measurements already waiting for their
        Confirmation stay, and the record of past Weekly Checks is kept. Refused when no
        Export Folder is set, on anything other than Windows, and, with nothing changed,
        when the Analyst declines the dialog or the host cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, WEEKLY_CHECK_REMOVAL_WHAT)
        setting = _weekly_check_to_remove(opened)
        with opened.locked():  # a busy Workspace refuses before the task is touched
            deleted = scheduling.delete(setting["scheduled_task"])
            opened.remove_weekly_check()
        return {"workspace": str(opened.root), "removed": setting,
                "scheduled_task_deleted": deleted, "confirmed_at": now(),
                "confirmed_via": VIA_DIALOG}

    @tool
    def record_interview_answer(
        workspace: str,
        topic: str,
        answer: str,
        target_kpis: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Record the Analyst's answer on an Interview Topic and mark the topic covered.

        Topics: objectives, operating_model, target_kpis, client_service_commitments
        and preferences. Write `answer` in English, as a faithful summary of what the
        Analyst said, whatever language they said it in; several answers on one topic are
        kept in order. For the target_kpis topic, also give the full list of Target KPIs
        as `target_kpis`, each {"name": ..., "target": ...} in English with `target`
        optional; it replaces any list recorded before. Returns the Interview's progress.
        """
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        record = interview.record_answer(_interview(opened), topic, answer, target_kpis, now())
        opened.record_interview(record.as_dict())
        return interview.progress(record)

    @tool
    def set_interview_topic_status(
        workspace: str, topic: str, status: str, reason: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_inferred_topic_dialog)],
    ) -> dict[str, Any]:
        """Mark an Interview Topic `not_applicable` or `inferred_from_data`, with the
        `reason` in English. Mark it not_applicable only when the Analyst says it does not
        apply to them. Mark it inferred_from_data only when engine results already answer
        it, the Field Mapping is confirmed and the Analyst agrees with what was inferred;
        the reason names those results. Marking it inferred_from_data is a Confirmation:
        the engine shows the Analyst a dialog with the reason and its own measures, and
        marks the topic only if they accept (declined, or on a host that cannot show it,
        nothing changes). Only operating_model can be inferred from data.
        A topic is covered by record_interview_answer, not by this tool. Marking
        client_service_commitments drops its Criticality Rules, and target_kpis its Target
        KPIs. Returns the Interview's progress."""
        opened = Workspace.existing(workspace)
        inferred = status == interview.INFERRED_FROM_DATA
        if inferred:
            confirmation.given(analyst, INFERRED_TOPIC_WHAT)
        record = _topic_status(opened, topic, status, reason,
                               VIA_DIALOG if inferred else None)
        opened.record_interview(record.as_dict())
        return interview.progress(record)

    @tool
    def record_criticality_rules(
        workspace: str, answer: str, rules: list[dict[str, Any]],
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_criticality_rules_dialog)],
    ) -> dict[str, Any]:
        """Record the Client service commitments the Analyst described as Criticality
        Rules, replacing any recorded before, and their `answer` on the
        client_service_commitments topic, which is then covered. Write `answer` in English
        as a faithful summary of what the Analyst said. Each rule is {"condition":
        {"client": ..., "category": ...}, "ved_class": "V", "E" or "D", "commitment": the
        Client service commitment it captures, in English}: every Item whose Client and
        category (as the Item Master gives them) match the condition, ignoring case, is of
        that VED class. A condition names the client, the category or both. Handling
        Attributes are never criticality, so no rule may name them.

        The engine applies the rules deterministically. Where several rules match an Item,
        a rule whose condition says everything another's does and more decides; rules that
        still give it different classes leave it for the Analyst to label. Call this once the
        Analyst agrees to the rules as you will record them: the engine then shows them a
        dialog with each rule and the number of Items it matches, and records the rules only
        if they accept (declined, or on a host that cannot show it, nothing changes). Refused
        before the Field Mapping is confirmed, or for a condition on a field it does not map.
        Returns each rule with the number of Items it matches, every Item's VED class as in
        summarize_ved_classes, and the Interview's progress."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, CRITICALITY_RULES_WHAT)
        confirmed, record = _criticality_rules_to_confirm(opened, answer, rules, VIA_DIALOG)
        opened.record_interview(record.as_dict())
        return {
            **_ved_summary(confirmed, record, VED_LISTED),
            "interview": interview.progress(record),
        }

    @tool
    def summarize_ved_classes(workspace: str, limit: int = VED_LISTED) -> dict[str, Any]:
        """Every Item's VED class as it stands, from the Criticality Rules, the Analyst's
        labels and the proposals they confirmed. Returns `criticality_rules`, each with
        the number of Items it matches; the number of `items`; and the Items in four groups,
        each with its `count` and up to `limit` of them `listed`, by Client and item code:
        - `confirmed`: each Item's `ved_class`, its `source` (rule, Analyst label or
          proposal), the `rule` that gives it, and for an Analyst label that corrected a
          proposal the `proposed_class`; with counts `by_source` and `by_class`;
        - `awaiting_confirmation`: proposals the Analyst has not confirmed yet, with their
          `basis`;
        - `conflicting_rules`: Items that Criticality Rules give different classes, which
          only the Analyst's label can settle;
        - `to_propose`: Items with no rule, label or proposal.
        Items are described by their description and category only. Only confirmed classes
        count towards VED's Feasibility Verdict. Report the numbers as returned."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        return _ved_summary(_confirmed_mapping(opened), _interview(opened), limit)

    @tool
    def propose_ved_classes(
        workspace: str, proposals: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Propose VED classes for Items no Criticality Rule covers, from the `to_propose`
        Items of summarize_ved_classes. Each proposal is {"client": ..., "item_code": ...,
        "ved_class": "V", "E" or "D", "basis": what in the Item's description and category
        it rests on, in English}. Base a proposal on the description and category only;
        Handling Attributes are never criticality. Proposals are stored as proposals and
        count for nothing until the Analyst confirms them with confirm_ved_classes; a new
        proposal for an Item replaces its earlier one. Refused, naming every problem, for an
        Item not in the data, one a rule covers or rules disagree on, or one whose class the
        Analyst already confirmed. Returns every Item's VED class as in
        summarize_ved_classes."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        confirmed = _confirmed_mapping(opened)
        record = _interview(opened)
        classes = segmentation.ved_classes(confirmed, record.criticality)
        updated = interview.with_criticality(
            record, criticality.propose(record.criticality, classes, proposals, now())
        )
        opened.record_interview(updated.as_dict())
        return _ved_summary(confirmed, updated, VED_LISTED)

    @tool
    def confirm_ved_classes(
        workspace: str, confirmations: list[dict[str, Any]],
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_ved_classes_dialog)],
    ) -> dict[str, Any]:
        """Record the VED classes the Analyst confirmed, each {"client": ...,
        "item_code": ..., "ved_class": "V", "E" or "D"}: the class they agreed to or gave.
        A class that agrees with the Item's proposal confirms the proposal (source
        proposal); any other class is the Analyst's label (source Analyst label), which
        also settles Criticality Rules that disagree and wins over a rule. Call this only
        with classes the Analyst agreed to or gave, never on their behalf: the engine shows
        them a dialog listing each Item with its class, and records the classes only if
        they accept (declined, or on a host that cannot show it, nothing changes). Returns
        every Item's VED class as in summarize_ved_classes."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, VED_CLASSES_WHAT)
        confirmed, updated, _ = _ved_classes_to_confirm(opened, confirmations, VIA_DIALOG)
        opened.record_interview(updated.as_dict())
        return _ved_summary(confirmed, updated, VED_LISTED)

    @tool
    def summarize_data_landscape(workspace: str) -> dict[str, Any]:
        """Summarize the Data Landscape as measured through the confirmed Field Mapping:
        each mapped part with its Data Source, rows and fields, and each measure (such as
        history_days or clients) with its value and what it means. Also lists every
        Discrepancy and whether the Data Landscape is already confirmed. Show the Analyst
        the summary as returned and confirm it with confirm_data_landscape once they agree.
        """
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        confirmed, summary = measured_landscape(opened)
        opened.record_landscape_summary({
            **summary,
            "field_mapping": confirmed.digest,
            "data_sources": confirmed.fingerprints,
        })
        return landscape_view(opened, summary)

    @tool
    def record_discrepancy(workspace: str, measure: str, statement: str) -> dict[str, Any]:
        """Record a Discrepancy: something the Analyst stated that conflicts with a
        measure of the Data Landscape Summary. `measure` is the measure's name, such as
        history_days; `statement` is what the Analyst said, in English. The engine records
        the measured value itself, and that value is the one used, whatever was stated.
        Recording one withdraws any Confirmation of the Data Landscape and Discovery's
        completion. Show the Analyst the Discrepancy and ask them to check it."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        measured = landscape.measured_value(_summary(_confirmed_mapping(opened)), measure)
        record, discrepancy = discrepancies.record(
            opened.interview(), measure, statement, measured, now()
        )
        opened.record_interview(record)
        opened.reopen_discovery()
        return {"discrepancy": discrepancy, "discrepancies": discrepancies.recorded(record)}

    @tool
    def resolve_discrepancy(
        workspace: str, discrepancy: int, resolution: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_discrepancy_dialog)],
    ) -> dict[str, Any]:
        """Record how the Analyst resolved Discrepancy number `discrepancy`: what they
        checked and what they concluded. Write `resolution` in English, as a faithful
        summary of what they said. The engine shows the Analyst a dialog with the
        Discrepancy, its measured value and your `resolution`, which they may correct
        there in their own words; what they accept is what is recorded, and it is
        returned. Declined, or on a host that cannot show it, nothing changes. The measured
        value is still the one used; if the Analyst finds data is missing, register and
        map it so it is measured."""
        opened = Workspace.existing(workspace)
        given = confirmation.given(analyst, DISCREPANCY_WHAT)
        record, resolved = discrepancies.resolve(
            opened.interview(), discrepancy, str(getattr(given, "resolution", resolution)),
            now(), VIA_DIALOG,
        )
        opened.record_interview(record)
        return {"discrepancy": resolved, "discrepancies": discrepancies.recorded(record)}

    @tool
    def confirm_data_landscape(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_landscape_dialog)],
    ) -> dict[str, Any]:
        """Ask the Analyst to confirm the Data Landscape Summary last returned by
        summarize_data_landscape, in a dialog the engine shows them with the summary as
        measured, and confirm it only if they accept. Call this after showing the Analyst
        the summary and once they say it is their data. Refused while a Discrepancy is
        open, or if the data or the Field Mapping changed since the summary; refused, with
        nothing changed, when the Analyst declines the dialog or the host cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, LANDSCAPE_WHAT)
        summary = _landscape_to_confirm(opened)
        confirmed = opened.confirm_data_landscape(summary, VIA_DIALOG)
        return {"confirmed_at": confirmed["confirmed_at"], "confirmed_via": VIA_DIALOG,
                "measures": summary["measures"]}

    @tool
    def complete_discovery(workspace: str) -> dict[str, Any]:
        """Mark Discovery complete. Refused, naming what is missing, while the Data
        Landscape is unconfirmed, its Data Sources changed since, or any Interview Topic
        is uncovered."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        _confirmed_landscape(opened)
        record = _interview(opened)
        interview.require_complete(record)
        return {
            "discovery_complete": True,
            "completed_at": opened.complete_discovery(),
            "interview": interview.progress(record),
        }

    @tool
    def check_feasibility(workspace: str) -> dict[str, Any]:
        """Give a Feasibility Verdict for each Segmentation Method: feasible,
        feasible_with_caveats or infeasible, with the `reason`, the `caveats`, and each
        Method Requirement's status and detail. Verdicts are computed from the data as
        measured through the confirmed Field Mapping, never from what the Analyst said;
        report them as returned. Each method is checked with its parameters as the
        Defaults set them: ABC with the Defaults' ABC Basis, units picked. A Segmentation
        Plan with another ABC Basis has ABC's verdict checked again for that basis."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        return _checked_feasibility(opened, _confirmed_mapping(opened), defaults.load())

    @tool
    def render_discovery_report(workspace: str) -> dict[str, Any]:
        """Render the Discovery Report in English Markdown to discovery_report.md in the
        Workspace, and return it with its `sections` in order. Sections of `kind`
        `deterministic` are written by the engine: the Basis of this report (with the
        Defaults version and the Data Sources), the confirmed Data Landscape, data
        quality, every Discrepancy and how it was resolved, the Feasibility Verdict of
        every Segmentation Method and the recommended methods. Rendering again from the
        same Workspace gives the same deterministic sections. Sections of `kind`
        `narrative` hold what was recorded with record_report_narrative, labelled as
        written by the LLM. Refused until Discovery is complete, or once the Data Sources
        changed since the Data Landscape was confirmed."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        sections = _report_sections(opened)
        markdown, rendered = report.render(sections, opened.report_narrative())
        path = opened.write_discovery_report(markdown)
        return {
            "path": str(path),
            "report": markdown,
            "sections": [section.as_dict() for section in rendered],
        }

    @tool
    def record_report_narrative(workspace: str, section: str, narrative: str) -> dict[str, Any]:
        """Record narrative for the Discovery Report on one `section`: `overview` (shown
        first) or a deterministic section (basis, data_landscape, data_quality,
        discrepancies, feasibility, recommended_methods), shown after that section and
        labelled as written by the LLM. Write it in English, from the engine's results
        only, and never state a number those results do not give. It replaces any
        narrative recorded on that section before. If the section changes afterwards, the
        report marks the narrative as written for an earlier version. Returns the
        sections that have narrative. Render the report again to include it."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        stored = report.with_narrative(
            opened.report_narrative(), _report_sections(opened), section, narrative, now()
        )
        opened.record_report_narrative(stored)
        return {"sections": list(stored)}

    @tool
    def draft_segmentation_plan(workspace: str) -> dict[str, Any]:
        """Draft the Segmentation Plan from the Defaults and fresh Feasibility Verdicts,
        replacing any earlier plan. Refused until Discovery is complete. Every choice
        carries its value, reasoning and source; Infeasible methods are left out with the
        reason and `left_out_by: Inventory Lens`. The plan records the Defaults
        version and the Data Source fingerprints, and starts as a draft: show it to the
        Analyst and confirm it with confirm_segmentation_plan only once they agree.

        The first plan drafted after a Data Update carries over the Analyst's own choices
        from the plan before it (source Analyst: values they changed, methods they left
        out, Overrides), each checked again against the new data as
        update_segmentation_plan checks a change. `carried_over` lists them, and
        `not_carried_over` those refused, each with its `reason`: show the Analyst both."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        confirmed = _completed_discovery(opened)
        loaded = defaults.load()
        verdicts = _checked_feasibility(opened, confirmed, loaded)
        plan = plans.draft(
            loaded, verdicts, confirmed.fingerprints, confirmed.digest,
            segmentation.measure_landscape(confirmed, loaded),
        )
        earlier = opened.plan_before_data_update()
        if earlier is None:
            return opened.record_plan(plan)
        recorded = _interview(opened).criticality
        plan, carried, refused = plans.carry_over(
            earlier, plan, now(),
            check=lambda changed: segmentation.plan_verdicts(confirmed, changed, loaded, recorded),
            level_problem=lambda level: segmentation.level_problem(confirmed, level),
        )
        opened.discard_plan_before_data_update()
        return {**opened.record_plan(plan), "carried_over": carried,
                "not_carried_over": refused}

    @tool
    def update_segmentation_plan(workspace: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Change the Segmentation Plan as the Analyst asks. `changes` has the plan's
        shape, naming only what changes, for example {"choices": {"demand.movement_types":
        {"value": ["pick"], "reasoning": ...}}, "methods": {"ABC": {"parameters":
        {"abc.cut_offs": {"value": {"A": 70, "B": 90}, "reasoning": ...}}}}}. The choice
        `combined_segmentations` lists the Combined Segmentations to produce, such as
        ["ABC-XYZ", "ABC-FSN"], each needing every method it combines in the plan. ABC's
        parameter `abc.basis` is its ABC Basis: units_picked, hits, cube_moved or value;
        Hits need order references (without them each pick Movement counts as one Hit, a
        caveat), cube moved needs the Items' length, width and height, and value their unit
        price or unit cost in the Item Master (a value mapped on Movements is not used).
        The choice `segmentation_level` is items_warehouse_wide (every Item ranked against
        all the others), items_within_each_client (each Client's Items ranked against each
        other) or stocking_points (each Item at each Site, ranked against the other
        Stocking Points of its Site); stocking_points is refused when the Field Mapping
        maps no Site for the Movements, since a Location such as a bin is not a Site, and
        no override can make up for it. Each method's Feasibility Verdict is checked at
        the plan's level: picks that name no Site are a caveat at the Stocking Point
        level. Each value
        needs the Analyst's `reasoning`, in English, and is recorded with source
        "Analyst". A method may also take `included` (true or false; leaving it out needs
        the Analyst's `reasoning`) and `override`: the Analyst's reason, in English, for
        including it although it is Infeasible. A method the Analyst leaves out records
        `left_out_by: Analyst`, and their reasoning is kept whatever its verdict becomes;
        for one Inventory Lens left out, the reasoning explains its current verdict.

        Every change is checked: unknown choices, methods or parameters, and values that
        cannot be used (such as Cut-offs that do not rise from A to B below 100), are
        rejected with the reason and nothing is changed. Each method's Feasibility Verdict
        is checked again with the changed plan, and an included Infeasible method needs an
        `override`. Record an override only when the Analyst asks for it, in their words.
        The changed plan is a draft again: show the Analyst what changed and confirm it with
        confirm_segmentation_plan once they agree. Refused, like drafting, until Discovery
        is complete or if the data changed since the plan was drafted."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        plan = opened.plan()
        plans.validate(plan)
        confirmed = _require_current(opened, plan)
        _completed_discovery(opened)
        loaded = defaults.load()
        recorded = _interview(opened).criticality
        updated = plans.update(
            plan, changes, now(),
            check=lambda changed: segmentation.plan_verdicts(confirmed, changed, loaded, recorded),
            level_problem=lambda level: segmentation.level_problem(confirmed, level),
        )
        return opened.record_plan(updated)

    @tool
    def confirm_segmentation_plan(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_plan_dialog)],
    ) -> dict[str, Any]:
        """Ask the Analyst to confirm the drafted Segmentation Plan in a dialog the engine
        shows them with every choice, method, parameter, Data Treatment and Lifecycle Class
        as the plan holds it, and mark it confirmed only if they accept. Call this after
        showing the Analyst the plan's choices with their reasoning and once they agree.
        Refused if its Data Sources or the Field Mapping changed since it was drafted;
        refused, with nothing changed, when the Analyst declines the dialog or the host
        cannot show it."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, PLAN_WHAT)
        plan = _plan_to_confirm(opened)
        return opened.confirm_plan(plans.digest(plan), VIA_DIALOG)

    @tool
    def run_segmentation(
        workspace: str,
        analyst: Annotated[ElicitationResult[Confirm], Resolve(_run_dialog)],
    ) -> dict[str, Any]:
        """Perform a Segmentation Run with the confirmed Segmentation Plan. Call this ONLY
        when the Analyst explicitly asks for a Segmentation Run: the engine then shows them
        a dialog asking them to confirm the run, and runs only if they accept (declined, or
        on a host that cannot show it, nothing runs). Refused unless Discovery is
        complete, if the plan file does not pass its checks (each problem is named), or if
        it was edited since the Analyst confirmed it. Refused for a Stale Plan, one whose
        Data Sources changed since it was drafted: offer the Analyst a fresh round of
        Profiling, as the refusal says. An Infeasible method runs only under the
        Analyst's override of the reason it is Infeasible now. Refused until the
        Analyst has chosen the Output Language (set_output_language). Writes the Item classes
        and joint classes (CSV, and Excel in the Output Language with its Glossary Sheet), the Class Summary (with each method's verdict and
        any override applied, and a grid for each Combined Segmentation) and a frozen copy
        of the plan to a new folder under runs/, and returns the
        Class Summary. Also writes and returns the `class_policies` from the Policy Library
        in the Defaults: a Class Policy (Storage Zone, Cycle Count frequency,
        event-triggered Cycle Counts, Pick Face, Pick-Face Replenishment, and review of slow
        and non-moving stock, each value with its `source` and the class it comes `from`)
        for each Lifecycle Class, every class of each method and every Combined
        Segmentation cell, with how a cell's policy is resolved. A class the Policy Library
        has no entry for has `policy: null` and says so in `no_policy`. They are frozen with
        the run, with the Defaults version they came from, and rendered to
        class_policies.md in the run folder.

        What is classed follows the plan's Segmentation Level. Warehouse-wide, the classes
        file has one row per Item, and each method and Combined Segmentation in the Class
        Summary has `by_client`: for each Client, its Items and, per class or cell, its
        Items there, their `share_of_client_items` (of the Client's own Items) and the
        Client's `client_share_of_class` (of all Items in the class). Within each Client,
        the Class Summary gives the counts over every Item and `clients`, each Client's
        own summary. At the Stocking Point level the classes file has one row per
        Stocking Point, with its `site` and its own Lifecycle Class, and the Class Summary
        counts `stocking_points`, with `sites`, each Site's own summary."""
        opened = Workspace.existing(workspace)
        confirmation.given(analyst, RUN_WHAT)
        language, plan, confirmed = _run_to_request(opened)
        loaded = defaults.load()
        result = segmentation.run(confirmed, plan, loaded, _interview(opened).criticality)
        class_policies = policies.class_policies(
            loaded,
            {name: REGISTRY[name].configured(plans.parameters(plan, name))
             for name, entry in plan["methods"].items() if entry["included"]},
            list(plan["choices"][plans.COMBINED]["value"]),
        )
        run_id = opened.record_run(
            plan, result.header, result.rows, result.class_summary, result.overrides,
            class_policies, language, requested_via=VIA_DIALOG,
        )
        opened.write_class_policies(run_id, policies.render(run_id, class_policies, {})[0])
        return {
            "run": run_id,
            "folder": str(opened.run_folder(run_id)),
            "output_language": language,
            "class_summary": result.class_summary,
            "class_policies": class_policies,
        }

    @tool
    def set_output_language(workspace: str, language: str) -> dict[str, Any]:
        """Record the Output Language of this Workspace: the language of classes.xlsx
        (its column headers, sheet names, Glossary Sheet), `english` or `vietnamese`.
        Ask the Analyst once, when they first ask for a Segmentation Run (run_segmentation
        is refused until it is set); call this again whenever they want another language.
        It applies to Segmentation Runs from then on and leaves kept runs as they were
        written: write a kept run's classes.xlsx again with render_classes_workbook.
        classes.csv, the YAML files and the Markdown files are always English. Returns the
        new `output_language` and the `previous` one (None if never set)."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        previous = opened.set_output_language(language)
        return {"output_language": opened.output_language, "previous": previous}

    @tool
    def render_classes_workbook(workspace: str, run: str) -> dict[str, Any]:
        """Write classes.xlsx of Segmentation Run `run` again in the Workspace's current
        Output Language, from the results the run kept, with its Glossary Sheet. Call it
        when the Analyst asks for a past run in their new language. classes.csv and the
        rest of the run are untouched. Refused until the Output Language is set."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        language = opened.require_output_language()
        path = opened.render_classes_workbook(run, language)
        return {"run": run, "output_language": language, "path": str(path)}

    @tool
    def record_advice(
        workspace: str, run: str, segmentation: str, class_name: str, advice: str
    ) -> dict[str, Any]:
        """Record Advice on one Class Policy of Segmentation Run `run`: the policy of
        `class_name` in `segmentation`, which is a method (such as "ABC" and "A"), a
        Combined Segmentation (such as "ABC-XYZ" and "AZ") or "Lifecycle Class" (with "New"
        or "Obsolete"). Advice is context-specific guidance for this organization, in
        English, drawn from what the Analyst said and the engine returned. It never carries
        policy numbers: Advice holding a digit or a number written as a word is refused,
        since every number in a Class Policy comes from the Policy Library. It is stored
        apart from the Class Policies and replaces any Advice recorded on that class
        before. Returns the classes with Advice. Render the Class Policies again with
        render_class_policies to include it."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        stored = policies.with_advice(
            opened.advice(run), opened.class_policies(run), segmentation, class_name, advice,
            now(),
        )
        opened.record_advice(run, stored)
        return {"advice": {name: list(classes) for name, classes in stored.items()}}

    @tool
    def render_class_policies(workspace: str, run: str) -> dict[str, Any]:
        """Render the Class Policies of Segmentation Run `run` in English Markdown to
        class_policies.md in its folder, and return it with its `sections` in order.
        Sections of `kind` `deterministic` are written by the engine from the Class
        Policies frozen with the run, whatever the Defaults are now. Sections of `kind`
        `advice` hold what was recorded with record_advice, each labelled as Advice
        written by the LLM, after the section of its class."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        markdown, rendered = policies.render(run, opened.class_policies(run), opened.advice(run))
        path = opened.write_class_policies(run, markdown)
        return {
            "path": str(path),
            "markdown": markdown,
            "sections": [section.as_dict() for section in rendered],
        }

    @tool
    def list_segmentation_runs(workspace: str) -> dict[str, Any]:
        """List every Segmentation Run kept in the Workspace, oldest first: its `run`
        number, when it ran (`ran_at`), the `defaults_version` its plan was built from,
        the `policy_library_version` its Class Policies came from, its `folder`, the Analyst's `overrides` it ran with, and a `plan_summary` of the
        plan it used: each choice's value, and each method's inclusion, Feasibility
        Verdict and parameter values, or who left it out. Each run is summarized from the
        frozen copy of its own plan, not the plan as it is now. Report them as returned."""
        return segmentation_runs(Workspace.existing(workspace))

    @tool
    def read_segmentation_run(workspace: str, run: str | None = None) -> dict[str, Any]:
        """Read a kept Segmentation Run back as saved in its folder: the latest run, or
        the run numbered `run` (such as "0002" or "2"). Returns its `run` number, `ran_at`,
        `folder`, `segmentation_level`, `defaults_version`, the Analyst's `overrides`, its
        `plan_summary` (as list_segmentation_runs gives it), its `class_summary` and its
        `class_policies` (with `policy_library_version`), exactly as run_segmentation
        returned them, and the `advice` recorded on it with record_advice, by segmentation
        and class. `runs` lists every run kept. Nothing is computed again: these are the
        run's own results, whatever the data or the Defaults are now. Refused for a run
        number the Workspace does not keep, naming those it does. Report the numbers as
        returned; for the Items or Stocking Points in a class, call look_up_items."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        return segmentation_run(opened, run)

    @tool
    def look_up_items(
        workspace: str, run: str | None = None, client: str | None = None,
        item_code: str | None = None, site: str | None = None,
        classes: dict[str, str] | None = None, lifecycle_class: str | None = None,
        page: int = 1,
    ) -> dict[str, Any]:
        """Look up the Items, or at the Stocking Point level the Stocking Points, of a kept
        Segmentation Run: the latest, or the run numbered `run`. Only those matching every
        filter given are found:
        - `client` and `item_code`: exactly as the classes file gives them; an item code
          alone finds it under every Client that uses it;
        - `site`: a Stocking Point's Site, only for a run at the stocking_points level;
        - `classes`: a class for each method or Combined Segmentation the run applied,
          such as {"ABC": "A"}, {"ABC": "A", "XYZ": "X"} or a Combined Segmentation cell,
          {"ABC-XYZ": "AX"};
        - `lifecycle_class`: New or Obsolete. An Item kept out of a method by its
          Lifecycle Class has no class in that method, nor a joint class using it.
        Results come a page at a time, `page_size` (50) per page, in the classes file's
        order: `total` found, `page`, `pages`, and `next_page` to pass as `page` for the
        rest (null on the last page). Each of `items` (or `stocking_points`) is its row of
        the run's classes file: what identifies it, its `lifecycle_class`, each method's
        values and class, and each joint class, an empty cell as null. `filters` gives the
        filters as applied. A filter the run cannot have (a method it did not apply, a
        class that method does not have, a Site at an Item level) is refused, naming what
        the run has. Report the counts and Items as returned, and say how many there are
        in all when only a page is shown."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        return looked_up_items(
            opened, run, client=client, item_code=item_code, site=site, classes=classes,
            lifecycle_class=lifecycle_class, page=page,
        )

    @tool
    def compare_segmentation_runs(
        workspace: str, earlier: str | None = None, later: str | None = None,
        segmentation: str | None = None, from_class: str | None = None,
        to_class: str | None = None, change: str | None = None, page: int | None = None,
    ) -> dict[str, Any]:
        """Compare two kept Segmentation Runs, a Run Comparison: by default the latest
        run (`later`) against the one before it (`earlier`), or any two, given by number
        (such as "0001" or "1"), the earlier first. Offer it when the Analyst asks what
        changed between runs, and never work the differences out yourself. Nothing is
        classed again: both runs are read from their folders. Refused with fewer than two
        runs, for a run not kept, for the same run twice, or when `earlier` is not the
        older run.

        Returns `plan_changes`: each plan choice that differs between the two runs' plans
        (`area` choice, data_treatment, lifecycle_class, method or defaults; the `method`;
        the `setting`; and its `earlier` and `later` value), `data_changes`: the Data
        Sources that differ between the runs, and `reading`: identical, plan_only,
        data_only or plan_and_data. A change the plan caused is not a change in the data:
        name every plan change before saying what moved, and never say the data changed
        unless `data_changes` names a Data Source. When both changed, say that the engine
        cannot tell how much of a Class Change each caused.

        When the runs' Segmentation Levels make their rows unmatchable (Items against
        Stocking Points), `comparable` is false and `reason` says why: tell the Analyst,
        and do not compare. Otherwise, for each method and Combined Segmentation both
        runs applied (and the Lifecycle Class), `segmentations` gives the classes, how many
        Items were `items_compared`, how many `changed` and `unchanged`, and the from-to
        `grid`: each non-empty cell with its `from` class, `to` class and `items` count
        (`no_class` is no class, such as an Item kept out of a method by its Lifecycle
        Class). `items_in_both`, `items_new_in_later` and `items_gone_from_earlier` count
        the Items in only one run (Stocking Points at that level); `only_in_earlier` and
        `only_in_later` name methods only one run applied. The Item list is not in the
        result: it is in `files`, class_changes.csv and class_changes.xlsx (in the Output
        Language, with a Glossary Sheet) in the later run's folder, with the number of
        `rows`; a later comparison replaces them. Tell the Analyst where they are; do not
        list Items in chat unless the Analyst asks.

        To show the Analyst Items, give any of `segmentation` (a name from `segmentations`,
        such as "ABC" or "ABC-XYZ": the Items whose class in it differs), `from_class` and
        `to_class` (a class of that segmentation, or `no_class`; they need `segmentation`),
        `change` (changed, new or gone) or `page`. The call then returns, instead of the
        counts, the matching rows of the Item list: `total` found, `page`, `pages`,
        `page_size` (50) and `next_page` to pass as `page` for the rest (null on the last
        page), and `filters` as applied. Each of `items` (or `stocking_points`) has what
        identifies it, its `change` and, per segmentation, its class `from` the earlier run
        and `to` the later one (null for none). A class or segmentation the comparison does
        not have is refused, naming what it has. Say how many there are in all when only a
        page is shown, and never present one page as the whole list. Report the numbers as
        returned."""
        opened = Workspace.existing(workspace)
        opened.require_notice_acknowledged()
        language = opened.require_output_language()
        later_id, compared = compared_runs(opened, earlier, later)
        if not compared.result["comparable"]:
            return compared.result
        found = compared_items(
            compared, segmentation=segmentation, from_class=from_class, to_class=to_class,
            change=change, page=page,
        )
        csv_path, xlsx_path = opened.write_class_changes(
            later_id, compared.header, compared.rows,
            comparison_workbook.sheets(language, compared),
        )
        if found is not None:
            return found
        return {**compared.result, "output_language": language, "files": {
            "csv": str(csv_path), "xlsx": str(xlsx_path), "rows": len(compared.rows),
        }}

    return server


# --- What the tools show, shared with the read-only `reading` API ------------------------------
#
# The tools that show a Workspace build their results with these functions, and so does
# `inventory_lens.reading`, which the desktop app's Data tab reads through, so the two cannot
# drift. None of them writes anything: what a tool records or writes, and its LLM log entry,
# stay in the tool.


def workspace_status(workspace: Workspace) -> dict[str, Any]:
    """What open_workspace returns about the opened `workspace`, all but `created`, for the
    host serving the call: its notice names that host's vendor (notice.host_vendor)."""
    return {
        "workspace": str(workspace.root),
        "organization": workspace.organization,
        "other_workspaces": [found_workspace(other) for other in workspace.neighbours()],
        "notice": notice.text(notice.host_vendor()),
        "notice_acknowledged": workspace.notice_acknowledged,
        "output_language": workspace.output_language,
        "interview": interview.progress(_interview(workspace)),
        "discrepancies": discrepancies.recorded(workspace.interview()),
        "data_landscape_confirmed": _confirmation_holds(workspace),
        "discovery_complete": workspace.discovery_complete and _confirmation_holds(workspace),
        "segmentation_plan": _plan_state(workspace),
        "data_update": _data_update(workspace),
        "data_updates_waiting": _waiting(workspace),
        "new_exports_not_confirmed": _not_confirmed(workspace),
        "weekly_check": _weekly_check(workspace),
    }


def measured_landscape(workspace: Workspace) -> tuple[ConfirmedMapping, dict[str, Any]]:
    """The Data Landscape Summary measured now through the confirmed Field Mapping, and that
    Field Mapping. Refused when none is confirmed or its Data Sources changed since."""
    confirmed = _confirmed_mapping(workspace)
    return confirmed, _summary(confirmed)


def landscape_view(workspace: Workspace, summary: dict[str, Any]) -> dict[str, Any]:
    """What summarize_data_landscape returns: the summary, every Discrepancy and whether the
    Data Landscape is confirmed."""
    return {
        **summary,
        "discrepancies": discrepancies.recorded(workspace.interview()),
        "confirmed": _confirmation_holds(workspace),
    }


def segmentation_runs(workspace: Workspace) -> dict[str, Any]:
    """What list_segmentation_runs returns."""
    return {"runs": [
        {
            "run": run["run"],
            "ran_at": run["ran_at"],
            "defaults_version": run["defaults_version"],
            "policy_library_version": run.get("policy_library_version"),
            "folder": str(workspace.run_folder(run["run"])),
            "overrides": run.get("overrides", {}),
            "plan_summary": plans.summary(run["plan"]),
        }
        for run in workspace.runs()
    ]}


def segmentation_run(workspace: Workspace, run: str | None) -> dict[str, Any]:
    """What read_segmentation_run returns for run `run`, or the latest."""
    run_id = results.run_id(run) if run is not None else workspace.latest_run()
    kept = workspace.run(run_id)
    has_policies = workspace.has_class_policies(run_id)
    policy_text = None if has_policies else (
        f"Segmentation Run {run_id} was made before runs kept Class Policies, so it has "
        "none. Run the Segmentation Plan again for Class Policies."
    )
    return {
        "run": run_id,
        "ran_at": kept["ran_at"],
        "folder": str(workspace.run_folder(run_id)),
        "segmentation_level": kept["plan"]["choices"]["segmentation_level"]["value"],
        "defaults_version": kept["defaults_version"],
        "policy_library_version": kept.get("policy_library_version"),
        "overrides": kept.get("overrides", {}),
        "plan_summary": plans.summary(kept["plan"]),
        "class_summary": workspace.class_summary(run_id),
        "class_policies": workspace.class_policies(run_id) if has_policies else None,
        **({"no_class_policies": policy_text} if policy_text else {}),
        "advice": results.advice(workspace.advice(run_id)),
        "runs": [str(entry["run"]) for entry in workspace.runs()],
    }


def looked_up_items(
    workspace: Workspace, run: str | None, *, client: str | None = None,
    item_code: str | None = None, site: str | None = None,
    classes: dict[str, str] | None = None, lifecycle_class: str | None = None, page: int = 1,
) -> dict[str, Any]:
    """What look_up_items returns for run `run`, or the latest."""
    run_id = results.run_id(run) if run is not None else workspace.latest_run()
    kept = workspace.run(run_id)
    header, rows = workspace.classes(run_id)
    found = results.ClassesFile(kept["plan"], header, rows).look_up(
        client=client, item_code=item_code, site=site, classes=classes,
        lifecycle_class=lifecycle_class, page=page,
    )
    return {
        "run": run_id,
        "segmentation_level": kept["plan"]["choices"]["segmentation_level"]["value"],
        **found,
    }


def compared_runs(
    workspace: Workspace, earlier: str | None, later: str | None
) -> tuple[str, comparison.Comparison]:
    """The Run Comparison compare_segmentation_runs makes, and the later run's number. Its
    `result` is what the tool returns, but the files it writes and the Output Language."""
    earlier_id, later_id = _runs_to_compare(workspace, earlier, later)
    return later_id, comparison.compare(
        comparison.load(workspace, earlier_id), comparison.load(workspace, later_id)
    )


def compared_items(
    compared: comparison.Comparison, *, segmentation: str | None = None,
    from_class: str | None = None, to_class: str | None = None, change: str | None = None,
    page: int | None = None,
) -> dict[str, Any] | None:
    """The page of the Item list compare_segmentation_runs returns when it is asked for
    Items (any filter or a page), else None."""
    asked = page is not None or any(
        given is not None for given in (segmentation, from_class, to_class, change)
    )
    return compared.look_up(
        segmentation=segmentation, from_class=from_class, to_class=to_class,
        change=change, page=page or 1,
    ) if asked else None


def _runs_to_compare(
    workspace: Workspace, earlier: str | None, later: str | None
) -> tuple[str, str]:
    """The numbers of the two runs to compare: those given, else the latest and the one
    before it."""
    if (earlier is None) != (later is None):
        raise EngineError(
            "Give both `earlier` and `later` run numbers to compare two runs, or neither to "
            "compare the latest run with the one before it."
        )
    if earlier is None or later is None:
        kept = [str(run["run"]) for run in workspace.runs()]
        if len(kept) < 2:
            raise EngineError(
                f"A Run Comparison needs at least two Segmentation Runs, and this Workspace "
                f"keeps {len(kept)}. A run is made with run_segmentation, only when the "
                "Analyst asks for one."
            )
        return kept[-2], kept[-1]
    first, second = results.run_id(earlier), results.run_id(later)
    workspace.run(first), workspace.run(second)  # refused, naming the runs kept, if not kept
    if first == second:
        raise EngineError(f"Run {first} cannot be compared with itself: name two different runs.")
    if int(first) > int(second):
        raise EngineError(
            f"Run {first} is not earlier than run {second}: give the earlier run first, as "
            f'earlier="{second}" and later="{first}".'
        )
    return first, second


def _checked_feasibility(
    workspace: Workspace, confirmed: ConfirmedMapping, loaded: defaults.Defaults
) -> dict[str, Any]:
    result = segmentation.check_feasibility(
        confirmed, loaded, _interview(workspace).criticality
    )
    workspace.record_feasibility(result)
    return result


def _interview(workspace: Workspace) -> interview.Record:
    return interview.Record.read(workspace.interview())


# How many Items each group of a VED summary lists, unless asked otherwise.
VED_LISTED = 100


def _ved_summary(
    confirmed: ConfirmedMapping, record: interview.Record, limit: int
) -> dict[str, Any]:
    if limit < 1:
        raise EngineError("`limit` must be at least 1.")
    return segmentation.ved_classes(confirmed, record.criticality).summary(limit)


def _changed(workspace: Workspace, fingerprints: dict[str, str]) -> list[str]:
    """The Data Sources whose files no longer have the recorded fingerprints, or that
    are no longer registered, such as a sheet dropped from its workbook; and those a Data
    Update in progress appended beside them (`_appended`)."""
    registered = {source["name"]: source for source in workspace.data_sources()}
    return [
        name for name, fingerprint in fingerprints.items()
        if name not in registered or data_sources.has_changed(registered[name], fingerprint)
    ] + _appended(workspace, fingerprints)


def _appended(workspace: Workspace, fingerprints: dict[str, str]) -> list[str]:
    """The Data Sources a Data Update in progress appended to a part whose Data Sources
    `fingerprints` names, while it does not name them: what was measured or drafted from
    `fingerprints` no longer covers all the data."""
    pending = set(_updating(workspace))
    return [
        entry["data_source"] for entry in workspace.data_updates()
        if entry.get("how") == "appended" and entry["data_source"] in pending
        and entry["data_source"] not in fingerprints
        and any(name in fingerprints for name in entry["appended_to"])
    ]


def _what_changed(workspace: Workspace, fingerprints: dict[str, str], since: str) -> str:
    """What `_changed` finds for `fingerprints`, said plainly: which Data Sources changed,
    and which a Data Update appended, `since` something."""
    added = _appended(workspace, fingerprints)
    changed = [name for name in _changed(workspace, fingerprints) if name not in added]
    said = []
    if changed:
        said.append(f"{', '.join(changed)} changed since {since}")
    if added:
        said.append(f"{', '.join(added)} {'was' if len(added) == 1 else 'were'} appended to "
                    f"its part by a Data Update since {since}")
    return " and ".join(said)


def _confirmed_mapping(workspace: Workspace) -> ConfirmedMapping:
    """The Data Landscape's confirmed Field Mapping, provided its Data Sources are
    unchanged since it was confirmed."""
    confirmed = workspace.data_landscape().get("field_mapping")
    if confirmed is None:
        raise EngineError(
            "There is no confirmed Field Mapping yet. Propose one, validate it, show the "
            "Analyst the evidence and confirm it first."
        )
    if _changed(workspace, confirmed["data_sources"]):
        what = _what_changed(workspace, confirmed["data_sources"],
                             "the Field Mapping was confirmed")
        raise EngineError(
            f"{what}. Profile it again, then validate and confirm the Field Mapping again."
        )
    records = {name: workspace.data_source(name) for name in confirmed["data_sources"]}
    return ConfirmedMapping(
        confirmed["mapping"], confirmed["evidence"], dict(confirmed["data_sources"]), records
    )


def _recorded_mapping(workspace: Workspace) -> ConfirmedMapping:
    """The confirmed Field Mapping as recorded, whether or not its Data Sources changed
    since, refused when there is none."""
    confirmed = workspace.data_landscape().get("field_mapping")
    if confirmed is None:
        raise EngineError(
            "There is no confirmed Field Mapping yet, so no new file can be measured against "
            "this Workspace's data. While Discovery has not got that far, register the new "
            "file with register_data_source and profile it, as any Data Source."
        )
    mapping = _mapping_with_appended(workspace) or confirmed["mapping"]
    names = {name for spec in mapping.values() for name in sources(spec)}
    records = {name: workspace.data_source(name) for name in names}
    return ConfirmedMapping(
        mapping, confirmed["evidence"], dict(confirmed["data_sources"]), records
    )


def _mapping_with_appended(workspace: Workspace) -> dict[str, Any] | None:
    """The confirmed Field Mapping as recorded, with the Data Sources a Data Update in
    progress appended added to their parts, after the others, and the Analyst's choice
    for the days they share; None when no Field Mapping was confirmed."""
    confirmed = workspace.data_landscape().get("field_mapping")
    if confirmed is None:
        return None
    mapping: dict[str, Any] = copy.deepcopy(confirmed["mapping"])
    pending = set(_updating(workspace))
    for entry in workspace.data_updates():
        if entry.get("how") != "appended" or entry["data_source"] not in pending:
            continue
        for part in entry["parts"]:
            spec = mapping[part]
            names = sources(spec)
            if entry["data_source"] not in names:
                spec.pop("data_source", None)
                spec["data_sources"] = [*names, entry["data_source"]]
            if entry.get("overlapping_days"):
                spec["overlapping_days"] = entry["overlapping_days"]
    return mapping


def _mapped_parts(confirmed: ConfirmedMapping, name: str) -> list[data_updates.Part]:
    """The parts of the Canonical Model the confirmed Field Mapping reads from Data Source
    `name`, refused when it reads none."""
    parts = [
        data_updates.Part(part, confirmed.columns(part), confirmed.date_format(part)
                          if "date" in confirmed.columns(part) else None)
        for part, entry in confirmed.mapping.items() if name in sources(entry)
    ]
    if not parts:
        raise EngineError(
            f"{name} is not used by the confirmed Field Mapping, so nothing depends on it. "
            "Register the new file with register_data_source instead."
        )
    return parts


def _baseline(
    workspace: Workspace, confirmed: ConfirmedMapping, name: str,
    parts: list[data_updates.Part],
) -> data_updates.Snapshot:
    """What Data Source `name` holds as this Workspace last confirmed it, to measure a new
    file against: the snapshot kept when the Field Mapping was confirmed, or else its file,
    if unchanged since. Refused when neither is left."""
    current = workspace.data_source(name)
    expected = (current["fingerprint"] if name in _updating(workspace)
                else confirmed.fingerprints[name])
    kept = workspace.snapshot(name)
    if kept is not None and kept[0]["fingerprint"] == expected:
        return data_updates.Snapshot.read(*kept)
    if not data_sources.has_changed(current, expected):
        return data_updates.take(current, parts)
    raise EngineError(
        f"The file behind {name} ({current['path']}) changed in place since it was "
        "confirmed, and this Workspace keeps no snapshot of what it held then (its Field "
        "Mapping was confirmed before Inventory Lens kept snapshots), so nothing can be "
        "measured against it. Tell the Analyst plainly, and offer a fresh round of "
        f"Profiling: profile {name} again, validate and confirm the Field Mapping, confirm "
        "the Data Landscape, complete Discovery and draft a new Segmentation Plan."
    )


def _updating(workspace: Workspace) -> list[str]:
    """The Data Sources a Data Update in progress replaced."""
    pending = workspace.pending_data_update
    return list(pending["data_sources"]) if pending else []


def _new_file(path: str, sheet: str | None, current: dict[str, Any]) -> dict[str, Any]:
    """The record of the new file at `path`, under the name of the Data Source `current`
    it would replace: for a workbook, its sheet `sheet`, by default the one of the same
    name as `current`'s."""
    records = data_sources.describe(path)
    if records[0]["format"] != "excel":
        (record,) = records
        return {**record, "name": current["name"]}
    wanted = sheet or current.get("sheet")
    for record in records:
        if record["sheet"] == wanted or (wanted is None and len(records) == 1):
            return {**record, "name": current["name"]}
    sheets = ", ".join(record["sheet"] for record in records)
    raise EngineError(
        f"Give the `sheet` of {Path(path).name} to measure against {current['name']}. Its "
        f"sheets: {sheets}."
    )


def _measured(
    workspace: Workspace, confirmed: ConfirmedMapping, data_source: str,
    parts: list[data_updates.Part], baseline: data_updates.Snapshot, new: dict[str, Any],
    columns: dict[str, str] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The new file `new` measured against `data_source`, as measure_data_update returns
    it, and as the Workspace keeps it until the Analyst confirms it."""
    if new["fingerprint"] == baseline.fingerprint:
        raise EngineError(
            f"{new['path']} holds exactly what {data_source} held when it was measured "
            "for the Field Mapping: there is nothing to update."
        )
    described = data_updates.take(new, parts, columns or {})
    measured = data_updates.measure(baseline, described, parts)
    appending, kept = _if_appended(workspace, confirmed, data_source, parts, new, measured)
    result = {
        "data_source": data_source,
        "current": {
            "path": baseline.path, "fingerprint": baseline.fingerprint,
            "rows": baseline.rows,
            "measured_from": (
                f"the snapshot of {data_source} kept when the Field Mapping was confirmed "
                f"({baseline.taken_at})" if baseline.taken_at else
                f"{data_source}'s file as it is now, unchanged since it was last "
                "confirmed"),
        },
        "new": {"path": new["path"], **({"sheet": new["sheet"]} if "sheet" in new else {}),
                "fingerprint": new["fingerprint"],
                "rows": described.rows},
        **measured,
        "if_appended": appending,
    }
    return result, {**result, "record": new, "appending": kept}


# What measured a new file waiting for the Analyst's Confirmation.
MEASURED_BY_WEEKLY_CHECK = "weekly_check"


def measure_export(
    workspace: Workspace, record: dict[str, Any],
) -> tuple[dict[str, dict[str, str] | None], list[str]]:
    """The Weekly Check's measuring (ADR-0008): measure the new file `record` describes, as
    measure_data_update does, against every Data Source of the confirmed Field Mapping that
    had the same columns when its Field Mapping was confirmed, and keep each measurement
    waiting for the Analyst's Confirmation. Nothing else in the Workspace changes. Returns
    the Data Sources it was measured against, in the order they were added, each with the
    new file's first and last date (None when it has none), and the file's columns."""
    confirmed = _recorded_mapping(workspace)
    columns = data_updates.columns(record)
    measured: dict[str, dict[str, str] | None] = {}
    for source in workspace.data_sources():
        name = source["name"]
        if name not in confirmed.records:
            continue
        parts = _mapped_parts(confirmed, name)
        try:
            baseline = _baseline(workspace, confirmed, name, parts)
        except EngineError:
            continue  # nothing kept of what it held to measure against
        if set(baseline.columns) != set(columns) or baseline.fingerprint == record["fingerprint"]:
            continue
        _, kept = _measured(workspace, confirmed, name, parts, baseline,
                            {**record, "name": name}, None)
        workspace.record_data_update_measurement(name, kept, MEASURED_BY_WEEKLY_CHECK)
        measured[name] = _new_dates(kept)
    return measured, columns


def _new_dates(measured: dict[str, Any]) -> dict[str, str] | None:
    """The new file's first and last date, as measured."""
    for part in (measured.get("parts") or {}).values():
        dates = part.get("dates")
        if dates:
            return {"first": dates["new"]["first"], "last": dates["new"]["last"]}
    for part in ((measured.get("if_appended") or {}).get("parts") or {}).values():
        if part["new"]["first"]:
            return {"first": part["new"]["first"], "last": part["new"]["last"]}
    return None


def _not_confirmed(workspace: Workspace) -> list[dict[str, Any]]:
    """Per Data Source, every new export the Weekly Check measured for it, or that waits
    for it, that is not yet part of the data, oldest first; which one is the measurement
    waiting for Confirmation; and whether there is more than one."""
    registered = {(source["fingerprint"], source.get("sheet"))
                  for source in workspace.data_sources()}
    waiting = workspace.data_update_measurements()
    found: dict[str, dict[tuple[str, str | None], dict[str, Any]]] = {}

    def add(name: str, key: tuple[str, str | None], entry: dict[str, Any]) -> None:
        if key not in registered:
            found.setdefault(name, {}).setdefault(key, entry)

    for check in workspace.weekly_check_runs():
        for file in check.get("files") or []:
            if file.get("outcome") != "measured":
                continue
            dates = file.get("dates") or {}
            for name in file["data_sources"]:
                add(name, (file["fingerprint"], file.get("sheet")), {
                    "file": file["file"], "path": file["path"],
                    **({"sheet": file["sheet"]} if "sheet" in file else {}),
                    "first": dates.get("first"), "last": dates.get("last"),
                    "measured_at": check["checked_at"]})
    for name, measured in waiting.items():
        record = measured["record"]
        dates = _new_dates(measured) or {}
        add(name, (record["fingerprint"], record.get("sheet")), {
            "file": Path(record["path"]).name, "path": record["path"],
            **({"sheet": record["sheet"]} if "sheet" in record else {}),
            "first": dates.get("first"), "last": dates.get("last"),
            "measured_at": measured.get("measured_at")})
    listed = []
    for name, files in found.items():
        record = waiting.get(name, {}).get("record") or {}
        current = (record.get("fingerprint"), record.get("sheet"))
        ordered = sorted(files.items(), key=lambda item: (
            item[1]["first"] or "", str(item[1]["measured_at"] or ""), item[1]["file"]))
        listed.append({
            "data_source": name,
            "files": [{**entry, "waiting": key == current} for key, entry in ordered],
            "more_than_one": len(ordered) > 1,
        })
    return listed


def _waiting(workspace: Workspace) -> list[dict[str, Any]]:
    """Each new file measured and waiting for the Analyst's Confirmation, with what
    measured it, as open_workspace reports them."""
    internal = ("record", "appending", "measured_by", "measured_at")
    return [
        {"data_source": name, "measured_by": measured.get("measured_by", "measure_data_update"),
         "measured_at": measured.get("measured_at"),
         **{key: value for key, value in measured.items() if key not in internal}}
        for name, measured in workspace.data_update_measurements().items()
    ]


def weekly_check_shown(workspace: Workspace) -> dict[str, Any]:
    """What show_weekly_check returns for `workspace`. Changes nothing."""
    setting = workspace.weekly_check
    return {
        "workspace": str(workspace.root),
        "weekly_check": _weekly_check(workspace),
        "scheduled_task_found": (scheduling.exists(setting["scheduled_task"])
                                 if setting is not None and scheduling.on_windows()
                                 else None),
        "checks": workspace.weekly_check_runs(),
        "data_updates_waiting": _waiting(workspace),
    }


def _weekly_check(workspace: Workspace) -> dict[str, Any] | None:
    """The Weekly Check the Analyst set and what it last did, or None."""
    setting = workspace.weekly_check
    if setting is None:
        return None
    checks = workspace.weekly_check_runs()
    return {**setting, **_engine_versions(setting),
            "last_check": checks[-1] if checks else None}


def _engine_versions(setting: dict[str, Any]) -> dict[str, Any]:
    """Whether the Weekly Check's scheduled task runs another engine version than the one
    running now: the version its recorded command pins and the running one, and whether they
    differ. Only reported: changing the task needs the Analyst's Confirmation (ADR-0006)."""
    recorded = scheduling.pinned_version(list(setting.get("command") or []))
    running = scheduling.engine_version()
    return {"engine_version_differs": recorded is not None and recorded != running,
            "recorded_version": recorded, "running_version": running}


def _if_appended(
    workspace: Workspace, confirmed: ConfirmedMapping, name: str,
    parts: list[data_updates.Part], new: dict[str, Any], measured: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Appending the `new` file beside the Data Sources of the part Data Source `name`
    belongs to, measured: what measure_data_update returns as `if_appended`, and what
    confirming it needs (the part, its Data Sources and their fingerprints), or None when
    it is not possible."""
    def refused(reason: str) -> tuple[dict[str, Any], None]:
        return {"possible": False, "reason": reason}, None

    fixed = [part.name for part in parts if part.name not in data_updates.APPENDABLE]
    if fixed or len(parts) != 1:
        words = " and ".join(PART_WORDS.get(part.name, part.name) for part in parts)
        return refused(
            f"{name} supplies the {words}, which takes one Data Source: only Movements and "
            f"Stock Snapshots are appended to. A newer file of it replaces {name}.")
    (part,) = parts
    missing = measured["columns"]["mapped_missing_from_new"]
    if missing:
        return refused(
            f"The new file has no column {', '.join(map(repr, missing))}, which the Field "
            f"Mapping maps for the {PART_WORDS[part.name]}. Files appended to one part must "
            "have the same columns for every field the Field Mapping maps, so this file can "
            f"only replace {name}, or be exported again with those columns.")
    names = confirmed.sources(part.name)
    records = [workspace.data_source(one) for one in names]
    if any(Path(record["path"]) == Path(new["path"]) and record.get("sheet") == new.get("sheet")
           for record in records):
        return refused(
            "The new file is written over a Data Source's own file, so what that file held "
            "is no longer there to append to: it can only replace it.")
    updating = _updating(workspace)
    expected = {one: (workspace.data_source(one)["fingerprint"] if one in updating
                      else confirmed.fingerprints[one]) for one in names}
    changed = [one for one, record in zip(names, records)
               if data_sources.has_changed(record, expected[one])]
    if changed:
        return refused(
            f"{', '.join(changed)} changed since its Field Mapping was confirmed, so the "
            "new file cannot be measured against it for appending. Measure it as replacing, "
            "or profile the changed file again first.")
    appending = data_updates.measure_append(records, new, part)
    result = {"possible": True, "data_sources": names, "parts": {part.name: appending}}
    if appending["overlap"] is None:
        return refused(
            f"No date could be read from the new file's column {part.columns['date']!r} "
            f"as the Field Mapping reads the {PART_WORDS[part.name]}' dates, so its overlap "
            "with them cannot be measured and it cannot be appended.")
    return result, {"part": part.name, "data_sources": names, "fingerprints": expected}


PART_WORDS = {"item_master": "Item Master", "movements": "Movements",
              "stock_snapshots": "Stock Snapshots", "locations": "Locations"}


def _data_update_to_confirm(
    workspace: Workspace, data_source: str, how: str, name: str | None,
    overlapping_days: str | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The measurement of the new file for `data_source` that confirm_data_update would
    confirm, once every check passes, and for appending what `_append_checked` gives;
    nothing is changed."""
    workspace.require_notice_acknowledged()
    if how not in ("replace", "append"):
        raise EngineError(f"`how` is 'replace' or 'append', not {how!r}.")
    measured = workspace.data_update_measurement(data_source)
    if measured is None:
        raise EngineError(
            f"No new file has been measured for {data_source}. Measure it with "
            "measure_data_update, show the Analyst the measurements and confirm only "
            "once they agree it updates this Workspace."
        )
    if how == "append":
        return measured, _append_checked(workspace, measured, name, overlapping_days)
    new, current = measured["record"], workspace.data_source(data_source)
    expected = (current["fingerprint"] if data_source in _updating(workspace)
                else _recorded_mapping(workspace).fingerprints.get(data_source))
    if data_sources.has_changed(new, new["fingerprint"]) or (
        expected != measured["current"]["fingerprint"]
    ):
        what = (f"The new file {new['path']}"
                if data_sources.has_changed(new, new["fingerprint"]) else data_source)
        raise EngineError(
            f"{what} changed since it was measured. Measure the new file again with "
            "measure_data_update and show the Analyst the new measurements."
        )
    return measured, None


def _append_checked(
    workspace: Workspace, measured: dict[str, Any], name: str | None,
    overlapping_days: str | None,
) -> dict[str, Any]:
    """Check appending the new file `measured`, as confirm_data_update describes, and
    return the `record` to register, the Data Sources it is appended to (`kept`) and its
    `overlap` with them; nothing is changed."""
    appending, kept = measured["if_appended"], measured.get("appending")
    if not appending["possible"] or kept is None:
        raise EngineError(
            f"The new file cannot be appended: {appending.get('reason', '')} Show the Analyst "
            "why, and offer to replace instead, if the measurements say it updates this "
            "Workspace.")
    overlap = appending["parts"][kept["part"]]["overlap"]
    if overlapping_days is not None and overlapping_days != data_updates.KEEP_NEWER:
        raise EngineError(
            f"`overlapping_days` {overlapping_days!r} cannot be used: for the days the new "
            f"file shares with {', '.join(kept['data_sources'])}, the Analyst either keeps "
            f"the newer file ({data_updates.KEEP_NEWER!r}) or cancels. Both are never kept, "
            "since that would count those days twice.")
    if overlap["days"] and overlapping_days is None:
        ranges = ", ".join(f"{each['first']} to {each['last']}" for each in overlap["ranges"])
        raise EngineError(
            f"The new file shares {overlap['days']} days ({ranges}) with "
            f"{', '.join(kept['data_sources'])}: appended, it would leave out "
            f"{overlap['rows_left_out']} of their rows on those days, beside its own "
            f"{overlap['new_rows']}, of which {overlap['identical_rows']} look identical. Show "
            "the Analyst these measurements and ask them to choose: keep the newer file for "
            f"those days (confirm with overlapping_days {data_updates.KEEP_NEWER!r}), or "
            "cancel (nothing changes). Both are never kept.")
    new = measured["record"]
    if data_sources.has_changed(new, new["fingerprint"]):
        raise EngineError(
            f"The new file {new['path']} changed since it was measured. Measure it again with "
            "measure_data_update and show the Analyst the new measurements.")
    changed = [one for one, fingerprint in kept["fingerprints"].items()
               if data_sources.has_changed(workspace.data_source(one), fingerprint)]
    if changed:
        raise EngineError(
            f"{', '.join(changed)} changed since the new file was measured. Measure it again "
            "with measure_data_update and show the Analyst the new measurements.")
    # Named as registering it would name it: `name`, by default the file's name, and for a
    # workbook's sheet `<name>.<sheet>`.
    described = data_sources.describe(new["path"], name or Path(new["path"]).stem)
    record = {**new, "name": next(one["name"] for one in described
                                  if one.get("sheet") == new.get("sheet"))}
    registered = {source["name"]: source for source in workspace.data_sources()}
    if record["name"] in registered:
        raise EngineError(
            f"A Data Source named {record['name']!r} is already registered. Give the new file "
            "another `name`, such as one naming the period it covers.")
    return {"record": record, "kept": kept, "overlap": overlap}


def _append(
    workspace: Workspace, data_source: str, measured: dict[str, Any],
    appending: dict[str, Any],
) -> dict[str, Any]:
    """Append the new file last measured for `data_source`, as the Analyst confirmed it in
    the dialog and `_append_checked` checked it: see confirm_data_update."""
    record, kept, overlap = appending["record"], appending["kept"], appending["overlap"]
    entry = workspace.append_data_source(
        record, data_source, kept["data_sources"], [kept["part"]],
        {key: measured[key] for key in ("columns", "if_appended")},
        data_updates.KEEP_NEWER if overlap["days"] else None, VIA_DIALOG,
    )
    reusable = _reusable_mapping(workspace)
    return {
        "data_source": record["name"],
        "how": "appended",
        "confirmed_at": entry["confirmed_at"],
        "confirmed_via": VIA_DIALOG,
        "appended_to": entry["appended_to"],
        "by": entry["by"],
        "overlapping_days": entry["overlapping_days"],
        "field_mapping_to_validate": reusable,
        "field_mapping_note": (
            f"Validate this Field Mapping, with {record['name']} appended, with "
            "validate_field_mapping and show the Analyst the evidence before confirming."),
        "data_update": _data_update(workspace),
    }


def _reusable_mapping(workspace: Workspace) -> dict[str, Any] | None:
    """The earlier confirmed Field Mapping, when every column it uses is in every file the
    Data Update in progress brought; else None."""
    names = _updating(workspace)
    latest = {entry["data_source"]: entry for entry in workspace.data_updates()}
    if any(latest[name]["measured"]["columns"]["mapped_missing_from_new"] for name in names):
        return None
    return _mapping_with_appended(workspace)


# What a Data Update keeps, as open_workspace says it.
KEPT_NOTE = (
    "Kept from before the Data Update: the Interview answers and Interview Topic statuses, "
    "the Target KPIs, the Criticality Rules, the Discrepancies with their resolutions, the "
    "VED classes the Analyst confirmed for Items still in the data, the Output Language, and "
    "every Segmentation Run as it ran, readable and comparable."
)
# Each step a Data Update makes to do again, in order: what it is, and how find_workspaces
# names it as the step reached.
TO_DO_AGAIN = {
    "profile_data_source": (
        "Profile the new file of each Data Source replaced.", "Profiling to do again"),
    "confirm_field_mapping": (
        "Validate the Field Mapping on the new data (the earlier one, when every column it "
        "uses is there), show the Analyst the evidence and confirm it again.",
        "Field Mapping to confirm again"),
    "confirm_ved_classes": (
        "Give the new Items their VED classes: the Criticality Rules apply to them, and any "
        "other needs a class the Analyst confirms.", "VED classes of new Items to confirm"),
    "confirm_data_landscape": (
        "Summarize the Data Landscape of the new data and confirm it with the Analyst.",
        "Data Landscape to confirm again"),
    "complete_discovery": ("Complete Discovery again.", "Discovery to complete again"),
    "draft_segmentation_plan": (
        "Draft the Segmentation Plan from the new data: the Analyst's own choices in the "
        "earlier plan are carried over and checked again.", "Segmentation Plan to draft again"),
    "confirm_segmentation_plan": (
        "Show the Analyst the plan and confirm it before any new Segmentation Run.",
        "Segmentation Plan to confirm again"),
}


def _data_update(workspace: Workspace) -> dict[str, Any] | None:
    """The Data Update in progress, as resuming needs it: what it replaced, what was kept
    and each step to do again, with whether it is done. None when none is in progress."""
    names = _updating(workspace)
    if not names:
        return None
    latest = {entry["data_source"]: entry for entry in workspace.data_updates()}
    record = _interview(workspace)
    statuses = [topic["status"] for topic in interview.progress(record)["topics"]]
    kept = {
        "interview_topics": sum(1 for status in statuses if status != "uncovered"),
        "target_kpis": len(record.target_kpis),
        "criticality_rules": len(record.criticality.rules),
        "discrepancies": len(record.discrepancies),
        "ved_classes_confirmed": sum(
            1 for entry in record.criticality.entries if entry.status == criticality.CONFIRMED),
        "segmentation_runs": len(workspace.runs()),
        "output_language": workspace.output_language,
    }
    current = {source["name"]: source for source in workspace.data_sources()}
    done: dict[str, bool] = {}
    done["profile_data_source"] = all(
        (profile := workspace.recorded_profile(name)) is not None
        and profile["fingerprint"] == current[name]["fingerprint"] for name in names)
    recorded = workspace.data_landscape().get("field_mapping")
    mapped = recorded is not None and not _changed(workspace, recorded["data_sources"])
    done["confirm_field_mapping"] = mapped
    confirmed = _confirmed_mapping(workspace) if mapped else None
    if record.criticality.rules or record.criticality.entries:
        summary = (segmentation.ved_classes(confirmed, record.criticality).summary(1)
                   if confirmed is not None else None)
        done["confirm_ved_classes"] = summary is not None and not any(
            summary[group]["count"] for group in
            ("to_propose", "awaiting_confirmation", "conflicting_rules"))
    done["confirm_data_landscape"] = _confirmation_holds(workspace)
    done["complete_discovery"] = workspace.discovery_complete and _confirmation_holds(workspace)
    plan = _plan_state(workspace)
    drafted = (confirmed is not None and plan is not None and plan.get("stale") is False
               and workspace.plan().get("field_mapping") == confirmed.digest)
    done["draft_segmentation_plan"] = drafted
    done["confirm_segmentation_plan"] = bool(
        drafted and plan and plan["status"] == "confirmed"
        and not plan["edited_since_confirmation"] and plan["confirmation_recorded"])
    return {
        "data_sources": [_update_entry(latest[name]) for name in names],
        "kept": kept,
        "kept_note": KEPT_NOTE,
        "to_do_again": [
            {"step": step, "what": TO_DO_AGAIN[step][0], "done": finished}
            for step, finished in done.items()
        ],
    }


def _update_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """A confirmed Data Update as resuming needs it: the Data Source, how it was updated,
    when, and the files."""
    common = {"data_source": entry["data_source"], "confirmed_at": entry["confirmed_at"]}
    if entry.get("how") == "appended":
        return {**common, "how": "appended", "appended_to": entry["appended_to"],
                "by": entry["by"]["path"]}
    return {**common, "how": "replaced", "replaced": entry["replaced"]["path"],
            "by": entry["by"]["path"]}


def _summary(confirmed: ConfirmedMapping) -> dict[str, Any]:
    measured = segmentation.measure_landscape(confirmed, defaults.load())
    return landscape.summarize(measured, confirmed)


# How the Confirmation recorded in the Workspace stands for the plan file as it is now.
HOLDS, EDITED, NOT_RECORDED = "holds", "edited", "not_recorded"


def _plan_confirmation(workspace: Workspace, plan: dict[str, Any]) -> str:
    """Whether the Confirmation recorded in the Workspace covers `plan`: HOLDS when its
    fingerprint matches, EDITED when the plan says something else since (comments, layout,
    `status` and `confirmed_at` do not count), and NOT_RECORDED when no Confirmation was
    ever recorded, as for a plan marked confirmed by hand or confirmed before
    Confirmations were recorded."""
    recorded = workspace.confirmed_plan_digest
    if recorded is None:
        return NOT_RECORDED
    return HOLDS if recorded == plans.digest(plan) else EDITED


def _plan_state(workspace: Workspace) -> dict[str, Any] | None:
    """The Segmentation Plan as resuming needs it, by the same checks run_segmentation
    makes; None before a plan is drafted. A plan file that cannot be read or used is
    reported, not raised, so the Workspace still opens."""
    if not workspace.has_plan:
        return None
    try:
        plan = workspace.plan()
    except EngineError as error:
        return {"status": "unreadable", "problem": str(error)}
    try:
        plans.validate(plan)
    except EngineError as error:
        return {"status": "invalid", "problem": str(error)}
    changed = _changed(workspace, plan["data_sources"])
    staleness = {"stale": bool(changed), "changed_data_sources": changed}
    if plan["status"] != "confirmed":
        return {"status": plan["status"], "edited_since_confirmation": False, **staleness}
    confirmation = _plan_confirmation(workspace, plan)
    return {
        "status": "confirmed",
        "edited_since_confirmation": confirmation == EDITED,
        "confirmation_recorded": confirmation != NOT_RECORDED,
        **staleness,
    }


def _confirmation_holds(workspace: Workspace) -> bool:
    """Whether the Analyst confirmed the Data Landscape and its Data Sources are unchanged
    since."""
    confirmation = workspace.landscape_confirmation()
    return confirmation is not None and not _changed(workspace, confirmation["data_sources"])


def _confirmed_landscape(workspace: Workspace) -> ConfirmedMapping:
    """The confirmed Field Mapping, provided the Analyst confirmed the Data Landscape
    measured through it and its Data Sources are unchanged since."""
    confirmed = _confirmed_mapping(workspace)
    confirmation = workspace.landscape_confirmation()
    if confirmation is None or confirmation["field_mapping"] != confirmed.digest:
        raise EngineError(
            "The Data Landscape is not confirmed. Summarize it with "
            "summarize_data_landscape, resolve any open Discrepancy with the Analyst, and "
            "confirm it once they agree."
        )
    return confirmed


def _completed_discovery(workspace: Workspace) -> ConfirmedMapping:
    """The confirmed Field Mapping, provided Discovery is complete and the Data Landscape
    it confirmed still holds. Recommendations require it."""
    if not workspace.discovery_complete:
        raise EngineError(
            "Discovery is not complete, and no recommendation is made before it is. Confirm "
            "the Data Landscape with the Analyst, cover every Interview Topic and call "
            "complete_discovery."
        )
    return _confirmed_landscape(workspace)


def _report_sections(workspace: Workspace) -> list[report.Section]:
    """The Discovery Report's deterministic sections. Like recommendations, the report
    needs a completed Discovery whose confirmed Data Landscape still holds."""
    return report.deterministic_sections(report.discovery(workspace, _completed_discovery(workspace)))


def _require_not_stale(workspace: Workspace, plan: dict[str, Any]) -> None:
    """Refuse a Stale Plan: one whose Data Sources no longer have the fingerprints it
    was drafted from. It stays stale until a new plan is drafted from a fresh round of
    Profiling, whatever is registered or confirmed in between."""
    changed = _changed(workspace, plan["data_sources"])
    if changed:
        names = ", ".join(changed)
        what = _what_changed(workspace, plan["data_sources"],
                             "the Segmentation Plan was drafted")
        raise EngineError(
            f"The Segmentation Plan is a Stale Plan: {what}, so its choices and Feasibility "
            "Verdicts may no longer fit the data. Offer the Analyst a fresh round of "
            "Profiling: register and profile "
            f"{names} again with register_data_source and profile_data_source, validate "
            "and confirm the Field Mapping again, confirm the Data Landscape, complete "
            "Discovery, then draft a new Segmentation Plan with draft_segmentation_plan "
            "and confirm it."
        )


def _require_current(workspace: Workspace, plan: dict[str, Any]) -> ConfirmedMapping:
    """The confirmed Field Mapping `plan` was drafted from, refused if it is a Stale Plan
    or the Field Mapping was confirmed again since."""
    _require_not_stale(workspace, plan)
    confirmed = _confirmed_mapping(workspace)
    if confirmed.digest != plan.get("field_mapping"):
        raise EngineError(
            "A different Field Mapping was confirmed after the Segmentation Plan was drafted. "
            "Draft a new Segmentation Plan from it and confirm that."
        )
    return confirmed


def _require_level(confirmed: ConfirmedMapping, plan: dict[str, Any]) -> None:
    """Refuse a plan, such as one edited by hand, whose Segmentation Level the confirmed
    data cannot give."""
    problem = segmentation.level_problem(
        confirmed, plan["choices"]["segmentation_level"]["value"]
    )
    if problem:
        raise plans.PlanError(
            f"segmentation_plan.yaml cannot be used: segmentation_level: {problem} Fix the "
            "file, or draft a new Segmentation Plan with draft_segmentation_plan."
        )


def _profiled(workspace: Workspace, name: str) -> dict[str, Any]:
    """The profile of Data Source `name`, with the data issues detected in it when it
    holds the Movements of the confirmed Field Mapping, is unchanged since, and is within
    the supported scale."""
    profile = profiler.profile(workspace.data_source(name), _item_identity(workspace, name))
    confirmed = workspace.data_landscape().get("field_mapping")
    movements = sources(confirmed["mapping"]["movements"]) if confirmed is not None else []
    if (
        confirmed is not None
        and name in movements
        and not _changed(workspace, confirmed["data_sources"])
        and "report" not in profile["scale"]
    ):
        measured = segmentation.measure_landscape(_confirmed_mapping(workspace), defaults.load())
        assert measured.data_issues is not None
        profile["data_issues"] = measured.data_issues.profile()
        if len(movements) > 1:
            # Counted over all the Movements' Data Sources together, as the Canonical Model
            # reads them, not over this file alone.
            profile["data_issues_cover"] = movements
    return profile


def _item_identity(workspace: Workspace, name: str) -> tuple[str, str] | None:
    """The Client and item code columns of Data Source `name` in the confirmed Field
    Mapping, preferring the Item Master's when it supplies several parts."""
    confirmed = workspace.data_landscape().get("field_mapping")
    if confirmed is None:
        return None
    mapping = confirmed["mapping"]
    for part in sorted(mapping, key=lambda part: part != "item_master"):
        columns = mapping[part].get("columns", {})
        if name in sources(mapping[part]) and set(ITEM_IDENTITY) <= set(columns):
            client, item_code = (columns[field] for field in ITEM_IDENTITY)
            return client, item_code
    return None


def found_workspaces(folder: str) -> dict[str, Any]:
    """What find_workspaces returns for `folder`. The desktop app lists Workspaces with it
    too, so both hosts show the Analyst the same Workspaces the same way."""
    return {
        "folder": str(Path(folder).expanduser().resolve()),
        "default_location": DEFAULT_LOCATION,
        "workspaces": [found_workspace(found) for found in _search(folder)],
    }


def _search(folder: str) -> list[Workspace]:
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise EngineError(f"There is no folder at {root} to look for Workspaces in.")
    return workspace_module.find_all(root)


def _existing_or_nearby(path: str) -> Workspace:
    """The Workspace at `path`; refused when there is none, naming the Workspaces found
    in the folder, or in its parent folder when it does not exist."""
    found = Workspace.find(path)
    if found is not None:
        return found
    root = Path(path).expanduser().resolve()
    base = root if root.is_dir() else root.parent
    nearby = workspace_module.find_all(base) if base.is_dir() else []
    if nearby:
        listed = "; ".join(
            f"{entry['workspace']} (organization: {entry['organization'] or 'not recorded'}; "
            f"{entry['step_reached']}; last activity {entry['last_activity'] or 'unknown'})"
            for entry in map(found_workspace, nearby)
        )
        raise EngineError(
            f"No Workspace at {root}. Existing Workspaces found in {base}: {listed}. Open "
            "the Analyst's Workspace with its path; if there are several, ask the Analyst "
            "which one. Never create a new Workspace unless the Analyst asks for one."
        )
    raise EngineError(
        f"No Workspace at {root}, and none found in {base}. Call find_workspaces with the "
        f"Analyst's project folder; the default Workspace is {DEFAULT_LOCATION}. Create a "
        "Workspace with create: true only when the Analyst asks for a new one."
    )


def found_workspace(workspace: Workspace) -> dict[str, Any]:
    """A found Workspace as the Analyst picks one: whose it is, when it was last used,
    and how far it has got."""
    try:
        sources = [source["name"] for source in workspace.data_sources()]
        runs = len(workspace.runs())
        plan = _plan_state(workspace)
        progress = {
            "notice_acknowledged": workspace.notice_acknowledged,
            "data_sources_registered": len(sources),
            "field_mapping_confirmed": "field_mapping" in workspace.data_landscape(),
            "data_landscape_confirmed": _confirmation_holds(workspace),
            "discovery_complete": workspace.discovery_complete and _confirmation_holds(workspace),
            "segmentation_plan": plan["status"] if plan is not None else None,
            "segmentation_runs": runs,
        }
        update = _data_update(workspace)
        organization = workspace.organization
        setting = workspace.weekly_check
        checks = workspace.weekly_check_runs()
        weekly = None if setting is None else {
            "export_folder": setting["export_folder"],
            "last_checked_at": checks[-1]["checked_at"] if checks else None,
            **_engine_versions(setting),
        }
        waiting = [{"data_source": entry["data_source"],
                    "file": Path(entry["new"]["path"]).name,
                    "measured_by": entry["measured_by"],
                    "measured_at": entry["measured_at"]} for entry in _waiting(workspace)]
        not_confirmed = _not_confirmed(workspace)
    except Exception as error:  # a damaged Workspace is still listed, with the problem
        return {
            "workspace": str(workspace.root), "organization": None,
            "last_activity": workspace.last_activity, "data_sources": [],
            "progress": None, "step_reached": f"Unreadable: {error}",
            "step_reached_code": [{"code": "unreadable", "values": {"problem": str(error)}}],
            "weekly_check": None, "data_updates_waiting": [], "new_exports_not_confirmed": [],
        }
    parts = _step_parts(progress, stale=bool(plan and plan.get("stale")), update=update,
                        waiting=waiting, not_confirmed=not_confirmed, weekly=weekly)
    return {
        "workspace": str(workspace.root),
        "organization": organization,
        "last_activity": workspace.last_activity,
        "data_sources": sources,
        "progress": progress,
        "step_reached": ", ".join(text for _, _, text in parts),
        "step_reached_code": step_reached_code(parts),
        "weekly_check": weekly,
        "data_updates_waiting": waiting,
        "new_exports_not_confirmed": not_confirmed,
    }


def step_reached_code(parts: list[tuple[str, dict[str, Any], str]]) -> list[dict[str, Any]]:
    """The step reached as codes the desktop app can translate: one `{"code", "values"}`
    per part of the English sentence, in its order. `values` holds what the part's text
    names (counts, files, Data Sources)."""
    return [{"code": code, "values": values} for code, values, _ in parts]


# Every code the engine can report in `step_reached_code`; the app has a string for each.
STEP_CODES = (
    "unreadable",
    "data_update_confirmed", *(f"to_do_again.{step}" for step in TO_DO_AGAIN),
    "notice_not_acknowledged", "no_data_source", "field_mapping_not_confirmed",
    "data_landscape_not_confirmed", "discovery_not_complete", "discovery_complete",
    "segmentation_plan.draft", "segmentation_plan.confirmed", "segmentation_plan.other",
    "stale_plan", "segmentation_runs", "waiting.weekly_check", "waiting.measure_data_update",
    "exports_not_confirmed", "engine_version_differs",
)


def _step_parts(
    progress: dict[str, Any], *, stale: bool, update: dict[str, Any] | None = None,
    waiting: list[dict[str, Any]] | None = None,
    not_confirmed: list[dict[str, Any]] | None = None,
    weekly: dict[str, Any] | None = None,
) -> list[tuple[str, dict[str, Any], str]]:
    """The step reached as parts: a code, the values its text names, and its English text.
    The sentence `step_reached` is the texts joined; the codes are the same logic's."""
    parts: list[tuple[str, dict[str, Any], str]] = []
    if update is not None:
        names = " and ".join(entry["data_source"] for entry in update["data_sources"])
        steps = [step["step"] for step in update["to_do_again"] if not step["done"]]
        parts.append(("data_update_confirmed", {"data_sources": names},
                      f"Data Update of {names} confirmed"))
        if steps:
            parts.append((f"to_do_again.{steps[0]}", {}, TO_DO_AGAIN[steps[0]][1]))
    elif not progress["notice_acknowledged"]:
        parts.append(("notice_not_acknowledged", {},
                      "Workspace created, notice not yet acknowledged"))
    elif not progress["data_sources_registered"]:
        parts.append(("no_data_source", {}, "Notice acknowledged, no Data Source registered yet"))
    elif not progress["field_mapping_confirmed"]:
        count = progress["data_sources_registered"]
        parts.append(("field_mapping_not_confirmed", {"count": count},
                      f"{count} Data Source{'s' if count != 1 else ''} registered, Field "
                      "Mapping not yet confirmed"))
    elif not progress["data_landscape_confirmed"]:
        parts.append(("data_landscape_not_confirmed", {},
                      "Field Mapping confirmed, Data Landscape not yet confirmed"))
    elif not progress["discovery_complete"]:
        parts.append(("discovery_not_complete", {},
                      "Data Landscape confirmed, Discovery not yet complete"))
    else:
        parts.append(("discovery_complete", {}, "Discovery complete"))
        plan = progress["segmentation_plan"]
        if plan is not None:
            text = {"draft": "Segmentation Plan drafted",
                    "confirmed": "Segmentation Plan confirmed"}.get(
                        plan, f"Segmentation Plan {plan}")
            parts.append((f"segmentation_plan.{plan}" if plan in ("draft", "confirmed")
                          else "segmentation_plan.other", {"status": plan}, text))
            if stale:
                parts.append(("stale_plan", {}, "a Stale Plan"))
    runs = progress["segmentation_runs"]
    if runs:
        parts.append(("segmentation_runs", {"count": runs},
                      f"{runs} Segmentation Run{'s' if runs != 1 else ''}"))
    for measured_by, how in ((MEASURED_BY_WEEKLY_CHECK, "measured by the Weekly Check"),
                             ("measure_data_update", "measured")):
        files = list(dict.fromkeys(entry["file"] for entry in waiting or []
                                   if entry["measured_by"] == measured_by))
        if files:
            joined = " and ".join(files)
            parts.append((f"waiting.{measured_by}", {"files": joined},
                          f"{joined} {how}, waiting for Confirmation"))
    for exports in not_confirmed or []:
        if exports["more_than_one"]:
            count = len(exports["files"])
            parts.append(("exports_not_confirmed",
                          {"count": count, "data_source": exports["data_source"]},
                          f"{count} new exports for {exports['data_source']} "
                          "not yet confirmed"))
    if weekly is not None and weekly["engine_version_differs"]:
        parts.append(("engine_version_differs",
                      {"recorded_version": weekly["recorded_version"],
                       "running_version": weekly["running_version"]},
                      f"the Weekly Check runs engine {weekly['recorded_version']}, this is "
                      f"{weekly['running_version']}"))
    return parts


# --- Confirmation through the engine's dialogs (ADR-0006) -------------------------------------
#
# Each confirming tool has a resolver here that runs before the tool: it makes the same checks
# the tool makes, so that nothing is shown for a Confirmation the engine would refuse, and
# returns the dialog the host shows the Analyst. The Analyst's answer is injected into the
# tool's `analyst` parameter by the MCP SDK; the tool changes nothing unless it was accepted.
# Resolvers are module-level because the tools' annotations are resolved from this module.

NOTICE_WHAT = "Agreeing to the notice about what is sent to the LLM"
FIELD_MAPPING_WHAT = "The Field Mapping"
DATA_UPDATE_WHAT = "The Data Update"
CRITICALITY_RULES_WHAT = "The Criticality Rules"
VED_CLASSES_WHAT = "These VED classes"
DISCREPANCY_WHAT = "The Discrepancy's resolution"
LANDSCAPE_WHAT = "The Data Landscape"
INFERRED_TOPIC_WHAT = "The Interview Topic inferred from data"
PLAN_WHAT = "The Segmentation Plan"
RUN_WHAT = "The Segmentation Run"
WEEKLY_CHECK_WHAT = "Setting the Weekly Check"
WEEKLY_CHECK_REMOVAL_WHAT = "Removing the Weekly Check"
# The measures shown beside an Interview Topic inferred from data.
INFERENCE_MEASURES = ("clients", "items", "sites")


def _dialog(tool_name: str) -> Callable[[DialogFn], DialogFn]:
    """Mark a resolver that asks the Analyst for `tool_name`'s Confirmation: a refusal
    before the dialog is shown reaches the LLM as a tool error and is logged, as one from
    the tool itself."""
    def decorate(fn: DialogFn) -> DialogFn:
        @functools.wraps(fn)
        def wrapper(**arguments: Any) -> Any:
            try:
                with notice.serving(_vendor(arguments)):
                    return fn(**arguments)
            except EngineError as error:
                given = {key: value for key, value in arguments.items()
                         if value is not None and not isinstance(value, Context)}
                if _logs(arguments):
                    _log(tool_name, given, str(error), is_error=True)
                raise ToolError(str(error)) from error
        return wrapper  # type: ignore[return-value]
    return decorate


def _server(arguments: dict[str, Any]) -> EngineServer | None:
    """The engine server a dialog is for, from the context among its arguments."""
    for value in arguments.values():
        if isinstance(value, Context) and isinstance(value.mcp_server, EngineServer):
            return value.mcp_server
    return None


def _vendor(arguments: dict[str, Any]) -> str | None:
    """The vendor of the host a dialog is for, from the server its context names."""
    server = _server(arguments)
    return server.vendor if server is not None else None


def _logs(arguments: dict[str, Any]) -> bool:
    """Whether the server a dialog is for appends its responses to the LLM log."""
    server = _server(arguments)
    return server.llm_log if server is not None else True


@_dialog("acknowledge_notice")
def _notice_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    return confirmation.ask(ctx, NOTICE_WHAT, confirmation.notice(
        str(opened.root), notice.text(notice.host_vendor())))


def _field_mapping_to_confirm(workspace: Workspace) -> dict[str, Any]:
    """The validated Field Mapping confirm_field_mapping would confirm, once every check
    passes; nothing is changed."""
    workspace.require_notice_acknowledged()
    proposal = workspace.field_mapping_proposal()
    field_mapping.require_overlap_chosen(proposal["evidence"])
    changed = [
        name
        for name, fingerprint in proposal["data_sources"].items()
        if data_sources.has_changed(workspace.data_source(name), fingerprint)
    ]
    if changed:
        raise EngineError(
            f"{', '.join(changed)} changed since the Field Mapping was validated. "
            "Validate it again and show the Analyst the new evidence before confirming."
        )
    return proposal


@_dialog("confirm_field_mapping")
def _field_mapping_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    proposal = _field_mapping_to_confirm(opened)
    return confirmation.ask(ctx, FIELD_MAPPING_WHAT,
                            confirmation.field_mapping(str(opened.root), proposal))


@_dialog("confirm_data_update")
def _data_update_dialog(
    workspace: str, data_source: str, how: str, name: str | None,
    overlapping_days: str | None, ctx: Context,
) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    measured, appending = _data_update_to_confirm(
        opened, data_source, how, name, overlapping_days)
    named = appending["record"]["name"] if appending is not None else None
    return confirmation.ask(ctx, DATA_UPDATE_WHAT, confirmation.data_update(
        str(opened.root), measured, how, named, overlapping_days))


def _criticality_rules_to_confirm(
    workspace: Workspace, answer: str, rules: list[dict[str, Any]], confirmed_via: str | None,
) -> tuple[ConfirmedMapping, interview.Record]:
    """The Interview record with the rules recorded as record_criticality_rules would
    record them, once every check passes; nothing is stored."""
    workspace.require_notice_acknowledged()
    confirmed = _confirmed_mapping(workspace)
    mapped = confirmed.columns("item_master") if confirmed.has("item_master") else {}
    parsed = criticality.parse_rules(rules, mapped)
    return confirmed, interview.record_criticality_rules(
        _interview(workspace), answer, parsed, now(), confirmed_via)


@_dialog("record_criticality_rules")
def _criticality_rules_dialog(
    workspace: str, answer: str, rules: list[dict[str, Any]], ctx: Context,
) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    confirmed, record = _criticality_rules_to_confirm(opened, answer, rules, None)
    matched = _ved_summary(confirmed, record, 1)["criticality_rules"]
    return confirmation.ask(ctx, CRITICALITY_RULES_WHAT,
                            confirmation.criticality_rules(answer.strip(), matched))


def _ved_classes_to_confirm(
    workspace: Workspace, confirmations: list[dict[str, Any]], confirmed_via: str | None,
) -> tuple[ConfirmedMapping, interview.Record, list[dict[str, Any]]]:
    """The Interview record with the VED classes confirmed as confirm_ved_classes would
    record them, once every check passes, and each Item as the dialog shows it; nothing is
    stored."""
    workspace.require_notice_acknowledged()
    confirmed = _confirmed_mapping(workspace)
    record = _interview(workspace)
    classes = segmentation.ved_classes(confirmed, record.criticality)
    updated = interview.with_criticality(record, criticality.confirm(
        record.criticality, classes, confirmations, now(), confirmed_via))
    rows = []
    for given in confirmations:
        found = classes.find(str(given["client"]), str(given["item_code"]))
        assert found is not None  # criticality.confirm refused any Item not in the data
        entry = found.entry
        rows.append({
            **found.item.described(), "ved_class": given["ved_class"],
            "proposed": entry.ved_class if entry is not None and entry.source == "proposal"
            else None,
            "rule": found.rule, "rule_class": found.ved_class if found.rule else None,
        })
    return confirmed, updated, rows


@_dialog("confirm_ved_classes")
def _ved_classes_dialog(
    workspace: str, confirmations: list[dict[str, Any]], ctx: Context,
) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    _, _, rows = _ved_classes_to_confirm(opened, confirmations, None)
    return confirmation.ask(ctx, VED_CLASSES_WHAT, confirmation.ved_classes(rows))


@_dialog("resolve_discrepancy")
def _discrepancy_dialog(
    workspace: str, discrepancy: int, resolution: str, ctx: Context,
) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    opened.require_notice_acknowledged()
    _, entry = discrepancies.resolve(opened.interview(), discrepancy, resolution, now())
    form = confirmation.correction_form(
        "resolution", "What you checked and what you concluded, in your own words.",
        entry["resolution"])
    return confirmation.ask(ctx, DISCREPANCY_WHAT, confirmation.discrepancy(entry), form)


def _landscape_to_confirm(workspace: Workspace) -> dict[str, Any]:
    """The Data Landscape Summary confirm_data_landscape would confirm, once every check
    passes; nothing is changed."""
    workspace.require_notice_acknowledged()
    summary = workspace.landscape_summary()
    changed = _changed(workspace, summary["data_sources"])
    if changed:
        raise EngineError(
            f"{', '.join(changed)} changed since the Data Landscape was summarized. "
            "Profile it again, confirm the Field Mapping again and summarize again."
        )
    if _confirmed_mapping(workspace).digest != summary["field_mapping"]:
        raise EngineError(
            "The Field Mapping changed since the Data Landscape was summarized. "
            "Summarize it again and show the Analyst the new summary."
        )
    discrepancies.require_none_open(workspace.interview())
    return summary


@_dialog("confirm_data_landscape")
def _landscape_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    summary = _landscape_to_confirm(opened)
    return confirmation.ask(ctx, LANDSCAPE_WHAT, confirmation.data_landscape(
        str(opened.root), summary, discrepancies.recorded(opened.interview())))


def _topic_status(
    workspace: Workspace, topic: str, status: str, reason: str, confirmed_via: str | None,
) -> interview.Record:
    """The Interview record with `topic` marked as set_interview_topic_status would mark
    it, once every check passes; nothing is stored."""
    workspace.require_notice_acknowledged()
    return interview.set_status(
        _interview(workspace), topic, status, reason, now(),
        require_current_data=lambda: _confirmed_mapping(workspace),
        confirmed_via=confirmed_via,
    )


@_dialog("set_interview_topic_status")
def _inferred_topic_dialog(
    workspace: str, topic: str, status: str, reason: str, ctx: Context,
) -> Elicit[Confirm] | None:
    """The dialog for a topic inferred from data; none for another status, which records
    what the Analyst said rather than confirming an inference."""
    if status != interview.INFERRED_FROM_DATA:
        return None
    opened = Workspace.existing(workspace)
    _topic_status(opened, topic, status, reason, None)
    measures = _summary(_confirmed_mapping(opened))["measures"]
    shown = {name: measures[name]["value"] for name in INFERENCE_MEASURES if name in measures}
    return confirmation.ask(ctx, INFERRED_TOPIC_WHAT, confirmation.inferred_topic(
        topic, interview.TOPICS[topic].asks_about, reason.strip(), shown))


def _plan_to_confirm(workspace: Workspace) -> dict[str, Any]:
    """The drafted plan confirm_segmentation_plan would confirm, once every check passes;
    nothing is changed."""
    plan = workspace.plan()
    plans.validate(plan)
    _require_level(_require_current(workspace, plan), plan)
    _completed_discovery(workspace)
    return plan


@_dialog("confirm_segmentation_plan")
def _plan_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    plan = _plan_to_confirm(opened)
    return confirmation.ask(ctx, PLAN_WHAT,
                            confirmation.segmentation_plan(str(opened.root), plan))


def _run_to_request(workspace: Workspace) -> tuple[str, dict[str, Any], ConfirmedMapping]:
    """The Output Language, the confirmed plan and the confirmed Field Mapping a
    Segmentation Run would use, once every check passes; nothing is changed."""
    workspace.require_notice_acknowledged()
    language = workspace.require_output_language()
    plan = workspace.plan()
    plans.validate(plan)
    _require_not_stale(workspace, plan)
    if plan["status"] != "confirmed":
        raise EngineError(
            "The Segmentation Plan is still a draft. Show it to the Analyst and confirm "
            "it with confirm_segmentation_plan before any Segmentation Run."
        )
    standing = _plan_confirmation(workspace, plan)
    if standing == NOT_RECORDED:
        raise EngineError(
            "segmentation_plan.yaml says it is confirmed, but no Confirmation of it is "
            "recorded in this Workspace: it was marked confirmed by hand, or confirmed "
            "before Confirmations were recorded. Show the Analyst the plan and confirm it "
            "with confirm_segmentation_plan before any Segmentation Run."
        )
    if standing == EDITED:
        raise EngineError(
            "segmentation_plan.yaml changed since the Analyst confirmed it. Show them the "
            "plan as it is now and confirm it again with confirm_segmentation_plan before "
            "any Segmentation Run."
        )
    confirmed = _require_current(workspace, plan)
    _require_level(confirmed, plan)
    _completed_discovery(workspace)
    return language, plan, confirmed


@_dialog("run_segmentation")
def _run_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    language, plan, _ = _run_to_request(opened)
    return confirmation.ask(ctx, RUN_WHAT,
                            confirmation.segmentation_run(str(opened.root), plan, language))


def _weekly_check_to_set(
    workspace: Workspace, export_folder: str, day: str, time: str,
) -> tuple[dict[str, Any], str]:
    """The Weekly Check set_weekly_check would record, and its scheduled task's definition,
    once every check passes; nothing is changed."""
    scheduling.require_windows(WEEKLY_CHECK_WHAT)
    workspace.require_notice_acknowledged()
    if workspace.data_landscape().get("field_mapping") is None:
        raise EngineError(
            "There is no confirmed Field Mapping yet, and the Weekly Check measures new "
            "exports through it. Set the Weekly Check once the Field Mapping is confirmed."
        )
    when = scheduling.schedule(day, time)
    folder = Path(export_folder).expanduser().resolve()
    root = workspace.root
    if folder == root or root in folder.parents:
        raise EngineError(
            f"{folder} is {'the Workspace folder' if folder == root else 'inside the Workspace folder'}"
            f" {root}. The Export Folder is never the Workspace folder itself: ask the "
            "Analyst for the folder their exports arrive in, such as the one a mail rule "
            "saves attachments to."
        )
    if not folder.is_dir():
        raise EngineError(
            f"There is no folder at {folder}. Ask the Analyst for the folder their exports "
            "arrive in; it must exist before the Weekly Check can look in it."
        )
    name = scheduling.task_name(root)
    program, arguments = scheduling.command(root, scheduling.engine_version(), scheduling.uvx())
    setting = {"export_folder": str(folder), "day": when.day, "time": when.time,
               "scheduled_task": name, "command": [program, *arguments]}
    return setting, scheduling.task_xml(name, root, folder, when, (program, arguments))


@_dialog("set_weekly_check")
def _weekly_check_dialog(
    workspace: str, export_folder: str, day: str, time: str, ctx: Context,
) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    setting, _ = _weekly_check_to_set(opened, export_folder, day, time)
    return confirmation.ask(ctx, WEEKLY_CHECK_WHAT, confirmation.weekly_check(
        str(opened.root), setting, opened.weekly_check))


def _weekly_check_to_remove(workspace: Workspace) -> dict[str, Any]:
    """The Weekly Check remove_weekly_check would remove, once every check passes."""
    scheduling.require_windows(WEEKLY_CHECK_REMOVAL_WHAT)
    setting = workspace.weekly_check
    if setting is None:
        raise EngineError(
            "No Export Folder is set for this Workspace, so there is no Weekly Check to "
            "remove."
        )
    return setting


@_dialog("remove_weekly_check")
def _weekly_check_removal_dialog(workspace: str, ctx: Context) -> Elicit[Confirm]:
    opened = Workspace.existing(workspace)
    setting = _weekly_check_to_remove(opened)
    return confirmation.ask(ctx, WEEKLY_CHECK_REMOVAL_WHAT,
                            confirmation.weekly_check_removal(str(opened.root), setting))


def _log(
    tool: str, arguments: dict[str, Any], response: dict[str, Any] | str, *, is_error: bool
) -> None:
    # A response about a Workspace that does not exist yet has nowhere to be logged; it
    # carries only the path the LLM itself sent. Finding Workspaces is about none of them.
    if "workspace" not in arguments:
        return
    workspace = Workspace.find(str(arguments["workspace"]))
    if workspace is not None:
        workspace.log_response(tool, arguments, response, is_error)


def _no_log(
    tool: str, arguments: dict[str, Any], response: dict[str, Any] | str, *, is_error: bool
) -> None:
    """For a server whose responses go to no LLM: nothing is logged."""


def main() -> None:
    create_server().run()
