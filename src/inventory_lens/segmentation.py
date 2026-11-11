"""Feasibility, plan drafting and Segmentation Runs over the confirmed Field Mapping."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens import canonical, feasibility, plans
from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements, measure
from inventory_lens.methods import (
    REGISTRY, Classed, ItemClass, Method, class_counts, combined_column, combined_methods,
    rounded,
)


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


def _measured_by_method(
    confirmed: ConfirmedMapping, settings: dict[str, tuple[list[str], int]]
) -> dict[str, Measurements]:
    """What the data measures for each method, given its demand Movement Types and
    Look-back Window in weeks; measured once for methods that share them."""
    measured: dict[tuple[tuple[str, ...], int], Measurements] = {}
    with duckdb.connect() as con:
        canonical.load(con, confirmed)
        for demand, weeks in settings.values():
            key = (tuple(demand), weeks)
            if key not in measured:
                measured[key] = measure(con, confirmed, demand, weeks)
    return {name: measured[(tuple(demand), weeks)] for name, (demand, weeks) in settings.items()}


def check_feasibility(confirmed: ConfirmedMapping, defaults: Defaults) -> dict[str, Any]:
    """Each method's Feasibility Verdict, with demand, its Look-back Window and its other
    parameters (such as the ABC Basis) as the Defaults set them."""
    demand = list(defaults.value("demand.movement_types"))
    parameters = {
        name: {**{key: defaults.value(key) for key in method.parameters},
               "demand.movement_types": demand}
        for name, method in REGISTRY.items()
    }
    configured = {name: REGISTRY[name].configured(values) for name, values in parameters.items()}
    measured = _measured_by_method(confirmed, {
        name: _settings(method, parameters[name]) for name, method in configured.items()
    })
    return {
        "defaults_version": defaults.version,
        "verdicts": [
            feasibility.verdict(method, measured[name], defaults)
            for name, method in configured.items()
        ],
    }


@dataclass(frozen=True)
class RunResult:
    header: list[str]
    rows: list[list[Any]]  # for CSV and Excel: numbers as Decimal, rounded
    class_summary: dict[str, Any]
    overrides: dict[str, str]  # method -> the Analyst's reason, for each override applied


def _settings(method: Method, parameters: dict[str, Any]) -> tuple[list[str], int]:
    """Demand, and the weeks of the method's Look-back Window (0 for a method with none)."""
    weeks = int(parameters[method.look_back]) if method.look_back else 0
    return list(parameters["demand.movement_types"]), weeks


def plan_verdicts(
    confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults
) -> dict[str, dict[str, Any]]:
    """Each method's Feasibility Verdict with the demand, Look-back Window and other
    parameters (such as the ABC Basis) `plan` gives it, rather than the Defaults'."""
    parameters = {name: plans.parameters(plan, name) for name in REGISTRY}
    configured = {name: REGISTRY[name].configured(values) for name, values in parameters.items()}
    measured = _measured_by_method(confirmed, {
        name: _settings(method, parameters[name]) for name, method in configured.items()
    })
    return {
        name: feasibility.verdict(method, measured[name], defaults)
        for name, method in configured.items()
    }


def run(confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults) -> RunResult:
    """Apply the confirmed `plan`: class every Item with each included method, using the
    parameter values frozen in the plan, not the current Defaults, then give each Item its
    joint class in every Combined Segmentation the plan chooses. Each method's Method
    Requirements are checked again first, against the data as it is now; an Infeasible
    method runs only with the Analyst's override recorded in the plan."""
    included = [name for name, entry in plan["methods"].items() if entry["included"]]
    if not included:
        raise EngineError(
            "The Segmentation Plan includes no Segmentation Method, so there is nothing to "
            "run. See the plan's reasoning for each method."
        )
    level = plan["choices"]["segmentation_level"]["value"]
    classed: dict[str, Classed] = {}
    methods: dict[str, Method] = {}
    summary: dict[str, Any] = {}
    overrides: dict[str, str] = {}
    with duckdb.connect() as con:
        canonical.load(con, confirmed)
        for name in included:
            parameters = plans.parameters(plan, name)
            method = methods[name] = REGISTRY[name].configured(parameters)
            demand, weeks = _settings(method, parameters)
            measured = measure(con, confirmed, demand, weeks)
            verdict = feasibility.verdict(method, measured, defaults)
            # An override counts only while the method is Infeasible for the reason
            # overridden.
            override = plan["methods"][name].get("override")
            problem = plans.override_problem(name, verdict, override, "this Segmentation Plan")
            if problem:
                raise EngineError(problem)
            if verdict["verdict"] != feasibility.INFEASIBLE:
                override = None
            classed[name] = method.classify(con, parameters, measured)
            start = measured.look_back_start
            summary[name] = {
                "verdict": verdict["verdict"],
                **({"override": override} if override is not None else {}),
                "segmentation_level": level,
                **({"look_back_window": {
                    "start": start.isoformat() if start else None,
                    "end": measured.latest.isoformat() if measured.latest else None,
                }} if method.look_back else {}),
                **classed[name].summary,
            }
            if override is not None:
                overrides[name] = override["reason"]
    combined = list(plan["choices"]["combined_segmentations"]["value"])
    joint = {name: _joint_classes(name, classed) for name in combined}
    for name in combined:
        summary[name] = _grid(name, joint[name])
    header, rows = _table(included, methods, classed, combined, joint)
    return RunResult(header, rows, summary, overrides)


Item = tuple[str, str]


def _joint_classes(name: str, classed: dict[str, Classed]) -> dict[Item, str]:
    """Each Item's joint class in Combined Segmentation `name`: its classes in the methods
    combined, in order, such as AX for ABC A and XYZ X."""
    by_method = [
        {(item.client, item.item_code): item.class_ for item in classed[method].items}
        for method in combined_methods(name)
    ]
    return {item: "".join(classes[item] for classes in by_method) for item in by_method[0]}


def _grid(name: str, joint: dict[Item, str]) -> dict[str, Any]:
    """The Class Summary's grid for Combined Segmentation `name`: one level of nesting per
    method combined, in order, down to each cell's joint class, Items and item share."""
    methods = combined_methods(name)
    items = [ItemClass(client, code, (), class_) for (client, code), class_ in joint.items()]
    cells = class_counts(
        items,
        tuple("".join(cell) for cell in itertools.product(
            *(REGISTRY[method].classes for method in methods)
        )),
    )
    grid: dict[str, Any] = {}
    for cell in cells:
        level = grid
        for letter in cell["class"][:-1]:
            level = level.setdefault(letter, {})
        level[cell["class"][-1]] = cell
    return {"methods": methods, "items": len(joint), "grid": grid}


def _table(
    included: list[str], methods: dict[str, Method], classed: dict[str, Classed],
    combined: list[str], joint: dict[str, dict[Item, str]],
) -> tuple[list[str], list[list[Any]]]:
    """The classes file: one row per Item, in the order of the first method run, with each
    method's columns (as the plan configures it) and class, then each joint class."""
    header = ["client", "item_code"]
    for name in included:
        header += [*methods[name].columns, methods[name].class_column]
    header += [combined_column(name) for name in combined]
    cells: dict[Item, list[Any]] = {}
    for name in included:
        for item in classed[name].items:
            cells.setdefault((item.client, item.item_code), []).extend(
                [*(_cell(value) for value in item.values), item.class_]
            )
    rows = []
    for item in classed[included[0]].items:
        key = (item.client, item.item_code)
        rows.append([*key, *cells[key], *(joint[name][key] for name in combined)])
    return header, rows


def _cell(value: Any) -> Any:
    return rounded(value) if isinstance(value, Decimal) else value
