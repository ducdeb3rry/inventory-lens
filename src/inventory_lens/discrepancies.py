"""Discrepancies: what the Analyst stated against what the engine measured, and how the
Analyst resolved each. The measured value is always the one used.

Discrepancies live in the Interview record under "discrepancies", numbered from 1. These
functions return a new record; they never change the one they are given.
"""

from __future__ import annotations

import copy
from typing import Any

from inventory_lens.errors import EngineError

OPEN, RESOLVED = "open", "resolved"


def record(
    interview: dict[str, Any], measure: str, statement: str, measured: Any, at: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Add an open Discrepancy between `statement` and the `measured` value of `measure`.
    Returns the new record and the Discrepancy."""
    statement = _required_text(statement, "The statement")
    updated = copy.deepcopy(interview)
    existing = updated.setdefault("discrepancies", [])
    discrepancy = {
        "id": max((d["id"] for d in existing), default=0) + 1,
        "measure": measure,
        "statement": statement,
        "measured": measured,
        "status": OPEN,
        "resolution": None,
        "recorded_at": at,
    }
    existing.append(discrepancy)
    return updated, dict(discrepancy)


def resolve(
    interview: dict[str, Any], discrepancy: int, resolution: str, at: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Record how the Analyst resolved Discrepancy `discrepancy`. Returns the new record
    and the Discrepancy."""
    resolution = _required_text(resolution, "The resolution")
    updated = copy.deepcopy(interview)
    for entry in updated.get("discrepancies", []):
        if entry["id"] == discrepancy:
            entry.update({"status": RESOLVED, "resolution": resolution, "resolved_at": at})
            return updated, dict(entry)
    known = ", ".join(str(d["id"]) for d in listed(interview)) or "none"
    raise EngineError(f"There is no Discrepancy {discrepancy}. Recorded: {known}.")


def listed(interview: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(d) for d in interview.get("discrepancies", [])]


def require_none_open(interview: dict[str, Any]) -> None:
    """Refuse, naming them, while any Discrepancy is unresolved."""
    unresolved = [d for d in listed(interview) if d["status"] == OPEN]
    if unresolved:
        named = "; ".join(
            f"Discrepancy {d['id']} on {d['measure']}: stated {d['statement']!r}, "
            f"measured {d['measured']}"
            for d in unresolved
        )
        raise EngineError(
            f"The Data Landscape cannot be confirmed while Discrepancies are open: {named}. "
            "Show each to the Analyst, ask them to check it, and record how they resolve it "
            "with resolve_discrepancy."
        )


def _required_text(value: str, what: str) -> str:
    if not value.strip():
        raise EngineError(f"{what} is empty. Give it in English.")
    return value.strip()
