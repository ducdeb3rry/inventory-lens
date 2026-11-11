"""The Method Registry: each Segmentation Method declares its Method Requirements, its
parameters (as Defaults keys) and its classing logic."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens.defaults import Defaults
from inventory_lens.data_sources import MAX_ITEMS, MAX_MOVEMENTS
from inventory_lens.measurements import Measurements

MET, CAVEAT, UNMET = "met", "caveat", "unmet"

# A check gives a status and a sentence for the Analyst, with numbers from the data.
Check = Callable[[Measurements, Defaults], tuple[str, str]]

# A parameter's check gives what is wrong with a value, for the Analyst, or None.
Accepts = Callable[[Any], str | None]


@dataclass(frozen=True)
class Requirement:
    name: str
    description: str
    check: Check


@dataclass(frozen=True)
class Method:
    name: str
    description: str
    parameters: dict[str, Accepts]  # Defaults keys, in plan order, with their checks
    look_back: str  # the parameter giving the Look-back Window in weeks
    requirements: tuple[Requirement, ...]
    classify: Callable[[duckdb.DuckDBPyConnection, dict[str, Any], Measurements], list[dict[str, Any]]]


def one_of(*supported: str) -> Accepts:
    """Accepts only the `supported` values: the ones the engine implements."""
    def accepts(value: Any) -> str | None:
        if value in supported:
            return None
        return f"{shown(value)} is not supported. Supported: {', '.join(supported)}."
    return accepts


def whole_weeks(value: Any) -> str | None:
    """A Look-back Window is a whole number of weeks."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return None
    return f"{shown(value)} must be a whole number of weeks, at least 1."


def shown(value: Any) -> str:
    """A value as the Analyst wrote it, for a message: text quoted."""
    return repr(value) if isinstance(value, str) else str(value)


def _is_percentage(value: Any) -> bool:
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    )


# --- ABC by units picked ---------------------------------------------------------------

def _abc_cut_offs(value: Any) -> str | None:
    """Cut-offs on the cumulative share, in percent: A below B, both between 0 and 100,
    so that each class holds some share."""
    if not isinstance(value, dict) or set(value) != {"A", "B"}:
        return f"{shown(value)} needs a Cut-off for A and for B, such as {{A: 80, B: 95}}."
    for name in ("A", "B"):
        if not _is_percentage(value[name]):
            return f"{name} ({shown(value[name])}) must be a percentage, such as 80."
    a, b = value["A"], value["B"]
    if a <= 0:
        return f"A ({shown(a)}) must be above 0."
    if b <= a:
        return f"B ({shown(b)}) must be above A ({shown(a)}): it is the cumulative share at the end of B."
    if b >= 100:
        return f"B ({shown(b)}) must be below 100, so that C holds the rest."
    return None


_ABC_FIELDS = ("date", "client", "item_code", "quantity", "movement_type")


def _required_fields(measured: Measurements, _: Defaults) -> tuple[str, str]:
    mapped = measured.mapped_fields.get("movements", ())
    missing = [field for field in _ABC_FIELDS if field not in mapped]
    if missing:
        return UNMET, f"The Field Mapping does not map Movements' {', '.join(missing)}."
    return MET, "Movements map their date, Client, item code, quantity and Movement Type."


def _picks(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if not measured.pick_codes:
        types = ", ".join(measured.demand_types)
        return UNMET, (
            f"No movement code is mapped to a Movement Type that counts as demand ({types}), "
            "so there is no demand to rank Items by."
        )
    readable = measured.pick_movements - measured.unreadable_picks
    if readable <= 0:
        return UNMET, "No pick Movement has a readable date and quantity."
    window = measured.summary()["look_back_window"]
    if not measured.look_back_picks:
        return UNMET, (
            f"No pick Movement falls in the {measured.look_back_weeks}-week Look-back Window "
            f"({window['start']} to {window['end']}), so there is no recent demand to rank "
            "Items by."
        )
    if not measured.items_with_positive_picks:
        return UNMET, (
            f"No Item's picks in the Look-back Window add up to more than zero: "
            f"{measured.negative_picks:,} of the {measured.look_back_picks:,} picks there have "
            "negative quantities. If the WMS records picks as negative quantities, set the "
            "negative_quantities Data Treatment to absolute in the Segmentation Plan."
        )
    return MET, (
        f"{measured.look_back_picks:,} pick Movements (codes "
        f"{', '.join(measured.pick_codes)}) in the Look-back Window, {window['start']} to "
        f"{window['end']}."
    )


def _history(measured: Measurements, _: Defaults) -> tuple[str, str]:
    weeks = measured.look_back_weeks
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


def _pick_quantities(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.negative_picks:
        return CAVEAT, (
            f"{measured.negative_picks:,} pick Movements have negative quantities. They are "
            "netted against the Item's other picks, and an Item whose picks add up to zero "
            "or less is classed C with no share."
        )
    return MET, "No pick Movement has a negative quantity."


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
    if measured.items > MAX_ITEMS or measured.largest_data_source_rows > MAX_MOVEMENTS:
        return UNMET, (
            f"The data holds {measured.items:,} Items and up to "
            f"{measured.largest_data_source_rows:,} rows in one Data Source; Inventory Lens "
            f"supports about {MAX_ITEMS:,} Items and {MAX_MOVEMENTS:,} Movements."
        )
    return MET, f"{measured.items:,} Items, within the supported scale."


def _classify_abc(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> list[dict[str, Any]]:
    """Class every Item by its share of units picked in the Look-back Window. Items are
    ranked by units picked, most first, then by Client and item code. Only Items whose
    picks add up to more than zero hold a share; the others are C."""
    if parameters["abc.basis"] != "units_picked" or parameters["abc.cut_off_rule"] != "cumulative_share":
        raise ValueError("Only ABC by cumulative share of units picked is implemented.")
    if parameters["abc.boundary_item"] != "lower_class":
        raise ValueError("Only the lower-class boundary rule is implemented.")
    universe = (
        "SELECT DISTINCT client, item_code FROM movements "
        "WHERE client IS NOT NULL AND item_code IS NOT NULL"
    )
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
        [list(parameters["demand.movement_types"]), measured.look_back_start, measured.latest],
    ).fetchall()
    cut_offs = [Decimal(parameters["abc.cut_offs"][name]) for name in ("A", "B")]
    total = sum((Decimal(units) for _, _, units in rows if units > 0), Decimal(0))
    members = {"A": 0, "B": 0, "C": 0}
    classed, running = [], Decimal(0)
    for rank, (client, item_code, units) in enumerate(rows, start=1):
        units = Decimal(units)
        if units > 0:
            before, running = running, running + units
            class_ = _abc_class(before, running, total, cut_offs, members)
        else:
            class_ = "C"
        members[class_] += 1
        classed.append({
            "rank": rank,
            "client": client,
            "item_code": item_code,
            "units_picked": units,
            "share": units / total if units > 0 else Decimal(0),
            "cumulative_share": running / total if total > 0 else Decimal(0),
            "abc_class": class_,
        })
    return classed


def _abc_class(
    before: Decimal, running: Decimal, total: Decimal, cut_offs: list[Decimal],
    members: dict[str, int],
) -> str:
    """The class of an Item that takes the running total of units picked from `before`
    to `running`. Classes fill in order, A then B then C: the class being filled is the
    first whose Cut-off the running total has not reached yet. An Item that takes the
    total past that Cut-off goes one class down (SAP EWM's boundary rule), unless the class
    has no Items yet, so that the top Item is never pushed out of an empty A."""
    names = ["A", "B", "C"]
    filling = 0
    while filling < 2 and before * 100 >= cut_offs[filling] * total:
        filling += 1
    if filling < 2 and running * 100 > cut_offs[filling] * total and members[names[filling]]:
        return names[filling + 1]
    return names[filling]


ABC = Method(
    name="ABC",
    description="Classes Items by their share of units picked: A, B and C.",
    parameters={
        "abc.basis": one_of("units_picked"),
        "abc.cut_off_rule": one_of("cumulative_share"),
        "abc.cut_offs": _abc_cut_offs,
        "abc.boundary_item": one_of("lower_class"),
        "abc.look_back_weeks": whole_weeks,
    },
    look_back="abc.look_back_weeks",
    requirements=(
        Requirement("required_fields", "Movements map date, Client, item code, quantity and "
                    "Movement Type.", _required_fields),
        Requirement("picks", "The Look-back Window holds picks with a readable date and a "
                    "positive quantity.", _picks),
        Requirement("history", "Movements cover the Look-back Window.", _history),
        Requirement("readable_picks", "Every pick has a readable date and quantity.",
                    _readable_picks),
        Requirement("pick_quantities", "No pick has a negative quantity.", _pick_quantities),
        Requirement("movement_types", "Every Movement has a Movement Type.", _movement_types),
        Requirement("units_of_measure", "Units picked are counted in one Unit of Measure.",
                    _units_of_measure),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_abc,
)

REGISTRY = {method.name: method for method in (ABC,)}
