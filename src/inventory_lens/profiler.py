"""Profiler: deterministic structural statistics for one Data Source (ADR-0001)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from inventory_lens import data_sources

_INTEGER = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
            "UINTEGER", "UBIGINT", "UHUGEINT"}
_DECIMAL = {"FLOAT", "DOUBLE", "REAL"}
_TIMESTAMP_WITH_ZONE = "TIMESTAMP WITH TIME ZONE"


def column_type(duckdb_type: str) -> str:
    """A DuckDB column type in the engine's own small vocabulary."""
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


@dataclass(frozen=True)
class _Column:
    name: str
    duckdb_type: str

    @property
    def type(self) -> str:
        """The column's inferred type in the engine's own small vocabulary."""
        return column_type(self.duckdb_type)

    @property
    def has_date_range(self) -> bool:
        return self.type in ("date", "datetime")

    @property
    def is_zoned(self) -> bool:
        return self.duckdb_type == _TIMESTAMP_WITH_ZONE

    def aggregates(self) -> list[str]:
        """SQL aggregates for this column, consumed in the same order by `describe`."""
        quoted = '"' + self.name.replace('"', '""') + '"'
        found = [f"count({quoted})"]
        if self.has_date_range:
            # Zoned timestamps are compared in UTC so the range does not depend on the
            # machine's time zone.
            value = f"timezone('UTC', {quoted})" if self.is_zoned else quoted
            found += [f"min({value})", f"max({value})"]
        return found

    def describe(self, row_count: int, values: list[Any]) -> dict[str, Any]:
        present, *extremes = values
        column: dict[str, Any] = {
            "name": self.name,
            "type": self.type,
            "missing_rate": round((row_count - present) / row_count, 6) if row_count else 0.0,
        }
        if self.has_date_range:
            earliest, latest = extremes
            suffix = "+00:00" if self.is_zoned else ""
            column["date_range"] = (
                {"min": earliest.isoformat() + suffix, "max": latest.isoformat() + suffix}
                if earliest is not None
                else None
            )
        return column


def profile(
    record: dict[str, Any], item_identity: tuple[str, str] | None = None
) -> dict[str, Any]:
    """Profile the Data Source described by `record`: row count, and for each column its
    inferred type, missing-value rate and, for date columns, the date range; and whether
    it is within the supported scale. `item_identity` names its Client and item code
    columns, from a confirmed Field Mapping; with it, its Items are counted too."""
    fingerprint = data_sources.fingerprint(Path(record["path"]))
    columns: list[_Column] = []
    row_count, values = 0, []  # an empty sheet has no rows and no columns
    item_count: int | None = None
    with duckdb.connect() as con:
        try:
            source = data_sources.read(con, record)
            if source is not None:
                source.create_view("source")
                columns = [
                    _Column(str(name), str(duckdb_type))
                    for name, duckdb_type, *_ in con.execute("DESCRIBE source").fetchall()
                ]
                aggregates = ["count(*)"] + [
                    sql for column in columns for sql in column.aggregates()
                ]
                row = con.execute(f"SELECT {', '.join(aggregates)} FROM source").fetchone()
                assert row is not None
                row_count, values = int(row[0]), list(row[1:])
                names = {column.name for column in columns}
                if item_identity is not None and set(item_identity) <= names:
                    item_count = _count_items(con, item_identity)
        except duckdb.Error as error:
            raise data_sources.unreadable(record, error) from error

    described = []
    for column in columns:
        width = len(column.aggregates())
        described.append(column.describe(row_count, values[:width]))
        values = values[width:]

    return {
        "data_source": record["name"],
        "fingerprint": fingerprint,
        "row_count": row_count,
        "scale": data_sources.scale(record, row_count, item_count),
        "columns": described,
    }


def _count_items(con: duckdb.DuckDBPyConnection, item_identity: tuple[str, str]) -> int:
    """The number of Items, each identified by its Client together with its item code."""
    client, code = ('"' + name.replace('"', '""') + '"' for name in item_identity)
    row = con.execute(
        f"SELECT count(*) FROM (SELECT DISTINCT CAST({client} AS VARCHAR), "
        f"CAST({code} AS VARCHAR) FROM source "
        f"WHERE {client} IS NOT NULL AND {code} IS NOT NULL)"
    ).fetchone()
    assert row is not None
    return int(row[0])
