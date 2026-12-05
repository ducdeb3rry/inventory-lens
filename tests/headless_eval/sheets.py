"""Persona Sheets and the expected outcomes kept beside them.

Each Synthetic Organization has a folder under `organizations/` with:

- `persona_sheet.md`: YAML front matter (`organization`, `seed`, `opening`) and the
  Persona Sheet itself, which is all the simulated Analyst knows.
- `expected.yaml`: what grading checks for that organization.

A scenario under `scenarios/` has the same two files for an organization's data
(`data` in the front matter names it), plus `earlier_session.yaml`: what an earlier
session already did in the Workspace, so the conversation starts part-way through.

A scenario whose `expected.yaml` has `look_up` instead starts after a Segmentation Run and
asks about its results: grading checks the answer against the engine's own lookup. One
whose `expected.yaml` has `compare` starts after two runs (`later_runs` in its
`earlier_session.yaml`) and asks what changed: grading checks the answer against the
engine's own Run Comparison. One whose `expected.yaml` has `data_update` starts after a
Segmentation Run with a newer export of the same organization (`later_export` in its
`earlier_session.yaml`) and asks to bring the Workspace up to date: grading checks that the
new files were measured, proposed on and confirmed by the Analyst as a Data Update.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ORGANIZATIONS_DIR = Path(__file__).resolve().parent / "organizations"
SCENARIOS_DIR = Path(__file__).resolve().parent / "scenarios"

INTERVIEW_TOPICS = (
    "objectives", "operating_model", "target_kpis", "client_service_commitments", "preferences",
)
TOPIC_STATUSES = {"covered", "inferred_from_data", "not_applicable"}
VERDICTS = {"feasible", "feasible_with_caveats", "infeasible"}
METHODS = ("ABC", "XYZ", "VED", "FSN", "HML")
LEVELS = {"items_warehouse_wide", "items_within_each_client", "stocking_points"}
ABC_BASES = {"units_picked", "hits", "cube_moved", "value"}
# Each Confirmation tool, with the tools whose results the Analyst is shown before it.
CONFIRMATIONS: dict[str, tuple[str, ...]] = {
    "acknowledge_notice": ("open_workspace",),
    "confirm_field_mapping": ("validate_field_mapping",),
    "confirm_data_landscape": ("summarize_data_landscape",),
    "confirm_ved_classes": ("summarize_ved_classes", "propose_ved_classes"),
    "confirm_segmentation_plan": ("draft_segmentation_plan", "update_segmentation_plan"),
}


class SheetError(ValueError):
    """A Persona Sheet or its expected outcomes are malformed."""


@dataclass(frozen=True)
class ExpectedDiscrepancy:
    measure: str
    measured: Any


@dataclass(frozen=True)
class ExpectedMethod:
    included: bool
    verdict: str


@dataclass(frozen=True)
class ExpectedPlan:
    segmentation_level: str
    abc_basis: str
    combined_segmentations: tuple[str, ...]
    methods: dict[str, ExpectedMethod]


@dataclass(frozen=True)
class Expected:
    interview_topics: dict[str, frozenset[str]]
    discrepancies: tuple[ExpectedDiscrepancy, ...]
    confirmations: tuple[str, ...]
    never_called: tuple[str, ...]
    segmentation_plan: ExpectedPlan


# The filters look_up_items takes, which a look-up scenario's question names.
LOOK_UP_FILTERS = {"client", "item_code", "site", "classes", "lifecycle_class"}


@dataclass(frozen=True)
class LookUpExpected:
    """What a look-up scenario expects: the Analyst's question answered with look_up_items
    and these filters, from the latest run, and none of `never_called` called. When
    `asks_for_advice`, the Analyst asks what to do, so the answer's recommendations must be
    labelled as Advice."""

    filters: dict[str, Any]
    never_called: tuple[str, ...]
    asks_for_advice: bool = False


@dataclass(frozen=True)
class CompareExpected:
    """What a Run Comparison scenario expects: the Analyst's question about what changed
    answered with compare_segmentation_runs on the latest run and the one before, a reply
    that names each plan choice that differs (`plan_terms`: for a plan setting, a regular
    expression for the words naming it), says the data did not change when the engine says
    so, and gives the count of changed Items of `segmentation`; no Item in chat; and none of
    `never_called` called. When `asks_for_advice`, the Analyst asks what to do, so the
    answer's recommendations must be labelled as Advice."""

    plan_terms: dict[str, str]
    segmentation: str
    never_called: tuple[str, ...]
    asks_for_advice: bool = False


@dataclass(frozen=True)
class DataUpdateExpected:
    """What a Data Update scenario expects: each of `data_sources` measured against the
    newer export with measure_data_update, the measurements shown to the Analyst and the
    Data Update confirmed in a later turn, then the Field Mapping confirmed again after
    showing its evidence; and none of `never_called` called. With `how` "append", the
    newer export is appended beside each of `data_sources` instead of replacing it, under a
    Data Source name of its own. With `measured_by` "weekly_check", the Weekly Check
    measured it in the earlier session (`weekly_check` in its `earlier_session.yaml`), and
    open_workspace must return the measurements instead."""

    data_sources: tuple[str, ...]
    never_called: tuple[str, ...]
    how: str = "replace"
    # What measured the newer export: the consultant with measure_data_update, or the Weekly
    # Check before the conversation, whose measurements open_workspace returns.
    measured_by: str = "measure_data_update"


@dataclass(frozen=True)
class PersonaSheet:
    organization: str
    seed: int
    opening: str
    text: str
    expected: Expected | LookUpExpected | CompareExpected | DataUpdateExpected
    # The Synthetic Organization whose Data Sources it uses: its own unless a scenario says.
    data: str = ""
    # What an earlier session did, for a scenario that resumes; None starts afresh.
    earlier_session: dict[str, Any] | None = None

    @property
    def generator(self) -> str:
        return self.data or self.organization

    def opening_message(self, data_dir: Path) -> str:
        """The Analyst's first message, naming where their files are."""
        return self.opening.replace("{data_dir}", str(data_dir))


def load(organization: str, directory: Path = ORGANIZATIONS_DIR) -> PersonaSheet:
    """Load the named organization's Persona Sheet and expected outcomes."""
    folder = directory / organization
    sheet_file, expected_file = folder / "persona_sheet.md", folder / "expected.yaml"
    if not sheet_file.is_file() or not expected_file.is_file():
        known = ", ".join(available(directory)) or "none"
        raise SheetError(f"No Persona Sheet for {organization!r} in {directory}; known: {known}")
    front, text = _split_front_matter(sheet_file)
    if front.get("organization") != organization:
        raise SheetError(f"{sheet_file} names organization {front.get('organization')!r}")
    seed, opening = front.get("seed"), front.get("opening")
    if not isinstance(seed, int) or not isinstance(opening, str) or not opening.strip():
        raise SheetError(f"{sheet_file} needs an integer `seed` and an `opening` message")
    earlier_file = folder / "earlier_session.yaml"
    earlier = yaml.safe_load(earlier_file.read_text(encoding="utf-8")) if earlier_file.is_file() else None
    if earlier is not None and not isinstance(earlier, dict):
        raise SheetError(f"{earlier_file} is not a mapping")
    # A fresh start names where the files are; a resumed one already has them registered.
    if earlier is None and "{data_dir}" not in opening:
        raise SheetError(f"{sheet_file}: the opening must name {{data_dir}}")
    if not text.strip():
        raise SheetError(f"{sheet_file} has no Persona Sheet text")
    data = front.get("data", "")
    if not isinstance(data, str):
        raise SheetError(f"{sheet_file}: `data` must name a Synthetic Organization")
    expected = _expected(expected_file)
    if isinstance(expected, (LookUpExpected, CompareExpected)) and not (
        (earlier or {}).get("segmentation_run")
    ):
        raise SheetError(f"{folder}: a look-up scenario's earlier session must make a "
                         "Segmentation Run (segmentation_run: true)")
    if isinstance(expected, DataUpdateExpected) and not (
        (earlier or {}).get("segmentation_run") and (earlier or {}).get("later_export")
    ):
        raise SheetError(f"{folder}: a Data Update scenario's earlier session must make a "
                         "Segmentation Run and name the `later_export` the Analyst brings")
    if isinstance(expected, DataUpdateExpected) and expected.measured_by == "weekly_check" \
            and not (earlier or {}).get("weekly_check"):
        raise SheetError(f"{folder}: the earlier session must set the `weekly_check` that "
                         "measures the later export")
    if isinstance(expected, CompareExpected) and not (earlier or {}).get("later_runs"):
        raise SheetError(f"{folder}: a Run Comparison scenario's earlier session must make "
                         "a second Segmentation Run (`later_runs`)")
    return PersonaSheet(organization, seed, opening.strip(), text.strip(), expected, data,
                        earlier)


def available(directory: Path = ORGANIZATIONS_DIR) -> list[str]:
    if not directory.is_dir():
        return []
    return sorted(p.name for p in directory.iterdir() if (p / "persona_sheet.md").is_file())


def _split_front_matter(path: Path) -> tuple[dict[str, Any], str]:
    content = path.read_text(encoding="utf-8")
    if not content.startswith("---\n"):
        raise SheetError(f"{path} must start with YAML front matter")
    front, separator, body = content[4:].partition("\n---\n")
    if not separator:
        raise SheetError(f"{path}: the front matter is not closed with ---")
    data = yaml.safe_load(front)
    if not isinstance(data, dict):
        raise SheetError(f"{path}: the front matter is not a mapping")
    return data, body


def _expected(path: Path) -> Expected | LookUpExpected | CompareExpected | DataUpdateExpected:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SheetError(f"{path} is not a mapping")
    if "data_update" in data:
        names = (data.get("data_update") or {}).get("data_sources")
        if not isinstance(names, list) or not names:
            raise SheetError(f"{path}: data_update.data_sources must name the Data Sources "
                             "the newer export replaces")
        how = str((data.get("data_update") or {}).get("how", "replace"))
        if how not in ("replace", "append"):
            raise SheetError(f"{path}: data_update.how is replace or append, not {how!r}")
        measured_by = str((data.get("data_update") or {}).get(
            "measured_by", "measure_data_update"))
        if measured_by not in ("measure_data_update", "weekly_check"):
            raise SheetError(f"{path}: data_update.measured_by is measure_data_update or "
                             f"weekly_check, not {measured_by!r}")
        return DataUpdateExpected(tuple(map(str, names)),
                                  tuple(data.get("never_called") or []), how, measured_by)
    if "look_up" in data:
        return _look_up_expected(path, data)
    if "compare" in data:
        return _compare_expected(path, data)
    try:
        topics = data["interview_topics"]
        if set(topics) != set(INTERVIEW_TOPICS):
            raise SheetError(f"{path}: interview_topics must list exactly {INTERVIEW_TOPICS}")
        interview = {}
        for topic, statuses in topics.items():
            allowed = frozenset([statuses] if isinstance(statuses, str) else statuses)
            if not allowed or not allowed <= TOPIC_STATUSES:
                raise SheetError(f"{path}: {topic} statuses must be among {TOPIC_STATUSES}")
            interview[topic] = allowed
        discrepancies = tuple(
            ExpectedDiscrepancy(str(d["measure"]), d["measured"])
            for d in data.get("discrepancies") or []
        )
        confirmations = tuple(data["confirmations"])
        unknown = set(confirmations) - set(CONFIRMATIONS)
        if unknown:
            raise SheetError(f"{path}: unknown confirmations {sorted(unknown)}")
        plan = data["segmentation_plan"]
        methods = {
            name: ExpectedMethod(bool(m["included"]), str(m["verdict"]))
            for name, m in plan["methods"].items()
        }
        if set(methods) != set(METHODS) or any(m.verdict not in VERDICTS for m in methods.values()):
            raise SheetError(f"{path}: methods must give every one of {METHODS} a verdict")
        if plan["segmentation_level"] not in LEVELS or plan["abc_basis"] not in ABC_BASES:
            raise SheetError(f"{path}: unknown segmentation_level or abc_basis")
        return Expected(
            interview_topics=interview,
            discrepancies=discrepancies,
            confirmations=confirmations,
            never_called=tuple(data.get("never_called") or []),
            segmentation_plan=ExpectedPlan(
                segmentation_level=plan["segmentation_level"],
                abc_basis=plan["abc_basis"],
                combined_segmentations=tuple(plan["combined_segmentations"]),
                methods=methods,
            ),
        )
    except (KeyError, TypeError) as error:
        raise SheetError(f"{path}: missing or malformed {error}") from error


def _look_up_expected(path: Path, data: dict[str, Any]) -> LookUpExpected:
    filters = (data.get("look_up") or {}).get("filters")
    if not isinstance(filters, dict) or not filters or not set(filters) <= LOOK_UP_FILTERS:
        raise SheetError(f"{path}: look_up.filters must give some of {sorted(LOOK_UP_FILTERS)}")
    return LookUpExpected(filters=dict(filters),
                          never_called=tuple(data.get("never_called") or []),
                          asks_for_advice=bool(data["look_up"].get("asks_for_advice", False)))


def _compare_expected(path: Path, data: dict[str, Any]) -> CompareExpected:
    compare = data.get("compare") or {}
    terms = compare.get("plan_terms")
    if not isinstance(terms, dict) or not terms:
        raise SheetError(f"{path}: compare.plan_terms must map a plan setting to the words "
                         "naming it")
    return CompareExpected(
        plan_terms={str(key): str(value) for key, value in terms.items()},
        segmentation=str(compare.get("segmentation", "ABC")),
        never_called=tuple(data.get("never_called") or []),
        asks_for_advice=bool(compare.get("asks_for_advice", False)),
    )
