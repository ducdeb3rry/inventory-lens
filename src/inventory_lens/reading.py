"""The engine's read-only API: what the tools that show a Workspace return, read without
changing anything.

The desktop app's Data tab reads Workspaces through this module, not through the MCP tools
(docs/research/standalone-app.md, section 4): every tool call is appended to the
Workspace's `llm_log.jsonl`, which holds only what was sent to an LLM, and
compare_segmentation_runs writes the Item list to files. Each function here returns what the
matching tool returns, built by the same functions in `inventory_lens.server`, so the two
cannot drift; but nothing is written to the Workspace, nothing is recorded (such as the Data
Landscape Summary waiting for Confirmation) and nothing is appended to its LLM log.

What a tool refuses, the function here refuses with the same `EngineError`, with one
difference: reading needs no acknowledged notice, because nothing read here is sent to an
LLM. Nothing here confirms or changes anything: Confirmation is given only through the
engine's own dialogs (ADR-0006).
"""

from __future__ import annotations

from typing import Any

from inventory_lens import notice, server
from inventory_lens.workspace import Workspace


def _opened(workspace: str) -> Workspace:
    """The existing Workspace at `workspace`; refused when there is none."""
    return Workspace.open(workspace)


def workspaces(folder: str) -> dict[str, Any]:
    """What find_workspaces returns for `folder`."""
    return server.found_workspaces(folder)


def workspace(workspace: str, vendor: str | None = None) -> dict[str, Any]:
    """What open_workspace returns for the existing Workspace at `workspace`, all but
    `created`: its notice, Interview progress, Discrepancies, plan state, the Data Update
    in progress, `data_updates_waiting`, `new_exports_not_confirmed` and its Weekly Check.
    As the engine started for `vendor` returns it (create_server(vendor)): the notice names
    that vendor, and is acknowledged only if acknowledged for it. Without one, as the
    plugin's engine returns it."""
    with notice.serving(vendor):
        return server.workspace_status(_opened(workspace))


def weekly_check(workspace: str) -> dict[str, Any]:
    """What show_weekly_check returns: the Weekly Check, whether its scheduled task is found
    on this computer, every Weekly Check so far and the measurements waiting."""
    return server.weekly_check_shown(_opened(workspace))


def data_landscape_summary(workspace: str) -> dict[str, Any]:
    """What summarize_data_landscape returns: the Data Landscape Summary measured now through
    the confirmed Field Mapping, every Discrepancy and whether the Data Landscape is
    confirmed. Unlike the tool, it records nothing for the Analyst to confirm."""
    opened = _opened(workspace)
    _, summary = server.measured_landscape(opened)
    return server.landscape_view(opened, summary)


def segmentation_runs(workspace: str) -> dict[str, Any]:
    """What list_segmentation_runs returns: every kept Segmentation Run, oldest first."""
    return server.segmentation_runs(_opened(workspace))


def segmentation_run(workspace: str, run: str | None = None) -> dict[str, Any]:
    """What read_segmentation_run returns: the run numbered `run`, or the latest, with its
    Class Summary."""
    return server.segmentation_run(_opened(workspace), run)


def items(
    workspace: str, run: str | None = None, *, client: str | None = None,
    item_code: str | None = None, site: str | None = None,
    classes: dict[str, str] | None = None, lifecycle_class: str | None = None, page: int = 1,
) -> dict[str, Any]:
    """What look_up_items returns: one page of the Items (or Stocking Points) of the run
    numbered `run`, or the latest, matching every filter given."""
    return server.looked_up_items(
        _opened(workspace), run, client=client, item_code=item_code, site=site,
        classes=classes, lifecycle_class=lifecycle_class, page=page,
    )


def run_comparison(
    workspace: str, earlier: str | None = None, later: str | None = None, *,
    segmentation: str | None = None, from_class: str | None = None,
    to_class: str | None = None, change: str | None = None, page: int | None = None,
) -> dict[str, Any]:
    """What compare_segmentation_runs returns, without writing class_changes.csv and
    class_changes.xlsx: the Run Comparison of `earlier` and `later` (by default the latest
    run against the one before it), or, when asked for Items (any filter or a page), that
    page of its Item list. The counts carry no `files` and no `output_language`, which only
    describe the files the tool writes."""
    _, compared = server.compared_runs(_opened(workspace), earlier, later)
    if not compared.result["comparable"]:
        return compared.result
    found = server.compared_items(
        compared, segmentation=segmentation, from_class=from_class, to_class=to_class,
        change=change, page=page,
    )
    return found if found is not None else compared.result
