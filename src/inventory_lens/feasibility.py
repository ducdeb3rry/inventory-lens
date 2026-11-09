"""The Feasibility checker: each Segmentation Method's Method Requirements, evaluated
against what the data measures (never against what the Analyst stated)."""

from __future__ import annotations

from typing import Any

from inventory_lens.defaults import Defaults
from inventory_lens.measurements import Measurements
from inventory_lens.methods import CAVEAT, REGISTRY, UNMET, Method

FEASIBLE, WITH_CAVEATS, INFEASIBLE = "feasible", "feasible_with_caveats", "infeasible"


def verdict(method: Method, measured: Measurements, defaults: Defaults) -> dict[str, Any]:
    requirements = []
    for requirement in method.requirements:
        status, detail = requirement.check(measured, defaults)
        requirements.append({
            "requirement": requirement.name,
            "description": requirement.description,
            "status": status,
            "detail": detail,
        })
    unmet = [r["detail"] for r in requirements if r["status"] == UNMET]
    caveats = [r["detail"] for r in requirements if r["status"] == CAVEAT]
    result: dict[str, Any] = {
        "method": method.name,
        "verdict": INFEASIBLE if unmet else WITH_CAVEATS if caveats else FEASIBLE,
        "reason": " ".join(unmet) or None,
        "caveats": caveats,
        "requirements": requirements,
        "measured": measured.summary(),
    }
    return result


def check(measured: Measurements, defaults: Defaults) -> dict[str, Any]:
    return {
        "defaults_version": defaults.version,
        "verdicts": [verdict(method, measured, defaults) for method in REGISTRY.values()],
    }
