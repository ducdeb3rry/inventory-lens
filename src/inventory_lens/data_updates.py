"""Data Update: measuring new files against the Data Source they would replace.

The engine measures, the LLM proposes and the Analyst confirms (ADR-0001, ADR-0004): this
module only measures. It compares a new file with a Workspace's current Data Source
through the confirmed Field Mapping: whether the columns are the same, how many Clients
and Items (or Locations) the two have in common, and how their dates relate. Whether the
new file updates this Workspace or belongs to another organization is never decided here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import duckdb

from inventory_lens import data_sources, sql
from inventory_lens.canonical import date_value
from inventory_lens.errors import EngineError

# The fields whose column in the new file the LLM may name, when the new file's headers
# differ from the current one's: what identifies Clients and Items, and the dates.
MEASURED_FIELDS = ("client", "item_code", "date")
# How the new file's dates stand against the current file's.
SAME, NEWER, OLDER, OVERLAPPING = "same", "newer", "older", "overlapping"


class DataUpdateError(EngineError):
    """A Data Update the engine cannot measure or record, phrased for the Analyst."""


@dataclass(frozen=True)
class Part:
    """One part of the Canonical Model the Data Source supplies, as the confirmed Field
    Mapping maps it."""

    name: str
    columns: dict[str, str]
    date_format: str | None


def measure(
    current: dict[str, Any], new: dict[str, Any], parts: list[Part], given: dict[str, str],
) -> dict[str, Any]:
    """Measure Data Source record `new` against `current`, which supplies `parts`. `given`
    names the new file's columns for MEASURED_FIELDS where they differ from the mapped
    ones."""
    unknown = sorted(set(given) - set(MEASURED_FIELDS))
    if unknown:
        raise DataUpdateError(
            f"`columns` may only name the new file's client, item_code and date columns, "
            f"not {', '.join(unknown)}."
        )
    with duckdb.connect() as con:
        current_columns = _view(con, current, "current_file", parts, {})
        new_columns = _view(con, new, "new_file", parts, given)
        missing_given = [column for column in given.values() if column not in new_columns]
        if missing_given:
            raise DataUpdateError(
                f"The new file has no column {', '.join(map(repr, missing_given))}. Its "
                f"columns are: {', '.join(new_columns)}."
            )
        mapped = list(dict.fromkeys(
            column for part in parts for column in part.columns.values()))
        measured, not_measured = {}, []
        for part in parts:
            measured[part.name], notes = _measure_part(con, part, new_columns, given)
            not_measured += notes
        rows = {view: _count(con, f"SELECT count(*) FROM {view}")
                for view in ("current_file", "new_file")}
    missing = [column for column in mapped if column not in new_columns]
    return {
        "current": {"path": current["path"], **_sheet(current),
                    "fingerprint": current["fingerprint"], "rows": rows["current_file"]},
        "new": {"path": new["path"], **_sheet(new), "fingerprint": new["fingerprint"],
                "rows": rows["new_file"]},
        "columns": {
            "same": set(current_columns) == set(new_columns),
            "only_in_current": [c for c in current_columns if c not in new_columns],
            "only_in_new": [c for c in new_columns if c not in current_columns],
            "mapped_missing_from_new": missing,
        },
        "parts": measured,
        "not_measured": not_measured,
        # Every column the Field Mapping uses is in the new file, so the earlier Field
        # Mapping can be proposed again as it is, for the Analyst to confirm.
        "field_mapping_reusable": not missing,
    }


def _sheet(record: dict[str, Any]) -> dict[str, Any]:
    return {"sheet": record["sheet"]} if "sheet" in record else {}


def _view(
    con: duckdb.DuckDBPyConnection, record: dict[str, Any], view: str, parts: list[Part],
    given: dict[str, str],
) -> list[str]:
    """Read `record` as `view` and return its columns. A CSV's date columns read as text
    are parsed with the date format the Analyst confirmed, as the Canonical Model does."""
    text = [given.get("date", part.columns["date"]) for part in parts
            if part.date_format and "date" in part.columns]
    try:
        relation = data_sources.read(con, record, f"{view}_sheet")
        present = [column for column in text if relation is not None and column in relation.columns]
        if present and record["format"] == "csv":
            relation = data_sources.read(con, record, f"{view}_sheet", present)
    except duckdb.Error as error:
        raise data_sources.unreadable(record, error) from error
    if relation is None:
        raise DataUpdateError(f"{record['path']} holds no columns: it is empty.")
    relation.create_view(view)
    return [str(name) for name, *_ in con.execute(f"DESCRIBE {view}").fetchall()]


def _measure_part(
    con: duckdb.DuckDBPyConnection, part: Part, new_columns: list[str], given: dict[str, str],
) -> tuple[dict[str, Any], list[str]]:
    measured: dict[str, Any] = {}
    notes: list[str] = []

    def in_new(field: str) -> str | None:
        """The new file's column for `field`, or None (with a note) when it has none."""
        column = given.get(field, part.columns[field])
        if column in new_columns:
            return column
        notes.append(
            f"{part.name} {_FIELD_WORDS[field]}: the new file has no column {column!r}, the "
            f"one the Field Mapping maps to {field}. Give the new file's {field} column in "
            "`columns` to measure it."
        )
        return None

    if "client" in part.columns and "item_code" in part.columns:
        client, item_code = in_new("client"), in_new("item_code")
        if client is not None and item_code is not None:
            current_client, current_code = part.columns["client"], part.columns["item_code"]
            measured["clients"] = _overlap(
                con,
                f"SELECT DISTINCT CAST({sql.quoted(current_client)} AS VARCHAR) FROM "
                f"current_file WHERE {sql.quoted(current_client)} IS NOT NULL",
                f"SELECT DISTINCT CAST({sql.quoted(client)} AS VARCHAR) FROM new_file "
                f"WHERE {sql.quoted(client)} IS NOT NULL",
            )
            measured["items"] = _overlap(
                con,
                f"SELECT client, item_code FROM ({sql.items('current_file', current_client, current_code)})",
                f"SELECT client, item_code FROM ({sql.items('new_file', client, item_code)})",
            )
    if "location" in part.columns and part.name == "locations":
        location = given.get("location", part.columns["location"])
        if location in new_columns:
            current_location = sql.quoted(part.columns["location"])
            measured["locations"] = _overlap(
                con,
                f"SELECT DISTINCT CAST({current_location} AS VARCHAR) FROM current_file "
                f"WHERE {current_location} IS NOT NULL",
                f"SELECT DISTINCT CAST({sql.quoted(location)} AS VARCHAR) FROM new_file "
                f"WHERE {sql.quoted(location)} IS NOT NULL",
            )
    if "date" in part.columns:
        column = in_new("date")
        if column is not None:
            dates, unread = _dates(con, part, column)
            if dates is not None:
                measured["dates"] = dates
            else:
                notes.append(f"{part.name} dates: no date could be read from {unread}.")
    return measured, notes


_FIELD_WORDS = {"client": "Clients", "item_code": "Items", "date": "dates"}


def _types(con: duckdb.DuckDBPyConnection, view: str) -> dict[str, str]:
    return {str(name): str(type_)
            for name, type_, *_ in con.execute(f"DESCRIBE {view}").fetchall()}


def _range(
    con: duckdb.DuckDBPyConnection, view: str, column: str, date_format: str | None
) -> tuple[date | None, date | None]:
    value = date_value(_types(con, view), column, date_format)
    row = con.execute(f"SELECT min({value}), max({value}) FROM {view}").fetchone()
    assert row is not None
    return row[0], row[1]


def _dates(
    con: duckdb.DuckDBPyConnection, part: Part, new_column: str
) -> tuple[dict[str, Any] | None, str]:
    """How the new file's dates stand against the current file's, or None and which date
    column has no readable date."""
    first, last = _range(con, "current_file", part.columns["date"], part.date_format)
    new_first, new_last = _range(con, "new_file", new_column, part.date_format)
    if first is None or last is None:
        return None, f"the current file's column {part.columns['date']!r}"
    if new_first is None or new_last is None:
        return None, f"the new file's column {new_column!r}"
    if (new_first, new_last) == (first, last):
        relation = SAME
    elif new_first > last:
        relation = NEWER
    elif new_last < first:
        relation = OLDER
    else:
        relation = OVERLAPPING
    later = "new" if new_last > last else "current" if new_last < last else "same"
    return {
        "current": {"first": first.isoformat(), "last": last.isoformat()},
        "new": {"first": new_first.isoformat(), "last": new_last.isoformat()},
        "relation": relation,
        "later": later,
        "days_in_both": max(0, (min(last, new_last) - max(first, new_first)).days + 1),
    }, ""


def _overlap(con: duckdb.DuckDBPyConnection, current: str, new: str) -> dict[str, Any]:
    """How many distinct rows the queries `current` and `new` give, and have in common."""
    in_current = _count(con, f"SELECT count(*) FROM ({current})")
    in_new = _count(con, f"SELECT count(*) FROM ({new})")
    both = _count(con, f"SELECT count(*) FROM ({current} INTERSECT {new})")
    return {
        "current": in_current,
        "new": in_new,
        "in_both": both,
        "only_in_current": in_current - both,
        "only_in_new": in_new - both,
        "in_both_share_of_current": round(both / in_current, 6) if in_current else None,
        "in_both_share_of_new": round(both / in_new, 6) if in_new else None,
    }


def _count(con: duckdb.DuckDBPyConnection, query: str) -> int:
    row = con.execute(query).fetchone()
    assert row is not None
    return int(row[0])
