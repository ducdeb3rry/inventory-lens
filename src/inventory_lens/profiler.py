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


@dataclass(frozen=True)
class _Column:
    name: str
    duckdb_type: str

    @property
    def type(self) -> str:
        """The column's inferred type in the engine's own small vocabulary."""
        if self.duckdb_type in _INTEGER:
            return "integer"
        if self.duckdb_type in _DECIMAL or self.duckdb_type.startswith("DECIMAL"):
            return "decimal"
        if self.duckdb_type == "DATE":
            return "date"
        if self.duckdb_type.startswith("TIMESTAMP"):
            return "datetime"
        if self.duckdb_type == "BOOLEAN":
            return "boolean"
        return "text"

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


def profile(record: dict[str, Any]) -> dict[str, Any]:
    """Profile the Data Source described by `record`: row count, and for each column its
    inferred type, missing-value rate and, for date columns, the date range; and whether
    it is within the supported scale."""
    fingerprint = data_sources.fingerprint(Path(record["path"]))
    columns: list[_Column] = []
    row_count, values = 0, []  # an empty sheet has no rows and no columns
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
        "scale": data_sources.scale(record, row_count),
        "columns": described,
    }
