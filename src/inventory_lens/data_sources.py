"""Data Source reader: locating, fingerprinting and reading the Analyst's files."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import duckdb

from inventory_lens.errors import EngineError

SUPPORTED_FORMATS = {".csv": "csv"}


class DataSourceError(EngineError):
    """A Data Source that cannot be used, phrased for the Analyst."""


def describe(path: str, name: str | None = None) -> dict[str, Any]:
    """Locate the file at `path` and describe it as a Data Source record."""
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
    name = name or file.stem
    if not name or name.startswith(".") or any(char in name for char in "/\\\0"):
        raise DataSourceError(
            f"{name!r} cannot be used as a Data Source name: it must not be empty, start "
            "with a dot, or contain a slash or backslash. Choose a plain name such as "
            "'movements'."
        )
    return {
        "name": name,
        "path": str(file),
        "format": file_format,
        "fingerprint": fingerprint(file),
        "size_bytes": file.stat().st_size,
    }


def fingerprint(file: Path) -> str:
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def read(con: duckdb.DuckDBPyConnection, record: dict[str, Any]) -> duckdb.DuckDBPyRelation:
    """Read the Data Source described by `record`, inferring types from every row so the
    result does not depend on sampling."""
    return con.read_csv(record["path"], header=True, sample_size=-1)


def unreadable(record: dict[str, Any], error: duckdb.Error) -> DataSourceError:
    """Turn a DuckDB read failure into an error the Analyst can act on."""
    lines = [line for line in str(error).splitlines() if line.strip()]
    reason = " ".join(line for line in lines if not line.startswith("Possible Solution"))
    return DataSourceError(f"Could not read {Path(record['path']).name}: {reason}")
