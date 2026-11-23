"""classes.xlsx in the Analyst's Output Language: the classes sheet and its Glossary Sheet.

The workbook is made from what a Segmentation Run kept (classes.csv and the frozen plan),
never from the run in memory, so a past run can be written again in another language and
come out as it would have in that language the first time.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from inventory_lens import data_issues, excel, glossary, output_text, plans
from inventory_lens.methods import REGISTRY, combined_column, combined_methods

PERCENT_FORMAT = "0.0%"
MONEY_FORMAT = "#,##0.00"

# What classes.csv columns hold, as numbers; every other column is text.
PERCENTAGES = ("share", "cumulative_share", "fsn_frequency", "hml_share_priced_above")
WHOLE_NUMBERS = ("abc_rank", "units_picked", "hits", "fsn_weeks_picked", "ved_rule")
DECIMALS = {"cube": None, "cube_moved": None, "unit_price": MONEY_FORMAT, "value": MONEY_FORMAT,
            "xyz_mean_units_picked": MONEY_FORMAT, "xyz_cv": MONEY_FORMAT,
            "hml_unit_price": MONEY_FORMAT}
LIFECYCLE = "lifecycle_class"
# The columns whose values are words that have text of their own.
WORDS = ("ved_source",)


def sheets(
    language: str, header: Sequence[str], rows: Sequence[Sequence[str]], plan: dict[str, Any]
) -> list[excel.Sheet]:
    """The classes sheet and the Glossary Sheet for the rows of a classes.csv, as text, and
    the plan the run was made with."""
    combined = {
        combined_column(name): name for name in plan["choices"]["combined_segmentations"]["value"]
    }
    classes = [Column(name, language, combined.get(name)) for name in header]
    shown = [[column.cell(value, language) for column, value in zip(classes, row)] for row in rows]
    formats = {index: column.format for index, column in enumerate(classes) if column.format}
    classes_sheet = excel.Sheet(
        output_text.text(language, "sheet.classes"), [c.header for c in classes], shown,
        formats, [c.width for c in classes],
    )
    terms = [column.term for column in classes if column.term is not None]
    for index, column in enumerate(classes):
        terms += column.class_terms({row[index] for row in rows if row[index]})
    if "abc_rank" in header and "ABC" in plan["methods"] and plan["methods"]["ABC"]["included"]:
        terms.append(basis_term(language, str(plans.parameters(plan, "ABC")["abc.basis"])))
    return [classes_sheet, glossary.sheet(language, terms)]


def basis_term(language: str, basis: str) -> glossary.Term:
    name = output_text.text(language, f"basis.{basis}")
    return glossary.Term(
        glossary.BASIS, output_text.text(language, "basis.term", name=name),
        output_text.text(language, f"basis.{basis}.meaning"),
    )


class Column:
    """One column of classes.csv: how it is shown, and its terms for the Glossary Sheet."""

    def __init__(self, name: str, language: str, combined: str | None) -> None:
        self.name, self.language, self.combined = name, language, combined
        self.header, self.term = self._header_and_term()
        self.format = (
            PERCENT_FORMAT if name in PERCENTAGES else DECIMALS.get(name)
        )
        self.width = max(12, min(40, len(self.header) + 4))

    def _header_and_term(self) -> tuple[str, glossary.Term | None]:
        language = self.language
        if self.combined is not None:
            header = output_text.text(language, "combined.column", name=self.combined)
            meaning = output_text.text(language, "combined.column.meaning", name=self.combined)
            return header, glossary.Term(glossary.COLUMN, header, meaning)
        if f"column.{self.name}" not in output_text.TEXTS[language]:
            return self.name, None
        header = output_text.text(language, f"column.{self.name}")
        return header, glossary.column(language, self.name, header)

    def cell(self, value: str, language: str) -> Any:
        """`value`, the CSV text of one cell, as it is shown."""
        if value == "":
            return None
        if self.name in PERCENTAGES or self.name in DECIMALS:
            return float(value)
        if self.name in WHOLE_NUMBERS:
            return int(value) if value.lstrip("-").isdigit() else float(value)
        if self.name in WORDS:
            key = f"value.{self.name}.{value}"
            return output_text.text(language, key) if key in output_text.TEXTS[language] else value
        return value

    def class_terms(self, present: set[str]) -> list[glossary.Term]:
        """The Glossary Sheet's terms for the class values `present` in this column, if it
        is a class column: each class of a method or Lifecycle Class, in the method's order,
        or each cell of a Combined Segmentation, explained from its parts."""
        language = self.language
        if self.combined is not None:
            methods = combined_methods(self.combined)
            separator = output_text.text(language, "combined.separator")
            return [
                glossary.Term(glossary.CLASS, cell, separator.join(
                    output_text.text(language, "combined.part", **{"class": letter, "method": m})
                    for letter, m in zip(cell, methods)
                ))
                for cell in sorted(present)
            ]
        order: tuple[str, ...]
        if self.name == LIFECYCLE:
            method, order = "Lifecycle", (data_issues.NEW, data_issues.OBSOLETE)
        elif self.name.endswith("_class") and self.name.removesuffix("_class").upper() in REGISTRY:
            method = self.name.removesuffix("_class").upper()
            order = REGISTRY[method].classes
        else:
            return []
        return [
            glossary.Term(
                glossary.CLASS, output_text.text(language, f"class.{method}.{value}"),
                output_text.text(language, f"class.{method}.{value}.meaning"),
            )
            for value in order if value in present
        ]
