"""Feasibility, plan drafting and Segmentation Runs over the confirmed Field Mapping."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens import (
    canonical, criticality, data_issues, feasibility, levels, plans, treatments,
)
from inventory_lens.canonical import ConfirmedMapping
from inventory_lens.criticality import Criticality, VedClasses
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError
from inventory_lens.measurements import Measurements, measure
from inventory_lens.levels import Level
from inventory_lens.methods import (
    REGISTRY, Classed, ItemClass, Method, class_counts, combined_column, combined_methods,
    described_items, number, rounded,
)


def _measured(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, demand: list[str], weeks: int
) -> Measurements:
    canonical.load(con, confirmed)
    return measure(con, confirmed, demand, weeks)


def measure_landscape(confirmed: ConfirmedMapping, defaults: Defaults) -> Measurements:
    """What the data measures through the confirmed Field Mapping, with demand and the
    Look-back Window as the Defaults set them, and the data issues Profiling detects
    with the Defaults' Cut-offs, before any Data Treatment."""
    demand = list(defaults.value("demand.movement_types"))
    with duckdb.connect() as con:
        measured = _measured(con, confirmed, demand, int(defaults.value("abc.look_back_weeks")))
        issues = data_issues.detect(
            con, demand, Decimal(str(defaults.value("outliers.median_multiple"))),
            int(defaults.value("lifecycle.new_days")),
            int(defaults.value("lifecycle.obsolete_days")),
        )
    return replace(measured, data_issues=issues)


def _ved_classes(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, recorded: Criticality
) -> VedClasses:
    """Each Item's VED class, from the Criticality Rules and VED classes `recorded` in the
    Interview, applied to the canonical views that `canonical.load` created on `con`."""
    return criticality.apply(recorded, described_items(con, confirmed.has("item_master")))


def ved_classes(confirmed: ConfirmedMapping, recorded: Criticality) -> VedClasses:
    """Each Item's VED class, applied to the data through the confirmed Field Mapping."""
    with duckdb.connect() as con:
        canonical.load(con, confirmed)
        return _ved_classes(con, confirmed, recorded)


def _measure(
    con: duckdb.DuckDBPyConnection, confirmed: ConfirmedMapping, demand: list[str],
    weeks: int, classes: VedClasses,
) -> Measurements:
    """What the data measures with `demand` over a Look-back Window of `weeks` (0 for a
    method with none), with each Item's VED class."""
    return replace(measure(con, confirmed, demand, weeks), ved_classes=classes)


def _measured_by_method(
    confirmed: ConfirmedMapping, settings: dict[str, tuple[list[str], int]],
    recorded: Criticality, plan_wide: dict[str, Any] | None = None,
) -> dict[str, Measurements]:
    """What the data measures for each method, given its demand Movement Types and
    Look-back Window in weeks; measured once for methods that share them. Under a plan,
    `plan_wide` gives its Data Treatments, applied first."""
    measured: dict[tuple[tuple[str, ...], int], Measurements] = {}
    with duckdb.connect() as con:
        canonical.load(con, confirmed)
        if plan_wide is not None:
            treatments.apply(con, plan_wide)
        classes = _ved_classes(con, confirmed, recorded)
        for demand, weeks in settings.values():
            key = (tuple(demand), weeks)
            if key not in measured:
                measured[key] = _measure(con, confirmed, demand, weeks, classes)
    return {name: measured[(tuple(demand), weeks)] for name, (demand, weeks) in settings.items()}


def check_feasibility(
    confirmed: ConfirmedMapping, defaults: Defaults, recorded: Criticality
) -> dict[str, Any]:
    """Each method's Feasibility Verdict, with demand, its Look-back Window and its other
    parameters (such as the ABC Basis) as the Defaults set them, and the Criticality Rules
    and VED classes `recorded` in the Interview."""
    demand = list(defaults.value("demand.movement_types"))
    parameters = {
        name: {**{key: defaults.value(key) for key in method.parameters},
               "demand.movement_types": demand}
        for name, method in REGISTRY.items()
    }
    configured = {name: REGISTRY[name].configured(values) for name, values in parameters.items()}
    measured = _measured_by_method(confirmed, {
        name: _settings(method, parameters[name]) for name, method in configured.items()
    }, recorded)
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


def _plan_wide(plan: dict[str, Any]) -> dict[str, Any]:
    """The values `plan` gives every method alike: demand, the Data Treatments and the
    Lifecycle Class choices."""
    return plans.parameters(plan, next(iter(plan["methods"])))


def plan_verdicts(
    confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults,
    recorded: Criticality,
) -> dict[str, dict[str, Any]]:
    """Each method's Feasibility Verdict with the demand, Look-back Window and other
    parameters (such as the ABC Basis) `plan` gives it, rather than the Defaults', and the
    Method Requirements its Segmentation Level adds."""
    level = _level(plan)
    parameters = {name: plans.parameters(plan, name) for name in REGISTRY}
    configured = {name: REGISTRY[name].configured(values) for name, values in parameters.items()}
    measured = _measured_by_method(confirmed, {
        name: _settings(method, parameters[name]) for name, method in configured.items()
    }, recorded, _plan_wide(plan))
    return {
        name: feasibility.verdict(levels.at_level(method, level), measured[name], defaults)
        for name, method in configured.items()
    }


def _level(plan: dict[str, Any]) -> Level:
    return levels.LEVELS[plan["choices"]["segmentation_level"]["value"]]


def level_problem(confirmed: ConfirmedMapping, level: str) -> str | None:
    """Why Segmentation Level `level` cannot be applied to the confirmed data, or None."""
    return levels.unmapped(level, confirmed.columns("movements"))


def run(
    confirmed: ConfirmedMapping, plan: dict[str, Any], defaults: Defaults,
    recorded: Criticality,
) -> RunResult:
    """Apply the confirmed `plan`: class every Item with each included method, using the
    parameter values frozen in the plan, not the current Defaults, and the Criticality
    Rules and VED classes `recorded` in the Interview, then give each Item its joint class
    in every Combined Segmentation the plan chooses. Each method's Method Requirements,
    with those of the plan's Segmentation Level, are checked again first, against the data
    as it is now; an Infeasible method runs only with the Analyst's override recorded in
    the plan.

    The Segmentation Level says what is classed, Items or Stocking Points (an Item at one
    Site), and across what scope: each method classes the Items of the whole warehouse
    together, or those of each Client, or the Stocking Points of each Site, reading the
    canonical views narrowed to that scope. A Stocking Point has its Item's VED class."""
    included = [name for name, entry in plan["methods"].items() if entry["included"]]
    if not included:
        raise EngineError(
            "The Segmentation Plan includes no Segmentation Method, so there is nothing to "
            "run. See the plan's reasoning for each method."
        )
    level = _level(plan)
    problem = level_problem(confirmed, level.name)
    if problem:
        raise EngineError(f"The Segmentation Plan's segmentation_level cannot be used: {problem}")
    classed: dict[str, dict[Key, ItemClass]] = {}
    methods: dict[str, Method] = {}
    summary: dict[str, Any] = {}
    overrides: dict[str, str] = {}
    plan_wide = _plan_wide(plan)
    with duckdb.connect() as con:
        canonical.load(con, confirmed)
        # Before any method runs: the plan's Data Treatments are applied and each Item's
        # (or Stocking Point's) Lifecycle Class assigned, once for every method.
        treatments.apply(con, plan_wide, level.keys)
        lifecycle = treatments.lifecycle(con)
        treatments.keep_out(con, plan_wide, None, level.keys)
        scopes = levels.scopes(con, level, confirmed.has("item_master"))
        classes = _ved_classes(con, confirmed, recorded)
        for name in included:
            parameters = plans.parameters(plan, name)
            method = methods[name] = REGISTRY[name].configured(parameters)
            demand, weeks = _settings(method, parameters)
            # The Method Requirements and the Look-back Window are measured on every Item,
            # warehouse-wide; the method then classes each scope of the level in turn,
            # without what the plan keeps out of it.
            treatments.keep_out(con, plan_wide, None, level.keys)
            measured = _measure(con, confirmed, demand, weeks, classes)
            verdict = feasibility.verdict(levels.at_level(method, level), measured, defaults)
            # An override counts only while the method is Infeasible for the reason
            # overridden.
            override = plan["methods"][name].get("override")
            problem = plans.override_problem(name, verdict, override, "this Segmentation Plan")
            if problem:
                raise EngineError(problem)
            if verdict["verdict"] != feasibility.INFEASIBLE:
                override = None
            scoped: dict[str | None, Classed] = {}
            for scope in scopes:
                within = (level.scope, scope) if level.scope and scope is not None else None
                treatments.keep_out(con, plan_wide, name, level.keys, within)
                # The VED classes a method classes from are those of the Items in the
                # scope, without the ones kept out of it.
                in_scope = replace(measured, ved_classes=_ved_classes(con, confirmed, recorded))
                scoped[scope] = method.classify(con, parameters, in_scope)
            classed[name] = {
                level.key(item.client, item.item_code, scope): item
                for scope, found in scoped.items() for item in found.items
            }
            start = measured.look_back_start
            summary[name] = {
                "verdict": verdict["verdict"],
                **({"override": override} if override is not None else {}),
                "segmentation_level": level.name,
                **({"look_back_window": {
                    "start": start.isoformat() if start else None,
                    "end": measured.latest.isoformat() if measured.latest else None,
                }} if method.look_back else {}),
                **levels.named(_method_summary(level, method, scoped, classed[name]), level),
                # What its Lifecycle Classes kept out of the method, by class.
                "kept_out": {
                    class_: sum(1 for found in lifecycle.values() if found == class_)
                    if name in plan_wide["lifecycle.kept_out_of"] else 0
                    for class_ in (data_issues.NEW, data_issues.OBSOLETE)
                },
            }
            if override is not None:
                overrides[name] = override["reason"]
    combined = list(plan["choices"]["combined_segmentations"]["value"])
    joint = {name: _joint_classes(name, classed) for name in combined}
    for name in combined:
        summary[name] = levels.named(_combined_summary(level, name, joint[name]), level)
    header, rows = _table(level, included, methods, classed, combined, joint, lifecycle)
    return RunResult(header, rows, summary, overrides)


# What identifies one thing classed: an Item's Client and item code, and for a Stocking
# Point its Site (see Level.keys).
Key = tuple[str, ...]


def _method_summary(
    level: Level, method: Method, scoped: dict[str | None, Classed], classed: dict[Key, ItemClass]
) -> dict[str, Any]:
    """A method's part of the Class Summary at `level`: the method's own summary for a
    level with one scope, else the counts over every scope and each scope's own summary;
    warehouse-wide, with each class broken down by Client."""
    if level.scope is None:
        (only,) = scoped.values()
        summary = dict(only.summary)
    else:
        items = list(classed.values())
        summary = {
            "items": len(items),
            "classes": class_counts(items, method.classes),
            str(level.scopes_key): {scope: found.summary for scope, found in scoped.items()},
        }
    if level.by_client:
        summary["by_client"] = {
            client: {"items": items, "classes": cells}
            for client, (items, cells) in _by_client(
                {key: item.class_ for key, item in classed.items()}, method.classes
            ).items()
        }
    return summary


def _by_client(
    classes: dict[Key, str], names: tuple[str, ...]
) -> dict[str, tuple[int, list[dict[str, Any]]]]:
    """For each Client, in order, its Items in `classes` and, for each class in `names`,
    its Items in the class, their share of the Client's own Items, and the Client's share
    of all Items in the class."""
    in_class = {name: sum(1 for found in classes.values() if found == name) for name in names}
    breakdown = {}
    for client in sorted({key[0] for key in classes}):
        own = [found for key, found in classes.items() if key[0] == client]
        cells = []
        for name in names:
            members = sum(1 for found in own if found == name)
            cells.append({
                "class": name,
                "items": members,
                "share_of_client_items": number(Decimal(members) / len(own)),
                "client_share_of_class": (
                    number(Decimal(members) / in_class[name]) if in_class[name] else 0
                ),
            })
        breakdown[client] = (len(own), cells)
    return breakdown


def _joint_classes(name: str, classed: dict[str, dict[Key, ItemClass]]) -> dict[Key, str]:
    """Each Item's (or Stocking Point's) joint class in Combined Segmentation `name`: its
    classes in the methods combined, in order, such as AX for ABC A and XYZ X. One kept out
    of one of those methods by its Lifecycle Class has no joint class."""
    by_method = [
        {key: item.class_ for key, item in classed[method].items()}
        for method in combined_methods(name)
    ]
    return {
        key: "".join(classes[key] for classes in by_method)
        for key in by_method[0] if all(key in classes for classes in by_method)
    }


def cells_of(name: str) -> tuple[str, ...]:
    """Every joint class of Combined Segmentation `name`, in grid order."""
    return tuple("".join(cell) for cell in itertools.product(
        *(REGISTRY[method].classes for method in combined_methods(name))
    ))


def _nested(cells: list[dict[str, Any]]) -> dict[str, Any]:
    """`cells`, one per joint class, nested one level per method combined."""
    grid: dict[str, Any] = {}
    for cell in cells:
        level = grid
        for letter in cell["class"][:-1]:
            level = level.setdefault(letter, {})
        level[cell["class"][-1]] = cell
    return grid


def _grid(name: str, joint: dict[Key, str]) -> dict[str, Any]:
    """The grid of Combined Segmentation `name`: one level of nesting per method combined,
    in order, down to each cell's joint class, Items and item share."""
    items = [ItemClass("", "", (), class_) for class_ in joint.values()]
    return {"items": len(joint), "grid": _nested(class_counts(items, cells_of(name)))}


def _combined_summary(level: Level, name: str, joint: dict[Key, str]) -> dict[str, Any]:
    """The Class Summary's part for Combined Segmentation `name`: its grid over everything
    classed and, at a level with scopes, each scope's own grid; warehouse-wide, each
    cell broken down by Client."""
    summary = {"methods": combined_methods(name), **_grid(name, joint)}
    if level.scope is not None:
        scopes = sorted({str(level.scope_of(key)) for key in joint})
        summary[str(level.scopes_key)] = {
            scope: _grid(name, {
                key: class_ for key, class_ in joint.items() if level.scope_of(key) == scope
            })
            for scope in scopes
        }
    if level.by_client:
        summary["by_client"] = {
            client: {"items": items, "grid": _nested(cells)}
            for client, (items, cells) in _by_client(joint, cells_of(name)).items()
        }
    return summary


def _table(
    level: Level, included: list[str], methods: dict[str, Method],
    classed: dict[str, dict[Key, ItemClass]], combined: list[str],
    joint: dict[str, dict[Key, str]], lifecycle: dict[Key, str],
) -> tuple[list[str], list[list[Any]]]:
    """The classes file: one row per Item (or Stocking Point, with its Site), with its
    Lifecycle Class, each method's columns (as the plan configures it) and class, then
    each joint class. Rows come in the order of the first method run, scope by scope,
    then those it did not class, in each later method's order, then those with a
    Lifecycle Class that no method classed, in order of what identifies them. A method
    that one was kept out of leaves its cells empty."""
    header = [*level.keys, "lifecycle_class"]
    for name in included:
        header += [*methods[name].columns, methods[name].class_column]
    header += [combined_column(name) for name in combined]
    cells: dict[str, dict[Key, list[Any]]] = {
        name: {
            key: [*(_cell(value) for value in item.values), item.class_]
            for key, item in classed[name].items()
        }
        for name in included
    }
    order = list(dict.fromkeys(
        [key for name in included for key in cells[name]] + sorted(lifecycle)
    ))
    rows = []
    for key in order:
        row = [*key, lifecycle.get(key)]
        for name in included:
            row += cells[name].get(key, [None] * (len(methods[name].columns) + 1))
        row += [joint[name].get(key) for name in combined]
        rows.append(row)
    return header, rows


def _cell(value: Any) -> Any:
    return rounded(value) if isinstance(value, Decimal) else value
