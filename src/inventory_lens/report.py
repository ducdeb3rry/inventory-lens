"""The Report renderer: the Discovery Report, in English Markdown.

The deterministic sections are rendered by the engine from Workspace state and from what
the data measures through the confirmed Field Mapping, so rendering again from the same
Workspace gives the same sections. Narrative written by the LLM is stored separately in
the Workspace and rendered only in its own sections, each labelled as written by the LLM.

Feasibility Verdicts and recommendations are listed from whatever the Method Registry
holds: no Segmentation Method is named here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from inventory_lens import defaults, plans, segmentation
from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.criticality import Criticality
from inventory_lens.errors import EngineError, required_text
from inventory_lens.methods import CAVEAT, MET, REGISTRY, UNMET
from inventory_lens.workspace import Workspace

DETERMINISTIC, NARRATIVE = "deterministic", "narrative"

TITLE = "# Discovery Report"
INTRODUCTION = (
    "Inventory Lens writes every section of this report except those headed "
    "\"Narrative\". Its sections are computed by its engine from the Data Sources and the "
    "Workspace, never from what the Analyst stated: rendering the report again from the "
    "same Workspace gives the same sections. Sections headed \"Narrative\" are written by "
    "the LLM to explain them."
)

# The narrative section with no deterministic section of its own: it comes first and
# comments on the whole report.
OVERVIEW = "overview"


class ReportError(EngineError):
    """A Discovery Report request the engine cannot satisfy."""


# --- typed readers of the Workspace records the report is rendered from ----------------

@dataclass(frozen=True)
class Discrepancy:
    """One Discrepancy as the Interview record keeps it."""

    id: int
    measure: str
    statement: str
    measured: Any
    status: str
    resolution: str | None
    recorded_at: str
    resolved_at: str | None

    @classmethod
    def read(cls, entry: dict[str, Any]) -> Discrepancy:
        return cls(
            id=int(entry["id"]),
            measure=str(entry["measure"]),
            statement=str(entry["statement"]),
            measured=entry["measured"],
            status=str(entry["status"]),
            resolution=entry.get("resolution"),
            recorded_at=str(entry["recorded_at"]),
            resolved_at=entry.get("resolved_at"),
        )


def discrepancies(interview: dict[str, Any]) -> list[Discrepancy]:
    """Every Discrepancy in the Interview record, in the order they were recorded."""
    return [Discrepancy.read(entry) for entry in interview.get("discrepancies", [])]


@dataclass(frozen=True)
class Part:
    """One mapped part of the Canonical Model in the Data Landscape Summary."""

    part: str
    data_source: str
    rows: int
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Measure:
    name: str
    value: Any
    description: str


@dataclass(frozen=True)
class LandscapeConfirmation:
    """The Data Landscape Summary the Analyst confirmed, with what it was measured from."""

    confirmed_at: str
    parts: tuple[Part, ...]
    measures: tuple[Measure, ...]
    field_mapping: str  # digest of the confirmed Field Mapping
    data_sources: dict[str, str]  # Data Source -> fingerprint

    @classmethod
    def read(cls, confirmation: dict[str, Any]) -> LandscapeConfirmation:
        return cls(
            confirmed_at=str(confirmation["confirmed_at"]),
            parts=tuple(
                Part(name, _named(part), int(part["rows"]),
                     tuple(str(field) for field in part["fields"]))
                for name, part in confirmation["parts"].items()
            ),
            measures=tuple(
                Measure(name, measure["value"], str(measure["description"]))
                for name, measure in confirmation["measures"].items()
            ),
            field_mapping=str(confirmation["field_mapping"]),
            data_sources={str(k): str(v) for k, v in confirmation["data_sources"].items()},
        )


def _named(part: dict[str, Any]) -> str:
    """A confirmed part's Data Source, or its appended Data Sources, each with the dates it
    covers."""
    if "data_sources" not in part:
        return str(part["data_source"])
    return ", ".join(
        f"{each['data_source']} ({each['first_date']} to {each['last_date']})"
        + (f", {each['rows_left_out']} rows left out for a newer file"
           if each["rows_left_out"] else "")
        for each in part["data_sources"])


@dataclass(frozen=True)
class Discovery:
    """Everything the deterministic sections are rendered from."""

    defaults_version: str
    field_mapping_confirmed_at: str
    confirmation: LandscapeConfirmation
    evidence: dict[str, Any]  # the confirmed Field Mapping's evidence
    discrepancies: list[Discrepancy]
    verdicts: list[dict[str, Any]]  # one Feasibility Verdict per registered method
    recommendations: dict[str, dict[str, Any]]  # method -> its entry in a drafted plan
    combined_segmentations: dict[str, Any]  # the drafted plan's choice of them


def discovery(workspace: Workspace, confirmed: ConfirmedMapping) -> Discovery:
    """What the report is rendered from: the Workspace's records, and fresh Feasibility
    Verdicts and recommendations from the data as measured through `confirmed`, with the
    current Defaults. The recommendations are the methods the Plan builder includes when
    it drafts a Segmentation Plan from this Discovery."""
    confirmation = workspace.landscape_confirmation()
    if confirmation is None:
        raise ReportError("The Data Landscape is not confirmed, so there is no report yet.")
    loaded = defaults.load()
    recorded = Criticality.read(workspace.interview())
    feasibility = segmentation.check_feasibility(confirmed, loaded, recorded)
    draft = plans.draft(
        loaded, feasibility, confirmed.fingerprints, confirmed.digest,
        segmentation.measure_landscape(confirmed, loaded),
    )
    return Discovery(
        defaults_version=str(feasibility["defaults_version"]),
        field_mapping_confirmed_at=str(workspace.data_landscape()["field_mapping"]["confirmed_at"]),
        confirmation=LandscapeConfirmation.read(confirmation),
        evidence=confirmed.evidence,
        discrepancies=discrepancies(workspace.interview()),
        verdicts=list(feasibility["verdicts"]),
        recommendations=dict(draft["methods"]),
        combined_segmentations=dict(draft["choices"][plans.COMBINED]),
    )


# --- sections --------------------------------------------------------------------------

@dataclass(frozen=True)
class Section:
    section: str
    title: str
    kind: str  # DETERMINISTIC or NARRATIVE
    markdown: str

    def as_dict(self) -> dict[str, str]:
        return {
            "section": self.section, "title": self.title, "kind": self.kind,
            "markdown": self.markdown,
        }


def deterministic_sections(discovered: Discovery) -> list[Section]:
    return [
        Section(name, title, DETERMINISTIC, f"## {title}\n\n{render(discovered).strip()}\n")
        for name, (title, render) in SECTIONS.items()
    ]


def _basis(discovered: Discovery) -> str:
    confirmation = discovered.confirmation
    lines = [
        f"- Defaults version: {discovered.defaults_version}",
        f"- Field Mapping confirmed at: {discovered.field_mapping_confirmed_at}",
        f"- Data Landscape confirmed at: {confirmation.confirmed_at}",
        "",
        "The Data Sources, as fingerprinted when the Data Landscape was confirmed:",
        "",
        *_table(("Data Source", "Fingerprint"),
                [(name, fingerprint) for name, fingerprint in confirmation.data_sources.items()]),
    ]
    return "\n".join(lines)


def _data_landscape(discovered: Discovery) -> str:
    confirmation = discovered.confirmation
    lines = [
        f"The Data Landscape Summary the Analyst confirmed at {confirmation.confirmed_at}, "
        "measured through the confirmed Field Mapping.",
        "",
        *_table(
            ("Part of the Canonical Model", "Data Source", "Rows", "Fields"),
            [(part.part, part.data_source, _value(part.rows), ", ".join(part.fields))
             for part in confirmation.parts],
        ),
        "",
        *_table(
            ("Measure", "Value", "What it means"),
            [(m.name, _value(m.value), m.description) for m in confirmation.measures],
        ),
    ]
    return "\n".join(lines)


def _data_quality(discovered: Discovery) -> str:
    evidence = discovered.evidence
    lines = ["As checked on the Data Sources when the Field Mapping was confirmed."]
    for part, found in evidence["parts"].items():
        lines += [
            "",
            f"### {part} (Data Source {found.get('data_source') or ', '.join(found['data_sources'])}, "
            f"{_value(found['rows'])} rows)",
            "",
            *_table(
                ("Field", "Column", "Missing", "Type conformance", "Dates read"),
                [(field, checked["column"], _percent(checked["missing_rate"]),
                  _percent(checked["type_conformance"]), _dates_read(checked))
                 for field, checked in found["fields"].items()],
            ),
        ]
        if "movement_types" in found:
            lines += ["", *_movement_types(found["movement_types"])]
    lines += ["", "### Items", "", *_items(evidence)]
    return "\n".join(lines)


def _dates_read(checked: dict[str, Any]) -> str:
    if "date_parse_rate" not in checked:
        return ""
    read = _percent(checked["date_parse_rate"])
    return f"{read} as {checked['date_format']}" if checked.get("date_format") else read


def _movement_types(found: dict[str, Any]) -> list[str]:
    lines = [
        f"{_percent(found['coverage'])} of the rows have a movement code mapped to a "
        "Movement Type.",
        "",
        *_table(
            ("Movement code", "Rows", "Movement Type"),
            [(code["code"], _value(code["rows"]), code["movement_type"] or "not mapped")
             for code in found["codes"]],
        ),
    ]
    if found.get("codes_not_shown"):
        lines += ["", f"{_value(found['codes_not_shown'])} more movement codes are not shown."]
    if found.get("unused"):
        lines += ["", f"Mapped codes that no row holds: {', '.join(found['unused'])}."]
    return lines


def _items(evidence: dict[str, Any]) -> list[str]:
    lines = []
    coverage = evidence.get("join_coverage")
    if coverage is None:
        lines.append(
            "- No Item Master is mapped, so no Item is checked against one."
        )
    else:
        for part, found in coverage.items():
            lines.append(
                f"- {part}: {_percent(found['row_coverage'])} of rows and "
                f"{_percent(found['item_coverage'])} of Items are found in the Item Master; "
                f"{_value(found['missing_items'])} Items are missing from it."
            )
    shared = evidence["shared_item_codes"]["count"]
    if shared:
        lines.append(
            f"- {_value(shared)} item codes are used by more than one Client. An Item is its "
            "Client together with its item code, so these stay separate Items."
        )
    else:
        lines.append("- No item code is used by more than one Client.")
    return lines


def _discrepancies(discovered: Discovery) -> str:
    if not discovered.discrepancies:
        return (
            "No Discrepancy was recorded: nothing the Analyst stated conflicted with a "
            "Measure."
        )
    lines = [
        "Where what the Analyst stated conflicted with a Measure, the measured value is the "
        "one used, whatever was stated.",
    ]
    for d in discovered.discrepancies:
        status = (
            f"Resolved at {d.resolved_at}" if d.status == "resolved" and d.resolved_at
            else d.status.capitalize()
        )
        lines += [
            "",
            f"### Discrepancy {d.id}: {d.measure}",
            "",
            f"- Stated: {_text(d.statement)}",
            f"- Measured: {_value(d.measured)}",
            f"- Recorded at: {d.recorded_at}",
            f"- Status: {status}",
            f"- Resolution: {_text(d.resolution) if d.resolution else 'none yet'}",
        ]
    return "\n".join(lines)


REQUIREMENT_STATUSES = {MET: "Met", CAVEAT: "Caveat", UNMET: "Not met"}


def _feasibility(discovered: Discovery) -> str:
    lines = [
        "Each Segmentation Method's Method Requirements, checked against the data as "
        "measured through the confirmed Field Mapping with the Defaults "
        f"{discovered.defaults_version}, never against what the Analyst stated.",
    ]
    for verdict in discovered.verdicts:
        name = verdict["method"]
        lines += ["", f"### {name}: {_verdict(verdict['verdict'])}"]
        method = REGISTRY.get(name)
        if method is not None:
            lines += ["", method.description]
        if verdict.get("reason"):
            lines += ["", f"Infeasible because: {_text(verdict['reason'])}"]
        if verdict.get("caveats"):
            lines += ["", "Caveats:", "", *(f"- {_text(c)}" for c in verdict["caveats"])]
        lines += [
            "",
            *_table(
                ("Method Requirement", "Status", "Detail"),
                [(r["description"], REQUIREMENT_STATUSES.get(r["status"], r["status"]),
                  r["detail"]) for r in verdict["requirements"]],
            ),
        ]
    return "\n".join(lines)


def _recommended_methods(discovered: Discovery) -> str:
    entries = discovered.recommendations.items()
    included = [(name, entry) for name, entry in entries if entry["included"]]
    left_out = [(name, entry) for name, entry in entries if not entry["included"]]
    lines = [
        "What Inventory Lens recommends from this Discovery: every Segmentation Method that "
        "is not Infeasible. The Segmentation Plan is drafted from this recommendation, and "
        "the Analyst may change it there.",
        "",
    ]
    if included:
        lines += ["Recommended:", "", *(_method(name, entry) for name, entry in included)]
    else:
        lines.append("No Segmentation Method is recommended: every one is Infeasible.")
    if left_out:
        lines += ["", "Not recommended:", "", *(_method(name, entry) for name, entry in left_out)]
    combined = discovered.combined_segmentations
    names = ", ".join(f"**{name}**" for name in combined["value"]) or "none"
    lines += [
        "", f"Combined Segmentations recommended: {names}. {_text(combined['reasoning'])}",
    ]
    return "\n".join(lines)


def _method(name: str, entry: dict[str, Any]) -> str:
    return f"- **{name}** ({_verdict(entry['verdict'])}): {_text(entry['reasoning'])}"


SECTIONS: dict[str, tuple[str, Callable[[Discovery], str]]] = {
    "basis": ("Basis of this report", _basis),
    "data_landscape": ("Data Landscape", _data_landscape),
    "data_quality": ("Data quality", _data_quality),
    "discrepancies": ("Discrepancies", _discrepancies),
    "feasibility": ("Feasibility Verdicts", _feasibility),
    "recommended_methods": ("Recommended Segmentation Methods", _recommended_methods),
}

NARRATIVE_SECTIONS = (OVERVIEW, *SECTIONS)


# --- narrative ---------------------------------------------------------------------------

def content_digest(content: str) -> str:
    """Identifies the deterministic content an LLM's text was written for."""
    return f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"


def _written_for(sections: list[Section], section: str) -> str:
    """Identifies the deterministic content a narrative on `section` comments on: that
    section, or the whole report for the overview."""
    return content_digest("\n".join(
        s.markdown for s in sections if section == OVERVIEW or s.section == section
    ))


def with_narrative(
    stored: dict[str, Any], sections: list[Section], section: str, narrative: str, at: str
) -> dict[str, Any]:
    """The stored narrative with `narrative` on `section`, replacing any there before, in
    report order."""
    if section not in NARRATIVE_SECTIONS:
        raise ReportError(
            f"There is no report section {section!r} for narrative. Sections: "
            f"{', '.join(NARRATIVE_SECTIONS)}."
        )
    text = required_text(narrative, "The narrative")
    updated = {**stored, section: {
        "narrative": text, "recorded_at": at, "written_for": _written_for(sections, section),
    }}
    return {name: updated[name] for name in NARRATIVE_SECTIONS if name in updated}


def _narrative(
    sections: list[Section], section: str, title: str, entry: dict[str, Any]
) -> Section:
    lines = [
        f"## Narrative: {title} (written by the LLM)",
        "",
        "> Written by the LLM to explain the report. It is not computed by the engine: "
        "where it disagrees with a section written by Inventory Lens, that section is right.",
    ]
    if entry.get("written_for") != _written_for(sections, section):
        what = "this report" if section == OVERVIEW else "the section above"
        lines.append(f"> It was written for an earlier version of {what} and may not match it.")
    lines += ["", str(entry["narrative"]).strip()]
    return Section(section, f"Narrative: {title}", NARRATIVE, "\n".join(lines) + "\n")


def render(sections: list[Section], narrative: dict[str, Any]) -> tuple[str, list[Section]]:
    """The report's Markdown, and its sections in order: the deterministic `sections`,
    each followed by the LLM's narrative on it, if any, and the overview first."""
    ordered: list[Section] = []
    if OVERVIEW in narrative:
        ordered.append(_narrative(sections, OVERVIEW, "Overview", narrative[OVERVIEW]))
    for section in sections:
        ordered.append(section)
        if section.section in narrative:
            ordered.append(
                _narrative(sections, section.section, section.title, narrative[section.section])
            )
    markdown = "\n".join([f"{TITLE}\n\n{INTRODUCTION}\n", *(s.markdown for s in ordered)])
    return markdown, ordered


# --- formatting --------------------------------------------------------------------------

def _verdict(verdict: str) -> str:
    return plans.VERDICTS.get(verdict, verdict)


def _value(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _percent(rate: float | None) -> str:
    """A rate as a percentage, without rounding a rate below 1 up to 100%."""
    if rate is None:
        return "no values"
    percent = (Decimal(str(rate)) * 100).normalize()
    return f"{percent:f}%"


def _text(value: Any) -> str:
    """Free text for a list item: kept on one item, whatever its line breaks."""
    return " ".join(str(value).split())


def _cell(value: Any) -> str:
    return _text(value).replace("|", "\\|")


def markdown_table(header: tuple[str, ...], rows: list[tuple[Any, ...]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
        *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows),
    ]


_table = markdown_table
