"""The Plan builder: drafts a Segmentation Plan deterministically from the Defaults and
the Feasibility Verdicts. Each choice records its value, its reasoning and its source."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable
from typing import Any, TypeGuard

from inventory_lens.canonical_model import MOVEMENT_TYPES
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError
from inventory_lens.feasibility import FEASIBLE, INFEASIBLE, WITH_CAVEATS
from inventory_lens.methods import (
    REGISTRY, Accepts, Method, combined_methods, combined_segmentation_problem, one_of, shown,
)

FORMAT_VERSION = 1


class PlanError(EngineError):
    """A Segmentation Plan, or a change to one, that cannot be used."""


# Who chose a value or left a method out. The Analyst's reasons are theirs and are kept
# whatever a method's verdict becomes; Inventory Lens's explanations follow the verdict.
ANALYST, INVENTORY_LENS = "Analyst", "Inventory Lens"
LEFT_OUT_BY = (ANALYST, INVENTORY_LENS)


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
        methods[name] = {
            "included": included,
            "verdict": verdict["verdict"],
            "reasoning": _reasoning(name, verdict) if included else _left_out(name, verdict),
            **({} if included else {"left_out_by": INVENTORY_LENS}),
            "parameters": {key: _choice(defaults, key) for key in method.parameters},
        }
    choices = {key: _choice(defaults, key) for key in CHOICES}
    choices[COMBINED] = _drafted_combinations(choices[COMBINED], methods)
    return {
        "format_version": FORMAT_VERSION,
        "status": "draft",
        "defaults_version": defaults.version,
        "data_sources": dict(fingerprints),
        "field_mapping": field_mapping,  # digest of the confirmed Field Mapping drafted from
        "choices": choices,
        "methods": methods,
    }


def _drafted_combinations(choice: dict[str, Any], methods: dict[str, Any]) -> dict[str, Any]:
    """The Defaults' Combined Segmentations that the drafted `methods` can produce: one
    that needs a method left out is left out too, and the reasoning says why."""
    kept, left_out = [], []
    for name in choice["value"]:
        missing = [method for method in combined_methods(name) if not methods[method]["included"]]
        if missing:
            because = " and ".join(
                f"{method} is {VERDICTS[methods[method]['verdict']]}" for method in missing
            )
            left_out.append(f"{name}, because {because}")
        else:
            kept.append(name)
    if not left_out:
        return choice
    return {
        **choice,
        "value": kept,
        "reasoning": f"{choice['reasoning']} Left out: {'; '.join(left_out)}.",
    }


def _left_out_combinations(plan: dict[str, Any]) -> list[str]:
    """A problem for each Combined Segmentation in `plan` that needs a method the plan
    leaves out: its joint classes cannot be produced."""
    problems = []
    for name in plan["choices"][COMBINED]["value"]:
        missing = [
            method for method in combined_methods(name)
            if plan["methods"][method]["included"] is not True
        ]
        if missing:
            them = "it" if len(missing) == 1 else "them"
            problems.append(
                f"Combined Segmentation {name} needs {', '.join(missing)}, which the plan "
                f"leaves out. Include {them}, or take {name} out of {COMBINED}."
            )
    return problems


def _reasoning(name: str, verdict: dict[str, Any], override: dict[str, Any] | None = None) -> str:
    """Why an included method is in the plan."""
    if override is not None:
        return (
            f"Included by the Analyst's override of the Infeasible verdict "
            f"({verdict['reason']}): {override['reason']}"
        )
    if verdict["verdict"] == WITH_CAVEATS:
        return f"Included: {name} is Feasible with Caveats. " + " ".join(verdict["caveats"])
    return f"Included: {name} is Feasible; every Method Requirement is met."


def _left_out(name: str, verdict: dict[str, Any]) -> str:
    """Why a method the engine left out is not in the plan."""
    if verdict["verdict"] == INFEASIBLE:
        return f"Left out: {name} is Infeasible. {verdict['reason']}"
    return (
        f"Left out: {name} is now {VERDICTS[verdict['verdict']]} with this plan, but stays "
        "out until the Analyst includes it."
    )


VERDICTS = {FEASIBLE: "Feasible", WITH_CAVEATS: "Feasible with Caveats", INFEASIBLE: "Infeasible"}

# Gives each method's Feasibility Verdict under a plan.
VerdictCheck = Callable[[dict[str, Any]], dict[str, dict[str, Any]]]


def update(
    plan: dict[str, Any], changes: dict[str, Any], at: str, check: VerdictCheck
) -> dict[str, Any]:
    """`plan` with the Analyst's `changes` applied, back to a draft for them to confirm.
    Every method's Feasibility Verdict is checked again with the changed plan by `check`,
    and an Infeasible method stays in it only with the Analyst's override. Refused,
    naming every problem, if any change names something unknown, gives a value that
    cannot be used, or includes an Infeasible method without an override."""
    updated = copy.deepcopy(plan)
    problems = []
    unknown = set(changes) - {"choices", "methods"}
    if unknown:
        problems.append(
            f"Changes may only name `choices` and `methods`, not {_names(unknown)}."
        )
    for key, change in _mapping(changes, "choices", problems).items():
        if key not in CHOICES:
            problems.append(
                f"There is no plan choice {key!r}. Choices: {', '.join(CHOICES)}."
            )
            continue
        _change_choice(updated["choices"], key, CHOICES[key], change, at, key, problems)
    inclusions = {}
    for name, method_changes in _mapping(changes, "methods", problems).items():
        if name not in REGISTRY:
            problems.append(
                f"There is no Segmentation Method {name!r} in the plan. "
                f"Methods: {', '.join(REGISTRY)}."
            )
            continue
        inclusions[name] = _change_method(
            updated["methods"][name], REGISTRY[name], method_changes, at, problems
        )
    if not problems:
        verdicts = check(updated)
        for name, entry in updated["methods"].items():
            _settle(name, entry, verdicts[name], inclusions.get(name, {}), at, problems)
    if not problems:
        problems += _left_out_combinations(updated)
    if problems:
        raise PlanError("The change is rejected. " + " ".join(problems))
    updated["status"] = "draft"
    updated.pop("confirmed_at", None)
    return updated


def _change_method(
    entry: dict[str, Any], method: Method, changes: Any, at: str, problems: list[str]
) -> dict[str, Any]:
    """Apply the parameter `changes` to the method's `entry`, and return its inclusion
    changes (`included`, `override`, `reasoning`) to settle once the verdict is known."""
    if not isinstance(changes, dict):
        problems.append(f"The changes to {method.name} must be a mapping.")
        return {}
    unknown = set(changes) - {"parameters", *INCLUSION}
    if unknown:
        problems.append(
            f"The changes to {method.name} may only name `parameters`, "
            f"{', '.join(f'`{key}`' for key in INCLUSION)}; not {_names(unknown)}."
        )
    for key, change in _mapping(changes, "parameters", problems).items():
        if key not in method.parameters:
            problems.append(
                f"{method.name} has no parameter {key!r}. Its parameters: "
                f"{', '.join(method.parameters)}."
            )
            continue
        _change_choice(
            entry["parameters"], key, method.parameters[key], change, at,
            f"{method.name} parameter {key}", problems,
        )
    inclusion = {key: changes[key] for key in INCLUSION if key in changes}
    if "included" in inclusion and not isinstance(inclusion["included"], bool):
        problems.append(f"{method.name} `included` must be true or false.")
    for key in ("override", "reasoning"):
        if key in inclusion and not _is_text(inclusion[key]):
            problems.append(f"{method.name} `{key}` must give the Analyst's reason, in English.")
    left_out = inclusion.get("included") is False
    if left_out and "override" in inclusion:
        problems.append(f"{method.name} cannot be both left out and overridden.")
    if left_out and "reasoning" not in inclusion:
        problems.append(
            f"Leaving {method.name} out needs the Analyst's `reasoning`, in English."
        )
    if "reasoning" in inclusion and not left_out:
        problems.append(
            f"{method.name} `reasoning` is the Analyst's reason for leaving it out; give it "
            "with `included: false`."
        )
    return inclusion


# What a change may say about including a method.
INCLUSION = ("included", "override", "reasoning")


def _settle(
    name: str, entry: dict[str, Any], verdict: dict[str, Any], inclusion: dict[str, Any],
    at: str, problems: list[str],
) -> None:
    """Record method `name`'s new `verdict` in its plan `entry` and apply the Analyst's
    `inclusion` changes. An included Infeasible method needs an override of that verdict,
    for the reason it is Infeasible now."""
    entry["verdict"] = verdict["verdict"]
    infeasible = verdict["verdict"] == INFEASIBLE
    if inclusion.get("included") is False:
        entry["included"] = False
        entry.pop("override", None)
        entry["left_out_by"] = ANALYST
        entry["reasoning"] = f"Left out by the Analyst: {inclusion['reasoning'].strip()}"
        return
    if "override" in inclusion:
        if not infeasible:
            problems.append(
                f"{name} is {VERDICTS[verdict['verdict']]} with this plan, so there is no "
                "Infeasible verdict to override."
            )
            return
        entry["override"] = {
            "reason": inclusion["override"].strip(),
            "verdict_reason": verdict["reason"],
            "recorded_at": at,
        }
        entry["included"] = True
    elif inclusion.get("included"):
        entry["included"] = True
    if entry["included"]:
        entry.pop("left_out_by", None)
    override = entry.get("override")
    if override is not None and not infeasible:
        # The verdict it overrode no longer holds.
        del entry["override"]
        override = None
    if not entry["included"]:
        entry["left_out_by"] = _left_out_by(name, entry)
        if entry["left_out_by"] == INVENTORY_LENS:
            entry["reasoning"] = _left_out(name, verdict)
        return
    problem = override_problem(name, verdict, override, "this plan")
    if problem:
        problems.append(problem)
        return
    entry["reasoning"] = _reasoning(name, verdict, override)


def _left_out_by(name: str, entry: dict[str, Any]) -> str:
    """Who left method `name` out of the plan. A plan saved before this was recorded, or
    a method left out by editing the file, may not say: Inventory Lens's own explanation
    marks a method it left out, and any other reasoning is the Analyst's, to be kept."""
    recorded = entry.get("left_out_by")
    if recorded in LEFT_OUT_BY:
        return str(recorded)
    explained = (f"Left out: {name} is Infeasible.", f"Left out: {name} is now ")
    return INVENTORY_LENS if str(entry.get("reasoning", "")).startswith(explained) else ANALYST


def override_problem(
    name: str, verdict: dict[str, Any], override: dict[str, Any] | None, under: str
) -> str | None:
    """Why included method `name` cannot be applied with its `verdict` under `under` (the
    plan being changed or run), or None. An Infeasible method needs the Analyst's
    override of the reason it is Infeasible now: an override of another reason, from
    before the data or the plan changed, does not hold."""
    if verdict["verdict"] != INFEASIBLE:
        return None
    if verdict.get("overridable") is False:
        return (
            f"{name} is Infeasible with {under}: {verdict['reason']} This verdict cannot be "
            f"overridden: leave {name} out until the data meets its Method Requirements."
        )
    if override is None:
        return (
            f"{name} is Infeasible with {under}: {verdict['reason']} Including it needs an "
            "`override` with the Analyst's reason, recorded with update_segmentation_plan."
        )
    if override["verdict_reason"] != verdict["reason"]:
        return (
            f"{name} is Infeasible with {under}: {verdict['reason']} The override recorded "
            f"was of: {override['verdict_reason']} Record a new `override` with the "
            "Analyst's reason with update_segmentation_plan, or leave it out."
        )
    return None


def _change_choice(
    choices: dict[str, Any], key: str, accepts: Accepts, change: Any, at: str, what: str,
    problems: list[str],
) -> None:
    """Set entry `key` of `choices` to the Analyst's `change`: a usable `value` with
    their `reasoning`, recorded with source "Analyst"."""
    if not isinstance(change, dict) or "value" not in change:
        problems.append(f"{what} needs a `value` and the Analyst's `reasoning`.")
        return
    reasoning = change.get("reasoning")
    if not _is_text(reasoning):
        problems.append(f"{what} needs the Analyst's reasoning for the change, in English.")
        return
    unknown = set(change) - {"value", "reasoning"}
    if unknown:
        problems.append(f"{what} takes only `value` and `reasoning`, not {_names(unknown)}.")
        return
    problem = accepts(change["value"])
    if problem:
        problems.append(f"{what}: {problem}")
        return
    choices[key] = {
        "value": change["value"],
        "reasoning": reasoning.strip(),
        "source": ANALYST,
        "changed_at": at,
    }


def _mapping(data: dict[str, Any], key: str, problems: list[str]) -> dict[str, Any]:
    """`data[key]`, which must be a mapping, or nothing if it is missing."""
    value = data.get(key, {})
    if isinstance(value, dict):
        return value
    problems.append(f"`{key}` must be a mapping.")
    return {}


def _movement_types(value: Any) -> str | None:
    """Demand is a list of distinct Movement Types."""
    if not isinstance(value, list) or not value:
        return "needs at least one Movement Type, such as [pick]."
    for type_ in value:
        if type_ not in MOVEMENT_TYPES:
            return (
                f"{shown(type_)} is not a Movement Type. Movement Types: "
                f"{', '.join(MOVEMENT_TYPES)}."
            )
    if len(set(value)) < len(value):
        return "names a Movement Type more than once."
    return None


def _combined_segmentations(value: Any) -> str | None:
    """The Combined Segmentations to produce: a list, each named once."""
    if not isinstance(value, list):
        return f"{shown(value)} must be a list of Combined Segmentations, such as [ABC-XYZ]."
    for name in value:
        problem = combined_segmentation_problem(name)
        if problem:
            return problem
    repeated = sorted({name for name in value if value.count(name) > 1})
    if repeated:
        return f"names {', '.join(repeated)} more than once."
    return None


COMBINED = "combined_segmentations"

# The plan-wide choices, in plan order, with the values each accepts.
CHOICES: dict[str, Accepts] = {
    "segmentation_level": one_of("items_warehouse_wide"),
    "demand.movement_types": _movement_types,
    COMBINED: _combined_segmentations,
}


def parameters(plan: dict[str, Any], name: str) -> dict[str, Any]:
    """The values `plan` gives method `name`, with the plan's demand Movement Types."""
    values = {key: entry["value"] for key, entry in plan["methods"][name]["parameters"].items()}
    values["demand.movement_types"] = list(plan["choices"]["demand.movement_types"]["value"])
    return values


def summary(plan: dict[str, Any]) -> dict[str, Any]:
    """What `plan` applies, without the reasoning and sources behind it: each choice's
    value, and for each method whether it is included, its Feasibility Verdict, and
    either its parameter values (with the Analyst's override reason, if any) or who left
    it out."""
    methods = {}
    for name, entry in plan["methods"].items():
        method: dict[str, Any] = {"included": entry["included"], "verdict": entry["verdict"]}
        if entry["included"]:
            method["parameters"] = {
                key: parameter["value"] for key, parameter in entry["parameters"].items()
            }
            if entry.get("override") is not None:
                method["override"] = entry["override"]["reason"]
        else:
            method["left_out_by"] = _left_out_by(name, entry)
        methods[name] = method
    return {
        "choices": {key: choice["value"] for key, choice in plan["choices"].items()},
        "methods": methods,
    }


def digest(plan: dict[str, Any]) -> str:
    """Identifies what the plan says, whether or not it is confirmed, so that a plan
    edited after its Confirmation can be told apart."""
    content = {key: value for key, value in plan.items() if key not in ("status", "confirmed_at")}
    encoded = json.dumps(_canonical(content), default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def validate(plan: dict[str, Any]) -> None:
    """Refuse `plan`, naming every problem, unless every choice and parameter is known
    and usable, and every included Infeasible method has the Analyst's override. Plans
    edited by hand are checked this way before they are confirmed, changed or run."""
    problems: list[str] = []
    missing = [key for key in PLAN_KEYS if key not in plan]
    problems += [f"The plan has no `{key}`." for key in missing]
    unknown = set(plan) - set(PLAN_KEYS) - {"confirmed_at"}
    if unknown:
        problems.append(f"The plan has {_names(unknown)}, which a plan does not take.")
    sources = plan.get("data_sources", {})
    if not isinstance(sources, dict) or not all(
        isinstance(name, str) and isinstance(fingerprint, str)
        for name, fingerprint in sources.items()
    ):
        problems.append("`data_sources` must give each Data Source's fingerprint.")
    if not _is_text(plan.get("field_mapping", "-")):
        problems.append("`field_mapping` must be the digest of the confirmed Field Mapping.")
    if not _is_text(plan.get("defaults_version", "-")):
        problems.append("`defaults_version` must name the version of the Defaults.")
    if plan.get("format_version", FORMAT_VERSION) != FORMAT_VERSION:
        problems.append(f"`format_version` must be {FORMAT_VERSION}.")
    if plan.get("status", "draft") not in ("draft", "confirmed"):
        problems.append("`status` must be draft or confirmed.")
    choices = _mapping(plan, "choices", problems)
    _check_entries(choices, CHOICES, "", "plan choice", problems)
    methods = _mapping(plan, "methods", problems)
    for name in sorted(set(methods) - set(REGISTRY)):
        problems.append(
            f"There is no Segmentation Method {name!r}. Methods: {', '.join(REGISTRY)}."
        )
    for name, method in REGISTRY.items():
        if "methods" in plan and name not in methods:
            problems.append(f"The plan is missing Segmentation Method {name}.")
        elif name in methods:
            _check_method(method, methods[name], problems)
    if not problems:
        problems += _left_out_combinations(plan)
    if problems:
        raise PlanError(
            "segmentation_plan.yaml cannot be used: " + " ".join(problems) + " Fix the file, "
            "or draft a new Segmentation Plan with draft_segmentation_plan."
        )


PLAN_KEYS = (
    "format_version", "status", "defaults_version", "data_sources", "field_mapping",
    "choices", "methods",
)
METHOD_KEYS = ("included", "verdict", "reasoning", "parameters")


def _check_method(method: Method, entry: Any, problems: list[str]) -> None:
    """Check one method's plan entry: its fields, its parameters, and that it is included
    while Infeasible only with an override."""
    name = method.name
    if not isinstance(entry, dict):
        problems.append(f"{name} must be a mapping.")
        return
    problems += [f"{name} has no `{key}`." for key in METHOD_KEYS if key not in entry]
    unknown = set(entry) - {*METHOD_KEYS, "override", "left_out_by"}
    if unknown:
        problems.append(f"{name} has {_names(unknown)}, which a method does not take.")
    if "included" in entry and not isinstance(entry["included"], bool):
        problems.append(f"{name} `included` must be true or false.")
    if "verdict" in entry and not (isinstance(entry["verdict"], str) and entry["verdict"] in VERDICTS):
        problems.append(f"{name} `verdict` must be one of {', '.join(VERDICTS)}.")
    if "reasoning" in entry and not _is_text(entry["reasoning"]):
        problems.append(f"{name} needs its reasoning.")
    # Left out of a plan without saying by whom, a method is taken as left out by the
    # Analyst unless Inventory Lens's own explanation says otherwise (_left_out_by). On an
    # included method, `left_out_by` is left over from a hand edit and means nothing; the
    # next change through update_segmentation_plan drops it.
    if "left_out_by" in entry and not (
        isinstance(entry["left_out_by"], str) and entry["left_out_by"] in LEFT_OUT_BY
    ):
        problems.append(
            f"{name} `left_out_by` must be {ANALYST} or {INVENTORY_LENS}. The Analyst's "
            "reasoning is kept whatever the verdict becomes; delete the line to let "
            "Inventory Lens tell from the reasoning."
        )
    _check_entries(
        _mapping(entry, "parameters", problems), method.parameters, f"{name} ",
        "parameter", problems,
    )
    override = entry.get("override")
    if override is not None and not (
        isinstance(override, dict)
        and _is_text(override.get("reason")) and _is_text(override.get("verdict_reason"))
    ):
        problems.append(
            f"{name} `override` needs the Analyst's `reason` and the `verdict_reason` it "
            "overrides, as the Feasibility Verdict gave it."
        )
    elif override is not None:
        unknown = set(override) - {"reason", "verdict_reason", "recorded_at"}
        if unknown:
            problems.append(
                f"{name} `override` has {_names(unknown)}, which an override does not take."
            )
    if entry.get("included") is True and entry.get("verdict") == INFEASIBLE and override is None:
        problems.append(
            f"{name} is included although it is Infeasible. Include it only with an "
            "`override` giving the Analyst's reason."
        )
    if override is not None and entry.get("verdict") != INFEASIBLE:
        problems.append(f"{name} has an `override`, but it is not Infeasible.")


def _check_entries(
    entries: dict[str, Any], accepted: dict[str, Accepts], prefix: str, kind: str,
    problems: list[str],
) -> None:
    """Check plan `entries` against the keys they must have, each with a usable value, its
    reasoning and its source."""
    owner = prefix.strip() or "The plan"
    for key in accepted:
        if key not in entries:
            problems.append(f"{owner} is missing {kind} {key}.")
    for key in entries:
        if key not in accepted:
            problems.append(
                f"{owner} has no {kind} {key!r}. Known: {', '.join(accepted)}."
                if prefix else f"There is no {kind} {key!r}. Known: {', '.join(accepted)}."
            )
    for key, accepts in accepted.items():
        if key not in entries:
            continue
        what = f"{prefix}{kind} {key}" if prefix else key
        entry = entries[key]
        if not isinstance(entry, dict):
            problems.append(f"{what} must have a `value`, `reasoning` and `source`.")
            continue
        unknown = set(entry) - {"value", "reasoning", "source", "changed_at"}
        problems += [
            f"{what} has {field!r}, which a plan entry does not take."
            for field in sorted(unknown, key=str)
        ]
        for field in ("reasoning", "source"):
            if not _is_text(entry.get(field)):
                problems.append(f"{what} needs its {field}.")
        if "value" not in entry:
            problems.append(f"{what} has no `value`.")
            continue
        problem = accepts(entry["value"])
        if problem:
            problems.append(f"{what}: {problem}")


def _is_text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _canonical(value: Any) -> Any:
    """`value` with every mapping as its items sorted by key as text, so that a file
    edited by hand, whose keys YAML may read as numbers, still has one digest."""
    if isinstance(value, dict):
        return sorted(([str(key), _canonical(item)] for key, item in value.items()), key=str)
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def _names(keys: set[Any]) -> str:
    """Keys from a hand-edited file, which YAML may read as numbers, for a message."""
    return ", ".join(sorted(str(key) for key in keys))
