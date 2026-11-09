"""The Data Landscape summary: what the data holds, as measured through the confirmed
Field Mapping, for the Analyst to confirm and for Discrepancies to be checked against."""

from __future__ import annotations

from typing import Any

from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements

# Each measure the summary gives, with what it means, in the order the summary lists them.
MEASURES = {
    "movements": "Movements in the mapped Data Sources.",
    "pick_movements": "Movements whose Movement Type counts as demand (picks).",
    "earliest_date": "The earliest readable Movement date.",
    "latest_date": "The latest readable Movement date.",
    "history_days": "Days from the earliest to the latest Movement date, both included.",
    "clients": "Distinct Clients in the Movements and the Item Master.",
    "items": "Distinct Items (a Client together with an item code).",
    "unmapped_movements": "Movements whose movement code has no Movement Type.",
    "unreadable_picks": "Picks whose date or quantity cannot be read.",
}


def summarize(measured: Measurements, confirmed: ConfirmedMapping) -> dict[str, Any]:
    """Each mapped part of the Canonical Model with its Data Source, rows and fields, and
    each measure with its value and what it means."""
    values = {
        "movements": measured.movements,
        "pick_movements": measured.pick_movements,
        "earliest_date": measured.earliest.isoformat() if measured.earliest else None,
        "latest_date": measured.latest.isoformat() if measured.latest else None,
        "history_days": measured.history_days,
        "clients": measured.clients,
        "items": measured.items,
        "unmapped_movements": measured.unmapped_movements,
        "unreadable_picks": measured.unreadable_picks,
    }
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
            name: {"value": values[name], "description": description}
            for name, description in MEASURES.items()
        },
    }


def value(summary: dict[str, Any], measure: str) -> Any:
    """The measured value of `measure` in `summary`."""
    if measure not in MEASURES:
        raise EngineError(
            f"Unknown measure {measure!r}. A Discrepancy is recorded against one of: "
            f"{', '.join(MEASURES)}."
        )
    return summary["measures"][measure]["value"]
