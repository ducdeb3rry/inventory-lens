"""Data Source reader: locating, fingerprinting and reading the Analyst's files."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import duckdb
import openpyxl

from inventory_lens.errors import EngineError

SUPPORTED_FORMATS = {".csv": "csv", ".parquet": "parquet", ".xlsx": "excel", ".xlsm": "excel"}

# The supported scale (spec, Out of Scope): about 50,000 Items and 10,000,000 Movements.
# Movements are the largest part of the Canonical Model, so no Data Source should hold
# more rows than that.
MAX_ITEMS = 50_000
MAX_MOVEMENTS = 10_000_000


class DataSourceError(EngineError):
    """A Data Source that cannot be used, phrased for the Analyst."""


def describe(path: str, name: str | None = None) -> list[dict[str, Any]]:
    """Locate the file at `path` and describe the Data Sources it holds: one for a CSV or
    Parquet file, one per sheet for an Excel workbook, named `<name>.<sheet>`."""
    file = Path(path).expanduser().resolve()
    if not file.is_file():
        raise DataSourceError(f"No file at {file}.")
    file_format = SUPPORTED_FORMATS.get(file.suffix.lower())
    if file_format is None:
        raise DataSourceError(
            f"{file.name} is not a supported Data Source. Supported formats: "
            + ", ".join(sorted(SUPPORTED_FORMATS))
            + "."
        )
    name = _checked_name(name or file.stem)
    common = {"path": str(file), "format": file_format}
    identity = {"fingerprint": fingerprint(file), "size_bytes": file.stat().st_size}
    if file_format != "excel":
        return [{"name": name, **common, **identity}]
    return [
        {"name": _checked_name(f"{name}.{sheet}"), **common, "sheet": sheet, **identity}
        for sheet in _sheet_names(file)
    ]


def _checked_name(name: str) -> str:
    if not name or name.startswith(".") or any(char in name for char in "/\\\0"):
        raise DataSourceError(
            f"{name!r} cannot be used as a Data Source name: it must not be empty, start "
            "with a dot, or contain a slash or backslash. Choose a plain name such as "
            "'movements'."
        )
    return name


def fingerprint(file: Path) -> str:
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def read(
    con: duckdb.DuckDBPyConnection, record: dict[str, Any]
) -> duckdb.DuckDBPyRelation | None:
    """Read the Data Source described by `record`, or None if it holds no columns at all
    (an empty sheet). Column types are inferred from every row, so the result does not
    depend on sampling; Parquet carries its own types."""
    if record["format"] == "parquet":
        return con.read_parquet(record["path"])
    if record["format"] == "excel":
        return _read_sheet(con, record)
    return con.read_csv(record["path"], header=True, sample_size=-1)


def scale(record: dict[str, Any], row_count: int) -> dict[str, Any]:
    """Whether a Data Source of `row_count` rows is within the supported scale, with a
    report of its size and the limit when it is not."""
    found: dict[str, Any] = {
        "within_supported_scale": row_count <= MAX_MOVEMENTS,
        "max_rows": MAX_MOVEMENTS,
    }
    if row_count > MAX_MOVEMENTS:
        found["report"] = (
            f"{record['name']} has {row_count:,} rows, more than the {MAX_MOVEMENTS:,} rows "
            f"Inventory Lens supports (about {MAX_MOVEMENTS:,} Movements and {MAX_ITEMS:,} "
            "Items). Its profile is reported, but segmenting data this large is not "
            "supported. Export a smaller part, for example one Client or a shorter period, "
            "and register it as its own Data Source."
        )
    return found


def unreadable(record: dict[str, Any], error: duckdb.Error) -> DataSourceError:
    """Turn a DuckDB read failure into an error the Analyst can act on."""
    lines = [line for line in str(error).splitlines() if line.strip()]
    reason = " ".join(line for line in lines if not line.startswith("Possible Solution"))
    return DataSourceError(f"Could not read {Path(record['path']).name}: {reason}")


# --- Excel workbooks ------------------------------------------------------------------
#
# DuckDB's own Excel reader takes each column's type from the first data row, so a column
# that starts with a number and later holds text cannot be read. Cells are read with
# openpyxl instead, which keeps each cell's own type; the column type is inferred from
# every cell, and the sheet is loaded into DuckDB for Profiling.


def _sheet_names(file: Path) -> list[str]:
    workbook = _open_workbook(file)
    try:
        return [sheet.title for sheet in workbook.worksheets]
    finally:
        workbook.close()


def _open_workbook(file: Path) -> Any:
    try:
        return openpyxl.load_workbook(file, read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises many kinds of error for a damaged file
        raise DataSourceError(
            f"Could not read {file.name} as an Excel workbook: {error}"
        ) from error


def _read_sheet(
    con: duckdb.DuckDBPyConnection, record: dict[str, Any]
) -> duckdb.DuckDBPyRelation | None:
    file, title = Path(record["path"]), record["sheet"]
    workbook = _open_workbook(file)
    try:
        if title not in workbook.sheetnames:
            raise DataSourceError(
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
            raise DataSourceError(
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
    table = "excel_sheet"
    definition = ", ".join(f"{_quoted(column)} {type_}" for column, type_ in zip(columns, types))
    con.execute(f"CREATE OR REPLACE TEMP TABLE {table} ({definition})")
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


def _quoted(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'
