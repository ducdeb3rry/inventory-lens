"""Confirmation through a channel the LLM cannot use (ADR-0006).

A confirming tool asks the host to show the Analyst a dialog (MCP elicitation, form mode)
and accepts the Confirmation only when the Analyst accepts it with its `confirm` box ticked.
The answer goes from the host to the engine, never through the LLM. The dialog's text is
written here, by the engine, from what the Workspace holds and the engine measured: never
from a message the LLM writes, and every number in it is the engine's (ADR-0001). A host
that cannot show the dialog is refused, and nothing ever falls back to the LLM's call.

The dialog is sent through the MCP SDK's resolver API (`Resolve` returning `Elicit`), which
follows the negotiated protocol: from 2026-07-28 it rides an `InputRequiredResult` that the
host answers by retrying the call, and before that it is a standalone `elicitation/create`
request sent mid-call.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from typing import Any

from mcp.server.elicitation import AcceptedElicitation, CancelledElicitation, ElicitationResult
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.resolve import Elicit
from pydantic import BaseModel, Field, create_model

from inventory_lens.errors import EngineError

# How a Confirmation was given, as the Workspace records it.
VIA_DIALOG = "elicitation"

CLOSING = ("Tick confirm and accept if this is right. If anything is wrong, decline and say "
           "in the chat what to correct: nothing is confirmed until you accept here.")


class Confirm(BaseModel):
    """The form every confirming dialog shows: one box the Analyst ticks to confirm."""

    confirm: bool = Field(default=False, title="Confirm",
                          description="Tick to confirm what this dialog shows.")


class ConfirmationRefused(EngineError):
    """No Confirmation: the host cannot show the dialog, or the Analyst did not accept it."""


def ask(ctx: Context[Any, Any], what: str, message: str,
        form: type[Confirm] = Confirm) -> Elicit[Confirm]:
    """The dialog asking the Analyst to confirm `what`, refused before anything is shown
    when the host cannot show it."""
    require_dialogs(ctx, what)
    return Elicit(f"{message.rstrip()}\n\n{CLOSING}", form)


def require_dialogs(ctx: Context[Any, Any], what: str) -> None:
    """Refuse unless the host declared form elicitation: a bare `elicitation: {}`, from
    before modes existed, counts as form support; URL mode alone does not."""
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities is not None else None
    if elicitation is not None and (elicitation.form is not None or elicitation.url is None):
        return
    raise ConfirmationRefused(
        f"{what} needs the Analyst's Confirmation, which Inventory Lens accepts only through "
        "a dialog it asks the host to show them (MCP elicitation, form mode), and this host "
        "cannot show one. Nothing was confirmed and nothing changed. The engine never accepts "
        "a Confirmation from the LLM instead: tell the Analyst plainly, and that confirming "
        "needs a host that shows these dialogs, such as Claude Code in an interactive session."
    )


def given(answer: ElicitationResult[Confirm], what: str) -> Confirm:
    """The Analyst's accepted answer, or a refusal saying what they did instead. Nothing is
    changed before this is called."""
    if isinstance(answer, AcceptedElicitation) and isinstance(answer.data, Confirm) \
            and answer.data.confirm:
        return answer.data
    if isinstance(answer, AcceptedElicitation):
        done = "accepted the dialog without ticking confirm"
    elif isinstance(answer, CancelledElicitation):
        done = "closed the dialog without answering"
    else:
        done = "declined the dialog"
    raise ConfirmationRefused(
        f"The Analyst {done}: {what} is not confirmed, and nothing changed. Never say it is "
        "confirmed. Ask the Analyst in the chat what is wrong; once it is corrected and they "
        "agree, call this tool again to show them the dialog again."
    )


def correction_form(name: str, description: str, proposed: str) -> type[Confirm]:
    """A form that also takes the Analyst's own wording for `name`, filled in with the
    wording `proposed` for them to accept or correct."""
    form: type[Confirm] = create_model(  # type: ignore[call-overload]
        "ConfirmWithCorrection", __base__=Confirm,
        **{name: (str, Field(default=proposed, title=name.capitalize(),
                             description=description))},
    )
    return form


# --- the dialogs' text, from the engine's own records -----------------------------------------


def percent(rate: Any) -> str:
    """A rate the engine returned (0 to 1) as a percentage with no digit dropped (0.795714 as
    79.5714%), only the float noise of multiplying by 100 left out."""
    if rate is None:
        return "not measured"
    return f"{float(rate) * 100:.10g}%"


def notice(root: str, text: str) -> str:
    return (f"Inventory Lens: agree to this notice for the Workspace at {root}.\n\n{text}\n\n"
            "Decline if you do not agree: then no Data Source is profiled.")


def field_mapping(root: str, proposal: dict[str, Any]) -> str:
    evidence = proposal["evidence"]
    lines = [f"Inventory Lens: confirm this Field Mapping for the Workspace at {root}. Each "
             "field of the Canonical Model and the column it is read from, with what the "
             "engine measured in that column."]
    for part, found in evidence["parts"].items():
        named = found.get("data_source") or ", ".join(found.get("data_sources") or [])
        lines += ["", f"{part} from {named} ({found['rows']} rows):"]
        for field, measured in found["fields"].items():
            details = [str(measured["type"]),
                       f"{percent(measured['type_conformance'])} of the expected type",
                       f"{percent(measured['missing_rate'])} missing"]
            if "date_parse_rate" in measured:
                read = f"{percent(measured['date_parse_rate'])} of dates read"
                if measured.get("date_format"):
                    read += f" as {measured['date_format']}"
                details.append(read)
            lines.append(f"- {field}: {measured['column']} ({', '.join(details)})")
        types = found.get("movement_types")
        if types is not None:
            codes = ", ".join(f"{code['code']}: {code['movement_type'] or 'no Movement Type'} "
                              f"({code['rows']} rows)" for code in types["codes"])
            lines.append(f"- Movement Types: {codes}; {percent(types['coverage'])} of rows "
                         "have a Movement Type")
            if types.get("codes_not_shown"):
                lines.append(f"  ({types['codes_not_shown']} more codes not shown)")
        appended = found.get("appended")
        if appended:
            for source in appended["data_sources"]:
                lines.append(f"- {source['data_source']}: {source['rows']} rows, "
                             f"{source['first']} to {source['last']}, "
                             f"{source['rows_left_out']} rows left out")
            for overlap in appended["overlaps"]:
                lines.append(
                    f"- {overlap['earlier']} and {overlap['later']} share {overlap['first']} "
                    f"to {overlap['last']} ({overlap['days']} days): for those days the newer "
                    f"file, {overlap['later']}, is kept ({overlap['later_rows']} rows) and "
                    f"{overlap['earlier_rows']} rows of {overlap['earlier']} are left out "
                    f"({overlap['identical_rows']} rows look identical)")
        unused = (types or {}).get("unused") or []
        if unused:
            lines.append(f"- Mapped codes not in the data: {', '.join(unused)}")
    coverage = evidence.get("join_coverage") or {}
    for part, joined in coverage.items():
        lines.append(f"\n{part} rows whose Item is in the item_master: "
                     f"{percent(joined['row_coverage'])} ({joined['missing_items']} Items "
                     "missing from it)")
    shared = evidence.get("shared_item_codes") or {}
    if shared.get("count"):
        lines.append(f"Item codes used by more than one Client: {shared['count']}")
    items = evidence.get("items") or {}
    if items:
        lines.append(f"Items: {items['count']} (the supported limit is {items['max_items']})")
    return "\n".join(lines)


def data_landscape(root: str, summary: dict[str, Any],
                   discrepancies: Iterable[dict[str, Any]]) -> str:
    lines = [f"Inventory Lens: confirm this Data Landscape Summary for the Workspace at {root}: "
             "your data as the engine measured it through the confirmed Field Mapping."]
    lines.append("")
    for part, found in summary["parts"].items():
        sources = found.get("data_sources")
        if sources:
            each = "; ".join(f"{s['data_source']}: {s['rows']} rows, {s.get('first_date')} "
                             f"to {s.get('last_date')}" for s in sources)
            lines.append(f"- {part}: {found['rows']} rows from {each}")
        else:
            lines.append(f"- {part}: {found['rows']} rows from {found['data_source']}")
    lines += ["", "Measures:"]
    lines += [f"- {name}: {measure['value']} ({measure['description']})"
              if measure.get("description") else f"- {name}: {measure['value']}"
              for name, measure in summary["measures"].items()]
    recorded = list(discrepancies)
    if recorded:
        lines += ["", "Discrepancies (the measured value is the one used):"]
        lines += [f"- {d['measure']}: you said {d['statement']!r}; measured {d['measured']}; "
                  f"{d['status']}" + (f": {d['resolution']}" if d.get("resolution") else "")
                  for d in recorded]
    return "\n".join(lines)


def discrepancy(entry: dict[str, Any]) -> str:
    return (f"Inventory Lens: confirm how you resolved Discrepancy {entry['id']}.\n\n"
            f"- {entry['measure']}: you said {entry['statement']!r}\n"
            f"- Measured: {entry['measured']}. The measured value is the one used, whatever "
            "is resolved here.\n\n"
            "Below is your resolution as the consultant wrote it: what you checked and what "
            "you concluded. Correct it in your own words if needed.")


def criticality_rules(answer: str, rules: Iterable[dict[str, Any]]) -> str:
    lines = ["Inventory Lens: confirm these Criticality Rules, recorded as your answer on "
             "Client service commitments. Each gives a VED class (V Vital, E Essential, "
             "D Desirable) to every Item matching its condition.", ""]
    for number, rule in enumerate(rules, 1):
        condition = " and ".join(f"{field} is {value}"
                                 for field, value in rule["condition"].items())
        lines.append(f"{number}. Every Item whose {condition}: {rule['ved_class']}. "
                     f"Commitment: {rule['commitment']} (matches {rule['items']} Items)")
    lines += ["", f"Your answer as the consultant summarized it: {answer}"]
    return "\n".join(lines)


def ved_classes(rows: Iterable[dict[str, Any]]) -> str:
    lines = ["Inventory Lens: confirm these VED classes (V Vital, E Essential, D Desirable). "
             "Each becomes the Item's confirmed class.", ""]
    for row in rows:
        described = ", ".join(str(part) for part in (row.get("description"),
                                                     row.get("category")) if part)
        line = f"- {row['client']} {row['item_code']}"
        if described:
            line += f" ({described})"
        line += f": {row['ved_class']}"
        if row.get("proposed") and row["proposed"] != row["ved_class"]:
            line += f" (proposed {row['proposed']})"
        elif row.get("rule"):
            line += f" (Criticality Rule {row['rule']} gives {row['rule_class']})"
        lines.append(line)
    return "\n".join(lines)


def inferred_topic(topic: str, asks: str, reason: str, measures: dict[str, Any]) -> str:
    lines = [f"Inventory Lens: confirm that the Interview Topic {topic} ({asks}) is answered "
             "by your data, so you are not asked about it.", "",
             f"What was inferred, as the consultant wrote it: {reason}"]
    if measures:
        lines += ["", "What the engine measured:"]
        lines += [f"- {name}: {value}" for name, value in measures.items()]
    return "\n".join(lines)


def segmentation_plan(root: str, plan: dict[str, Any]) -> str:
    lines = [f"Inventory Lens: confirm this Segmentation Plan for the Workspace at {root} "
             f"(Defaults version {plan['defaults_version']}). No Segmentation Run happens "
             "until you ask for one.", "", "Choices:"]
    lines += [f"- {name}: {_value(choice['value'])}" for name, choice in plan["choices"].items()]
    lines += ["", "Methods:"]
    for name, method in plan["methods"].items():
        if method["included"]:
            line = f"- {name}: included ({method.get('verdict')})"
            if method.get("override"):
                line += ", under your Override (below)"
            lines.append(line)
            lines += [f"  - {parameter}: {_value(entry['value'])}"
                      for parameter, entry in (method.get("parameters") or {}).items()]
        else:
            lines.append(f"- {name}: left out by {method.get('left_out_by')} "
                         f"({method.get('verdict')})")
    overrides = [(name, method["override"]) for name, method in plan["methods"].items()
                 if method["included"] and isinstance(method.get("override"), dict)]
    if overrides:
        lines += ["", "Overrides: methods included although they are Infeasible:"]
        lines += [f"- {name}: Infeasible because {override.get('verdict_reason')} Your "
                  f"reason for including it: {override.get('reason')}"
                  for name, override in overrides]
    lines += ["", "Data Treatments:"]
    lines += [f"- {name}: {_value(entry['value'])}"
              for name, entry in (plan.get("data_treatments") or {}).items()]
    lines += ["", "Lifecycle Classes:"]
    lines += [f"- {name}: {_value(entry['value'])}"
              for name, entry in (plan.get("lifecycle_classes") or {}).items()]
    return "\n".join(lines)


def segmentation_run(root: str, plan: dict[str, Any], language: str) -> str:
    included = [name for name, method in plan["methods"].items() if method["included"]]
    combined = plan["choices"].get("combined_segmentations", {}).get("value") or []
    lines = [f"Inventory Lens: run a Segmentation Run now, for the Workspace at {root}, with "
             f"the Segmentation Plan you confirmed at {plan.get('confirmed_at')}.", "",
             f"- Plan status: {plan['status']}",
             f"- Segmentation Level: {_value(plan['choices']['segmentation_level']['value'])}",
             f"- Methods: {', '.join(included) or 'none'}",
             f"- Combined Segmentations: {', '.join(combined) or 'none'}",
             f"- classes.xlsx in {language}"]
    overridden = [name for name, method in plan["methods"].items()
                  if method["included"] and method.get("override")]
    if overridden:
        lines.append(f"- Run under your Override of an Infeasible verdict: "
                     f"{', '.join(overridden)}")
    lines += ["",
             "It writes a new run folder under runs/; earlier runs are kept."]
    return "\n".join(lines)


def data_update(root: str, measured: dict[str, Any], how: str, name: str | None,
                overlapping_days: str | None) -> str:
    source = measured["data_source"]
    current, new = measured["current"], measured["new"]
    if how == "append":
        appending = measured["if_appended"]
        lines = [f"Inventory Lens: confirm this Data Update of the Workspace at {root}: add "
                 f"{new['path']} ({new['rows']} rows) as the new Data Source {name}, beside "
                 f"{', '.join(appending['data_sources'])}. The files stay as they are.", ""]
        for part, found in appending["parts"].items():
            for each in found["current"]:
                lines.append(f"- {part}: {each['data_source']} covers {each['first']} to "
                             f"{each['last']}")
            lines.append(f"- {part}: the new file covers {found['new']['first']} to "
                         f"{found['new']['last']}")
            overlap = found.get("overlap") or {}
            if overlap.get("days"):
                lines.append(
                    f"- They share {overlap['days']} days. For those days the newer file is "
                    f"kept ({overlap['new_rows']} rows) and {overlap['rows_left_out']} rows of "
                    f"the others are left out ({overlap['identical_rows']} rows look "
                    "identical)." if overlapping_days else
                    f"- They share {overlap['days']} days.")
    else:
        lines = [f"Inventory Lens: confirm this Data Update of the Workspace at {root}: "
                 f"replace the Data Source {source} with a new file. The earlier file is left "
                 "as it is.", "",
                 f"- Now: {current['path']} ({current['rows']} rows)",
                 f"- New: {new['path']} ({new['rows']} rows)"]
    lines.append("")
    columns = measured["columns"]
    lines.append("- Columns: the same" if columns["same"] else
                 f"- Columns only in the current file: {columns['only_in_current'] or 'none'}; "
                 f"only in the new file: {columns['only_in_new'] or 'none'}")
    for part, found in measured["parts"].items():
        for kind in ("clients", "items", "locations"):
            counted = found.get(kind)
            if counted:
                lines.append(f"- {part}, {kind}: {counted['current']} now, {counted['new']} "
                             f"in the new file, {counted['in_both']} in both")
        dates = found.get("dates")
        if dates and how != "append":
            lines.append(f"- {part}, dates: now {dates['current']['first']} to "
                         f"{dates['current']['last']}, new {dates['new']['first']} to "
                         f"{dates['new']['last']} ({dates['relation']})")
            left_out = dates.get("left_out_if_replaced") or []
            if left_out:
                ranges = ", ".join(f"{r['first']} to {r['last']}" for r in left_out)
                lines.append(f"- Replacing it leaves out the days {ranges}")
    lines += ["", "What you confirmed about the data is done again from the new files; your "
              "Interview answers, Criticality Rules and Segmentation Runs are kept."]
    return "\n".join(lines)


def weekly_check(root: str, setting: dict[str, Any], earlier: dict[str, Any] | None) -> str:
    lines = [f"Inventory Lens: set the Weekly Check for the Workspace at {root}.", "",
             f"- Export Folder: {setting['export_folder']}",
             f"- When: every {setting['day'].capitalize()} at {setting['time']}, this "
             "computer's time, or at its next start if it is off then",
             f"- Windows Task Scheduler task: {setting['scheduled_task']}, running "
             f"{subprocess.list2cmdline(setting['command'])}", "",
             "Each week it looks in the Export Folder for files it has not seen, measures "
             "them against this Workspace's Data Sources as a Data Update, and shows you a "
             "notification when something is waiting. It changes nothing in the Workspace: "
             "the measurements wait for your Confirmation, the next time you open it."]
    if earlier is not None:
        lines += ["", f"It replaces the Weekly Check set at {earlier.get('confirmed_at')}: "
                  f"every {str(earlier['day']).capitalize()} at {earlier['time']}, with the "
                  f"Export Folder {earlier['export_folder']}."]
    return "\n".join(lines)


def weekly_check_removal(root: str, setting: dict[str, Any]) -> str:
    return "\n".join([
        f"Inventory Lens: remove the Weekly Check of the Workspace at {root}.", "",
        f"- Export Folder: {setting['export_folder']}",
        f"- When: every {str(setting['day']).capitalize()} at {setting['time']}",
        f"- Windows Task Scheduler task {setting['scheduled_task']} is deleted", "",
        "Files in the Export Folder are no longer looked at. Measurements already waiting "
        "for your Confirmation stay."])


def _value(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key} {_value(item)}" for key, item in value.items())
    if isinstance(value, list):
        return ", ".join(_value(item) for item in value) or "none"
    return str(value)
