"""The Feasibility checker: each Segmentation Method's Method Requirements, evaluated
against what the data measures (never against what the Analyst stated)."""

from __future__ import annotations

from typing import Any

from inventory_lens.defaults import Defaults
from inventory_lens.measurements import Measurements
from inventory_lens.methods import CAVEAT, UNMET, Method

FEASIBLE, WITH_CAVEATS, INFEASIBLE = "feasible", "feasible_with_caveats", "infeasible"


# What the data measures over a Look-back Window, left out of the verdict of a method that
# is not measured over one.
_LOOK_BACK = ("look_back_window", "look_back_picks", "negative_picks")


def verdict(method: Method, measured: Measurements, defaults: Defaults) -> dict[str, Any]:
    """The method's Feasibility Verdict. `overridable` is false when a requirement that is
    not met cannot be overridden by the Analyst."""
    requirements = []
    overridable = True
    for requirement in method.requirements:
        status, detail = requirement.check(measured, defaults)
        requirements.append({
            "requirement": requirement.name,
            "description": requirement.description,
            "status": status,
            "detail": detail,
        })
        if status == UNMET and not requirement.overridable:
            overridable = False
    unmet = [r["detail"] for r in requirements if r["status"] == UNMET]
    caveats = [r["detail"] for r in requirements if r["status"] == CAVEAT]
    summary = measured.summary()
    if method.look_back is None:
        summary = {key: value for key, value in summary.items() if key not in _LOOK_BACK}
    result: dict[str, Any] = {
        "method": method.name,
        "verdict": INFEASIBLE if unmet else WITH_CAVEATS if caveats else FEASIBLE,
        "reason": " ".join(unmet) or None,
        "caveats": caveats,
        "overridable": overridable,
        "requirements": requirements,
        "measured": summary,
    }
    return result
