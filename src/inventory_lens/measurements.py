"""What the data measures, for checking Method Requirements (never what was stated)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import duckdb

from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.criticality import VedClasses
from inventory_lens.data_issues import DataIssues


@dataclass(frozen=True)
class Measurements:
    mapped_fields: dict[str, tuple[str, ...]]  # part -> mapped Canonical Model fields
    movements: int
    earliest: date | None  # of every Movement with a readable date
    latest: date | None
    demand_types: tuple[str, ...]  # the Movement Types that count as demand
    pick_codes: tuple[str, ...]  # movement codes mapped to a demand Movement Type
    pick_movements: int
    unreadable_picks: int  # picks whose date or quantity cannot be read
    look_back_weeks: int  # 0 for a method with no Look-back Window
    look_back_picks: int  # readable picks in the Look-back Window
    negative_picks: int  # of those, the ones with a negative quantity
    items_with_positive_picks: int  # Items whose picks in the window sum above zero
    unmapped_movements: int  # Movements whose code has no Movement Type
    unmapped_codes: tuple[str, ...]
    units_of_measure: tuple[str, ...] | None  # None when not mapped
    # Order references, dimensions and prices, for the ABC Bases other than units picked
    # and for HML (see `_bases_and_prices`). Picks "in the window" are the readable picks
    # in the Look-back Window, as `look_back_picks` counts them.
    order_references: bool  # whether the Field Mapping maps Movements' order reference
    order_lines: bool  # whether it maps their order line
    picks_with_order_reference: int  # of all pick Movements
    look_back_picks_without_order_reference: int
    dimensions_not_mapped: tuple[str, ...]  # of length, width and height
    items_with_cube: int  # Items whose length, width and height can all be read
    look_back_picks_without_cube: int  # picks in the window of Items with no Cube
    price_field: str | None  # unit_price; else unit_cost; None when neither is mapped
    items_with_unit_price: int  # Items whose unit price (from `price_field`) can be read
    look_back_picks_without_unit_price: int  # picks in the window of Items with none
    items: int
    clients: int  # distinct Clients in the Movements and the Item Master
    sites: int  # distinct Sites the Movements name
    unsited_picks: int  # picks whose Movement names no Site
    largest_data_source_rows: int
    # Each Item's VED class from the Interview's Criticality Rules and the classes the
    # Analyst confirmed, as applied to the data (see segmentation).
    ved_classes: VedClasses | None = None
    # The data issues Profiling detects, before any Data Treatment, when measured for the
    # Data Landscape (see segmentation.measure_landscape).
    data_issues: DataIssues | None = None

    @property
    def history_days(self) -> int:
        if self.earliest is None or self.latest is None:
            return 0
        return (self.latest - self.earliest).days + 1

    @property
    def look_back_start(self) -> date | None:
        """The first day of the Look-back Window: the last `look_back_weeks` weeks (7
        days each) ending on and including the latest Movement date, or the earliest
        date when there is less history than that."""
        return _look_back_start(self.earliest, self.latest, self.look_back_weeks)

    @property
    def look_back_days(self) -> int:
        """How many days the Look-back Window spans."""
        if self.look_back_start is None or self.latest is None:
            return 0
        return (self.latest - self.look_back_start).days + 1

    def summary(self) -> dict[str, Any]:
        return {
            "movements": self.movements,
            "earliest_date": self.earliest.isoformat() if self.earliest else None,
            "latest_date": self.latest.isoformat() if self.latest else None,
            "history_days": self.history_days,
            "pick_movements": self.pick_movements,
            "unreadable_picks": self.unreadable_picks,
            "look_back_window": {
                "start": self.look_back_start.isoformat() if self.look_back_start else None,
                "end": self.latest.isoformat() if self.latest else None,
            } if self.look_back_weeks else None,
            "look_back_picks": self.look_back_picks,
            "negative_picks": self.negative_picks,
            "unmapped_movements": self.unmapped_movements,
            "items": self.items,
        }


def _look_back_start(earliest: date | None, latest: date | None, weeks: int) -> date | None:
    if earliest is None or latest is None or weeks < 1:  # no Look-back Window
        return None
    return max(earliest, latest - timedelta(days=weeks * 7 - 1))


def measure(
    con: duckdb.DuckDBPyConnection,
    confirmed: ConfirmedMapping,
    demand_types: list[str],
    look_back_weeks: int,
) -> Measurements:
    """Measure the canonical views that `canonical.load` created on `con`."""
    demand = [code for code, type_ in sorted(confirmed.movement_types.items()) if type_ in demand_types]
    row = con.execute(
        "SELECT count(*), min(date), max(date), "
        "count(*) FILTER (movement_type IN (SELECT unnest($1::VARCHAR[]))), "
        "count(*) FILTER (movement_type IN (SELECT unnest($1::VARCHAR[])) "
        "AND (date IS NULL OR quantity IS NULL)), "
        "count(*) FILTER (movement_type IS NULL), count(DISTINCT site), "
        "count(*) FILTER (movement_type IN (SELECT unnest($1::VARCHAR[])) AND site IS NULL) "
        "FROM movements",
        [demand_types],
    ).fetchall()[0]
    start = _look_back_start(row[1], row[2], look_back_weeks)
    picks = con.execute(
        "WITH picks AS (SELECT client, item_code, quantity FROM movements "
        "WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity IS NOT NULL "
        "AND date BETWEEN $2 AND $3) "
        "SELECT (SELECT count(*) FROM picks), "
        "(SELECT count(*) FROM picks WHERE quantity < 0), "
        "(SELECT count(*) FROM (SELECT client, item_code FROM picks GROUP BY ALL "
        "HAVING sum(quantity) > 0))",
        [demand_types, start, row[2]],
    ).fetchall()[0]
    unmapped_codes = tuple(
        str(code) for (code,) in con.execute(
            "SELECT DISTINCT movement_code FROM movements WHERE movement_type IS NULL "
            "AND movement_code IS NOT NULL ORDER BY 1"
        ).fetchall()
    )
    units: tuple[str, ...] | None = None
    if "unit_of_measure" in confirmed.mapping.get("item_master", {}).get("columns", {}):
        units = tuple(
            str(unit) for (unit,) in con.execute(
                "SELECT DISTINCT unit_of_measure FROM item_master "
                "WHERE unit_of_measure IS NOT NULL ORDER BY 1"
            ).fetchall()
        )
    client_sources = ["SELECT client FROM movements"]
    if confirmed.has("item_master"):
        client_sources.append("SELECT client FROM item_master")
    (clients,) = con.execute(
        f"SELECT count(DISTINCT client) FROM ({' UNION '.join(client_sources)}) "
        "WHERE client IS NOT NULL"
    ).fetchall()[0]
    evidence = confirmed.evidence
    bases = _bases_and_prices(con, confirmed, demand_types, start, row[2])
    return Measurements(
        mapped_fields={part: tuple(spec["columns"]) for part, spec in confirmed.mapping.items()},
        movements=int(row[0]),
        earliest=row[1],
        latest=row[2],
        demand_types=tuple(demand_types),
        pick_codes=tuple(demand),
        pick_movements=int(row[3]),
        unreadable_picks=int(row[4]),
        look_back_weeks=look_back_weeks,
        look_back_picks=int(picks[0]),
        negative_picks=int(picks[1]),
        items_with_positive_picks=int(picks[2]),
        unmapped_movements=int(row[5]),
        unmapped_codes=unmapped_codes,
        units_of_measure=units,
        **bases,
        items=int(evidence["items"]["count"]),
        clients=int(clients),
        sites=int(row[6]),
        unsited_picks=int(row[7]),
        largest_data_source_rows=max(int(part["rows"]) for part in evidence["parts"].values()),
    )


# --- Order references, dimensions and prices -----------------------------------------------

DIMENSIONS = ("length", "width", "height")


def price_field(mapped_fields: dict[str, tuple[str, ...]]) -> str | None:
    """Which Item Master field gives an Item's unit price: unit_price, or unit_cost
    where the Field Mapping maps no unit price; None when it maps neither."""
    mapped = mapped_fields.get("item_master", ())
    return next((field for field in ("unit_price", "unit_cost") if field in mapped), None)


def item_values(mapped_fields: dict[str, tuple[str, ...]]) -> str:
    """A query giving one row per Item in the Item Master, with its length, width,
    height and unit price (from `price_field`); NULL where they cannot be read. An Item
    listed more than once takes the largest of each."""
    field = price_field(mapped_fields)
    if "item_master" not in mapped_fields:
        return (
            "SELECT CAST(NULL AS VARCHAR) AS client, CAST(NULL AS VARCHAR) AS item_code, "
            "CAST(NULL AS DECIMAL(38, 6)) AS length, CAST(NULL AS DECIMAL(38, 6)) AS width, "
            "CAST(NULL AS DECIMAL(38, 6)) AS height, "
            "CAST(NULL AS DECIMAL(38, 6)) AS unit_price WHERE false"
        )
    price = field or "CAST(NULL AS DECIMAL(38, 6))"
    return (
        "SELECT client, item_code, max(length) AS length, max(width) AS width, "
        f"max(height) AS height, max({price}) AS unit_price FROM item_master GROUP BY ALL"
    )


def _bases_and_prices(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, demand_types: list[str],
    start: date | None, end: date | None,
) -> dict[str, Any]:
    mapped_fields = {part: tuple(spec["columns"]) for part, spec in confirmed.mapping.items()}
    movements = mapped_fields["movements"]
    item_master = mapped_fields.get("item_master", ())
    no_cube = " OR ".join(f"{dimension} IS NULL" for dimension in DIMENSIONS)
    (with_reference,) = con.execute(
        "SELECT count(*) FROM movements WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) "
        "AND order_ref IS NOT NULL",
        [demand_types],
    ).fetchall()[0]
    items = con.execute(
        f"SELECT count(*) FILTER (NOT ({no_cube})), count(*) FILTER (unit_price IS NOT NULL) "
        f"FROM ({item_values(mapped_fields)})"
    ).fetchall()[0]
    window = con.execute(
        f"WITH items AS ({item_values(mapped_fields)}), picks AS ("
        "  SELECT client, item_code, order_ref FROM movements"
        "  WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity IS NOT NULL"
        "  AND date BETWEEN $2 AND $3)"
        f" SELECT count(*) FILTER (order_ref IS NULL), count(*) FILTER ({no_cube}),"
        " count(*) FILTER (unit_price IS NULL)"
        " FROM picks AS p LEFT JOIN items AS i USING (client, item_code)",
        [demand_types, start, end],
    ).fetchall()[0]
    return {
        "order_references": "order_ref" in movements,
        "order_lines": "order_line" in movements,
        "picks_with_order_reference": int(with_reference),
        "look_back_picks_without_order_reference": int(window[0]),
        "dimensions_not_mapped": tuple(d for d in DIMENSIONS if d not in item_master),
        "items_with_cube": int(items[0]),
        "look_back_picks_without_cube": int(window[1]),
        "price_field": price_field(mapped_fields),
        "items_with_unit_price": int(items[1]),
        "look_back_picks_without_unit_price": int(window[2]),
    }
