"""The fixed, reviewed text of the workbooks Inventory Lens writes in the Analyst's Output
Language: one module per language, each a flat dictionary of the same keys. The text is
never written by the LLM (ADR 0001). The Vietnamese is all in `vietnamese.py`, so that a
native speaker can review it in one file.

Keys, shared by every workbook that uses the Output Language and its Glossary Sheet:

- `sheet.<name>`, `glossary.<heading>` and `type.<kind>`: sheet names and the Glossary
  Sheet's headings and kinds of term.
- `column.<name>` and `column.<name>.meaning`: a classes.csv column's header and its meaning.
- `class.<Method>.<class>` and `.meaning`: a class value's term and its meaning.
- `basis.*`, `combined.*` and `value.*`: the ABC Basis, Combined Segmentations (a cell is
  explained from its parts) and cell values that are words.
- `column.change`, `value.change.*` and `changes.*`: class_changes.xlsx, the Item list of a
  Run Comparison: its Change column, the words for what changed, and the headers (and
  meanings) of each method's class in the earlier and the later run.
"""

from __future__ import annotations

from inventory_lens.errors import EngineError
from inventory_lens.output_text import english, vietnamese

TEXTS: dict[str, dict[str, str]] = {"english": english.TEXT, "vietnamese": vietnamese.TEXT}
LANGUAGES = tuple(TEXTS)
DEFAULT = "english"


def require(language: object) -> str:
    """`language` if it is a supported Output Language, else an error for the Analyst."""
    if language in TEXTS:
        return str(language)
    raise EngineError(
        f"{language!r} is not a supported Output Language. Supported: {', '.join(LANGUAGES)}."
    )


def text(language: str, key: str, **values: str) -> str:
    """The text for `key` in `language`, with `values` filled into its placeholders."""
    return TEXTS[language][key].format(**values)
