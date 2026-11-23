"""The Glossary Sheet: a sheet that explains in plain language each term a workbook uses.

Its text is fixed and reviewed (see `output_text`), never written by the LLM. A workbook
builds the list of `Term`s it uses and gets back the sheet; any workbook that has an
Output Language, such as classes.xlsx or a later Run Comparison workbook, reuses it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from inventory_lens import excel, output_text

# The kinds of term: each a `type.<kind>` text.
COLUMN, CLASS, BASIS = "column", "class", "basis"


@dataclass(frozen=True)
class Term:
    kind: str
    term: str
    meaning: str


def column(language: str, key: str, header: str, **values: str) -> Term:
    """The term for a column whose text is `column.<key>`, as `header` names it."""
    return Term(COLUMN, header, output_text.text(language, f"column.{key}.meaning", **values))


def sheet(language: str, terms: Sequence[Term]) -> excel.Sheet:
    """The Glossary Sheet of `terms` in `language`, each term once, in order."""
    seen: set[tuple[str, str]] = set()
    rows = []
    for term in terms:
        if (term.kind, term.term) not in seen:
            seen.add((term.kind, term.term))
            rows.append([output_text.text(language, f"type.{term.kind}"), term.term,
                         term.meaning])
    return excel.Sheet(
        output_text.text(language, "sheet.glossary"),
        [output_text.text(language, f"glossary.{heading}")
         for heading in ("type", "term", "meaning")],
        rows, widths=(16, 36, 90),
    )
