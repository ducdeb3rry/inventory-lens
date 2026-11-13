"""Class Policies from the Policy Library, and the LLM's Advice on them.

Every policy value comes from the Policy Library in the Defaults. A Segmentation Run gets
a Class Policy for every class of each method it applies, every cell of each Combined
Segmentation it produces, and each Lifecycle Class, with each value's source; the run
keeps them frozen in its folder. Classes are looked up by method name and class, so a
method the Policy Library has no entry for gets "no policy", said plainly.

Advice is written by the LLM, stored apart from the Class Policies in the run folder and
rendered only in its own sections, labelled as Advice, following the Discovery Report's
pattern for narrative (report.py). The engine refuses Advice that carries a number:
see `advice_problem`.
"""

from __future__ import annotations

import itertools
import re
from typing import Any

from inventory_lens import data_issues
from inventory_lens.defaults import Defaults
from inventory_lens.errors import EngineError, required_text
from inventory_lens.methods import Method, combined_methods
from inventory_lens.report import DETERMINISTIC, Section, content_digest, markdown_table

# The parts of a Class Policy, in order, with their titles; `_named` gives them mid-sentence.
PARTS = {
    "storage_zone": "Storage Zone",
    "cycle_count_frequency": "Cycle Count frequency",
    "event_triggered_counts": "Event-triggered Cycle Counts",
    "pick_face": "Pick Face",
    "pick_face_replenishment": "Pick-Face Replenishment",
    "slow_and_non_moving_review": "Review of slow and non-moving stock",
}

LIFECYCLE = "Lifecycle Class"
ADVICE = "advice"


class PolicyError(EngineError):
    """A Class Policy or Advice request the engine cannot satisfy."""


# --- Class Policies ------------------------------------------------------------------------

def class_policies(
    defaults: Defaults, methods: dict[str, Method], combined: list[str]
) -> dict[str, Any]:
    """The Class Policy of each Lifecycle Class, of every class of each method in
    `methods` (as the plan configures it, such as ABC on the plan's ABC Basis) and of
    every cell of each Combined Segmentation in `combined`, from the Policy Library in
    `defaults`, with the source of every value. A policy is looked up by the method's name
    and class, whatever its parameters."""
    library = defaults.policy_library
    entries = library.get("classes", {})
    resolution = library.get("resolution", {})
    return {
        "policy_library_version": defaults.version,
        "resolution": {key: resolution.get(key) for key in ("order", "source", "reasoning")},
        "lifecycle_classes": {
            class_: {
                "applies_to": (
                    f"Items (or Stocking Points) with the Lifecycle Class {class_}, in place "
                    "of the Class Policy of any other class they have"
                ),
                **_policy(library, [(LIFECYCLE, class_,
                                     library.get("lifecycle_classes", {}).get(class_))]),
            }
            for class_ in (data_issues.NEW, data_issues.OBSOLETE)
        },
        "methods": {
            name: {
                class_: _policy(library, [(name, class_, entries.get(name, {}).get(class_))])
                for class_ in method.classes
            }
            for name, method in methods.items()
        },
        "combined_segmentations": {
            name: _cells(library, name, methods) for name in combined
        },
    }


def _cells(
    library: dict[str, Any], name: str, configured: dict[str, Method]
) -> dict[str, Any]:
    methods = combined_methods(name)
    order = [method for method in library.get("resolution", {}).get("order", [])
             if method in methods]
    order += [method for method in methods if method not in order]
    entries = library.get("classes", {})
    cells = {}
    for classes in itertools.product(*(configured[method].classes for method in methods)):
        joined = dict(zip(methods, classes, strict=True))
        cells["".join(classes)] = {
            "classes": joined,
            **_policy(library, [
                (method, joined[method], entries.get(method, {}).get(joined[method]))
                for method in order
            ], " and ".join(f"{method} {class_}" for method, class_ in joined.items())),
        }
    return cells


def _named(part: str) -> str:
    title = PARTS[part]
    return title[0].lower() + title[1:] if title.startswith(("Review", "Event")) else title


def _policy(
    library: dict[str, Any], sources: list[tuple[str, str, dict[str, Any] | None]],
    named: str | None = None,
) -> dict[str, Any]:
    """The Class Policy put together from `sources`: (method, class, Policy Library entry)
    in order of precedence. Each part comes from the first entry with a value for it.
    `named` names the class or cell, by default from `sources`."""
    if named is None:
        named = " and ".join(f"{method} {class_}" for method, class_, _ in sources)
    if not any(entry for _, _, entry in sources):
        return {
            "policy": None,
            "no_policy": f"The Policy Library has no Class Policy for {named}.",
        }
    policy: dict[str, Any] = {}
    every_class = library.get("every_class", {})
    for part in PARTS:
        found = next(
            ((method, class_, entry[part]) for method, class_, entry in sources
             if entry and part in entry),
            None,
        )
        if found is not None:
            method, class_, value = found
            policy[part] = {**_value(value), "from": f"{method} {class_}"}
        elif part in every_class:
            policy[part] = {**_value(every_class[part]), "from": "every class"}
        else:
            policy[part] = {
                "value": None,
                "no_policy": f"The Policy Library has no {_named(part)} for {named}.",
            }
    return {"policy": policy}


def _value(entry: dict[str, Any]) -> dict[str, Any]:
    return {key: entry.get(key) for key in ("value", "source", "reasoning")}


def targets(policies: dict[str, Any]) -> dict[str, list[str]]:
    """Each segmentation in a run's Class Policies with its classes, as Advice names them."""
    return {
        LIFECYCLE: list(policies["lifecycle_classes"]),
        **{name: list(classes) for name, classes in policies["methods"].items()},
        **{name: list(cells) for name, cells in policies["combined_segmentations"].items()},
    }


def _entry(policies: dict[str, Any], segmentation: str, class_: str) -> dict[str, Any]:
    if segmentation == LIFECYCLE:
        return dict(policies["lifecycle_classes"][class_])
    if segmentation in policies["methods"]:
        return dict(policies["methods"][segmentation][class_])
    return dict(policies["combined_segmentations"][segmentation][class_])


# --- Advice ----------------------------------------------------------------------------------

_NUMBER_WORDS = (
    "zero two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy "
    "eighty ninety hundred thousand million dozen percent"
).split()
_NUMBER = re.compile(
    r"\d|\b(" + "|".join(_NUMBER_WORDS) + r")\b", re.IGNORECASE
)


def advice_problem(advice: str) -> str | None:
    """Why `advice` cannot be recorded: Advice never carries policy numbers, so it may
    hold no digit and no number written as a word. Numbers belong to the Class Policies,
    which come from the Policy Library."""
    found = _NUMBER.search(advice)
    if found is None:
        return None
    return (
        f"Advice never carries policy numbers, and this Advice has {found.group(0)!r}. "
        "Every number in a Class Policy comes from the Policy Library; write the Advice "
        "without digits or numbers in words, and refer to the Class Policy for its values."
    )


def with_advice(
    stored: dict[str, Any], policies: dict[str, Any], segmentation: str, class_: str,
    advice: str, at: str,
) -> dict[str, Any]:
    """The run's stored Advice with `advice` on the Class Policy of `class_` in
    `segmentation`, replacing any there before, in the order of the Class Policies."""
    known = targets(policies)
    if segmentation not in known:
        raise PolicyError(
            f"This Segmentation Run has no Class Policies for {segmentation!r}. It has: "
            f"{', '.join(known)}."
        )
    if class_ not in known[segmentation]:
        raise PolicyError(
            f"{segmentation} has no class {class_!r} in this Segmentation Run. Its classes: "
            f"{', '.join(known[segmentation])}."
        )
    text = required_text(advice, "The Advice")
    problem = advice_problem(text)
    if problem:
        raise PolicyError(problem)
    updated = {key: dict(value) for key, value in stored.items()}
    updated.setdefault(segmentation, {})[class_] = {
        "advice": text, "recorded_at": at,
        "written_for": content_digest(_policy_content(policies, segmentation, class_)),
    }
    return {
        name: {class_: updated[name][class_] for class_ in classes if class_ in updated[name]}
        for name, classes in known.items() if name in updated
    }


def _policy_content(policies: dict[str, Any], segmentation: str, class_: str) -> str:
    entry = _entry(policies, segmentation, class_)
    return repr(entry.get("policy"))


# --- Rendering -------------------------------------------------------------------------------

def _title(run: str) -> str:
    return f"# Class Policies: Segmentation Run {run}"


INTRODUCTION = (
    "Inventory Lens writes every section of this page except those headed \"Advice\". "
    "Every Class Policy value comes from the Policy Library in the Defaults, as frozen "
    "with this Segmentation Run, with its source. Sections headed \"Advice\" are written "
    "by the LLM for this organization; Advice never carries policy numbers, and where it "
    "seems to disagree with a Class Policy, the Class Policy is what the Policy Library "
    "gives."
)


def sections(policies: dict[str, Any]) -> list[Section]:
    """The deterministic sections: how cells are resolved, then the Class Policies of the
    Lifecycle Classes, of each method and of each Combined Segmentation."""
    resolution = policies["resolution"]
    found = [Section("resolution", "How a Combined Segmentation cell's policy is resolved",
                     DETERMINISTIC, "\n".join([
                         "## How a Combined Segmentation cell's policy is resolved", "",
                         f"- Policy Library: Defaults {policies['policy_library_version']}",
                         f"- Order: {', '.join(resolution.get('order') or [])}",
                         f"- Source: {_one_line(resolution.get('source'))}", "",
                         _one_line(resolution.get("reasoning")), "",
                         "Items with a Lifecycle Class get that class's policy in place of "
                         "any other.",
                     ]) + "\n")]
    groups = [(LIFECYCLE, policies["lifecycle_classes"])]
    groups += list(policies["methods"].items())
    groups += list(policies["combined_segmentations"].items())
    for name, classes in groups:
        found.append(_section(name, classes))
    return found


def _section(name: str, classes: dict[str, Any]) -> Section:
    title = "Lifecycle Classes" if name == LIFECYCLE else name
    rows = []
    sources = []
    for class_, entry in classes.items():
        policy = entry.get("policy")
        if policy is None:
            rows.append((class_, *([str(entry["no_policy"])] + [""] * (len(PARTS) - 1))))
            continue
        rows.append((class_, *(
            part["value"] if part.get("value") is not None else "no policy"
            for part in policy.values()
        )))
        for key, part in policy.items():
            if part.get("value") is not None:
                sources.append(
                    f"- {class_}, {PARTS[key]} (from {part['from']}): "
                    f"{_one_line(part['source'])}"
                )
    lines = [f"## {title}", "", *markdown_table(("Class", *PARTS.values()), rows)]
    if sources:
        lines += ["", "Sources:", "", *sources]
    return Section(name, title, DETERMINISTIC, "\n".join(lines) + "\n")


def render(
    run: str, policies: dict[str, Any], advice: dict[str, Any]
) -> tuple[str, list[Section]]:
    """The Class Policies page in Markdown, and its sections in order: each deterministic
    section followed by the Advice on its classes, if any."""
    ordered: list[Section] = []
    for section in sections(policies):
        ordered.append(section)
        for class_, entry in advice.get(section.section, {}).items():
            ordered.append(_advice(policies, section.section, class_, entry))
    markdown = "\n".join([f"{_title(run)}\n\n{INTRODUCTION}\n", *(s.markdown for s in ordered)])
    return markdown, ordered


def _advice(
    policies: dict[str, Any], segmentation: str, class_: str, entry: dict[str, Any]
) -> Section:
    title = f"Advice: {segmentation} {class_}"
    lines = [
        f"### {title} (written by the LLM)",
        "",
        "> Advice, written by the LLM for this organization. It is not part of the Class "
        "Policy and carries no policy numbers.",
    ]
    if entry.get("written_for") != content_digest(
        _policy_content(policies, segmentation, class_)
    ):
        lines.append("> It was written for another version of this Class Policy and may "
                     "not match it.")
    lines += ["", str(entry["advice"]).strip()]
    return Section(f"{segmentation}:{class_}", title, ADVICE, "\n".join(lines) + "\n")


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())
