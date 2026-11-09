"""Field Mapping: heuristic candidates for which column supplies each Canonical Model
field, and deterministic validation of a proposed Field Mapping (ADR-0001).

The LLM refines the candidates into a proposal; the engine validates the proposal and
returns the evidence; the Analyst confirms or corrects it.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar, cast

import duckdb

from inventory_lens import data_sources, sql
from inventory_lens.canonical_model import (
    DATE,
    FIELDS,
    ITEM_IDENTITY,
    INTEGER,
    MOVEMENT_TYPES,
    NUMBER,
    PARTS,
    TEXT,
    header_match,
    movement_type_of,
)
from inventory_lens.errors import EngineError
from inventory_lens.profiler import column_type

# A text column is taken to hold dates or numbers when at least this share of its values
# parse as such, and to hold movement codes when at least this share of its rows carry
# codes the dictionary knows.
MIN_PARSE_SHARE = 0.9
MIN_KNOWN_CODE_SHARE = 0.5
# At most this many distinct movement codes, and this many examples of missing Items or
# shared item codes, are listed.
MAX_CODES = 50
MAX_EXAMPLES = 10

# Tried in this order; when two formats read the same share of values (for example a
# column whose days are all 12 or less), the first one is chosen and the other is
# reported as an alternative reading.
DATE_FORMATS = (
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d",
    "%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
    "%m/%d/%Y", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M",
    "%d-%m-%Y", "%d.%m.%Y", "%Y%m%d",
)

T = TypeVar("T")


class FieldMappingError(EngineError):
    """A Field Mapping that cannot be validated, phrased for the Analyst."""


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 6)


def _memoized(method: Callable[..., T]) -> Callable[..., T]:
    """Cache a `_Source` method's result per instance, so a column is checked once."""

    @functools.wraps(method)
    def wrapper(self: _Source, *args: Any) -> T:
        key = (method.__name__, *args)
        if key not in self._memo:
            self._memo[key] = method(self, *args)
        return cast(T, self._memo[key])

    return wrapper


@dataclass(frozen=True)
class DateReading:
    rate: float | None
    format: str | None  # None when no text format reads the dates (or there is no text)
    also_parses_as: tuple[str, ...] = ()


class _Source:
    """One Data Source loaded into DuckDB as the view `view`, with its column checks."""

    def __init__(self, con: duckdb.DuckDBPyConnection, record: dict[str, Any], view: str):
        self.con, self.record, self.view = con, record, view
        self._memo: dict[tuple[Any, ...], Any] = {}
        self.fingerprint = data_sources.fingerprint(Path(record["path"]))
        try:
            relation = data_sources.read(con, record, f"{view}_sheet")
        except duckdb.Error as error:
            raise data_sources.unreadable(record, error) from error
        self.types: dict[str, str] = {}
        if relation is not None:
            relation.create_view(view)
            self.types = {
                str(name): column_type(str(duckdb_type))
                for name, duckdb_type, *_ in con.execute(f"DESCRIBE {view}").fetchall()
            }

    @property
    def name(self) -> str:
        return str(self.record["name"])

    def row(self, query: str, parameters: list[Any] | None = None) -> tuple[Any, ...]:
        """The one row `query` returns, fetched in full so the connection is free for the
        next read."""
        (found,) = self.con.execute(query, parameters).fetchall()
        return tuple(found)

    def scalar(self, query: str) -> Any:
        return self.row(query)[0]

    @functools.cached_property
    def rows(self) -> int:
        return int(self.scalar(f"SELECT count(*) FROM {self.view}")) if self.types else 0

    @_memoized
    def present(self, column: str) -> int:
        return int(self.scalar(f"SELECT count({sql.quoted(column)}) FROM {self.view}"))

    @_memoized
    def conformance(self, column: str, kind: str, date_format: str | None = None) -> float | None:
        """The share of the column's values that conform to `kind`, or None if it has no
        values. Dates written as text are read with `date_format`, or else the
        best-fitting format."""
        present = self.present(column)
        if not present:
            return None
        if kind == TEXT:
            return 1.0
        if kind == DATE:
            return self.dates(column, date_format).rate
        type_, quoted = self.types[column], sql.quoted(column)
        native = {NUMBER: ("integer", "decimal"), INTEGER: ("integer",)}[kind]
        if type_ in native:
            return 1.0
        if type_ == "text":
            target = "DOUBLE" if kind == NUMBER else "BIGINT"
            parsed = f"count(try_cast(trim({quoted}) AS {target}))"
        elif kind == INTEGER and type_ == "decimal":
            parsed = f"count(*) FILTER ({quoted} = round({quoted}))"
        else:
            return 0.0
        return _rate(int(self.scalar(f"SELECT {parsed} FROM {self.view}")), present)

    @_memoized
    def dates(self, column: str, date_format: str | None = None) -> DateReading:
        present = self.present(column)
        type_ = self.types[column]
        if not present:
            return DateReading(None, None)
        if type_ == "boolean":
            return DateReading(0.0, None)
        native = type_ in ("date", "datetime")
        if native and self.record["format"] != "csv":
            # Parquet and Excel store real dates, so there is no text to read a format from.
            if date_format:
                raise FieldMappingError(
                    f"{column!r} in {self.name} already holds dates, so it takes no "
                    "date_format. Leave date_format out for this part."
                )
            return DateReading(1.0, None)
        # The CSV reader may have taken text such as 01/02/2025 as dates in a format of
        # its own choosing, so check the text it read them from.
        view = self._csv_text_view() if native else self.view
        text = f"trim(CAST({sql.quoted(column)} AS VARCHAR))"
        formats = (date_format,) if date_format else DATE_FORMATS
        try:
            counts = self.row(
                "SELECT "
                + ", ".join(f"count(try_strptime({text}, ${i + 1}))" for i in range(len(formats)))
                + f" FROM {view}",
                list(formats),
            )
        except duckdb.Error as error:
            raise FieldMappingError(
                f"{date_format!r} is not a usable date format: {error}"
            ) from error
        if date_format:
            return DateReading(_rate(counts[0], present), date_format)
        best = max(counts)
        if native and best < present:
            return DateReading(1.0, None)  # read as dates, in a format not in DATE_FORMATS
        if not best:
            return DateReading(0.0, None)
        tied = [fmt for fmt, count in zip(DATE_FORMATS, counts) if count == best]
        return DateReading(_rate(best, present), tied[0], tuple(tied[1:]))

    @_memoized
    def _csv_text_view(self) -> str:
        view = f"{self.view}_text"
        self.con.read_csv(
            self.record["path"], header=True, all_varchar=True, sample_size=-1
        ).create_view(view)
        return view

    @_memoized
    def codes(self, column: str) -> tuple[list[tuple[str, int]], int]:
        """The column's most frequent distinct values with their row counts, most rows
        first, and how many distinct values it has in all."""
        quoted = sql.quoted(column)
        distinct = int(self.scalar(f"SELECT count(DISTINCT {quoted}) FROM {self.view}"))
        # Positional GROUP BY and ORDER BY, so that a column named like an alias (a header
        # "code" or "rows") cannot be bound instead of it.
        found = self.con.execute(
            f"SELECT CAST({quoted} AS VARCHAR), count(*) FROM {self.view} "
            f"WHERE {quoted} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {MAX_CODES}"
        ).fetchall()
        return [(str(code), int(rows)) for code, rows in found], distinct

    @_memoized
    def few_distinct(self, column: str) -> bool:
        """Whether the column has few enough distinct values to be a code column. The
        estimate only spares counting high-cardinality columns exactly."""
        estimate = self.scalar(f"SELECT approx_count_distinct({sql.quoted(column)}) FROM {self.view}")
        return int(estimate) <= 2 * MAX_CODES and self.codes(column)[1] <= MAX_CODES

    def known_code_share(self, column: str) -> float:
        present = self.present(column)
        if not present or not self.few_distinct(column):
            return 0.0
        known = sum(rows for code, rows in self.codes(column)[0] if movement_type_of(code))
        return known / present

    def code_evidence(self, column: str) -> dict[str, Any]:
        codes, distinct = self.codes(column)
        evidence: dict[str, Any] = {
            "codes": [
                {"code": code, "rows": rows, "movement_type": movement_type_of(code)}
                for code, rows in codes
            ]
        }
        if distinct > len(codes):
            evidence["codes_not_shown"] = distinct - len(codes)
        return evidence


# --- heuristic candidates --------------------------------------------------------------

_HEADER_RANK = {"exact": 0, "partial": 1, None: 2}


def suggest(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Heuristic candidate columns for each Canonical Model field, per Data Source."""
    suggestions = []
    with duckdb.connect() as con:
        for record in records:
            suggestions.append(_suggest(_Source(con, record, "source")))
            con.execute("DROP VIEW IF EXISTS source")
    return {"data_sources": suggestions}


def _suggest(source: _Source) -> dict[str, Any]:
    columns = list(source.types)
    candidates: dict[str, list[dict[str, Any]]] = {}
    for field_name, field in FIELDS.items():
        ranked: list[tuple[tuple[int, ...], dict[str, Any]]] = []
        for position, column in enumerate(columns):
            match = header_match(column, field_name)
            basis = ["header"] if match else []
            if field_name == "movement_type" and source.known_code_share(column) >= MIN_KNOWN_CODE_SHARE:
                basis.append("values")
            if not basis or not _plausible(source, column, field.kind):
                continue
            candidate: dict[str, Any] = {"column": column, "basis": basis}
            if field_name == "movement_type":
                candidate.update(source.code_evidence(column))
            rank = (_HEADER_RANK[match], 0 if "values" in basis else 1, position)
            ranked.append((rank, candidate))
        if not ranked and field.kind == DATE:
            # Type sniffing: with no header to go on, any column that reads as dates.
            ranked = [
                ((position,), {"column": column, "basis": ["type"]})
                for position, column in enumerate(columns)
                if _plausible(source, column, DATE)
            ]
        if ranked:
            candidates[field_name] = [candidate for _, candidate in sorted(ranked, key=lambda r: r[0])]
    return {
        "name": source.name,
        "likely_part": _likely_part(set(candidates)),
        "candidates": candidates,
    }


def _plausible(source: _Source, column: str, kind: str) -> bool:
    rate = source.conformance(column, kind)
    return rate is not None and rate >= MIN_PARSE_SHARE


def _likely_part(fields: set[str]) -> str | None:
    has_item = "item_code" in fields
    if has_item and {"date", "quantity", "movement_type"} <= fields:
        return "movements"
    if has_item and {"date", "quantity"} <= fields:
        return "stock_snapshots"
    if has_item:
        return "item_master"
    if "location" in fields:
        return "locations"
    return None


# --- validation ------------------------------------------------------------------------


@dataclass(frozen=True)
class PartMapping:
    part: str
    data_source: str
    columns: dict[str, str]  # Canonical Model field -> column
    movement_types: dict[str, str]  # movement code -> Movement Type (Movements only)
    date_format: str | None  # how a text date column is read; None picks the best fit


def parse(mapping: dict[str, Any]) -> list[PartMapping]:
    """Check the shape of a proposed Field Mapping: known parts and fields, every
    required field mapped, and Movement Types from the Canonical Model."""
    if not isinstance(mapping, dict) or not mapping:
        raise FieldMappingError(
            "A Field Mapping maps one or more parts of the Canonical Model ("
            + ", ".join(PARTS) + ") to a Data Source each."
        )
    unknown = sorted(set(mapping) - set(PARTS))
    if unknown:
        raise FieldMappingError(
            f"Unknown part(s) of the Canonical Model: {', '.join(unknown)}. "
            f"The parts are: {', '.join(PARTS)}."
        )
    if "movements" not in mapping:
        raise FieldMappingError("A Field Mapping must say which Data Source holds the Movements.")
    parsed = []
    for part, spec in mapping.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("data_source"), str):
            raise FieldMappingError(f"{part} needs a `data_source` and its `columns`.")
        columns = spec.get("columns") or {}
        if not isinstance(columns, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in columns.items()
        ):
            raise FieldMappingError(
                f"{part}.columns must map each Canonical Model field to a column name."
            )
        allowed = PARTS[part]
        extra = [field for field in columns if field not in allowed.fields]
        if extra:
            raise FieldMappingError(
                f"{part} has no field(s) {', '.join(extra)}. Its fields are: "
                + ", ".join(allowed.fields) + "."
            )
        missing = [field for field in allowed.required if field not in columns]
        if missing:
            raise FieldMappingError(
                f"{part} must map its required field(s): {', '.join(missing)}."
            )
        movement_types = spec.get("movement_types") or {}
        if movement_types and part != "movements":
            raise FieldMappingError("Only movements can map movement codes to Movement Types.")
        if not isinstance(movement_types, dict):
            raise FieldMappingError(
                "movements.movement_types must map each movement code to a Movement Type."
            )
        wrong = sorted(
            {str(type_) for type_ in movement_types.values()} - set(MOVEMENT_TYPES)
        )
        if wrong:
            raise FieldMappingError(
                f"Unknown Movement Type(s): {', '.join(wrong)}. The Movement Types are: "
                + ", ".join(MOVEMENT_TYPES) + "."
            )
        date_format = spec.get("date_format")
        if date_format is not None and (
            not isinstance(date_format, str) or "date" not in allowed.fields
        ):
            raise FieldMappingError(
                f"{part}.date_format must be a strptime format such as '%d/%m/%Y', and "
                "only parts with a date field take one."
            )
        parsed.append(PartMapping(
            part, spec["data_source"], dict(columns),
            {str(code): str(type_) for code, type_ in movement_types.items()},
            date_format or None,
        ))
    return parsed


def validate(parts: list[PartMapping], records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Deterministic evidence for a proposed Field Mapping, with the fingerprint of each
    Data Source as it was read. `records` holds the registered record of every Data Source
    the mapping names."""
    with duckdb.connect() as con:
        sources: dict[str, _Source] = {}
        for index, name in enumerate(dict.fromkeys(part.data_source for part in parts)):
            sources[name] = _Source(con, records[name], f"source_{index}")
        for part in parts:
            source = sources[part.data_source]
            absent = [column for column in part.columns.values() if column not in source.types]
            if absent:
                raise FieldMappingError(
                    f"{source.name} has no column(s) {', '.join(map(repr, absent))}. Its "
                    "columns are: " + (", ".join(map(repr, source.types)) or "none") + "."
                )
        evidence = {
            "parts": {part.part: _part_evidence(part, sources[part.data_source]) for part in parts},
        }
        evidence.update(_item_evidence(con, parts, sources))
        fingerprints = {name: source.fingerprint for name, source in sources.items()}
        return {"data_sources": fingerprints, "evidence": evidence}


def _item_evidence(
    con: duckdb.DuckDBPyConnection, parts: list[PartMapping], sources: dict[str, _Source]
) -> dict[str, Any]:
    """Join coverage, item codes shared across Clients, and the number of Items, all with
    an Item identified by its Client together with its item code."""
    with_items = [part for part in parts if set(ITEM_IDENTITY) <= set(part.columns)]
    for part in with_items:
        client, item_code = (part.columns[field] for field in ITEM_IDENTITY)
        items = sql.items(sources[part.data_source].view, client, item_code)
        con.execute(f"CREATE TEMP TABLE items_{part.part} AS {items}")
    union = " UNION ".join(f"SELECT client, item_code FROM items_{part.part}" for part in with_items)
    con.execute(f"CREATE TEMP TABLE all_items AS {union}")

    join_coverage: dict[str, Any] | None = None
    if any(part.part == "item_master" for part in with_items):
        join_coverage = {
            part.part: _join_coverage(con, part.part, sources[part.data_source].rows)
            for part in with_items
            if part.part != "item_master"
        }
    shared = con.execute(
        "SELECT item_code, list(client ORDER BY client) FROM all_items GROUP BY item_code "
        "HAVING count(*) > 1 ORDER BY item_code"
    ).fetchall()
    counted = con.execute("SELECT count(*) FROM all_items").fetchone()
    assert counted is not None
    return {
        "join_coverage": join_coverage,
        "shared_item_codes": {
            "count": len(shared),
            "examples": [
                {"item_code": code, "clients": list(clients)}
                for code, clients in shared[:MAX_EXAMPLES]
            ],
        },
        "items": data_sources.item_scale(int(counted[0]), what="The Field Mapping"),
    }


def _join_coverage(con: duckdb.DuckDBPyConnection, part: str, rows: int) -> dict[str, Any]:
    # items_<part> has one row per Item, so the join never repeats a row.
    found = con.execute(
        f"SELECT count(*), count(m.client), coalesce(sum(p.rows) FILTER (m.client IS NOT NULL), 0) "
        f"FROM items_{part} AS p LEFT JOIN items_item_master AS m "
        f"ON p.client = m.client AND p.item_code = m.item_code"
    ).fetchone()
    assert found is not None
    items, in_master_items, in_master_rows = (int(value) for value in found)
    missing = con.execute(
        f"SELECT client, item_code, rows FROM items_{part} "
        f"ANTI JOIN items_item_master USING (client, item_code) "
        f"ORDER BY rows DESC, client, item_code"
    ).fetchall()
    return {
        "row_coverage": _rate(in_master_rows, rows) if rows else None,
        "item_coverage": _rate(in_master_items, items) if items else None,
        "missing_items": len(missing),
        "missing_examples": [
            {"client": client, "item_code": code, "rows": int(count)}
            for client, code, count in missing[:MAX_EXAMPLES]
        ],
    }


def _part_evidence(part: PartMapping, source: _Source) -> dict[str, Any]:
    evidence = {
        "data_source": source.name,
        "rows": source.rows,
        "fields": {
            field: _field_evidence(source, column, FIELDS[field].kind, part.date_format)
            for field, column in part.columns.items()
        },
    }
    if part.part == "movements":
        evidence["movement_types"] = _movement_type_evidence(part, source)
    return evidence


def _movement_type_evidence(part: PartMapping, source: _Source) -> dict[str, Any]:
    column = part.columns["movement_type"]
    codes, distinct = source.codes(column)
    mapped = part.movement_types
    (covered,) = source.row(
        f"SELECT count(*) FROM {source.view} "
        f"WHERE list_contains(?, CAST({sql.quoted(column)} AS VARCHAR))",
        [sorted(mapped)],
    )
    unused = source.con.execute(
        f"SELECT code FROM unnest(?) AS mapped(code) WHERE code NOT IN "
        f"(SELECT CAST({sql.quoted(column)} AS VARCHAR) FROM {source.view} "
        f"WHERE {sql.quoted(column)} IS NOT NULL) ORDER BY code",
        [sorted(mapped)],
    ).fetchall()
    evidence: dict[str, Any] = {
        "coverage": _rate(int(covered), source.rows) if source.rows else None,
        "codes": [
            {"code": code, "rows": rows, "movement_type": mapped.get(code)}
            for code, rows in codes
        ],
    }
    if distinct > len(codes):
        evidence["codes_not_shown"] = distinct - len(codes)
    evidence["unused"] = [str(code) for (code,) in unused]
    return evidence


def _field_evidence(
    source: _Source, column: str, kind: str, date_format: str | None
) -> dict[str, Any]:
    rows = source.rows
    evidence: dict[str, Any] = {
        "column": column,
        "type": source.types[column],
        "missing_rate": _rate(rows - source.present(column), rows) if rows else 0.0,
        "type_conformance": source.conformance(column, kind, date_format),
    }
    if kind == DATE:
        reading = source.dates(column, date_format)
        evidence["date_parse_rate"] = reading.rate
        if reading.format:
            evidence["date_format"] = reading.format
        if reading.also_parses_as:
            evidence["also_parses_as"] = list(reading.also_parses_as)
    return evidence
