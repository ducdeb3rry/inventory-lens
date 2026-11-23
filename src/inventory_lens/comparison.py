"""Run Comparison: two kept Segmentation Runs compared, from each run's own files.

Nothing is classed again. For each method and Combined Segmentation both runs applied,
the Class Changes are counted in a from-to grid; Items in only one run are counted as new
or gone; and every plan choice that differs between the runs is named, so that a change
the plan caused is never presented as a change in the data. The Item list goes to a CSV
(and a workbook, see `comparison_workbook`), never into the result.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from inventory_lens import data_issues, levels, plans
from inventory_lens.results import ClassesFile

NO_CLASS = "no_class"
LIFECYCLE = "Lifecycle Class"
LIFECYCLE_COLUMN = "lifecycle_class"
CHANGED, NEW, GONE = "changed", "new", "gone"
# Plan settings that name a Data Treatment or Lifecycle Class choice.
SECTIONS = {"data_treatments": "data_treatment", "lifecycle_classes": "lifecycle_class"}


@dataclass(frozen=True)
class KeptRun:
    """A kept Segmentation Run: its number, its record from run.yaml (with the frozen
    plan as `plan`) and its classes file."""

    run: str
    record: dict[str, Any]
    classes: ClassesFile


@dataclass(frozen=True)
class Segmentation:
    """One method or Combined Segmentation compared: its column in the classes file, its
    classes and, for a Combined Segmentation, its name."""

    name: str
    column: str
    classes: tuple[str, ...]
    combined: str | None


@dataclass(frozen=True)
class Comparison:
    result: dict[str, Any]
    # The Item list: a header and rows as CSV text, empty when the runs cannot be compared.
    header: list[str]
    rows: list[list[str]]
    segmentations: list[Segmentation]
    bases: list[str]  # the ABC Basis of each run that applied ABC, for the Glossary Sheet


def load(workspace: Any, run_id: str) -> KeptRun:
    """Kept Segmentation Run `run_id` of `workspace` (a Workspace), read from its folder."""
    header, rows = workspace.classes(run_id)
    record = workspace.run(run_id)
    return KeptRun(run_id, record, ClassesFile(record["plan"], header, rows))


def compare(earlier: KeptRun, later: KeptRun) -> Comparison:
    """Compare `earlier` with the `later` run."""
    plan_changes = _plan_changes(earlier, later)
    data_changes = _data_changes(earlier, later)
    result: dict[str, Any] = {
        "earlier": earlier.run, "earlier_ran_at": earlier.record["ran_at"],
        "later": later.run, "later_ran_at": later.record["ran_at"],
        "reading": _reading(bool(plan_changes), bool(data_changes)),
        "plan_changes": plan_changes,
        "data_changes": data_changes,
    }
    before, after = earlier.classes, later.classes
    if before.level.keys != after.level.keys:
        result["comparable"] = False
        result["reason"] = _unmatchable(earlier, later)
        return Comparison(result, [], [], [], [])
    level = after.level
    shared = _shared(before, after)
    result["comparable"] = True
    result["segmentation_level"] = level.name
    result["earlier_segmentation_level"] = before.level.name

    keys = level.keys
    index_before = _index(before, keys)
    index_after = _index(after, keys)
    both = [key for key in index_after if key in index_before]
    result["items_in_both"] = len(both)
    result["items_new_in_later"] = len(index_after) - len(both)
    result["items_gone_from_earlier"] = len(index_before) - len(both)

    summaries: dict[str, Any] = {}
    for segmentation in shared:
        cells: Counter[tuple[str, str]] = Counter()
        for key in both:
            cells[(_class(before, index_before[key], segmentation.column),
                   _class(after, index_after[key], segmentation.column))] += 1
        order = [*segmentation.classes, NO_CLASS]
        grid = [
            {"from": start, "to": end, "items": cells[(start, end)]}
            for start in order for end in order if cells[(start, end)]
        ]
        changed = sum(count for (start, end), count in cells.items() if start != end)
        summaries[segmentation.name] = {
            "column": segmentation.column,
            "classes": list(segmentation.classes),
            "items_compared": len(both),
            "changed": changed,
            "unchanged": len(both) - changed,
            "grid": grid,
        }
    result["segmentations"] = summaries
    names = [segmentation.name for segmentation in shared]
    result["only_in_earlier"] = [n for n in before.segmentations() if n not in names]
    result["only_in_later"] = [n for n in after.segmentations() if n not in names]

    header = [*keys, "change", *(
        f"{segmentation.column}_{side}" for segmentation in shared for side in ("from", "to")
    )]
    rows = _changes(shared, keys, index_before, index_after, before, after)
    bases = [
        str(plans.parameters(run.classes.plan, "ABC")["abc.basis"]) for run in (earlier, later)
        if run.classes.plan["methods"].get("ABC", {}).get("included")
    ]
    return Comparison(levels.named(result, level), header, rows, shared, bases)


def _shared(before: ClassesFile, after: ClassesFile) -> list[Segmentation]:
    """The methods and Combined Segmentations both runs have, in the later run's order,
    then the Lifecycle Class."""
    earlier = before.segmentations()
    found = []
    for name, (column, classes) in after.segmentations().items():
        if name in earlier and column in before.header and column in after.header:
            combined = None if name in after.plan["methods"] else name
            found.append(Segmentation(name, column, classes, combined))
    found.append(Segmentation(
        LIFECYCLE, LIFECYCLE_COLUMN, (data_issues.NEW, data_issues.OBSOLETE), None
    ))
    return found


def _index(classes: ClassesFile, keys: tuple[str, ...]) -> dict[tuple[str, ...], list[str]]:
    """Each row of the classes file by what identifies it."""
    positions = [classes.header.index(key) for key in keys]
    return {tuple(row[position] for position in positions): row for row in classes.rows}


def _class(classes: ClassesFile, row: list[str], column: str) -> str:
    return row[classes.header.index(column)] or NO_CLASS


def _changes(
    shared: list[Segmentation], keys: tuple[str, ...],
    index_before: dict[tuple[str, ...], list[str]], index_after: dict[tuple[str, ...], list[str]],
    before: ClassesFile, after: ClassesFile,
) -> list[list[str]]:
    """The Item list: each Item whose class changed in a method, or that is new in or gone
    from the later run, with its classes in both runs (empty where it has none)."""

    def classes_in(file: ClassesFile, row: list[str] | None) -> list[str]:
        return [row[file.header.index(s.column)] if row else "" for s in shared]

    rows = []
    for key, row in index_after.items():
        start, end = classes_in(before, index_before.get(key)), classes_in(after, row)
        if key not in index_before:
            status = NEW
        elif start != end:
            status = CHANGED
        else:
            continue
        rows.append(_interleaved(key, status, start, end))
    for key, row in index_before.items():
        if key not in index_after:
            rows.append(_interleaved(
                key, GONE, classes_in(before, row), classes_in(after, None)
            ))
    return rows


def _interleaved(key: tuple[str, ...], status: str, start: list[str], end: list[str]) -> list[str]:
    return [*key, status, *(value for pair in zip(start, end) for value in pair)]


def _reading(plan: bool, data: bool) -> str:
    if plan and data:
        return "plan_and_data"
    return "plan_only" if plan else "data_only" if data else "identical"


def _data_changes(earlier: KeptRun, later: KeptRun) -> list[str]:
    """The Data Sources whose fingerprint differs between the runs, or that only one had."""
    before = earlier.record.get("data_sources", {})
    after = later.record.get("data_sources", {})
    return sorted(name for name in before.keys() | after.keys()
                  if before.get(name) != after.get(name))


def _plan_changes(earlier: KeptRun, later: KeptRun) -> list[dict[str, Any]]:
    """Each plan choice that differs between the two runs' frozen plans, with its value in
    each (None where a run has none): a choice, a Data Treatment, a Lifecycle Class choice,
    a method's inclusion, parameter or Override, or the version of the Defaults."""
    before, after = plans.summary(earlier.classes.plan), plans.summary(later.classes.plan)
    found: list[dict[str, Any]] = []

    def note(area: str, setting: str, start: Any, end: Any, method: str | None = None) -> None:
        if start != end:
            found.append({"area": area, "method": method, "setting": setting,
                          "earlier": start, "later": end})

    note("defaults", "defaults_version", earlier.record.get("defaults_version"),
         later.record.get("defaults_version"))
    for section, area in [("choices", "choice"), *SECTIONS.items()]:
        start, end = before.get(section, {}), after.get(section, {})
        for setting in [*end, *(key for key in start if key not in end)]:
            note(area, setting, start.get(setting), end.get(setting))
    for name in [*after["methods"], *(m for m in before["methods"] if m not in after["methods"])]:
        start, end = before["methods"].get(name, {}), after["methods"].get(name, {})
        note("method", "included", start.get("included"), end.get("included"), name)
        for setting in ("left_out_by", "override"):
            note("method", setting, start.get(setting), end.get(setting), name)
        both = start.get("parameters", {}), end.get("parameters", {})
        if start.get("included") and end.get("included"):
            for setting in [*both[1], *(key for key in both[0] if key not in both[1])]:
                note("method", setting, both[0].get(setting), both[1].get(setting), name)
    return found


def _unmatchable(earlier: KeptRun, later: KeptRun) -> str:
    def what(run: KeptRun) -> str:
        unit = "Stocking Points" if run.classes.level.stocking_points else "Items"
        return f"run {run.run} classes {unit} ({run.classes.level.name})"

    return (
        f"The two Segmentation Runs cannot be compared: {what(earlier)} and {what(later)}. "
        "An Item is one row and a Stocking Point is one row per Site, so a row of one run "
        "has no matching row in the other. Run both at the same Segmentation Level to "
        "compare them."
    )
