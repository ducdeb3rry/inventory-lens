"""The Method Registry: each Segmentation Method declares its Method Requirements, its
parameters (as Defaults keys) and its classing logic."""

from __future__ import annotations

import bisect
import calendar
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Any

import duckdb

from inventory_lens import criticality
from inventory_lens.defaults import Defaults
from inventory_lens.data_sources import MAX_ITEMS, MAX_MOVEMENTS
from inventory_lens.measurements import Measurements, item_values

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
class ItemClass:
    """One Item's class from one Segmentation Method, with the values it was classed by."""

    client: str
    item_code: str
    values: tuple[Any, ...]  # the method's `columns`, in order: numbers as Decimal or None
    class_: str


@dataclass(frozen=True)
class Classed:
    """A method's classes for every Item, in the method's own order, and what the method
    adds to its part of the Class Summary."""

    items: list[ItemClass]
    summary: dict[str, Any]


Classify = Callable[[duckdb.DuckDBPyConnection, dict[str, Any], Measurements], Classed]


@dataclass(frozen=True)
class Method:
    name: str
    description: str
    classes: tuple[str, ...]  # its classes, in order; each one letter
    columns: tuple[str, ...]  # what it classes by, in the classes file before its class
    parameters: dict[str, Accepts]  # Defaults keys, in plan order, with their checks
    # The parameter giving the Look-back Window in weeks; None for a method that does not
    # class by Movements, such as VED or HML.
    look_back: str | None
    requirements: tuple[Requirement, ...]
    classify: Classify
    # For a method whose description, columns, Method Requirements and classing depend on
    # one of its parameters, such as ABC on its ABC Basis: that parameter, and the method
    # as each of its values makes it.
    variants: tuple[str, dict[str, Method]] | None = None

    @property
    def class_column(self) -> str:
        return f"{self.name.lower()}_class"

    def configured(self, parameters: dict[str, Any]) -> Method:
        """The method as `parameters` (a plan's values, or the Defaults') make it."""
        if self.variants is None:
            return self
        key, by_value = self.variants
        return by_value.get(parameters[key], self)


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


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    )


def _exact(value: int | float) -> Decimal:
    """A Cut-off as the Analyst wrote it, so that 0.5 compares as exactly one half."""
    return Decimal(str(value))


def _rising_cut_offs(
    value: Any, names: tuple[str, str], example: str, check: Callable[[str, Any], str | None]
) -> str | None:
    """Two Cut-offs, the first above 0 and the second above the first, each passing
    `check` (given its name and value)."""
    first, second = names
    if not isinstance(value, dict) or set(value) != set(names):
        return f"{shown(value)} needs a Cut-off for {first} and for {second}, such as {example}."
    for name in names:
        problem = check(name, value[name])
        if problem:
            return problem
    if value[first] <= 0:
        return f"{first} ({shown(value[first])}) must be above 0."
    if value[second] <= value[first]:
        return (
            f"{second} ({shown(value[second])}) must be above {first} ({shown(value[first])})."
        )
    return None


# --- Method Requirements shared by the methods ---------------------------------------------

_DEMAND_FIELDS = ("date", "client", "item_code", "quantity", "movement_type")


def _required_fields(measured: Measurements, _: Defaults) -> tuple[str, str]:
    mapped = measured.mapped_fields.get("movements", ())
    missing = [field for field in _DEMAND_FIELDS if field not in mapped]
    if missing:
        return UNMET, f"The Field Mapping does not map Movements' {', '.join(missing)}."
    return MET, "Movements map their date, Client, item code, quantity and Movement Type."


def _no_readable_picks(measured: Measurements, purpose: str) -> str | None:
    """Why there are no picks to work with at all, or None."""
    if not measured.pick_codes:
        types = ", ".join(measured.demand_types)
        return (
            f"No movement code is mapped to a Movement Type that counts as demand ({types}), "
            f"so there is no demand to {purpose}."
        )
    if measured.pick_movements - measured.unreadable_picks <= 0:
        return "No pick Movement has a readable date and quantity."
    return None


def _demand_in_window(purpose: str) -> Check:
    """The Look-back Window holds picks that add up to more than zero for some Item:
    there is demand to `purpose`."""
    def check(measured: Measurements, _: Defaults) -> tuple[str, str]:
        problem = _no_readable_picks(measured, purpose)
        if problem:
            return UNMET, problem
        window = measured.summary()["look_back_window"]
        if not measured.look_back_picks:
            return UNMET, (
                f"No pick Movement falls in the {measured.look_back_weeks}-week Look-back "
                f"Window ({window['start']} to {window['end']}), so there is no recent demand "
                f"to {purpose}."
            )
        if not measured.items_with_positive_picks:
            return UNMET, (
                f"No Item's picks in the Look-back Window add up to more than zero: "
                f"{measured.negative_picks:,} of the {measured.look_back_picks:,} picks there "
                "have negative quantities. If the WMS records picks as negative quantities, "
                "set the negative_quantities Data Treatment to absolute in the Segmentation "
                "Plan."
            )
        return MET, (
            f"{measured.look_back_picks:,} pick Movements (codes "
            f"{', '.join(measured.pick_codes)}) in the Look-back Window, {window['start']} to "
            f"{window['end']}."
        )
    return check


def _readable_picks(name: str) -> Check:
    def check(measured: Measurements, _: Defaults) -> tuple[str, str]:
        if measured.unreadable_picks:
            return CAVEAT, (
                f"{measured.unreadable_picks:,} of {measured.pick_movements:,} pick Movements "
                f"have a date or quantity that cannot be read, and are left out of {name}."
            )
        return MET, "Every pick Movement has a readable date and quantity."
    return check


def _pick_quantities(consequence: str) -> Check:
    def check(measured: Measurements, _: Defaults) -> tuple[str, str]:
        if measured.negative_picks:
            return CAVEAT, (
                f"{measured.negative_picks:,} pick Movements have negative quantities. "
                f"{consequence}"
            )
        return MET, "No pick Movement has a negative quantity."
    return check


def _movement_types(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.unmapped_movements:
        codes = ", ".join(measured.unmapped_codes) or "none"
        return CAVEAT, (
            f"{measured.unmapped_movements:,} Movements have no Movement Type (codes: "
            f"{codes}) and do not count as picks."
        )
    return MET, "Every Movement has a Movement Type."


def _scale(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if measured.items > MAX_ITEMS or measured.largest_data_source_rows > MAX_MOVEMENTS:
        return UNMET, (
            f"The data holds {measured.items:,} Items and up to "
            f"{measured.largest_data_source_rows:,} rows in one Data Source; Inventory Lens "
            f"supports about {MAX_ITEMS:,} Items and {MAX_MOVEMENTS:,} Movements."
        )
    return MET, f"{measured.items:,} Items, within the supported scale."


# --- Items and Demand Periods -----------------------------------------------------------

def _universe(measured: Measurements) -> str:
    return _items("item_master" in measured.mapped_fields)


def _items(has_item_master: bool) -> str:
    """Every Item: those in the Item Master and those with any Movement."""
    universe = (
        "SELECT DISTINCT client, item_code FROM movements "
        "WHERE client IS NOT NULL AND item_code IS NOT NULL"
    )
    if has_item_master:
        universe = f"SELECT client, item_code FROM item_master UNION {universe}"
    return universe


def described_items(
    con: duckdb.DuckDBPyConnection, has_item_master: bool
) -> list[criticality.Item]:
    """Every Item with the description and category the Item Master gives it, if any,
    by Client and item code."""
    if not has_item_master:
        return [
            criticality.Item(client, item_code, None, None)
            for client, item_code in con.execute(
                f"{_items(False)} ORDER BY client, item_code"
            ).fetchall()
        ]
    rows = con.execute(
        f"WITH universe AS ({_items(True)}), described AS ("
        "  SELECT client, item_code, min(description) AS description,"
        "  min(category) AS category FROM item_master GROUP BY ALL)"
        " SELECT u.client, u.item_code, d.description, d.category FROM universe AS u"
        " LEFT JOIN described AS d USING (client, item_code) ORDER BY u.client, u.item_code"
    ).fetchall()
    return [criticality.Item(*row) for row in rows]


def demand_periods(start: date | None, end: date | None, period: str) -> list[tuple[date, date]]:
    """The whole Demand Periods (`week` or `month`) in the days `start` to `end`, counted
    back from `end`, most recent first, as (first day, last day). Days at the start too few
    to make a whole period are left out, so that every period counts fully."""
    if start is None or end is None:
        return []
    periods: list[tuple[date, date]] = []
    while True:
        k = len(periods)
        if period == "week":
            first, last = end - timedelta(days=7 * k + 6), end - timedelta(days=7 * k)
        else:
            first = _months_back(end, k + 1) + timedelta(days=1)
            last = _months_back(end, k)
        if first < start:
            return periods
        periods.append((first, last))


def _months_back(day: date, months: int) -> date:
    """`day`, `months` calendar months earlier: the last day of that month if `day` is the
    last of its own month or that month is shorter."""
    year, index = divmod(day.year * 12 + day.month - 1 - months, 12)
    length = calendar.monthrange(year, index + 1)[1]
    last_of_month = day.day == calendar.monthrange(day.year, day.month)[1]
    return date(year, index + 1, length if last_of_month else min(day.day, length))


def _periods_table(periods: list[tuple[date, date]]) -> tuple[str, list[Any]]:
    """A query giving each period's number (0 for the most recent), first and last day."""
    return (
        "SELECT unnest($4::INTEGER[]) AS period, unnest($5::DATE[]) AS first_day, "
        "unnest($6::DATE[]) AS last_day",
        [list(range(len(periods))), [first for first, _ in periods],
         [last for _, last in periods]],
    )


def _span(periods: list[tuple[date, date]]) -> dict[str, Any]:
    return {
        "count": len(periods),
        "start": periods[-1][0].isoformat() if periods else None,
        "end": periods[0][1].isoformat() if periods else None,
    }


def class_counts(items: list[ItemClass], classes: tuple[str, ...]) -> list[dict[str, Any]]:
    """Items, and their share of all Items, in each of `classes`."""
    counts = []
    for class_ in classes:
        members = sum(1 for item in items if item.class_ == class_)
        counts.append({
            "class": class_,
            "items": members,
            "item_share": number(Decimal(members) / len(items)) if items else 0,
        })
    return counts


def rounded(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001")).normalize() + Decimal(0)


def number(value: Decimal) -> int | float:
    """`value` rounded for the Class Summary: a whole number as int."""
    value = rounded(value)
    return int(value) if value == value.to_integral_value() else float(value)


# --- ABC by the ABC Basis ------------------------------------------------------------------

def _abc_cut_offs(value: Any) -> str | None:
    """Cut-offs on the cumulative share, in percent: A below B, both between 0 and 100,
    so that each class holds some share."""
    if not isinstance(value, dict) or set(value) != {"A", "B"}:
        return f"{shown(value)} needs a Cut-off for A and for B, such as {{A: 80, B: 95}}."
    for name in ("A", "B"):
        if not _is_number(value[name]):
            return f"{name} ({shown(value[name])}) must be a percentage, such as 80."
    a, b = value["A"], value["B"]
    if a <= 0:
        return f"A ({shown(a)}) must be above 0."
    if b <= a:
        return f"B ({shown(b)}) must be above A ({shown(a)}): it is the cumulative share at the end of B."
    if b >= 100:
        return f"B ({shown(b)}) must be below 100, so that C holds the rest."
    return None


def _abc_history(measured: Measurements, _: Defaults) -> tuple[str, str]:
    weeks = measured.look_back_weeks
    days = measured.history_days
    if days >= weeks * 7:
        return MET, f"{days:,} days of Movements cover the {weeks}-week Look-back Window."
    return CAVEAT, (
        f"Only {days:,} days of Movements, less than the {weeks}-week Look-back Window. ABC "
        "uses all of it, so Items with seasonal demand may be classed by part of their year."
    )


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


def _order_references(measured: Measurements, _: Defaults) -> tuple[str, str]:
    """Hits count distinct order lines; a pick with no order reference counts as one."""
    if not measured.order_references:
        return CAVEAT, (
            "The Field Mapping maps no order reference for Movements, so Hits count pick "
            "Movements instead of order lines: each pick Movement counts as one Hit, and an "
            "order line picked in several Movements counts more than once."
        )
    without, picks = measured.look_back_picks_without_order_reference, measured.look_back_picks
    if without:
        return CAVEAT, (
            f"{without:,} of the {picks:,} pick Movements in the Look-back Window have no order "
            "reference, so each of them counts as one Hit of its own."
        )
    if measured.order_lines:
        return MET, (
            "Every pick Movement in the Look-back Window has an order reference, so Hits "
            "count the distinct order lines picked."
        )
    return MET, (
        "Every pick Movement in the Look-back Window has an order reference. No order line "
        "is mapped, so Hits count the distinct orders each Item is picked for."
    )


def _either(names: tuple[str, ...]) -> str:
    """Names for a message, such as "length, width or height"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _no_item_master(measured: Measurements) -> bool:
    return "item_master" not in measured.mapped_fields


def _dimensions(measured: Measurements, _: Defaults) -> tuple[str, str]:
    """Cube moved needs the Cube of the Items picked: their length, width and height."""
    missing = measured.dimensions_not_mapped
    if _no_item_master(measured) or missing:
        what = "No Item Master is mapped" if _no_item_master(measured) else (
            f"The Field Mapping maps no {_either(missing)} for the Item Master"
        )
        return UNMET, (
            f"{what}, so no Item's Cube can be worked out from its length, width and height "
            "to rank Items by cube moved."
        )
    without, picks = measured.look_back_picks_without_cube, measured.look_back_picks
    if picks and without == picks:
        return UNMET, (
            f"None of the {picks:,} pick Movements in the Look-back Window is of an Item whose "
            "length, width and height can all be read, so there is no cube moved to rank "
            "Items by."
        )
    if without:
        return CAVEAT, (
            f"{without:,} of the {picks:,} pick Movements in the Look-back Window are of Items "
            "whose length, width and height cannot all be read, so they add no cube moved, "
            "and those Items are classed by the cube moved of their other picks."
        )
    return MET, (
        "Every pick Movement in the Look-back Window is of an Item whose length, width and "
        "height can be read."
    )


SUPPLY_VALUES = (
    "Clients would need to supply values for their Items, such as a unit price or unit cost "
    "in the Item Master."
)


def _price_label(measured: Measurements) -> str:
    if measured.price_field == "unit_cost":
        return "unit cost (no unit price is mapped)"
    return "unit price"


def _no_prices(measured: Measurements, purpose: str) -> str | None:
    """Why no Item can have a unit price, or None."""
    if _no_item_master(measured):
        return f"No Item Master is mapped, so there is no unit price or unit cost {purpose}."
    if measured.price_field is None:
        return (
            "The Field Mapping maps no unit price or unit cost for the Item Master, so there "
            f"is no unit price {purpose}."
        )
    return None


MOVEMENT_VALUE_UNUSED = (
    "The Movements map a value, but ABC by value is worked out from units picked times "
    "unit price, so it needs a unit price or unit cost in the Item Master; the Movements' "
    "value is not used."
)


def _picked_values(measured: Measurements, _: Defaults) -> tuple[str, str]:
    """Value moved needs a unit price for the Items picked. A value the Movements map is
    not used, and the detail says so, so that it never reads as missing value data."""
    status, detail = _picked_prices(measured)
    if "value" in measured.mapped_fields.get("movements", ()):
        detail = f"{detail} {MOVEMENT_VALUE_UNUSED}"
    if status == UNMET:
        detail = f"{detail} {SUPPLY_VALUES}"
    return status, detail


def _picked_prices(measured: Measurements) -> tuple[str, str]:
    problem = _no_prices(measured, "to work out the value of what is picked")
    if problem:
        return UNMET, problem
    label = _price_label(measured)
    without, picks = measured.look_back_picks_without_unit_price, measured.look_back_picks
    if picks and without == picks:
        return UNMET, (
            f"None of the {picks:,} pick Movements in the Look-back Window is of an Item with "
            f"a {label} that can be read, so there is no value to rank Items by."
        )
    if without:
        return CAVEAT, (
            f"{without:,} of the {picks:,} pick Movements in the Look-back Window are of Items "
            f"with no {label} that can be read, so they add no value, and those Items are "
            "classed by the value of their other picks."
        )
    return MET, f"Every pick Movement in the Look-back Window is of an Item with a {label}."


def _classify_abc(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> Classed:
    """Class every Item by its share of the ABC Basis in the Look-back Window. Items are
    ranked by their amount on the basis, most first, then by Client and item code. Only
    Items whose amount is above zero hold a share; the others are C.

    The amounts: units picked are the net units of an Item's picks. Hits are the distinct
    order lines (order reference and line) of its picks with a positive quantity, a pick
    with no order reference counting as one Hit of its own. Cube moved is its units picked
    times its Cube (length times width times height), and value its units picked times
    its unit price; an Item with no Cube or no unit price has no amount.

    Every amount is of the Movements as the plan's Data Treatments leave them. A capped
    outlier counts its capped quantity in units, cube and value, and is still one Hit; an
    excluded pick counts nowhere. A netted negative pick reduces units, cube and value but
    is not a Hit, while one taken as its absolute value is a pick like any other."""
    basis = ABC_BASES[parameters["abc.basis"]]
    if parameters["abc.cut_off_rule"] != "cumulative_share":
        raise ValueError("Only ABC by cumulative share is implemented.")
    if parameters["abc.boundary_item"] != "lower_class":
        raise ValueError("Only the lower-class boundary rule is implemented.")
    rows = con.execute(
        f"WITH universe AS ({_universe(measured)}), "
        f"items AS ({item_values(measured.mapped_fields)}), demand AS ("
        "  SELECT client, item_code, sum(quantity) AS units,"
        "  count(DISTINCT [order_ref, order_line]) FILTER (quantity > 0 AND order_ref IS NOT NULL)"
        "  + count(*) FILTER (quantity > 0 AND order_ref IS NULL) AS hits"
        "  FROM movements"
        "  WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity IS NOT NULL"
        "  AND date BETWEEN $2 AND $3 GROUP BY ALL)"
        " SELECT u.client, u.item_code, coalesce(d.units, 0), coalesce(d.hits, 0),"
        " i.length, i.width, i.height, i.unit_price FROM universe AS u"
        " LEFT JOIN demand AS d USING (client, item_code)"
        " LEFT JOIN items AS i USING (client, item_code)",
        [list(parameters["demand.movement_types"]), measured.look_back_start, measured.latest],
    ).fetchall()
    amounts = []
    for client, item_code, units, hits, length, width, height, price in rows:
        units = Decimal(units)
        cube = (
            Decimal(length) * Decimal(width) * Decimal(height)
            if None not in (length, width, height) else None
        )
        price = Decimal(price) if price is not None else None
        amount, shown_by = basis.amount(units, Decimal(hits), cube, price)
        amounts.append((amount, client, item_code, shown_by))
    amounts.sort(key=lambda row: (-(row[0] or 0), row[1], row[2]))
    cut_offs = [Decimal(parameters["abc.cut_offs"][name]) for name in ("A", "B")]
    total = sum((amount for amount, *_ in amounts if amount and amount > 0), Decimal(0))
    members = {"A": 0, "B": 0, "C": 0}
    classed, running = [], Decimal(0)
    for rank, (amount, client, item_code, shown_by) in enumerate(amounts, start=1):
        if amount is not None and amount > 0:
            before, running = running, running + amount
            class_ = _abc_class(before, running, total, cut_offs, members)
        else:
            class_ = "C"
        members[class_] += 1
        share = amount / total if amount is not None and amount > 0 else Decimal(0)
        cumulative = running / total if total > 0 else Decimal(0)
        classed.append(ItemClass(client, item_code, (rank, *shown_by, share, cumulative), class_))
    # The Class Summary's amounts count every Item's net amount, as the classes file.
    net = [(item.class_, amount or Decimal(0)) for item, (amount, *_) in zip(classed, amounts)]
    whole = sum((amount for _, amount in net), Decimal(0))
    classes = class_counts(classed, ABC_CLASSES)
    for entry in classes:
        in_class = sum(
            (amount for class_, amount in net if class_ == entry["class"]), Decimal(0)
        )
        entry[basis.amount_column] = number(in_class)
        entry[basis.share] = number(in_class / whole) if whole > 0 else 0
    summary: dict[str, Any] = {
        "basis": parameters["abc.basis"],
        **({"price_field": measured.price_field} if basis.priced else {}),
        "items": len(classed),
        f"total_{basis.amount_column}": number(whole),
        "classes": classes,
    }
    return Classed(classed, summary)


def _abc_class(
    before: Decimal, running: Decimal, total: Decimal, cut_offs: list[Decimal],
    members: dict[str, int],
) -> str:
    """The class of an Item that takes the running total on the ABC Basis from `before`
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


ABC_CLASSES = ("A", "B", "C")

# An Item's amount on an ABC Basis, and the values the classes file shows for it, from its
# units picked, Hits, Cube and unit price (None when the Item Master gives none).
Amount = Callable[
    [Decimal, Decimal, Decimal | None, Decimal | None],
    tuple[Decimal | None, tuple[Any, ...]],
]


def _times(units: Decimal, factor: Decimal | None) -> tuple[Decimal | None, tuple[Any, ...]]:
    amount = units * factor if factor is not None else None
    return amount, (units, factor, amount)


@dataclass(frozen=True)
class AbcBasis:
    description: str  # the method's description with this basis
    columns: tuple[str, ...]  # in the classes file before the share and cumulative share
    amount_column: str  # the column, and Class Summary key, of the amount ranked
    share: str  # the Class Summary key of a class's share of the amount
    amount: Amount
    requirement: Requirement  # what this basis needs that the others do not
    negative_picks: str  # what a negative pick does to the amount
    priced: bool = False  # whether the amount uses the unit price


_NETTED = (
    "They are netted against the Item's other picks, and an Item whose {} adds up to zero "
    "or less is classed C with no share."
)

ABC_BASES = {
    "units_picked": AbcBasis(
        description="Classes Items by their share of units picked: A, B and C.",
        columns=("units_picked",),
        amount_column="units_picked",
        share="units_share",
        amount=lambda units, hits, cube, price: (units, (units,)),
        requirement=Requirement(
            "units_of_measure", "Units picked are counted in one Unit of Measure.",
            _units_of_measure,
        ),
        negative_picks=(
            "They are netted against the Item's other picks, and an Item whose picks add up "
            "to zero or less is classed C with no share."
        ),
    ),
    "hits": AbcBasis(
        description=(
            "Classes Items by their share of Hits, the order lines picked whatever the "
            "quantity: A, B and C."
        ),
        columns=("hits",),
        amount_column="hits",
        share="hits_share",
        amount=lambda units, hits, cube, price: (hits, (hits,)),
        requirement=Requirement(
            "order_references", "Picks carry an order reference, so that Hits count order "
            "lines.", _order_references,
        ),
        negative_picks=(
            "A pick with a negative quantity is not a Hit, unless the negative_quantities "
            "Data Treatment takes it as its absolute value."
        ),
    ),
    "cube_moved": AbcBasis(
        description=(
            "Classes Items by their share of cube moved, units picked times Cube: A, B and C."
        ),
        columns=("units_picked", "cube", "cube_moved"),
        amount_column="cube_moved",
        share="cube_moved_share",
        amount=lambda units, hits, cube, price: _times(units, cube),
        requirement=Requirement(
            "dimensions", "The Item Master gives the length, width and height of the Items "
            "picked.", _dimensions,
        ),
        negative_picks=_NETTED.format("cube moved"),
    ),
    "value": AbcBasis(
        description=(
            "Classes Items by their share of the value picked, units picked times unit "
            "price: A, B and C."
        ),
        columns=("units_picked", "unit_price", "value"),
        amount_column="value",
        share="value_share",
        amount=lambda units, hits, cube, price: _times(units, price),
        requirement=Requirement(
            "values", "The Item Master gives the Items picked a unit price or unit cost.",
            _picked_values,
        ),
        negative_picks=_NETTED.format("value picked"),
        priced=True,
    ),
}


def _abc(basis: AbcBasis) -> Method:
    """ABC with one ABC Basis."""
    return Method(
        name="ABC",
        description=basis.description,
        classes=ABC_CLASSES,
        columns=("abc_rank", *basis.columns, "share", "cumulative_share"),
        parameters={
            "abc.basis": one_of(*ABC_BASES),
            "abc.cut_off_rule": one_of("cumulative_share"),
            "abc.cut_offs": _abc_cut_offs,
            "abc.boundary_item": one_of("lower_class"),
            "abc.look_back_weeks": whole_weeks,
        },
        look_back="abc.look_back_weeks",
        requirements=(
            Requirement("required_fields", "Movements map date, Client, item code, quantity "
                        "and Movement Type.", _required_fields),
            Requirement("picks", "The Look-back Window holds picks with a readable date and "
                        "a positive quantity.", _demand_in_window("rank Items by")),
            Requirement("history", "Movements cover the Look-back Window.", _abc_history),
            Requirement("readable_picks", "Every pick has a readable date and quantity.",
                        _readable_picks("ABC")),
            Requirement("pick_quantities", "No pick has a negative quantity.",
                        _pick_quantities(basis.negative_picks)),
            Requirement("movement_types", "Every Movement has a Movement Type.",
                        _movement_types),
            basis.requirement,
            Requirement("scale", "The data is within the supported scale.", _scale),
        ),
        classify=_classify_abc,
    )


# The registered ABC is ABC by units picked, the Defaults' ABC Basis; a plan's ABC Basis
# picks its variant (Method.configured).
ABC = replace(
    _abc(ABC_BASES["units_picked"]),
    variants=("abc.basis", {name: _abc(basis) for name, basis in ABC_BASES.items()}),
)


# --- XYZ by the variability of units picked per Demand Period -------------------------------

def _xyz_cut_offs(value: Any) -> str | None:
    """Cut-offs on the coefficient of variation: X up to the first, Y up to the second."""
    def check(name: str, cut_off: Any) -> str | None:
        if not _is_number(cut_off):
            return f"{name} ({shown(cut_off)}) must be a coefficient of variation, such as 0.5."
        return None
    return _rising_cut_offs(value, ("X", "Y"), "{X: 0.5, Y: 1.0}", check)


def _xyz_history(measured: Measurements, defaults: Defaults) -> tuple[str, str]:
    """The Look-back Window holds enough whole weeks to measure variability, and enough to
    see a season (the minimums are Defaults)."""
    minimum = defaults.value("xyz.minimum_history_weeks")
    least, season = int(minimum["feasible_with_caveats"]), int(minimum["feasible"])
    weeks = measured.look_back_days // 7
    held = f"The Look-back Window holds {weeks:,} whole weeks of Movements"
    if weeks < least:
        return UNMET, f"{held}; XYZ needs at least {least} to measure how demand varies."
    if weeks < season:
        return CAVEAT, (
            f"{held}, fewer than the {season} XYZ needs to see a season: Items with seasonal "
            "demand may look steadier or more variable than they are."
        )
    return MET, f"{held}, at least the {season} XYZ needs to see a season."


def _classify_xyz(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> Classed:
    """Class every Item by the coefficient of variation (population standard deviation
    over mean) of its units picked per Demand Period, over the whole Demand Periods of the
    Look-back Window, periods with no pick counted as zero. X is a CV up to the X Cut-off,
    Y up to the Y Cut-off, Z above. An Item whose picks add up to zero or less has no
    demand to vary: it has no CV and is Z. The comparison is exact: CV <= c exactly when
    n * sum(x^2) - sum(x)^2 <= c^2 * sum(x)^2 over the n periods."""
    if parameters["xyz.measure"] != "coefficient_of_variation":
        raise ValueError("Only XYZ by coefficient of variation is implemented.")
    periods = demand_periods(
        measured.look_back_start, measured.latest, parameters["xyz.demand_period"]
    )
    table, arguments = _periods_table(periods)
    rows = con.execute(
        f"WITH universe AS ({_universe(measured)}), periods AS ({table}), demand AS ("
        "  SELECT client, item_code, period, sum(quantity) AS units FROM movements"
        "  JOIN periods ON date BETWEEN first_day AND last_day"
        "  WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity IS NOT NULL"
        "  AND date BETWEEN $2 AND $3 GROUP BY ALL)"
        " SELECT u.client, u.item_code, list(d.units) FILTER (d.units IS NOT NULL)"
        " FROM universe AS u LEFT JOIN demand AS d USING (client, item_code)"
        " GROUP BY ALL ORDER BY u.client, u.item_code",
        [list(parameters["demand.movement_types"]), measured.look_back_start, measured.latest,
         *arguments],
    ).fetchall()
    x_cut, y_cut = (_exact(parameters["xyz.cut_offs"][name]) for name in ("X", "Y"))
    n = len(periods)
    measured_items: list[tuple[Decimal | None, str, str, Decimal, Decimal | None, str]] = []
    for client, item_code, units in rows:
        units = [Decimal(value) for value in units or []]
        total = sum(units, Decimal(0))
        mean = total / n if n else Decimal(0)
        if total <= 0 or not n:
            measured_items.append((None, client, item_code, mean, None, "Z"))
            continue
        spread = n * sum((value * value for value in units), Decimal(0)) - total * total
        class_ = "X" if spread <= x_cut ** 2 * total ** 2 else (
            "Y" if spread <= y_cut ** 2 * total ** 2 else "Z")
        with localcontext() as context:
            context.prec = 40
            cv = spread.sqrt() / total
        measured_items.append((cv, client, item_code, mean, cv, class_))
    # Steadiest first; Items with no demand last.
    measured_items.sort(key=lambda row: (row[0] is None, row[0] or 0, row[1], row[2]))
    classed = [
        ItemClass(client, item_code, (mean, cv), class_)
        for _, client, item_code, mean, cv, class_ in measured_items
    ]
    return Classed(classed, {
        "demand_periods": {"period": parameters["xyz.demand_period"], **_span(periods)},
        "items": len(classed),
        "items_without_demand": sum(1 for item in classed if item.values[1] is None),
        "classes": class_counts(classed, XYZ_CLASSES),
    })


XYZ_CLASSES = ("X", "Y", "Z")

XYZ = Method(
    name="XYZ",
    description=(
        "Classes Items by how much their units picked vary from one Demand Period to the "
        "next: X (steady), Y and Z (most variable)."
    ),
    classes=XYZ_CLASSES,
    columns=("xyz_mean_units_picked", "xyz_cv"),
    parameters={
        "xyz.measure": one_of("coefficient_of_variation"),
        "xyz.demand_period": one_of("week", "month"),
        "xyz.cut_offs": _xyz_cut_offs,
        "xyz.look_back_weeks": whole_weeks,
    },
    look_back="xyz.look_back_weeks",
    requirements=(
        Requirement("required_fields", "Movements map date, Client, item code, quantity and "
                    "Movement Type.", _required_fields),
        Requirement("picks", "The Look-back Window holds picks with a readable date and a "
                    "positive quantity.", _demand_in_window("measure the variability of")),
        Requirement("history", "The Look-back Window holds enough whole weeks to measure "
                    "variability and see a season.", _xyz_history),
        Requirement("readable_picks", "Every pick has a readable date and quantity.",
                    _readable_picks("XYZ")),
        Requirement("pick_quantities", "No pick has a negative quantity.", _pick_quantities(
            "They are netted against the Item's other picks in the same Demand Period, and an "
            "Item whose picks add up to zero or less has no demand to vary and is classed Z.")),
        Requirement("movement_types", "Every Movement has a Movement Type.", _movement_types),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_xyz,
)


# --- FSN by the share of weeks with a pick -------------------------------------------------

def _fsn_cut_offs(value: Any) -> str | None:
    """The Cut-off for F: the share of weeks picked, in percent, above 0 and at most 100.
    S is any share below it but above 0; N is no pick at all."""
    if not isinstance(value, dict) or set(value) != {"F"}:
        return f"{shown(value)} needs a Cut-off for F, such as {{F: 50}}."
    f = value["F"]
    if not _is_number(f):
        return f"F ({shown(f)}) must be a percentage, such as 50."
    if f <= 0:
        return f"F ({shown(f)}) must be above 0, so that an Item with no pick is N."
    if f > 100:
        return f"F ({shown(f)}) must be at most 100."
    return None


def _fsn_picks(measured: Measurements, _: Defaults) -> tuple[str, str]:
    problem = _no_readable_picks(measured, "measure how often Items move")
    if problem:
        return UNMET, problem
    window = measured.summary()["look_back_window"]
    if not measured.items_with_positive_picks:
        return CAVEAT, (
            f"No Item has a pick with a positive quantity in the {measured.look_back_weeks}-"
            f"week Look-back Window ({window['start']} to {window['end']}), so every Item is N."
        )
    return MET, (
        f"{measured.look_back_picks:,} pick Movements (codes "
        f"{', '.join(measured.pick_codes)}) in the Look-back Window, {window['start']} to "
        f"{window['end']}."
    )


def _fsn_history(measured: Measurements, _: Defaults) -> tuple[str, str]:
    weeks, days = measured.look_back_weeks, measured.history_days
    whole = measured.look_back_days // 7
    if whole < 1:
        return UNMET, (
            f"Movements cover only {days:,} days, less than the one whole week FSN needs to "
            "measure how often Items move."
        )
    if days >= weeks * 7:
        return MET, f"{days:,} days of Movements cover the {weeks}-week Look-back Window."
    return CAVEAT, (
        f"Only {days:,} days of Movements, less than the {weeks}-week Look-back Window, so "
        f"FSN measures {whole:,} whole weeks: an Item picked less often than that may be "
        "classed N."
    )


def _classify_fsn(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> Classed:
    """Class every Item by the share of the whole weeks of the Look-back Window, counted
    back from its end, in which it has a pick with a positive quantity: F from the F
    Cut-off up, S above none, N for none."""
    if parameters["fsn.measure"] != "share_of_weeks_picked":
        raise ValueError("Only FSN by share of weeks picked is implemented.")
    weeks = demand_periods(measured.look_back_start, measured.latest, "week")
    table, arguments = _periods_table(weeks)
    rows = con.execute(
        f"WITH universe AS ({_universe(measured)}), periods AS ({table}), picked AS ("
        "  SELECT DISTINCT client, item_code, period FROM movements"
        "  JOIN periods ON date BETWEEN first_day AND last_day"
        "  WHERE movement_type IN (SELECT unnest($1::VARCHAR[])) AND quantity > 0"
        "  AND date BETWEEN $2 AND $3)"
        " SELECT u.client, u.item_code, count(p.period) AS weeks_picked"
        " FROM universe AS u LEFT JOIN picked AS p USING (client, item_code)"
        " GROUP BY ALL ORDER BY weeks_picked DESC, u.client, u.item_code",
        [list(parameters["demand.movement_types"]), measured.look_back_start, measured.latest,
         *arguments],
    ).fetchall()
    cut_off = _exact(parameters["fsn.cut_offs"]["F"])
    n = len(weeks)
    classed = []
    for client, item_code, picked in rows:
        class_ = "N" if not picked else "F" if picked * 100 >= cut_off * n else "S"
        frequency = Decimal(picked) / n if n else Decimal(0)
        classed.append(ItemClass(client, item_code, (int(picked), frequency), class_))
    return Classed(classed, {
        "weeks": _span(weeks),
        "items": len(classed),
        "classes": class_counts(classed, FSN_CLASSES),
    })


FSN_CLASSES = ("F", "S", "N")

FSN = Method(
    name="FSN",
    description=(
        "Classes Items by how often they move: F (Fast-moving), S (Slow-moving) and N "
        "(Non-moving)."
    ),
    classes=FSN_CLASSES,
    columns=("fsn_weeks_picked", "fsn_frequency"),
    parameters={
        "fsn.measure": one_of("share_of_weeks_picked"),
        "fsn.cut_offs": _fsn_cut_offs,
        "fsn.look_back_weeks": whole_weeks,
    },
    look_back="fsn.look_back_weeks",
    requirements=(
        Requirement("required_fields", "Movements map date, Client, item code, quantity and "
                    "Movement Type.", _required_fields),
        Requirement("picks", "Picks have a readable date and quantity, and some fall in the "
                    "Look-back Window.", _fsn_picks),
        Requirement("history", "Movements cover the Look-back Window.", _fsn_history),
        Requirement("readable_picks", "Every pick has a readable date and quantity.",
                    _readable_picks("FSN")),
        Requirement("pick_quantities", "No pick has a negative quantity.", _pick_quantities(
            "A week counts as picked only for a pick with a positive quantity.")),
        Requirement("movement_types", "Every Movement has a Movement Type.", _movement_types),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_fsn,
)

# --- HML by unit price ------------------------------------------------------------------------

def _hml_cut_offs(value: Any) -> str | None:
    """Cut-offs on the share of the Items with a unit price that are priced above an Item,
    in percent: H above 0, M above H, at most 100."""
    def check(name: str, cut_off: Any) -> str | None:
        if not _is_number(cut_off):
            return f"{name} ({shown(cut_off)}) must be a percentage, such as 10."
        if cut_off > 100:
            return f"{name} ({shown(cut_off)}) must be at most 100."
        return None
    return _rising_cut_offs(value, ("H", "M"), "{H: 10, M: 30}", check)


def _hml_prices(measured: Measurements, _: Defaults) -> tuple[str, str]:
    """HML needs Items with a unit price; an Item without one is classed L."""
    problem = _no_prices(measured, "to class Items by")
    if problem:
        return UNMET, f"{problem} {SUPPLY_VALUES}"
    label, items = _price_label(measured), measured.items
    priced = measured.items_with_unit_price
    if not priced:
        return UNMET, (
            f"None of the {items:,} Items has a {label} that can be read, so there is no "
            f"unit price to class Items by. {SUPPLY_VALUES}"
        )
    without = items - priced
    if without:
        has, is_ = ("has", "is") if without == 1 else ("have", "are")
        return CAVEAT, (
            f"{without:,} of the {items:,} Items {has} no {label} that can be read and {is_} "
            "classed L."
        )
    return MET, f"Every one of the {items:,} Items has a {label}."


def _classify_hml(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> Classed:
    """Class every Item by its unit price, against the other Items with one: H when fewer
    than the H Cut-off (a percentage of the Items with a unit price) are priced above it,
    M when fewer than the M Cut-off are, and L otherwise. Items with the same unit price
    share a class. An Item with no unit price is L. Items are listed by unit price, highest
    first, then by Client and item code; Items with no unit price last."""
    rows = con.execute(
        f"WITH universe AS ({_universe(measured)}), "
        f"items AS ({item_values(measured.mapped_fields)})"
        " SELECT u.client, u.item_code, i.unit_price FROM universe AS u"
        " LEFT JOIN items AS i USING (client, item_code)"
    ).fetchall()
    prices = sorted(Decimal(price) for _, _, price in rows if price is not None)
    n = len(prices)
    h_cut, m_cut = (_exact(parameters["hml.cut_offs"][name]) for name in ("H", "M"))
    measured_items: list[tuple[Decimal | None, str, str, Decimal | None, str]] = []
    for client, item_code, price in rows:
        if price is None:
            measured_items.append((None, client, item_code, None, "L"))
            continue
        price = Decimal(price)
        above = n - bisect.bisect_right(prices, price)
        class_ = "H" if above * 100 < h_cut * n else "M" if above * 100 < m_cut * n else "L"
        measured_items.append((price, client, item_code, Decimal(above) / n, class_))
    measured_items.sort(key=lambda row: (row[0] is None, -(row[0] or 0), row[1], row[2]))
    classed = [
        ItemClass(client, item_code, (price, above), class_)
        for price, client, item_code, above, class_ in measured_items
    ]
    return Classed(classed, {
        "price_field": measured.price_field,
        "items": len(classed),
        "items_without_unit_price": sum(1 for item in classed if item.values[0] is None),
        "classes": class_counts(classed, HML_CLASSES),
    })


HML_CLASSES = ("H", "M", "L")

HML = Method(
    name="HML",
    description="Classes Items by unit price: H (High), M (Medium) and L (Low).",
    classes=HML_CLASSES,
    columns=("hml_unit_price", "hml_share_priced_above"),
    parameters={"hml.cut_offs": _hml_cut_offs},
    look_back=None,
    requirements=(
        Requirement("unit_prices", "The Item Master gives Items a unit price or unit cost.",
                    _hml_prices),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_hml,
)



# --- VED from Criticality Rules and the classes the Analyst confirmed ------------------------

def _confirmed_classes(measured: Measurements, _: Defaults) -> tuple[str, str]:
    ved = measured.ved_classes
    assert ved is not None, "VED classes are applied to the data before VED is checked"
    counts, sources = ved.counts(), ved.by_source()
    items, confirmed = counts["items"], counts["confirmed"]
    by = (
        f"{sources[criticality.RULE]:,} by Criticality Rules, "
        f"{sources[criticality.ANALYST_LABEL]:,} by the Analyst's labels and "
        f"{sources[criticality.PROPOSAL]:,} by proposals they confirmed"
    )
    if items and confirmed == items:
        return MET, f"Every one of the {items:,} Items has a VED class the Analyst confirmed: {by}."
    return UNMET, (
        f"{confirmed:,} of {items:,} Items have a VED class the Analyst confirmed ({by}); "
        f"{items - confirmed:,} do not: {counts['awaiting_confirmation']:,} proposals await "
        f"the Analyst's Confirmation, Criticality Rules give "
        f"{counts['conflicting_rules']:,} Items different classes, and "
        f"{counts['to_propose']:,} have no Criticality Rule, label or proposal. An Item's "
        "criticality is never invented: under an Override, VED classes only the Items with "
        "a confirmed class, and the others have no VED class."
    )


def _classify_ved(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], measured: Measurements
) -> Classed:
    """Class every Item with a VED class the Analyst confirmed by that class, with its
    source and, for a class from a Criticality Rule, the rule's number: Vital first, then
    Essential and Desirable, each by Client and item code. An Item with no confirmed class,
    which VED's Feasibility Verdict allows only under the Analyst's Override, is never given
    one: it is left unclassed, and the summary counts it by where its class stands."""
    ved = measured.ved_classes
    assert ved is not None, "VED classes are applied to the data before VED runs"
    items = sorted(ved.confirmed, key=lambda item: VED_CLASSES.index(str(item.ved_class)))
    classed = [
        ItemClass(item.item.client, item.item.item_code, (item.source, item.rule),
                  str(item.ved_class))
        for item in items
    ]
    counts = ved.counts()
    return Classed(classed, {
        "items": len(classed),
        "criticality_rules": len(ved.rules),
        "sources": ved.by_source(),
        "classes": class_counts(classed, VED_CLASSES),
        "unclassed": {
            "items": counts["items"] - counts["confirmed"],
            "awaiting_confirmation": counts["awaiting_confirmation"],
            "conflicting_rules": counts["conflicting_rules"],
            "nothing_recorded": counts["to_propose"],
        },
    })


VED_CLASSES = criticality.VED_CLASSES

VED = Method(
    name="VED",
    description=(
        "Classes Items by how critical they are to their Client's service commitments: V "
        "(Vital), E (Essential) and D (Desirable), from the Analyst's Criticality Rules and "
        "the VED classes they confirmed."
    ),
    classes=VED_CLASSES,
    columns=("ved_source", "ved_rule"),
    parameters={},
    look_back=None,
    requirements=(
        Requirement("confirmed_classes", "Every Item has a VED class the Analyst confirmed: "
                    "from a Criticality Rule, their label, or a proposal they confirmed.",
                    _confirmed_classes),
        Requirement("scale", "The data is within the supported scale.", _scale),
    ),
    classify=_classify_ved,
)

REGISTRY = {method.name: method for method in (ABC, XYZ, VED, FSN, HML)}


# --- Combined Segmentations ----------------------------------------------------------------

def combined_methods(name: str) -> list[str]:
    """The Segmentation Methods a Combined Segmentation such as 'ABC-XYZ' combines."""
    return name.split("-")


def combined_segmentation_problem(name: Any) -> str | None:
    """What is wrong with `name` as a Combined Segmentation, or None: it names two or more
    different registered methods, in Method Registry order, joined by '-'."""
    if not isinstance(name, str):
        return f"{shown(name)} must name its methods joined by '-', such as 'ABC-XYZ'."
    methods = combined_methods(name)
    unknown = [method for method in methods if method not in REGISTRY]
    if unknown:
        return (
            f"{shown(name)} names {', '.join(unknown)}, which is not a Segmentation Method. "
            f"Methods: {', '.join(REGISTRY)}."
        )
    if len(methods) < 2 or len(set(methods)) < len(methods):
        return (
            f"{shown(name)} must combine two or more different Segmentation Methods, such as "
            "'ABC-XYZ'."
        )
    ordered = [method for method in REGISTRY if method in methods]
    if methods != ordered:
        return (
            f"{shown(name)} must name its methods in the order {', '.join(REGISTRY)}: "
            f"{shown('-'.join(ordered))}."
        )
    return None


def combined_column(name: str) -> str:
    return f"{name.lower().replace('-', '_')}_class"
