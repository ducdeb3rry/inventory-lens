"""A kept Segmentation Run's results, read back from its folder: the Items or Stocking
Points of its classes file looked up by Client, item code, Site, class and Lifecycle
Class, a page at a time.

Nothing here classes anything again: every value comes from the files the run wrote.
A Run Comparison can read each run's classes through `ClassesFile` the same way.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from inventory_lens import data_issues, levels, plans
from inventory_lens.errors import EngineError
from inventory_lens.methods import REGISTRY, combined_column
from inventory_lens.segmentation import cells_of

PAGE_SIZE = 50
LIFECYCLE_CLASSES = (data_issues.NEW, data_issues.OBSOLETE)


def run_id(given: str) -> str:
    """A run number as its folder is named: "2" and "0002" both name run 0002."""
    text = str(given).strip()
    return f"{int(text):04d}" if text.isdigit() else text


@dataclass(frozen=True)
class ClassesFile:
    """A run's classes file with the plan it ran: one row per Item, or per Stocking
    Point, as the run wrote it."""

    plan: dict[str, Any]
    header: list[str]
    rows: list[list[str]]

    @property
    def level(self) -> levels.Level:
        return levels.LEVELS[self.plan["choices"]["segmentation_level"]["value"]]

    def segmentations(self) -> dict[str, tuple[str, tuple[str, ...]]]:
        """Each method the run applied and each Combined Segmentation it produced, in
        order, with its column in the classes file and its classes."""
        found: dict[str, tuple[str, tuple[str, ...]]] = {}
        for name, entry in self.plan["methods"].items():
            if entry["included"]:
                method = REGISTRY[name]
                found[name] = (method.class_column, method.classes)
        for name in self.plan["choices"][plans.COMBINED]["value"]:
            found[name] = (combined_column(name), cells_of(name))
        return found

    def look_up(
        self, *, client: str | None = None, item_code: str | None = None,
        site: str | None = None, classes: dict[str, str] | None = None,
        lifecycle_class: str | None = None, page: int = 1,
    ) -> dict[str, Any]:
        """One page of the rows matching every filter given, in the classes file's order,
        with the filters as applied, the total and the next page (None on the last)."""
        level = self.level
        unit = "stocking_points" if level.stocking_points else "items"
        wanted: dict[str, str] = {}
        filters: dict[str, Any] = {}
        for column, value in (("client", client), ("item_code", item_code)):
            if value is not None:
                wanted[column] = filters[column] = str(value).strip()
        if site is not None:
            if "site" not in self.header:
                raise EngineError(
                    f"This Segmentation Run classes Items ({level.name}), not Stocking "
                    "Points, so its Items have no Site. Only a run at the stocking_points "
                    "Segmentation Level can be looked up by Site."
                )
            wanted["site"] = filters["site"] = str(site).strip()
        if classes:
            chosen = self._classes(classes)
            wanted.update({column: class_ for _, column, class_ in chosen})
            filters["classes"] = {name: class_ for name, _, class_ in chosen}
        if lifecycle_class is not None:
            wanted["lifecycle_class"] = filters["lifecycle_class"] = _lifecycle(lifecycle_class)
        positions = {column: self.header.index(column) for column in wanted}
        matching = [
            row for row in self.rows
            if all(row[positions[column]] == value for column, value in wanted.items())
        ]
        pages = math.ceil(len(matching) / PAGE_SIZE)
        if page < 1 or (page > pages and not (page == 1 and pages == 0)):
            raise EngineError(
                f"There is no page {page}: the {len(matching):,} "
                f"{unit.replace('_', ' ')} found come in {pages} pages of {PAGE_SIZE}."
            )
        start = (page - 1) * PAGE_SIZE
        return {
            "filters": filters,
            "total": len(matching),
            "page": page,
            "pages": pages,
            "page_size": PAGE_SIZE,
            "next_page": page + 1 if page < pages else None,
            unit: [self._row(row) for row in matching[start:start + PAGE_SIZE]],
        }

    def _classes(self, classes: dict[str, str]) -> list[tuple[str, str, str]]:
        """Each segmentation filtered on, with its column and the class wanted, checked
        against what the run has."""
        known = self.segmentations()
        by_name = {name.upper(): name for name in known}
        chosen = []
        for given, wanted in classes.items():
            name = by_name.get(str(given).strip().upper())
            if name is None:
                raise EngineError(
                    f"This Segmentation Run has no {str(given)!r}. It applied: "
                    f"{', '.join(known)}."
                )
            column, names = known[name]
            class_ = str(wanted).strip().upper()
            if class_ not in names:
                raise EngineError(
                    f"{name} has no class {str(wanted)!r} in this Segmentation Run. Its "
                    f"classes: {', '.join(names)}."
                )
            chosen.append((name, column, class_))
        return chosen

    def _row(self, row: list[str]) -> dict[str, Any]:
        """A row with each empty cell as None and each number a method wrote as a
        number; what identifies the row and every class stay text."""
        text = {*self.level.keys, "lifecycle_class"}
        return {
            column: None if value == "" else (
                value if column in text or column.endswith("_class") else _number(value)
            )
            for column, value in zip(self.header, row)
        }


def _lifecycle(given: str) -> str:
    for name in LIFECYCLE_CLASSES:
        if str(given).strip().lower() == name.lower():
            return name
    raise EngineError(
        f"There is no Lifecycle Class {str(given)!r}. The Lifecycle Classes are: "
        f"{', '.join(LIFECYCLE_CLASSES)}."
    )


def _number(value: str) -> Any:
    try:
        number = Decimal(value)
    except InvalidOperation:
        return value
    return int(number) if number == number.to_integral_value() else float(number)


def advice(stored: dict[str, Any]) -> dict[str, Any]:
    """The Advice recorded on a run, by segmentation and class: its text and when it was
    recorded."""
    return {
        segmentation: {
            class_: {"advice": entry["advice"], "recorded_at": entry["recorded_at"]}
            for class_, entry in classes.items()
        }
        for segmentation, classes in stored.items()
    }

