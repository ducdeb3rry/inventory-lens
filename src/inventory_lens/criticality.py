"""Criticality: the Analyst's Criticality Rules, and each Item's VED class with its source.

A VED class comes from one of three sources:
- a Criticality Rule the Analyst described in the Interview, applied deterministically to
  every Item it matches;
- the Analyst's label on one Item;
- a proposal the LLM made for an Item no rule covers, which counts only once the Analyst
  confirms it. A proposal the Analyst corrects becomes their label.

The Interview record keeps the rules under `criticality_rules` and the labels and
proposals, one per Item, under `ved_classes`. Handling Attributes are never criticality: no
rule may name them, and they are never given to the LLM for proposing a class.

These functions return new values; they never change the ones they are given.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from inventory_lens.errors import EngineError

VED_CLASSES = ("V", "E", "D")
RULE, ANALYST_LABEL, PROPOSAL = "rule", "Analyst label", "proposal"
SOURCES = (RULE, ANALYST_LABEL, PROPOSAL)
PROPOSED, CONFIRMED = "proposed", "confirmed"

# What a Criticality Rule's condition may name: what an Item is to its Client.
CONDITIONS = ("client", "category")
# Where the Interview record keeps when and how the Analyst confirmed the rules.
RULES_CONFIRMATION = "criticality_rules_confirmation"
HANDLING_ATTRIBUTES = "handling_attributes"
_RULE_KEYS = ("condition", "ved_class", "commitment")
_PROPOSAL_KEYS = ("client", "item_code", "ved_class", "basis")
_CONFIRMATION_KEYS = ("client", "item_code", "ved_class")


class CriticalityError(EngineError):
    """Criticality Rules, proposals or Confirmations the engine cannot record."""


def _same(left: str, right: str) -> bool:
    """Condition values match ignoring case and surrounding blanks."""
    return left.strip().casefold() == right.strip().casefold()


@dataclass(frozen=True)
class Item:
    """An Item, described by what its Item Master says (never its Handling Attributes)."""

    client: str
    item_code: str
    description: str | None
    category: str | None

    @property
    def key(self) -> tuple[str, str]:
        return self.client, self.item_code

    def described(self) -> dict[str, Any]:
        return {"client": self.client, "item_code": self.item_code,
                "description": self.description, "category": self.category}


@dataclass(frozen=True)
class Rule:
    """A Criticality Rule: every Item matching `condition` is `ved_class`."""

    condition: dict[str, str]  # a field of CONDITIONS -> its value
    ved_class: str
    commitment: str  # the Client service commitment it captures, in English

    def matches(self, item: Item) -> bool:
        values = {"client": item.client, "category": item.category}
        return all(
            values[field] is not None and _same(str(values[field]), value)
            for field, value in self.condition.items()
        )

    def narrower_than(self, other: Rule) -> bool:
        """Whether this rule's condition says everything `other`'s does, and more."""
        return set(other.condition) < set(self.condition) and all(
            _same(self.condition[field], value) for field, value in other.condition.items()
        )

    def as_dict(self) -> dict[str, Any]:
        return {"condition": dict(self.condition), "ved_class": self.ved_class,
                "commitment": self.commitment}


@dataclass(frozen=True)
class Entry:
    """One Item's stored VED class: the Analyst's label, or a proposal, which waits for
    their Confirmation. A proposal the Analyst corrected is their label, and keeps the class
    that was proposed and its basis."""

    client: str
    item_code: str
    ved_class: str
    source: str  # ANALYST_LABEL or PROPOSAL
    status: str  # PROPOSED or CONFIRMED; a label is always confirmed
    basis: str | None = None  # what a proposal rests on
    proposed_class: str | None = None  # the class proposed, when the Analyst corrected it
    proposed_at: str | None = None
    confirmed_at: str | None = None
    confirmed_via: str | None = None  # how the Analyst confirmed it; not recorded before 0.4.0

    @property
    def key(self) -> tuple[str, str]:
        return self.client, self.item_code

    @classmethod
    def read(cls, data: dict[str, Any]) -> Entry:
        def text(key: str) -> str | None:
            return None if data.get(key) is None else str(data[key])
        return cls(
            str(data["client"]), str(data["item_code"]), str(data["ved_class"]),
            str(data["source"]), str(data["status"]), text("basis"), text("proposed_class"),
            text("proposed_at"), text("confirmed_at"), text("confirmed_via"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {key: value for key, value in self.__dict__.items() if value is not None}


@dataclass(frozen=True)
class Criticality:
    """The Criticality Rules, in the Analyst's order, and the stored VED classes."""

    rules: tuple[Rule, ...] = ()
    entries: tuple[Entry, ...] = ()
    # When and how the Analyst confirmed the rules; not recorded before 0.4.0.
    rules_confirmation: dict[str, str] | None = None

    @classmethod
    def read(cls, record: dict[str, Any]) -> Criticality:
        """From the Interview record."""
        return cls(
            rules=tuple(
                Rule({str(k): str(v) for k, v in rule["condition"].items()},
                     str(rule["ved_class"]), str(rule["commitment"]))
                for rule in record.get("criticality_rules", [])
            ),
            entries=tuple(Entry.read(entry) for entry in record.get("ved_classes", [])),
            rules_confirmation=(
                {str(k): str(v) for k, v in record[RULES_CONFIRMATION].items()}
                if isinstance(record.get(RULES_CONFIRMATION), dict) else None),
        )

    def as_dict(self) -> dict[str, Any]:
        """Its part of the Interview record: nothing when empty."""
        stored: dict[str, Any] = {}
        if self.rules:
            stored["criticality_rules"] = [rule.as_dict() for rule in self.rules]
            if self.rules_confirmation is not None:
                stored[RULES_CONFIRMATION] = dict(self.rules_confirmation)
        if self.entries:
            stored["ved_classes"] = [entry.as_dict() for entry in self.entries]
        return stored

    def _with(self, changed: Iterable[Entry]) -> Criticality:
        """With `changed` replacing the entries of their Items, in Client and item code order."""
        entries = {entry.key: entry for entry in self.entries}
        entries.update({entry.key: entry for entry in changed})
        return replace(self, entries=tuple(entries[key] for key in sorted(entries)))


# --- each Item's VED class -----------------------------------------------------------------

@dataclass(frozen=True)
class ItemVed:
    """One Item's VED class as it stands: confirmed, with its source, or not yet."""

    item: Item
    ved_class: str | None  # confirmed
    source: str | None
    rule: int | None  # the rule that gives it, numbered from 1
    entry: Entry | None  # its stored label or proposal
    conflict: tuple[int, ...]  # the rules giving it different classes, if any

    @property
    def awaiting_confirmation(self) -> bool:
        return (
            self.ved_class is None and not self.conflict
            and self.entry is not None and self.entry.status == PROPOSED
        )

    @property
    def to_propose(self) -> bool:
        return self.ved_class is None and not self.conflict and self.entry is None

    def name(self) -> str:
        return f"{self.item.client} {self.item.item_code}"


@dataclass(frozen=True)
class VedClasses:
    """Every Item's VED class, from the Criticality Rules, labels and proposals."""

    rules: tuple[Rule, ...]
    items: tuple[ItemVed, ...]  # by Client and item code

    def find(self, client: str, item_code: str) -> ItemVed | None:
        return self._by_key.get((client, item_code))

    @property
    def _by_key(self) -> dict[tuple[str, str], ItemVed]:
        return {item.item.key: item for item in self.items}

    @property
    def confirmed(self) -> list[ItemVed]:
        return [item for item in self.items if item.ved_class is not None]

    def by_source(self) -> dict[str, int]:
        return {source: sum(1 for i in self.confirmed if i.source == source) for source in SOURCES}

    def by_class(self) -> dict[str, int]:
        return {c: sum(1 for i in self.confirmed if i.ved_class == c) for c in VED_CLASSES}

    def counts(self) -> dict[str, int]:
        return {
            "items": len(self.items),
            "confirmed": len(self.confirmed),
            "awaiting_confirmation": sum(1 for i in self.items if i.awaiting_confirmation),
            "conflicting_rules": sum(1 for i in self.items if i.conflict),
            "to_propose": sum(1 for i in self.items if i.to_propose),
        }

    def summary(self, limit: int) -> dict[str, Any]:
        """The rules with the Items each matches, and the Items grouped by where their VED
        class stands, each group with its count and its first `limit` Items listed."""
        def group(items: list[ItemVed], show: Any) -> dict[str, Any]:
            return {"count": len(items), "listed": [show(item) for item in items[:limit]]}

        confirmed = group(self.confirmed, lambda i: {
            "client": i.item.client, "item_code": i.item.item_code, "ved_class": i.ved_class,
            "source": i.source, "rule": i.rule,
            "proposed_class": i.entry.proposed_class
            if i.source == ANALYST_LABEL and i.entry else None,
        })
        return {
            "criticality_rules": [
                {"rule": number, **rule.as_dict(),
                 "items": sum(1 for i in self.items if rule.matches(i.item))}
                for number, rule in enumerate(self.rules, start=1)
            ],
            "items": len(self.items),
            "confirmed": {**confirmed, "by_source": self.by_source(), "by_class": self.by_class()},
            "awaiting_confirmation": group(
                [i for i in self.items if i.awaiting_confirmation],
                lambda i: {**i.item.described(), "ved_class": i.entry.ved_class,
                           "basis": i.entry.basis},
            ),
            "conflicting_rules": group(
                [i for i in self.items if i.conflict],
                lambda i: {**i.item.described(), "rules": list(i.conflict),
                           "classes": _distinct(self.rules[n - 1].ved_class for n in i.conflict)},
            ),
            "to_propose": group([i for i in self.items if i.to_propose],
                                lambda i: i.item.described()),
        }


def _distinct(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def apply(criticality: Criticality, items: Iterable[Item]) -> VedClasses:
    """Each Item's VED class. The Analyst's label wins. Otherwise the Criticality Rules
    that match it decide, ignoring any rule another matching rule is narrower than; if
    those give different classes, the Item is left for the Analyst to label. Only an Item
    no rule matches takes the class of a proposal, once the Analyst confirms it."""
    entries = {entry.key: entry for entry in criticality.entries}
    classed = []
    for item in sorted(items, key=lambda item: item.key):
        matching = [(n, r) for n, r in enumerate(criticality.rules, start=1) if r.matches(item)]
        deciding = [
            (n, rule) for n, rule in matching
            if not any(other.narrower_than(rule) for _, other in matching)
        ]
        classes = _distinct(rule.ved_class for _, rule in deciding)
        entry = entries.get(item.key)
        ved_class: str | None = None
        source: str | None = None
        rule_number: int | None = None
        conflict: tuple[int, ...] = ()
        if entry is not None and entry.source == ANALYST_LABEL:
            ved_class, source = entry.ved_class, ANALYST_LABEL
        elif len(classes) == 1:
            ved_class, source, rule_number = classes[0], RULE, deciding[0][0]
        elif classes:
            conflict = tuple(n for n, _ in deciding)
        elif entry is not None and entry.status == CONFIRMED:
            ved_class, source = entry.ved_class, PROPOSAL
        classed.append(ItemVed(item, ved_class, source, rule_number, entry, conflict))
    return VedClasses(criticality.rules, tuple(classed))


# --- recording -----------------------------------------------------------------------------

def parse_rules(given: Any, mapped: Iterable[str]) -> tuple[Rule, ...]:
    """The Criticality Rules `given`, refused naming every problem. `mapped` are the Item
    Master fields the confirmed Field Mapping maps; a condition on an unmapped field could
    match no Item."""
    if not isinstance(given, list):
        raise CriticalityError("`rules` must be a list of Criticality Rules.")
    mapped = {"client", *mapped}
    problems: list[str] = []
    rules = []
    for number, rule in enumerate(given, start=1):
        what = f"Rule {number}"
        if not isinstance(rule, dict):
            problems.append(f"{what} must be a mapping with {', '.join(_RULE_KEYS)}.")
            continue
        unknown = sorted(str(key) for key in set(rule) - set(_RULE_KEYS))
        if unknown:
            problems.append(
                f"{what} has {', '.join(repr(key) for key in unknown)}, which a Criticality "
                f"Rule does not take. It takes {', '.join(_RULE_KEYS)}."
            )
        problem = _ved_class_problem(rule.get("ved_class"))
        if problem:
            problems.append(f"{what}: {problem}")
        commitment = rule.get("commitment")
        if not _is_text(commitment):
            problems.append(
                f"{what} needs its commitment: the Client service commitment it captures, "
                "in English."
            )
        condition = rule.get("condition")
        condition_problems = _condition_problems(condition, mapped)
        problems += [f"{what}: {problem}" for problem in condition_problems]
        if problems:
            continue
        assert isinstance(condition, dict) and isinstance(commitment, str)
        rules.append(Rule(
            {field: str(value).strip() for field, value in condition.items()},
            str(rule["ved_class"]), commitment.strip(),
        ))
    if problems:
        raise CriticalityError("The Criticality Rules are refused. " + " ".join(problems))
    return tuple(rules)


def _condition_problems(condition: Any, mapped: set[str]) -> list[str]:
    if not isinstance(condition, dict) or not condition:
        return ['needs a condition, such as {"client": "ACME", "category": "Medical"}.']
    problems = []
    for field, value in condition.items():
        if field == HANDLING_ATTRIBUTES:
            problems.append(
                "it names handling_attributes. Handling Attributes, such as hazardous or "
                "temperature-controlled, limit where and how an Item may be stored: they are "
                "not criticality, so no Criticality Rule may name them. Ask the Analyst which "
                "Client service commitment makes these Items critical, if any."
            )
        elif field not in CONDITIONS:
            problems.append(
                f"{field!r} cannot be a condition. Conditions: {', '.join(CONDITIONS)}."
            )
        elif not _is_text(value):
            problems.append(f"{field} must be text, as the Item Master gives it.")
        elif field not in mapped:
            problems.append(
                f"it names {field}, but the confirmed Field Mapping maps no {field} for the "
                "Item Master, so it would match no Item. Map that column first, or use another "
                "condition."
            )
    return problems


def propose(
    criticality: Criticality, classes: VedClasses, given: Any, at: str
) -> Criticality:
    """`criticality` with the LLM's proposals stored, each waiting for the Analyst's
    Confirmation. Refused, naming every problem, for an Item that is not in the data, that a
    rule covers, or whose class is already confirmed."""
    problems: list[str] = []
    proposals = []
    for item, entry in _items(given, _PROPOSAL_KEYS, "proposal", classes, problems):
        basis = entry.get("basis")
        if not isinstance(basis, str) or not basis.strip():
            problems.append(
                f"The proposal for {item.name()} needs its basis: what in its description and "
                "category it rests on, in English."
            )
            continue
        if item.source == RULE:
            problems.append(
                f"Criticality Rule {item.rule} already gives {item.name()} its VED class, "
                f"{item.ved_class}: propose only for Items no rule covers."
            )
        elif item.conflict:
            problems.append(_conflict(item, classes))
        elif item.ved_class is not None:
            origin = "a proposal" if item.source == PROPOSAL else "the Analyst's label"
            problems.append(
                f"{item.name()}'s VED class is already confirmed: {item.ved_class}, from "
                f"{origin}. It is not proposed again."
            )
        else:
            proposals.append(Entry(
                item.item.client, item.item.item_code, str(entry["ved_class"]), PROPOSAL,
                PROPOSED, basis=basis.strip(), proposed_at=at,
            ))
    if problems:
        raise CriticalityError("The proposals are refused. " + " ".join(problems))
    return criticality._with(proposals)


def confirm(
    criticality: Criticality, classes: VedClasses, given: Any, at: str,
    confirmed_via: str | None = None,
) -> Criticality:
    """`criticality` with the VED classes the Analyst confirmed, and how they confirmed
    them. A class that agrees with the Item's proposal confirms the proposal; any other
    class is the Analyst's label, which wins over a rule and settles rules that disagree."""
    problems: list[str] = []
    confirmed = []
    for item, entry in _items(given, _CONFIRMATION_KEYS, "Confirmation", classes, problems):
        ved_class = str(entry["ved_class"])
        stored = item.entry
        if stored is not None and stored.source == PROPOSAL:
            if ved_class == stored.ved_class:
                confirmed.append(replace(stored, status=CONFIRMED, confirmed_at=at,
                                         confirmed_via=confirmed_via))
            else:
                confirmed.append(replace(
                    stored, ved_class=ved_class, source=ANALYST_LABEL, status=CONFIRMED,
                    proposed_class=stored.ved_class, confirmed_at=at,
                    confirmed_via=confirmed_via,
                ))
        elif stored is None and item.source == RULE and item.ved_class == ved_class:
            continue  # the rule already gives it this class
        else:
            confirmed.append(Entry(
                item.item.client, item.item.item_code, ved_class, ANALYST_LABEL, CONFIRMED,
                confirmed_at=at, confirmed_via=confirmed_via,
            ))
    if problems:
        raise CriticalityError("The Confirmations are refused. " + " ".join(problems))
    return criticality._with(confirmed)


def _items(
    given: Any, keys: tuple[str, ...], what: str, classes: VedClasses, problems: list[str]
) -> list[tuple[ItemVed, dict[str, Any]]]:
    """Each entry of `given` with its Item, once its keys, Item and VED class are checked."""
    if not isinstance(given, list) or not given:
        problems.append(f"Give at least one {what}, each with {', '.join(keys)}.")
        return []
    found = []
    seen: set[tuple[str, str]] = set()
    for entry in given:
        if not isinstance(entry, dict) or set(entry) != set(keys):
            problems.append(
                f"Every {what} needs {', '.join(keys)}, and nothing else: {entry!r} does not."
            )
            continue
        item = classes.find(str(entry["client"]), str(entry["item_code"]))
        name = f"{entry['client']} {entry['item_code']}"
        if item is None:
            problems.append(f"{name} is not an Item in the data.")
            continue
        if item.item.key in seen:
            problems.append(f"{name} is given more than once.")
            continue
        seen.add(item.item.key)
        problem = _ved_class_problem(entry["ved_class"])
        if problem:
            problems.append(f"{name}: {problem}")
            continue
        found.append((item, entry))
    return found


def _conflict(item: ItemVed, classes: VedClasses) -> str:
    numbers = " and ".join(str(n) for n in item.conflict)
    given = " and ".join(_distinct(classes.rules[n - 1].ved_class for n in item.conflict))
    return (
        f"Criticality Rules {numbers} give {item.name()} different classes ({given}): only "
        "the Analyst can settle it, by labelling the Item with confirm_ved_classes or by "
        "changing a rule."
    )


def _ved_class_problem(value: Any) -> str | None:
    if value in VED_CLASSES:
        return None
    shown = repr(value) if isinstance(value, str) else str(value)
    return f"{shown} is not a VED class. VED classes: {', '.join(VED_CLASSES)}."


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def without_rules(criticality: Criticality) -> Criticality:
    return replace(criticality, rules=(), rules_confirmation=None)
