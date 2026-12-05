"""Data Update: measuring new files against the Data Source they would replace.

The engine measures, the LLM proposes and the Analyst confirms (ADR-0001, ADR-0004): this
module only measures. Each file is described the same way through the confirmed Field
Mapping, as a `Snapshot`: its columns, and for each part of the Canonical Model it
supplies, its Clients, its Items (or its Locations) and the range of its dates. The
Workspace keeps a snapshot of each mapped Data Source from the time the Field Mapping was
confirmed, so a newer export written over the same file can still be measured against what
it held. Two snapshots are then compared: whether the columns are the same, how many
Clients and Items the two have in common, and how their dates relate. Whether the new file
updates this Workspace or belongs to another organization is never decided here.

Movements and Stock Snapshots may instead be appended to: a new file added beside the
part's Data Sources. For that, the engine measures the overlap: the days the new file shares
with them, the rows it would leave out of them, and the rows that look identical (the same
values in every mapped column). The new file is then the newer file: on the days it covers,
its rows are kept (see `canonical.read_files`). Keeping both is never offered, and no
duplicate is ever removed on the engine's own account.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import duckdb

from inventory_lens import data_sources, sql
from inventory_lens.canonical import FILE, date_value, read_files
from inventory_lens.errors import EngineError

# The fields whose column in the new file the LLM may name, when the new file's headers
# differ from the current one's: what identifies Clients and Items, and the dates.
MEASURED_FIELDS = ("client", "item_code", "date")
# How the new file's dates stand against the current file's.
SAME, NEWER, OLDER, OVERLAPPING = "same", "newer", "older", "overlapping"
SNAPSHOT_FORMAT = 1
# The parts of the Canonical Model that may take several Data Sources, appended; the Item
# Master and Locations take one each, replaced.
APPENDABLE = ("movements", "stock_snapshots")
# What the Analyst may choose for days two appended files share: keep the newer file. The
# other choice is to cancel; keeping both would count those days twice.
KEEP_NEWER = "keep_newer_file"
# The tables a snapshot keeps beside its record, each a list of rows with this header.
ITEMS_HEADER, LOCATIONS_HEADER = ["client", "item_code"], ["location"]

Table = tuple[list[str], list[tuple[str, ...]]]


class DataUpdateError(EngineError):
    """A Data Update the engine cannot measure or record, phrased for the Analyst."""


@dataclass(frozen=True)
class Part:
    """One part of the Canonical Model the Data Source supplies, as the confirmed Field
    Mapping maps it."""

    name: str
    columns: dict[str, str]
    date_format: str | None


@dataclass(frozen=True)
class PartSnapshot:
    """What one part of a file holds: None for what it has no column for."""

    clients: frozenset[str] | None = None
    items: frozenset[tuple[str, str]] | None = None
    locations: frozenset[str] | None = None
    dates: tuple[date, date] | None = None


@dataclass(frozen=True)
class Snapshot:
    """A file described through the confirmed Field Mapping."""

    path: str
    fingerprint: str
    rows: int
    columns: tuple[str, ...]
    parts: dict[str, PartSnapshot]
    taken_at: str | None = None
    # Why some of the new file could not be described, for the Analyst.
    notes: tuple[str, ...] = field(default=())

    def stored(self, name: str) -> tuple[dict[str, Any], dict[str, Table]]:
        """The snapshot as the Workspace keeps it: a record, and its Item and Location
        lists as tables, sorted, by file name."""
        parts: dict[str, Any] = {}
        tables: dict[str, Table] = {}
        for part, held in self.parts.items():
            entry: dict[str, Any] = {}
            if held.clients is not None:
                entry["clients"] = sorted(held.clients)
            if held.items is not None:
                entry["items"] = f"{part}.items.csv.gz"
                tables[entry["items"]] = (ITEMS_HEADER, sorted(held.items))
            if held.locations is not None:
                entry["locations"] = f"{part}.locations.csv.gz"
                tables[entry["locations"]] = (
                    LOCATIONS_HEADER, [(location,) for location in sorted(held.locations)])
            if held.dates is not None:
                entry["dates"] = {"first": held.dates[0].isoformat(),
                                  "last": held.dates[1].isoformat()}
            parts[part] = entry
        record = {
            "format_version": SNAPSHOT_FORMAT, "data_source": name, "path": self.path,
            "fingerprint": self.fingerprint, "taken_at": self.taken_at, "rows": self.rows,
            "columns": list(self.columns), "parts": parts,
        }
        return record, tables

    @classmethod
    def read(cls, record: dict[str, Any], tables: dict[str, Table]) -> Snapshot:
        """A snapshot from the record and tables the Workspace kept."""
        parts = {}
        for part, entry in record["parts"].items():
            dates = entry.get("dates")
            parts[part] = PartSnapshot(
                clients=frozenset(entry["clients"]) if "clients" in entry else None,
                items=frozenset((client, code) for client, code in tables[entry["items"]][1])
                if "items" in entry else None,
                locations=frozenset(row[0] for row in tables[entry["locations"]][1])
                if "locations" in entry else None,
                dates=(date.fromisoformat(dates["first"]), date.fromisoformat(dates["last"]))
                if dates else None,
            )
        return cls(str(record["path"]), str(record["fingerprint"]), int(record["rows"]),
                   tuple(record["columns"]), parts, record.get("taken_at"))


def take(
    record: dict[str, Any], parts: list[Part], given: dict[str, str] | None = None,
    taken_at: str | None = None,
) -> Snapshot:
    """Describe the file behind Data Source `record`, which supplies `parts` (or, for a
    new file, would). `given` names a new file's columns for MEASURED_FIELDS where they
    differ from the mapped ones; what the file has no column for is left out, with a
    note."""
    given = dict(given or {})
    unknown = sorted(set(given) - set(MEASURED_FIELDS))
    if unknown:
        raise DataUpdateError(
            f"`columns` may only name the new file's client, item_code and date columns, "
            f"not {', '.join(unknown)}."
        )
    with duckdb.connect() as con:
        columns = _view(con, record, parts, given)
        missing = [column for column in given.values() if column not in columns]
        if missing:
            raise DataUpdateError(
                f"The new file has no column {', '.join(map(repr, missing))}. Its columns "
                f"are: {', '.join(columns)}."
            )
        held: dict[str, PartSnapshot] = {}
        notes: list[str] = []
        for part in parts:
            held[part.name] = _part(con, part, columns, given, notes)
        rows = _count(con, "SELECT count(*) FROM data_file")
    return Snapshot(record["path"], record["fingerprint"], rows, tuple(columns), held,
                    taken_at, tuple(notes))


def columns(record: dict[str, Any]) -> list[str]:
    """The columns of the file `record` describes, in its order."""
    with duckdb.connect() as con:
        try:
            relation = data_sources.read(con, record, "data_file_sheet")
        except duckdb.Error as error:
            raise data_sources.unreadable(record, error) from error
        return [str(name) for name in relation.columns] if relation is not None else []


def measure(current: Snapshot, new: Snapshot, parts: list[Part]) -> dict[str, Any]:
    """Measure the `new` file against the `current` snapshot of the Data Source it would
    replace, which supplies `parts`."""
    mapped = list(dict.fromkeys(
        column for part in parts for column in part.columns.values()))
    missing = [column for column in mapped if column not in new.columns]
    measured: dict[str, Any] = {}
    for part in parts:
        before, after = current.parts[part.name], new.parts[part.name]
        entry: dict[str, Any] = {}
        for what in ("clients", "items", "locations"):
            earlier, later = getattr(before, what), getattr(after, what)
            if earlier is not None and later is not None:
                entry[what] = _overlap(earlier, later)
        if before.dates is not None and after.dates is not None:
            entry["dates"] = _dates(before.dates, after.dates)
        measured[part.name] = entry
    return {
        "columns": {
            "same": set(current.columns) == set(new.columns),
            "count_in_current": len(current.columns),
            "count_in_new": len(new.columns),
            "only_in_current": [c for c in current.columns if c not in new.columns],
            "only_in_new": [c for c in new.columns if c not in current.columns],
            "mapped_missing_from_new": missing,
        },
        "parts": measured,
        "not_measured": list(new.notes),
        # Every column the Field Mapping uses is in the new file, so the earlier Field
        # Mapping can be proposed again as it is, for the Analyst to confirm.
        "field_mapping_reusable": not missing,
    }


def _view(
    con: duckdb.DuckDBPyConnection, record: dict[str, Any], parts: list[Part],
    given: dict[str, str],
) -> list[str]:
    """Read `record` as the view data_file and return its columns. A CSV's date columns
    read as text are parsed with the date format the Analyst confirmed, as the Canonical
    Model does."""
    text = [given.get("date", part.columns["date"]) for part in parts
            if part.date_format and "date" in part.columns]
    try:
        relation = data_sources.read(con, record, "data_file_sheet")
        present = [column for column in text if relation is not None and column in relation.columns]
        if present and record["format"] == "csv":
            relation = data_sources.read(con, record, "data_file_sheet", present)
    except duckdb.Error as error:
        raise data_sources.unreadable(record, error) from error
    if relation is None:
        raise DataUpdateError(f"{record['path']} holds no columns: it is empty.")
    relation.create_view("data_file")
    return [str(name) for name, *_ in con.execute("DESCRIBE data_file").fetchall()]


_FIELD_WORDS = {"client": "Clients", "item_code": "Items", "date": "dates"}


def _part(
    con: duckdb.DuckDBPyConnection, part: Part, columns: list[str], given: dict[str, str],
    notes: list[str],
) -> PartSnapshot:
    def column(field: str) -> str | None:
        """The file's column for `field`, or None (with a note) when it has none."""
        name = given.get(field, part.columns[field])
        if name in columns:
            return name
        notes.append(
            f"{part.name} {_FIELD_WORDS[field]}: the new file has no column {name!r}, the one "
            f"the Field Mapping maps to {field}. Give the new file's {field} column in "
            "`columns` to measure it."
        )
        return None

    clients = items = locations = None
    dates = None
    if "client" in part.columns and "item_code" in part.columns:
        client, item_code = column("client"), column("item_code")
        if client is not None and item_code is not None:
            clients = frozenset(row[0] for row in con.execute(
                f"SELECT DISTINCT CAST({sql.quoted(client)} AS VARCHAR) FROM data_file "
                f"WHERE {sql.quoted(client)} IS NOT NULL").fetchall())
            items = frozenset((row[0], row[1]) for row in con.execute(
                f"SELECT client, item_code FROM ({sql.items('data_file', client, item_code)})"
            ).fetchall())
    if part.name == "locations" and "location" in part.columns:
        location = part.columns["location"]
        if location in columns:
            locations = frozenset(row[0] for row in con.execute(
                f"SELECT DISTINCT CAST({sql.quoted(location)} AS VARCHAR) FROM data_file "
                f"WHERE {sql.quoted(location)} IS NOT NULL").fetchall())
    if "date" in part.columns:
        name = column("date")
        if name is not None:
            value = date_value(_types(con), name, part.date_format)
            row = con.execute(f"SELECT min({value}), max({value}) FROM data_file").fetchone()
            assert row is not None
            if row[0] is None:
                notes.append(f"{part.name} dates: no date could be read from column {name!r}.")
            else:
                dates = (row[0], row[1])
    return PartSnapshot(clients, items, locations, dates)


def _types(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    return {str(name): str(type_)
            for name, type_, *_ in con.execute("DESCRIBE data_file").fetchall()}


def _dates(current: tuple[date, date], new: tuple[date, date]) -> dict[str, Any]:
    """How the new file's dates stand against the current file's."""
    (first, last), (new_first, new_last) = current, new
    if (new_first, new_last) == (first, last):
        relation = SAME
    elif new_first > last:
        relation = NEWER
    elif new_last < first:
        relation = OLDER
    else:
        relation = OVERLAPPING
    # The current file's dates the new one does not cover: replacing it leaves them out.
    left_out = []
    if first < new_first:
        left_out.append((first, min(last, new_first - timedelta(days=1))))
    if last > new_last:
        left_out.append((max(first, new_last + timedelta(days=1)), last))
    return {
        "current": {"first": first.isoformat(), "last": last.isoformat()},
        "new": {"first": new_first.isoformat(), "last": new_last.isoformat()},
        "relation": relation,
        "later": "new" if new_last > last else "current" if new_last < last else "same",
        "days_in_both": max(0, (min(last, new_last) - max(first, new_first)).days + 1),
        "left_out_if_replaced": [
            {"first": start.isoformat(), "last": end.isoformat()} for start, end in left_out],
    }


def _overlap(current: frozenset[Any], new: frozenset[Any]) -> dict[str, Any]:
    """How many distinct values each file holds, and both."""
    both = len(current & new)
    return {
        "current": len(current),
        "new": len(new),
        "in_both": both,
        "only_in_current": len(current) - both,
        "only_in_new": len(new) - both,
        "in_both_share_of_current": round(both / len(current), 6) if current else None,
        "in_both_share_of_new": round(both / len(new), 6) if new else None,
    }


def _count(con: duckdb.DuckDBPyConnection, query: str) -> int:
    row = con.execute(query).fetchone()
    assert row is not None
    return int(row[0])


# --- Appending ------------------------------------------------------------------------


def appended(
    con: duckdb.DuckDBPyConnection, name: str, names: list[str], columns: dict[str, str],
) -> dict[str, Any]:
    """How the appended Data Sources `names` of one part stand together, once read with
    `canonical.read_files` as `name` on `con`: each file's rows and dates and the rows the
    newer files leave out of it, each pair of files that share days (with the rows of each
    on those days and the rows that look identical), and the rows kept."""
    files, day = f"{name}_files", sql.quoted(columns["date"])
    found = {index: (rows, first, last) for index, rows, first, last in con.execute(
        f"SELECT {FILE}, count(*), min({day}), max({day}) FROM {files} GROUP BY 1"
    ).fetchall()}
    kept = dict(con.execute(f"SELECT {FILE}, count(*) FROM {name}_kept GROUP BY 1").fetchall())
    each = []
    for index, source in enumerate(names):
        rows, first, last = found.get(index, (0, None, None))
        each.append({
            "data_source": source, "rows": int(rows), "first": _iso(first),
            "last": _iso(last), "rows_left_out": int(rows) - int(kept.get(index, 0)),
        })
    overlaps = []
    for later in range(len(names)):
        for earlier in range(later):
            shared = _shared(found.get(earlier), found.get(later))
            if shared is None:
                continue
            first, last = shared
            within = f"{day} BETWEEN DATE '{first.isoformat()}' AND DATE '{last.isoformat()}'"
            overlaps.append({
                "earlier": names[earlier], "later": names[later],
                "first": first.isoformat(), "last": last.isoformat(),
                "days": (last - first).days + 1,
                "earlier_rows": _count(
                    con, f"SELECT count(*) FROM {files} WHERE {FILE} = {earlier} AND {within}"),
                "later_rows": _count(
                    con, f"SELECT count(*) FROM {files} WHERE {FILE} = {later} AND {within}"),
                "identical_rows": identical_rows(
                    con, columns, f"SELECT * FROM {files} WHERE {FILE} = {earlier} AND {within}",
                    f"SELECT * FROM {files} WHERE {FILE} = {later} AND {within}"),
            })
    return {
        "data_sources": each,
        "overlaps": overlaps,
        "rows_kept": _count(con, f"SELECT count(*) FROM {name}_kept"),
    }


def measure_append(
    current: list[dict[str, Any]], new: dict[str, Any], part: Part,
) -> dict[str, Any]:
    """Measure appending the `new` file to the `current` Data Sources of `part`: each
    file's first and last date, and the overlap: the days the new file shares with them
    (as date ranges), the rows of theirs it would leave out on those days, its own rows
    there, and how many of those look identical to theirs.

    Two facts about missing days (never a judgement: Movements can skip days, such as
    weekends and holidays, and the Analyst decides what a gap means). A "day" is a
    calendar date of the part's date column, read as the Canonical Model reads it.
    - `gap`, only when the new file's first date is more than one day after the current
      data's last date: the days strictly between those two dates, as `first` (the day
      after the current last date), `last` (the day before the new first date) and
      `days`. A new file starting the day after the current last date has no gap, and
      neither has one that starts on or before it (it overlaps), or lies wholly before the
      current data.
    - `longest_gap_in_current_data_days`: the most days strictly between two consecutive
      dates the current data of the part holds, across all of its Data Sources (0 when
      it holds no two dates, or a row on every day). It is the yardstick a `gap` is
      read against, and is always given."""
    with duckdb.connect() as con:
        read_files(con, current, "current", part.columns, part.date_format)
        read_files(con, [new], "new", part.columns, part.date_format)
        day = sql.quoted(part.columns["date"])
        ranges = con.execute(
            f"SELECT {FILE}, min({day}), max({day}) FROM current_files GROUP BY 1 ORDER BY 1"
        ).fetchall()
        row = con.execute(f"SELECT min({day}), max({day}) FROM new_files").fetchone()
        assert row is not None
        new_first, new_last = row
        by_file = {index: (first, last) for index, first, last in ranges}
        result: dict[str, Any] = {
            "current": [
                {"data_source": record["name"],
                 "first": _iso(by_file.get(index, (None, None))[0]),
                 "last": _iso(by_file.get(index, (None, None))[1])}
                for index, record in enumerate(current)
            ],
            "new": {"first": _iso(new_first), "last": _iso(new_last)},
        }
        if new_first is None:
            result["overlap"] = None
            return result
        result.update(_gaps(con, day, new_first))
        shared = _merged([found for first, last in by_file.values()
                          if (found := _shared((0, first, last), (0, new_first, new_last)))])
        within = " OR ".join(
            f"{day} BETWEEN DATE '{first.isoformat()}' AND DATE '{last.isoformat()}'"
            for first, last in shared) or "false"
        left_out = f"SELECT * FROM current_kept WHERE {within}"
        on_those_days = f"SELECT * FROM new_files WHERE {within}"
        result["overlap"] = {
            "days": sum((last - first).days + 1 for first, last in shared),
            "ranges": [{"first": first.isoformat(), "last": last.isoformat()}
                       for first, last in shared],
            "rows_left_out": _count(con, f"SELECT count(*) FROM ({left_out})"),
            "new_rows": _count(con, f"SELECT count(*) FROM ({on_those_days})"),
            "identical_rows": identical_rows(con, part.columns, left_out, on_those_days),
        }
        return result


def _gaps(con: duckdb.DuckDBPyConnection, day: str, new_first: date) -> dict[str, Any]:
    """`gap` (only when there is one) and `longest_gap_in_current_data_days`, as
    `measure_append` defines them, from the dates of the rows the current Data Sources
    keep (the view `current_kept`) and the new file's first date. `day` is the quoted
    date column."""
    dates = [row[0] for row in con.execute(
        f"SELECT DISTINCT {day} FROM current_kept WHERE {day} IS NOT NULL ORDER BY 1"
    ).fetchall()]
    measured: dict[str, Any] = {
        "longest_gap_in_current_data_days": max(
            ((later - earlier).days - 1 for earlier, later in zip(dates, dates[1:])),
            default=0),
    }
    if dates and (days := (new_first - dates[-1]).days - 1) > 0:
        measured["gap"] = {
            "first": (dates[-1] + timedelta(days=1)).isoformat(),
            "last": (new_first - timedelta(days=1)).isoformat(),
            "days": days,
        }
    return measured


def identical_rows(
    con: duckdb.DuckDBPyConnection, columns: dict[str, str], left: str, right: str,
) -> int:
    """How many rows of the query `right` look identical to a row of the query `left`:
    the same value in every mapped column, each row matched once."""
    mapped = list(dict.fromkeys(columns.values()))
    values = ", ".join(f"CAST({sql.quoted(column)} AS VARCHAR) AS c{index}"
                       for index, column in enumerate(mapped))
    on = " AND ".join(f"a.c{index} IS NOT DISTINCT FROM b.c{index}"
                      for index in range(len(mapped)))
    return _count(con, (
        f"SELECT coalesce(sum(least(a.n, b.n)), 0) FROM "
        f"(SELECT {values}, count(*) AS n FROM ({left}) GROUP BY ALL) AS a JOIN "
        f"(SELECT {values}, count(*) AS n FROM ({right}) GROUP BY ALL) AS b ON {on}"
    ))


def _shared(
    earlier: tuple[Any, date | None, date | None] | None,
    later: tuple[Any, date | None, date | None] | None,
) -> tuple[date, date] | None:
    """The days two files' date ranges share, or None."""
    if earlier is None or later is None:
        return None
    (_, earlier_first, earlier_last), (_, later_first, later_last) = earlier, later
    if None in (earlier_first, earlier_last, later_first, later_last):
        return None
    assert earlier_first and earlier_last and later_first and later_last
    first, last = max(earlier_first, later_first), min(earlier_last, later_last)
    return (first, last) if first <= last else None


def _merged(ranges: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Date ranges joined where they touch or overlap, in order."""
    merged: list[tuple[date, date]] = []
    for first, last in sorted(ranges):
        if merged and first <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None
