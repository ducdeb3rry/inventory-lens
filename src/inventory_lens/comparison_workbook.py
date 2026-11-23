"""class_changes.xlsx in the Analyst's Output Language: the Item list of a Run Comparison
and its Glossary Sheet, made from the same rows as class_changes.csv."""

from __future__ import annotations

from inventory_lens import excel, glossary, output_text
from inventory_lens.classes_workbook import Column, basis_term
from inventory_lens.comparison import CHANGED, GONE, NEW, Comparison

CHANGES = "change"


def sheets(language: str, comparison: Comparison) -> list[excel.Sheet]:
    """The Class changes sheet and the Glossary Sheet for a comparison whose runs could be
    compared."""
    earlier, later = comparison.result["earlier"], comparison.result["later"]
    keys = comparison.header[:comparison.header.index(CHANGES)]
    key_columns = [Column(key, language, None) for key in keys]
    change = output_text.text(language, f"column.{CHANGES}")
    header = [column.header for column in key_columns] + [change]
    terms = [column.term for column in key_columns if column.term is not None]
    terms.append(glossary.Term(
        glossary.COLUMN, change, output_text.text(language, f"column.{CHANGES}.meaning")
    ))
    for segmentation in comparison.segmentations:
        column = Column(segmentation.column, language, segmentation.combined)
        for side, run in (("from", earlier), ("to", later)):
            heading = output_text.text(
                language, f"changes.{side}", column=column.header, run=run
            )
            header.append(heading)
            terms.append(glossary.Term(glossary.COLUMN, heading, output_text.text(
                language, f"changes.{side}.meaning", column=column.header, run=run
            )))
        wanted = {value for index in _positions(comparison, segmentation.column)
                  for value in (row[index] for row in comparison.rows) if value}
        terms += column.class_terms(wanted)
    terms += [basis_term(language, basis) for basis in comparison.bases]
    words = {status: output_text.text(language, f"value.{CHANGES}.{status}")
             for status in (CHANGED, NEW, GONE)}
    width = len(keys)
    rows = [
        [*row[:width], words[row[width]], *(value or None for value in row[width + 1:])]
        for row in comparison.rows
    ]
    widths = [max(12, min(40, len(title) + 4)) for title in header]
    changes_sheet = excel.Sheet(
        output_text.text(language, "sheet.class_changes"), header, rows, widths=widths
    )
    return [changes_sheet, glossary.sheet(language, terms)]


def _positions(comparison: Comparison, column: str) -> list[int]:
    """The columns of the Item list that hold `column` in the earlier and the later run."""
    first = comparison.header.index(f"{column}_from")
    return [first, first + 1]

