"""The Canonical Model as DuckDB views, read through the confirmed Field Mapping.

`load` turns the mapped Data Sources into the views `movements` (client, item_code,
date, quantity, movement_code, movement_type, order_ref, order_line, site) and, when an
Item Master is mapped, `item_master` (client, item_code, unit_price, unit_cost, length,
width, height, unit_of_measure, description, category). Optional fields the Field Mapping
does not map are NULL, and so are values that cannot be read as their field's type, so
every later computation sees the same, measured data.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import duckdb

from inventory_lens import data_sources, sql
from inventory_lens.errors import EngineError
from inventory_lens.profiler import column_type


@dataclass(frozen=True)
class ConfirmedMapping:
    """The Data Landscape's confirmed Field Mapping and the records it names."""

    mapping: dict[str, Any]
    evidence: dict[str, Any]
    fingerprints: dict[str, str]
    records: dict[str, dict[str, Any]]

    @property
    def digest(self) -> str:
        """Identifies what was confirmed: the mapping and the files it was checked on."""
        content = json.dumps([self.mapping, self.fingerprints], sort_keys=True, default=str)
        return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()

    def has(self, part: str) -> bool:
        return part in self.mapping

    def columns(self, part: str) -> dict[str, str]:
        return dict(self.mapping[part]["columns"])

    def record(self, part: str) -> dict[str, Any]:
        return self.records[self.mapping[part]["data_source"]]

    def date_format(self, part: str) -> str | None:
        """The format text dates are read with: the one the Analyst settled, else the one
        validation found and showed them."""
        given = self.mapping[part].get("date_format")
        if given:
            return str(given)
        found = self.evidence["parts"][part]["fields"].get("date", {}).get("date_format")
        return str(found) if found else None

    @property
    def movement_types(self) -> dict[str, str]:
        return dict(self.mapping["movements"].get("movement_types") or {})


def load(con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping) -> None:
    columns = confirmed.columns("movements")
    date_format = confirmed.date_format("movements")
    source = _read(con, confirmed, "movements", [columns["date"]] if date_format else [])
    con.execute("CREATE TEMP TABLE movement_type_codes (code VARCHAR, movement_type VARCHAR)")
    con.executemany(
        "INSERT INTO movement_type_codes VALUES (?, ?)", sorted(confirmed.movement_types.items())
    )
    # The canonical row is built in a subquery first, so that source columns named like
    # canonical ones (a header "movement_type") cannot clash with the join.
    con.execute(
        "CREATE TEMP VIEW movements AS SELECT m.*, codes.movement_type FROM (SELECT "
        f"CAST({sql.quoted(columns['client'])} AS VARCHAR) AS client, "
        f"CAST({sql.quoted(columns['item_code'])} AS VARCHAR) AS item_code, "
        f"{_date(source, columns['date'], date_format)} AS date, "
        f"{_quantity(source, columns['quantity'])} AS quantity, "
        f"CAST({sql.quoted(columns['movement_type'])} AS VARCHAR) AS movement_code, "
        f"{_text(columns.get('order_ref'))} AS order_ref, "
        f"{_text(columns.get('order_line'))} AS order_line, "
        f"{_text(columns.get('site'))} AS site "
        f"FROM {source.view}) AS m "
        "LEFT JOIN movement_type_codes AS codes ON codes.code = m.movement_code"
    )
    if confirmed.has("item_master"):
        columns = confirmed.columns("item_master")
        source = _read(con, confirmed, "item_master", [])
        numbers = "".join(
            f"{_optional_number(source, columns.get(field))} AS {field}, "
            for field in ITEM_NUMBERS
        )
        con.execute(
            "CREATE TEMP VIEW item_master AS SELECT DISTINCT "
            f"CAST({sql.quoted(columns['client'])} AS VARCHAR) AS client, "
            f"CAST({sql.quoted(columns['item_code'])} AS VARCHAR) AS item_code, "
            f"{numbers}{_text(columns.get('unit_of_measure'))} AS unit_of_measure, "
            f"{_text(columns.get('description'))} AS description, "
            f"{_text(columns.get('category'))} AS category "
            f"FROM {source.view} "
            f"WHERE {sql.quoted(columns['client'])} IS NOT NULL "
            f"AND {sql.quoted(columns['item_code'])} IS NOT NULL"
        )


@dataclass(frozen=True)
class _Read:
    view: str
    types: dict[str, str]  # column -> DuckDB type


def _read(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, part: str, text: list[str]
) -> _Read:
    record = confirmed.record(part)
    view = f"{part}_source"
    try:
        relation = data_sources.read(con, record, f"{part}_sheet", text)
    except duckdb.Error as error:
        raise data_sources.unreadable(record, error) from error
    if relation is None:
        raise EngineError(f"{record['name']} is now empty. Register it again and validate.")
    relation.create_view(view)
    types = {str(name): str(type_) for name, type_, *_ in con.execute(f"DESCRIBE {view}").fetchall()}
    missing = [column for column in confirmed.columns(part).values() if column not in types]
    if missing:
        raise EngineError(
            f"{record['name']} no longer has column(s) {missing}. Validate the Field Mapping "
            "again."
        )
    return _Read(view, types)


def date_value(types: dict[str, str], column: str, date_format: str | None) -> str:
    """SQL reading `column` (of a view whose DuckDB column `types` are given) as a date, as
    the Canonical Model reads a mapped date: with `date_format` for text dates."""
    return _date(_Read("", types), column, date_format)


def _date(source: _Read, column: str, date_format: str | None) -> str:
    quoted, duckdb_type = sql.quoted(column), source.types[column]
    kind = column_type(duckdb_type)
    if duckdb_type == "TIMESTAMP WITH TIME ZONE":
        return f"CAST(timezone('UTC', {quoted}) AS DATE)"
    if kind in ("date", "datetime"):
        return f"CAST({quoted} AS DATE)"
    if kind == "boolean":
        return "CAST(NULL AS DATE)"
    text = f"trim(CAST({quoted} AS VARCHAR))"
    if date_format:
        return f"CAST(try_strptime({text}, {sql.literal(date_format)}) AS DATE)"
    return f"TRY_CAST({text} AS DATE)"


# The Item Master's optional numbers, for ABC by cube moved or by value and for HML.
ITEM_NUMBERS = ("unit_price", "unit_cost", "length", "width", "height")


def _text(column: str | None) -> str:
    """An optional text field, NULL when the Field Mapping does not map it."""
    return f"CAST({sql.quoted(column)} AS VARCHAR)" if column else "CAST(NULL AS VARCHAR)"


def _optional_number(source: _Read, column: str | None) -> str:
    """An optional number field, NULL when the Field Mapping does not map it."""
    return _quantity(source, column) if column else "CAST(NULL AS DECIMAL(38, 6))"


def _quantity(source: _Read, column: str) -> str:
    quoted = sql.quoted(column)
    kind = column_type(source.types[column])
    if kind in ("integer", "decimal"):
        return f"CAST({quoted} AS DECIMAL(38, 6))"
    if kind == "text":
        return f"TRY_CAST(trim({quoted}) AS DECIMAL(38, 6))"
    return "CAST(NULL AS DECIMAL(38, 6))"
