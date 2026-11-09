"""The Method Registry: each Segmentation Method declares its Method Requirements, its
parameters (as Defaults keys) and its classing logic."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens.defaults import Defaults
from inventory_lens.measurements import MAX_ITEMS, MAX_ROWS, Measurements

MET, CAVEAT, UNMET = "met", "caveat", "unmet"

# A check gives a status and a sentence for the Analyst, with numbers from the data.
Check = Callable[[Measurements, Defaults], tuple[str, str]]


@dataclass(frozen=True)
class Requirement:
    name: str
    description: str
    check: Check


@dataclass(frozen=True)
class Method:
    name: str
    description: str
    parameters: tuple[str, ...]  # Defaults keys, in plan order
    requirements: tuple[Requirement, ...]
    classify: Callable[[duckdb.DuckDBPyConnection, dict[str, Any], Measurements], list[dict[str, Any]]]


# --- ABC by units picked ---------------------------------------------------------------

_ABC_FIELDS = ("date", "client", "item_code", "quantity", "movement_type")


def _required_fields(measured: Measurements, _: Defaults) -> tuple[str, str]:
    mapped = measured.mapped_fields.get("movements", ())
    missing = [field for field in _ABC_FIELDS if field not in mapped]
    if missing:
        return UNMET, f"The Field Mapping does not map Movements' {', '.join(missing)}."
    return MET, "Movements map their date, Client, item code, quantity and Movement Type."


def _picks(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if not measured.pick_codes:
        return UNMET, (
            "No movement code is mapped to the pick Movement Type, so there is no demand "
            "to rank Items by."
        )
    readable = measured.pick_movements - measured.unreadable_picks
    if readable <= 0:
        return UNMET, "No pick Movement has a readable date and quantity."
    return MET, (
        f"{measured.pick_movements:,} pick Movements (codes {', '.join(measured.pick_codes)})."
    )


def _history(measured: Measurements, defaults: Defaults) -> tuple[str, str]:
    weeks = int(defaults.value("abc.look_back_weeks"))
    days = measured.history_days
    if days >= weeks * 7:
        return MET, f"{days:,} days of Movements cover the {weeks}-week Look-back Window."
    return CAVEAT, (
        f"Only {days:,} days of Movements, less than the {weeks}-week Look-back Window. ABC "
        "uses all of it, so Items with seasonal demand may be classed by part of their year."
    )


def _readable_picks(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.unreadable_picks:
        return CAVEAT, (
            f"{measured.unreadable_picks:,} of {measured.pick_movements:,} pick Movements "
            "have a date or quantity that cannot be read, and are left out of ABC."
        )
    return MET, "Every pick Movement has a readable date and quantity."


def _movement_types(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.unmapped_movements:
        codes = ", ".join(measured.unmapped_codes) or "none"
        return CAVEAT, (
            f"{measured.unmapped_movements:,} Movements have no Movement Type (codes: "
            f"{codes}) and do not count as picks."
        )
    return MET, "Every Movement has a Movement Type."


def _units_of_measure(measured: Measurements, _: Defaults) -> tuple[str, str]:
    units = measured.units_of_measure
    if units is None:
        return MET, "No Unit of Measure is mapped, so units picked are taken as comparable."
    if len(units) > 1:
        return CAVEAT, (
            f"Items are counted in {len(units)} Units of Measure ({', '.join(units)}), so "
            "units picked are not comparable across all Items (Bartholdi & Hackman, "
            "§14.2.3, p. 241)."
        )
    return MET, "Every Item is counted in the same Unit of Measure."


def _scale(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.items > MAX_ITEMS or measured.largest_data_source_rows > MAX_ROWS:
        return UNMET, (
            f"The data holds {measured.items:,} Items and up to "
            f"{measured.largest_data_source_rows:,} rows in one Data Source; Inventory Lens "
            f"supports about {MAX_ITEMS:,} Items and {MAX_ROWS:,} Movements."
        )
    return MET, f"{measured.items:,} Items, within the supported scale."


def _classify_abc(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> list[dict[str, Any]]:
    """Class every Item by its share of units picked in the Look-back Window. Items are
    ranked by units picked, most first, then by Client and item code."""
    if parameters["abc.basis"] != "units_picked" or parameters["abc.cut_off_rule"] != "cumulative_share":
        raise ValueError("Only ABC by cumulative share of units picked is implemented.")
    if parameters["abc.boundary_item"] != "lower_class":
        raise ValueError("Only the lower-class boundary rule is implemented.")
    start: date | None = measured.window_start(int(parameters["abc.look_back_weeks"]))
    universe = "SELECT client, item_code FROM movements WHERE client IS NOT NULL AND item_code IS NOT NULL"
    if "item_master" in measured.mapped_fields:
        universe = f"SELECT client, item_code FROM item_master UNION {universe}"
    rows = con.execute(
        f"WITH universe AS ({universe}), demand AS ("
        "  SELECT client, item_code, sum(quantity) AS units FROM movements"
        "  WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity IS NOT NULL"
        "  AND date BETWEEN $2 AND $3 GROUP BY ALL)"
        " SELECT u.client, u.item_code, coalesce(d.units, 0) AS units FROM universe AS u"
        " LEFT JOIN demand AS d USING (client, item_code)"
        " ORDER BY units DESC, u.client, u.item_code",
        [list(parameters["demand.movement_types"]), start, measured.latest],
    ).fetchall()
    limits = {name: Decimal(limit) for name, limit in parameters["abc.cumulative_limits"].items()}
    total = sum((Decimal(units) for _, _, units in rows), Decimal(0))
    classed, running = [], Decimal(0)
    for rank, (client, item_code, units) in enumerate(rows, start=1):
        units = Decimal(units)
        running += units
        if units <= 0 or total <= 0:
            class_ = "C"
        elif running * 100 <= limits["A"] * total:  # SAP's boundary rule: the Item that
            class_ = "A"  # takes the running total past a Cut-off goes to the next class
        elif running * 100 <= limits["B"] * total:
            class_ = "B"
        else:
            class_ = "C"
        classed.append({
            "rank": rank,
            "client": client,
            "item_code": item_code,
            "units_picked": units,
            "share": units / total if total > 0 else Decimal(0),
            "cumulative_share": running / total if total > 0 else Decimal(0),
            "abc_class": class_,
        })
    return classed


ABC = Method(
    name="ABC",
    description="Classes Items by their share of units picked: A, B and C.",
    parameters=(
        "abc.basis", "abc.cut_off_rule", "abc.cumulative_limits", "abc.boundary_item",
        "abc.look_back_weeks",
    ),
    requirements=(
        Requirement("required_fields", "Movements map date, Client, item code, quantity and "
                    "Movement Type.", _required_fields),
        Requirement("picks", "Some Movements are picks with a readable date and quantity.", _picks),
        Requirement("history", "Movements cover the Look-back Window.", _history),
        Requirement("readable_picks", "Every pick has a readable date and quantity.",
                    _readable_picks),
        Requirement("movement_types", "Every Movement has a Movement Type.", _movement_types),
        Requirement("units_of_measure", "Units picked are counted in one Unit of Measure.",
                    _units_of_measure),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_abc,
)

REGISTRY = {method.name: method for method in (ABC,)}
