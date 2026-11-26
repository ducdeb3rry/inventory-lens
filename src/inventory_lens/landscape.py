"""The Data Landscape Summary: what the data holds, as measured through the confirmed
Field Mapping, for the Analyst to confirm and for Discrepancies to be checked against."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.data_issues import DESCRIPTIONS, DataIssues
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


def _issue(name: str) -> tuple[str, Callable[[Measurements], Any]]:
    """The measure of data issue `name`: how many Profiling detected."""
    def read(measured: Measurements) -> Any:
        assert measured.data_issues is not None, "the Data Landscape measures data issues"
        return getattr(measured.data_issues, name)
    return DESCRIPTIONS[name], read


def _percent(part: int, whole: int) -> int | float | None:
    """`part` as a percentage of `whole`, to two decimals; never 0 or 100 unless exactly
    so, so that "every" and "none" are told apart from "almost". None for no `whole`."""
    if not whole:
        return None
    share = (Decimal(100) * part / whole).quantize(Decimal("0.01"), ROUND_HALF_EVEN)
    if part and share == 0:
        share = Decimal("0.01")
    if part < whole and share == 100:
        share = Decimal("99.99")
    return int(share) if share == share.to_integral_value() else float(share)


# Each measure the summary gives: what it means, and how it is read from what the data
# measures. The summary lists them in this order.
MEASURES: dict[str, tuple[str, Callable[[Measurements], Any]]] = {
    "movements": ("Movements in the mapped Data Sources.", lambda m: m.movements),
    "pick_movements": (
        "Movements whose Movement Type counts as demand (picks).", lambda m: m.pick_movements,
    ),
    "earliest_date": ("The earliest readable Movement date.", lambda m: _iso(m.earliest)),
    "latest_date": ("The latest readable Movement date.", lambda m: _iso(m.latest)),
    "history_days": (
        "Days from the earliest to the latest Movement date, both included.",
        lambda m: m.history_days,
    ),
    "clients": ("Distinct Clients in the Movements and the Item Master.", lambda m: m.clients),
    "items": ("Distinct Items (a Client together with an item code).", lambda m: m.items),
    "unmapped_movements": (
        "Movements whose movement code has no Movement Type.", lambda m: m.unmapped_movements,
    ),
    "unreadable_picks": (
        "Picks whose date or quantity cannot be read.", lambda m: m.unreadable_picks,
    ),
    # The data issues Profiling detects, each of which the Segmentation Plan gives a Data
    # Treatment or a Lifecycle Class.
    **{field.name: _issue(field.name) for field in fields(DataIssues)},
    # Order references, dimensions and prices: what Hits, cube moved, value and HML need.
    "picks_with_order_reference": (
        "Pick Movements that carry an order reference, in percent of all pick Movements "
        "(0 when no order reference is mapped).",
        lambda m: _percent(m.picks_with_order_reference, m.pick_movements),
    ),
    "items_with_dimensions": (
        "Items whose length, width and height can all be read from the Item Master, in "
        "percent of all Items.",
        lambda m: _percent(m.items_with_cube, m.items),
    ),
    "items_with_unit_price": (
        "Items whose unit price (or unit cost, where no unit price is mapped) can be read "
        "from the Item Master, in percent of all Items.",
        lambda m: _percent(m.items_with_unit_price, m.items),
    ),
}


def summarize(measured: Measurements, confirmed: ConfirmedMapping) -> dict[str, Any]:
    """Each mapped part of the Canonical Model with its Data Source, rows and fields, and
    each measure with its value and what it means."""
    parts = {part: _part(confirmed, part) for part in confirmed.mapping}
    return {
        "parts": parts,
        "measures": {
            name: {"value": read(measured), "description": description}
            for name, (description, read) in MEASURES.items()
        },
    }


def _part(confirmed: ConfirmedMapping, part: str) -> dict[str, Any]:
    """A mapped part with its Data Source, rows and fields; for a part appended from several
    Data Sources, each of them with its rows, the first and last date it covers and the rows
    left out of it on days a newer file covers."""
    evidence = confirmed.evidence["parts"][part]
    named: dict[str, Any] = {"data_source": confirmed.sources(part)[0]}
    if "appended" in evidence:
        named = {"data_sources": [
            {"data_source": each["data_source"], "rows": each["rows"],
             "first_date": each["first"], "last_date": each["last"],
             "rows_left_out": each["rows_left_out"]}
            for each in evidence["appended"]["data_sources"]
        ]}
    return {**named, "rows": int(evidence["rows"]),
            "fields": list(confirmed.mapping[part]["columns"])}


def measured_value(summary: dict[str, Any], measure: str) -> Any:
    """The measured value of `measure` in `summary`."""
    if measure not in MEASURES:
        raise EngineError(
            f"Unknown measure {measure!r}. A Discrepancy is recorded against one of: "
            f"{', '.join(MEASURES)}."
        )
    return summary["measures"][measure]["value"]
