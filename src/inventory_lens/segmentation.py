"""Feasibility, plan drafting and Segmentation Runs over the confirmed Field Mapping."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens import canonical, feasibility
from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements, measure
from inventory_lens.methods import REGISTRY, Method

CLASS_COLUMNS = ("rank", "client", "item_code", "units_picked", "share", "cumulative_share")


def _measured(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, demand: list[str], weeks: int
) -> Measurements:
    canonical.load(con, confirmed)
    return measure(con, confirmed, demand, weeks)


def measure_landscape(confirmed: ConfirmedMapping, defaults: Defaults) -> Measurements:
    """What the data measures through the confirmed Field Mapping, with demand and the
    Look-back Window as the Defaults set them."""
    with duckdb.connect() as con:
        return _measured(
            con, confirmed, list(defaults.value("demand.movement_types")),
            int(defaults.value("abc.look_back_weeks")),
        )


def check_feasibility(confirmed: ConfirmedMapping, defaults: Defaults) -> dict[str, Any]:
    return feasibility.check(measure_landscape(confirmed, defaults), defaults)


@dataclass(frozen=True)
class RunResult:
    header: list[str]
    rows: list[list[Any]]  # for CSV and Excel: numbers as Decimal, rounded
    class_summary: dict[str, Any]


def _parameters(plan: dict[str, Any], name: str) -> dict[str, Any]:
    """The values `plan` gives method `name`, with the plan's demand Movement Types."""
    parameters = {key: entry["value"] for key, entry in plan["methods"][name]["parameters"].items()}
    parameters["demand.movement_types"] = list(plan["choices"]["demand.movement_types"]["value"])
    return parameters


def _measured_for(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, method: Method,
    parameters: dict[str, Any],
) -> Measurements:
    return _measured(
        con, confirmed, parameters["demand.movement_types"], int(parameters[method.look_back])
    )


def plan_verdicts(
    confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults
) -> dict[str, dict[str, Any]]:
    """Each method's Feasibility Verdict with the demand and Look-back Window `plan` gives
    it, rather than the Defaults'."""
    verdicts = {}
    for name, method in REGISTRY.items():
        with duckdb.connect() as con:
            measured = _measured_for(con, confirmed, method, _parameters(plan, name))
        verdicts[name] = feasibility.verdict(method, measured, defaults)
    return verdicts


def run(confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults) -> RunResult:
    """Apply the confirmed `plan`: class every Item with each included method, using the
    parameter values frozen in the plan, not the current Defaults. The method's Method
    Requirements are checked again first, against the data as it is now; an Infeasible
    method runs only with the Analyst's override recorded in the plan."""
    included = [name for name, entry in plan["methods"].items() if entry["included"]]
    if not included:
        raise EngineError(
            "The Segmentation Plan includes no Segmentation Method, so there is nothing to "
            "run. See the plan's reasoning for each method."
        )
    # v1 has one method, ABC; other methods and Combined Segmentations come later.
    (name,) = included
    method = REGISTRY[name]
    parameters = _parameters(plan, name)
    override = plan["methods"][name].get("override")
    with duckdb.connect() as con:
        measured = _measured_for(con, confirmed, method, parameters)
        verdict = feasibility.verdict(method, measured, defaults)
        if verdict["verdict"] == feasibility.INFEASIBLE and override is None:
            raise EngineError(
                f"{name} is Infeasible with this Segmentation Plan: {verdict['reason']} "
                "Change the plan, or record the Analyst's override of the verdict with "
                "update_segmentation_plan."
            )
        classed = method.classify(con, parameters, measured)
    start = measured.look_back_start
    header = [*CLASS_COLUMNS, "abc_class"]
    rows = [
        [item["rank"], item["client"], item["item_code"], _rounded(item["units_picked"]),
         _rounded(item["share"]), _rounded(item["cumulative_share"]), item["abc_class"]]
        for item in classed
    ]
    total = sum((item["units_picked"] for item in classed), Decimal(0))
    classes = []
    for class_ in ("A", "B", "C"):
        members = [item for item in classed if item["abc_class"] == class_]
        units = sum((item["units_picked"] for item in members), Decimal(0))
        classes.append({
            "class": class_,
            "items": len(members),
            "item_share": _number(Decimal(len(members)) / len(classed)) if classed else 0,
            "units_picked": _number(units),
            "units_share": _number(units / total) if total > 0 else 0,
        })
    summary = {name: {
        "verdict": verdict["verdict"],
        **({"override": override} if override is not None else {}),
        "basis": parameters["abc.basis"],
        "segmentation_level": plan["choices"]["segmentation_level"]["value"],
        "look_back_window": {
            "start": start.isoformat() if start else None,
            "end": measured.latest.isoformat() if measured.latest else None,
        },
        "items": len(classed),
        "total_units_picked": _number(total),
        "classes": classes,
    }}
    return RunResult(header, rows, summary)


def _rounded(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001")).normalize() + Decimal(0)


def _number(value: Decimal) -> int | float:
    rounded = _rounded(value)
    return int(rounded) if rounded == rounded.to_integral_value() else float(rounded)
