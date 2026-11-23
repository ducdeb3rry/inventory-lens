"""Excel workbooks: listing their sheets and reading one sheet into DuckDB.

DuckDB's own Excel reader takes each column's type from the first data row, so a column
that starts with a number and later holds text cannot be read. Cells are read with
openpyxl instead, which keeps each cell's own type; the column type is inferred from
every cell, and the sheet is loaded into DuckDB for Profiling.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import duckdb
import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from inventory_lens import sql
from inventory_lens.errors import EngineError


class WorkbookError(EngineError):
    """A workbook or sheet that cannot be read, phrased for the Analyst."""


def sheet_names(file: Path) -> list[str]:
    workbook = _open_workbook(file)
    try:
        return [sheet.title for sheet in workbook.worksheets]
    finally:
        workbook.close()


def _open_workbook(file: Path) -> Any:
    try:
        return openpyxl.load_workbook(file, read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises many kinds of error for a damaged file
        raise WorkbookError(
            f"Could not read {file.name} as an Excel workbook: {error}"
        ) from error


def read_sheet(
    con: duckdb.DuckDBPyConnection, file: Path, title: str, table: str = "excel_sheet"
) -> duckdb.DuckDBPyRelation | None:
    """The sheet `title` of the workbook `file` as a DuckDB relation over the temporary
    table `table`, with its first non-blank row as the header, or None if the sheet is
    empty."""
    workbook = _open_workbook(file)
    try:
        if title not in workbook.sheetnames:
            raise WorkbookError(
                f"{file.name} no longer has a sheet named {title!r}. Register the workbook "
                "again to pick up its current sheets."
            )
        try:
            rows = [
                list(row)
                for row in workbook[title].iter_rows(values_only=True)
                if any(value is not None for value in row)
            ]
        except Exception as error:
            raise WorkbookError(
                f"Could not read sheet {title!r} of {file.name}: {error}"
            ) from error
    finally:
        workbook.close()

    width = max((len(row) for row in rows), default=0)
    for row in rows:
        row.extend([None] * (width - len(row)))
    # Trailing columns with no header and no values are only formatting.
    while width and all(row[width - 1] is None for row in rows):
        width -= 1
    header = rows[0][:width] if rows else []
    data = [row[:width] for row in rows[1:]]
    columns = _column_names(header)
    types = [_column_type([row[index] for row in data]) for index in range(width)]

    if not columns:
        return None
    definition = ", ".join(f"{sql.quoted(column)} {type_}" for column, type_ in zip(columns, types))
    con.execute(f"CREATE OR REPLACE TEMP TABLE {sql.quoted(table)} ({definition})")
    appender = con.appender(table)
    appender.append_rows(
        [[_converted(value, type_) for value, type_ in zip(row, types)] for row in data]
    )
    appender.flush()
    return con.table(table)


def _column_names(header: Sequence[Any]) -> list[str]:
    """Header cells as column names, named and de-duplicated the way DuckDB's CSV reader
    does: a blank header is `column<index>`, a repeated one gets `_1`, `_2`, ..."""
    names: list[str] = []
    for index, cell in enumerate(header):
        base = f"column{index}" if cell is None or str(cell) == "" else str(cell)
        name, suffix = base, 0
        while name in names:
            suffix += 1
            name = f"{base}_{suffix}"
        names.append(name)
    return names


def _cell_kind(value: Any) -> str:
    # Excel has no date type: a date is a number shown in a date format, which openpyxl
    # returns as a datetime. One at midnight is taken as a date, the way a CSV value
    # written without a time is.
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, int):
        return "BIGINT"
    if isinstance(value, float):
        return "DOUBLE"
    if isinstance(value, datetime):
        return "DATE" if value.time() == time() else "TIMESTAMP"
    if isinstance(value, date):
        return "DATE"
    return "VARCHAR"


def _column_type(values: list[Any]) -> str:
    """The narrowest type that holds every cell of a column."""
    kinds = {_cell_kind(value) for value in values if value is not None}
    for type_, allowed in (
        ("BOOLEAN", {"BOOLEAN"}),
        ("BIGINT", {"BIGINT"}),
        ("DOUBLE", {"BIGINT", "DOUBLE"}),
        ("DATE", {"DATE"}),
        ("TIMESTAMP", {"DATE", "TIMESTAMP"}),
    ):
        if kinds and kinds <= allowed:
            return type_
    return "VARCHAR"


def _converted(value: Any, type_: str) -> Any:
    if value is None:
        return None
    if type_ == "VARCHAR":
        return value if isinstance(value, str) else str(value)
    if type_ == "DOUBLE":
        return float(value)
    if type_ == "DATE" and isinstance(value, datetime):
        return value.date()
    if type_ == "TIMESTAMP" and not isinstance(value, datetime):
        return datetime.combine(value, time())
    return value


@dataclass(frozen=True)
class Sheet:
    """One sheet to write: its title, header row, rows, the number format of the columns
    that have one (by column index) and the width of each column, in characters."""

    title: str
    header: Sequence[str]
    rows: Sequence[Sequence[Any]]
    formats: dict[int, str] = field(default_factory=dict)
    widths: Sequence[int] = ()


def write_sheets(file: Path, sheets: Sequence[Sheet]) -> None:
    """Write `sheets` to a new workbook `file`, each with a bold header row kept in view
    and its columns in their number formats."""
    workbook = openpyxl.Workbook(write_only=True)
    bold = Font(bold=True)
    for sheet in sheets:
        target = workbook.create_sheet(sheet.title)
        target.freeze_panes = "A2"
        for index, width in enumerate(sheet.widths, start=1):
            target.column_dimensions[get_column_letter(index)].width = width
        header = []
        for title in sheet.header:
            cell = WriteOnlyCell(target, value=title)
            cell.font = bold
            header.append(cell)
        target.append(header)
        for row in sheet.rows:
            cells: list[Any] = []
            for index, value in enumerate(row):
                if index in sheet.formats and value is not None:
                    cell = WriteOnlyCell(target, value=value)
                    cell.number_format = sheet.formats[index]
                    cells.append(cell)
                else:
                    cells.append(value)
            target.append(cells)
    workbook.save(file)
