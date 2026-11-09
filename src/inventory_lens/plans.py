"""The Plan builder: drafts a Segmentation Plan deterministically from the Defaults and
the Feasibility Verdicts. Each choice records its value, its reasoning and its source."""

from __future__ import annotations

from typing import Any

from inventory_lens.defaults import Defaults
from inventory_lens.feasibility import INFEASIBLE, WITH_CAVEATS
from inventory_lens.methods import REGISTRY

FORMAT_VERSION = 1
PLAN_CHOICES = ("segmentation_level", "demand.movement_types")


def _choice(defaults: Defaults, key: str) -> dict[str, Any]:
    entry = defaults.entry(key)
    return {
        "value": entry["value"],
        "reasoning": str(entry.get("reasoning", "")).strip()
        or f"The default from the Defaults {defaults.version}.",
        "source": entry["source"],
    }


def draft(
    defaults: Defaults,
    feasibility: dict[str, Any],
    fingerprints: dict[str, str],
    field_mapping: str,
) -> dict[str, Any]:
    verdicts = {verdict["method"]: verdict for verdict in feasibility["verdicts"]}
    methods = {}
    for name, method in REGISTRY.items():
        verdict = verdicts[name]
        included = verdict["verdict"] != INFEASIBLE
        if not included:
            reasoning = f"Left out: {name} is Infeasible. {verdict['reason']}"
        elif verdict["verdict"] == WITH_CAVEATS:
            reasoning = (
                f"Included: {name} is Feasible with Caveats. " + " ".join(verdict["caveats"])
            )
        else:
            reasoning = f"Included: {name} is Feasible; every Method Requirement is met."
        methods[name] = {
            "included": included,
            "verdict": verdict["verdict"],
            "reasoning": reasoning,
            "parameters": {key: _choice(defaults, key) for key in method.parameters},
        }
    return {
        "format_version": FORMAT_VERSION,
        "status": "draft",
        "defaults_version": defaults.version,
        "data_sources": dict(fingerprints),
        "field_mapping": field_mapping,  # digest of the confirmed Field Mapping drafted from
        "choices": {key: _choice(defaults, key) for key in PLAN_CHOICES},
        "methods": methods,
    }
