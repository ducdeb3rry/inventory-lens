"""Data Source reader: locating, fingerprinting and reading the Analyst's files."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import duckdb

from inventory_lens import excel
from inventory_lens.errors import EngineError

SUPPORTED_FORMATS = {".csv": "csv", ".parquet": "parquet", ".xlsx": "excel", ".xlsm": "excel"}

# The supported scale (spec, Out of Scope): about 50,000 Items and 10,000,000 Movements.
# Movements are the largest part of the Canonical Model, so no Data Source may hold more
# rows than that. Items can only be counted once Field Mapping says which columns
# identify them.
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
    location = {"path": str(file), "format": file_format}
    contents = {"fingerprint": fingerprint(file), "size_bytes": file.stat().st_size}
    if file_format != "excel":
        return [{"name": name, **location, **contents}]
    return [
        {"name": _checked_name(f"{name}.{sheet}"), **location, "sheet": sheet, **contents}
        for sheet in excel.sheet_names(file)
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
        return excel.read_sheet(con, Path(record["path"]), record["sheet"])
    return con.read_csv(record["path"], header=True, sample_size=-1)


def scale(record: dict[str, Any], row_count: int) -> dict[str, Any]:
    """How a Data Source of `row_count` rows stands against the supported scale, with a
    report of its size and the limit when it holds too many rows."""
    standing: dict[str, Any] = {
        "within_row_limit": row_count <= MAX_MOVEMENTS,
        "max_rows": MAX_MOVEMENTS,
        "max_items": MAX_ITEMS,
        "items_checked": False,
    }
    if row_count > MAX_MOVEMENTS:
        standing["report"] = (
            f"{record['name']} has {row_count:,} rows, more than the {MAX_MOVEMENTS:,} rows "
            "Inventory Lens supports in one Data Source. Its profile is reported, but "
            "segmenting data this large is not supported. Export a smaller part, for "
            "example one Client or a shorter period, and register it as its own Data Source."
        )
    return standing


def unreadable(record: dict[str, Any], error: duckdb.Error) -> DataSourceError:
    """Turn a DuckDB read failure into an error the Analyst can act on."""
    lines = [line for line in str(error).splitlines() if line.strip()]
    reason = " ".join(line for line in lines if not line.startswith("Possible Solution"))
    return DataSourceError(f"Could not read {Path(record['path']).name}: {reason}")
