"""The Data Landscape summary: what the data holds, as measured through the confirmed
Field Mapping, for the Analyst to confirm and for Discrepancies to be checked against."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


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
}


def summarize(measured: Measurements, confirmed: ConfirmedMapping) -> dict[str, Any]:
    """Each mapped part of the Canonical Model with its Data Source, rows and fields, and
    each measure with its value and what it means."""
    parts = {
        part: {
            "data_source": spec["data_source"],
            "rows": int(confirmed.evidence["parts"][part]["rows"]),
            "fields": list(spec["columns"]),
        }
        for part, spec in confirmed.mapping.items()
    }
    return {
        "parts": parts,
        "measures": {
            name: {"value": read(measured), "description": description}
            for name, (description, read) in MEASURES.items()
        },
    }


def measured_value(summary: dict[str, Any], measure: str) -> Any:
    """The measured value of `measure` in `summary`."""
    if measure not in MEASURES:
        raise EngineError(
            f"Unknown measure {measure!r}. A Discrepancy is recorded against one of: "
            f"{', '.join(MEASURES)}."
        )
    return summary["measures"][measure]["value"]
