"""The Plan builder: drafts a Segmentation Plan deterministically from the Defaults and
the Feasibility Verdicts. Each choice records its value, its reasoning and its source."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from inventory_lens.canonical_model import MOVEMENT_TYPES
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError
from inventory_lens.feasibility import FEASIBLE, INFEASIBLE, WITH_CAVEATS
from inventory_lens.methods import REGISTRY, Accepts, Method, one_of, shown

FORMAT_VERSION = 1


class PlanError(EngineError):
    """A Segmentation Plan, or a change to one, that cannot be used."""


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
            "parameters": {key: _choice(defaults, key) for key in method.parameters},
        }
    return {
        "format_version": FORMAT_VERSION,
        "status": "draft",
        "defaults_version": defaults.version,
        "data_sources": dict(fingerprints),
        "field_mapping": field_mapping,  # digest of the confirmed Field Mapping drafted from
        "choices": {key: _choice(defaults, key) for key in CHOICES},
        "methods": methods,
    }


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
Check = Callable[[dict[str, Any]], dict[str, dict[str, Any]]]


def update(
    plan: dict[str, Any], changes: dict[str, Any], at: str, check: Check
) -> dict[str, Any]:
    """`plan` with the Analyst's `changes` applied, back to a draft for them to confirm.
    Every method's Feasibility Verdict is checked again with the changed plan by `check`,
    and an Infeasible method stays in it only with the Analyst's override. Refused,
    naming every problem, if any change names something unknown, gives a value that
    cannot be used, or includes an Infeasible method without an override."""
    updated = copy.deepcopy(plan)
    problems = []
    unknown = sorted(set(changes) - {"choices", "methods"})
    if unknown:
        problems.append(
            f"Changes may only name `choices` and `methods`, not {', '.join(unknown)}."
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
    unknown = sorted(set(changes) - {"parameters", *INCLUSION})
    if unknown:
        problems.append(
            f"The changes to {method.name} may only name `parameters`, "
            f"{', '.join(f'`{key}`' for key in INCLUSION)}; not {', '.join(unknown)}."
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
        if key in inclusion and (
            not isinstance(inclusion[key], str) or not inclusion[key].strip()
        ):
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
    previous, entry["verdict"] = entry["verdict"], verdict["verdict"]
    infeasible = verdict["verdict"] == INFEASIBLE
    if inclusion.get("included") is False:
        entry["included"] = False
        entry.pop("override", None)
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
    override = entry.get("override")
    if override is not None and not infeasible:
        # The verdict it overrode no longer holds.
        del entry["override"]
        override = None
    if not entry["included"]:
        if (previous == INFEASIBLE) != infeasible:
            entry["reasoning"] = _left_out(name, verdict)
        return
    if infeasible:
        if override is None:
            problems.append(
                f"{name} is Infeasible with this plan: {verdict['reason']} Including it "
                "needs an `override` with the Analyst's reason."
            )
            return
        if override["verdict_reason"] != verdict["reason"]:
            problems.append(
                f"{name} is now Infeasible for another reason: {verdict['reason']} The "
                f"override recorded was of: {override['verdict_reason']} Give a new "
                "`override` with the Analyst's reason, or leave it out."
            )
            return
    entry["reasoning"] = _reasoning(name, verdict, override)


def _change_choice(
    choices: dict[str, Any], key: str, accepts: Accepts, change: Any, at: str, what: str,
    problems: list[str],
) -> None:
    if not isinstance(change, dict) or "value" not in change:
        problems.append(f"{what} needs a `value` and the Analyst's `reasoning`.")
        return
    reasoning = change.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        problems.append(f"{what} needs the Analyst's reasoning for the change, in English.")
        return
    unknown = sorted(set(change) - {"value", "reasoning"})
    if unknown:
        problems.append(f"{what} takes only `value` and `reasoning`, not {', '.join(unknown)}.")
        return
    problem = accepts(change["value"])
    if problem:
        problems.append(f"{what}: {problem}")
        return
    choices[key] = {
        "value": change["value"],
        "reasoning": reasoning.strip(),
        "source": "Analyst",
        "changed_at": at,
    }


def _mapping(data: dict[str, Any], key: str, problems: list[str]) -> dict[str, Any]:
    value = data.get(key, {})
    if isinstance(value, dict):
        return value
    problems.append(f"`{key}` must be a mapping.")
    return {}


def _movement_types(value: Any) -> str | None:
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


# The plan-wide choices, in plan order, with the values each accepts.
CHOICES: dict[str, Accepts] = {
    "segmentation_level": one_of("items_warehouse_wide"),
    "demand.movement_types": _movement_types,
}


def overrides(plan: dict[str, Any]) -> dict[str, str]:
    """The Analyst's reason for each included method whose Infeasible verdict they
    overrode."""
    return {
        name: entry["override"]["reason"]
        for name, entry in plan["methods"].items()
        if entry["included"] and entry.get("override") is not None
    }


def validate(plan: dict[str, Any]) -> None:
    """Refuse `plan`, naming every problem, unless every choice and parameter is known
    and usable, and every included Infeasible method has the Analyst's override. Plans
    edited by hand are checked this way before they are confirmed, changed or run."""
    problems: list[str] = []
    missing = [key for key in PLAN_KEYS if key not in plan]
    problems += [f"The plan has no `{key}`." for key in missing]
    unknown = sorted(set(plan) - set(PLAN_KEYS) - {"confirmed_at"})
    if unknown:
        problems.append(f"The plan has {', '.join(unknown)}, which a plan does not take.")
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
    name = method.name
    if not isinstance(entry, dict):
        problems.append(f"{name} must be a mapping.")
        return
    problems += [f"{name} has no `{key}`." for key in METHOD_KEYS if key not in entry]
    unknown = sorted(set(entry) - {*METHOD_KEYS, "override"})
    if unknown:
        problems.append(f"{name} has {', '.join(unknown)}, which a method does not take.")
    if "included" in entry and not isinstance(entry["included"], bool):
        problems.append(f"{name} `included` must be true or false.")
    if "verdict" in entry and entry["verdict"] not in VERDICTS:
        problems.append(f"{name} `verdict` must be one of {', '.join(VERDICTS)}.")
    if "reasoning" in entry and not _is_text(entry["reasoning"]):
        problems.append(f"{name} needs its reasoning.")
    _check_entries(
        _mapping(entry, "parameters", problems), method.parameters, f"{name} ",
        "parameter", problems,
    )
    override = entry.get("override")
    if override is not None and not (isinstance(override, dict) and _is_text(override.get("reason"))):
        problems.append(f"{name} `override` needs the Analyst's `reason`.")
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
        unknown = sorted(set(entry) - {"value", "reasoning", "source", "changed_at"})
        problems += [f"{what} has {field!r}, which a plan entry does not take." for field in unknown]
        for field in ("reasoning", "source"):
            if not _is_text(entry.get(field)):
                problems.append(f"{what} needs its {field}.")
        if "value" not in entry:
            problems.append(f"{what} has no `value`.")
            continue
        problem = accepts(entry["value"])
        if problem:
            problems.append(f"{what}: {problem}")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())
