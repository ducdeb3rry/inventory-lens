"""Profiler: deterministic structural statistics for one Data Source (ADR-0001)."""

from __future__ import annotations

from typing import Any

import duckdb

from inventory_lens import data_sources

_INTEGER = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
            "UINTEGER", "UBIGINT", "UHUGEINT"}
_DECIMAL = {"FLOAT", "DOUBLE", "REAL"}


def profile(record: dict[str, Any]) -> dict[str, Any]:
    """Profile the Data Source described by `record`: row count, and for each column its
    inferred type, missing-value rate and, for date columns, the date range."""
    with duckdb.connect() as con:
        try:
            data_sources.read(con, record).create_view("source")
            described = con.execute("DESCRIBE source").fetchall()
            names = [str(row[0]) for row in described]
            types = [_simple_type(str(row[1])) for row in described]

            aggregates = ["count(*)"]
            for name, simple in zip(names, types, strict=True):
                quoted = _quote(name)
                aggregates.append(f"count({quoted})")
                if simple in ("date", "datetime"):
                    aggregates += [f"min({quoted})", f"max({quoted})"]
            row = con.execute(f"SELECT {', '.join(aggregates)} FROM source").fetchone()
        except duckdb.Error as error:
            raise data_sources.unreadable(record, error) from error
    assert row is not None

    values = iter(row)
    row_count = int(next(values))
    columns: list[dict[str, Any]] = []
    for name, simple in zip(names, types, strict=True):
        present = int(next(values))
        column: dict[str, Any] = {
            "name": name,
            "type": simple,
            "missing_rate": _rate(row_count - present, row_count),
        }
        if simple in ("date", "datetime"):
            earliest, latest = next(values), next(values)
            column["date_range"] = (
                {"min": earliest.isoformat(), "max": latest.isoformat()}
                if earliest is not None
                else None
            )
        columns.append(column)

    return {
        "data_source": record["name"],
        "fingerprint": record["fingerprint"],
        "row_count": row_count,
        "columns": columns,
    }


def _simple_type(duckdb_type: str) -> str:
    if duckdb_type in _INTEGER:
        return "integer"
    if duckdb_type in _DECIMAL or duckdb_type.startswith("DECIMAL"):
        return "decimal"
    if duckdb_type == "DATE":
        return "date"
    if duckdb_type.startswith("TIMESTAMP"):
        return "datetime"
    if duckdb_type == "BOOLEAN":
        return "boolean"
    return "text"


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 6) if whole else 0.0


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'
