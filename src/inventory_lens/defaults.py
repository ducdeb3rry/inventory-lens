"""Defaults: the versioned, source-cited starting values the engine plans with.

The values live in YAML files in the `defaults` folder next to this module. `base.yaml`
holds the v1 values; an overlay names the file it `extends` and only the values it
changes (see the header of base.yaml).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from inventory_lens.errors import EngineError

DIRECTORY = Path(__file__).resolve().parent / "defaults"


class DefaultsError(EngineError):
    """A Defaults file that cannot be used."""


@dataclass(frozen=True)
class Defaults:
    version: str
    entries: dict[str, dict[str, Any]]

    def value(self, key: str) -> Any:
        return self.entry(key)["value"]

    def entry(self, key: str) -> dict[str, Any]:
        try:
            return self.entries[key]
        except KeyError:
            raise DefaultsError(f"The Defaults {self.version} have no value {key!r}.") from None


def load(name: str = "base", directory: Path = DIRECTORY) -> Defaults:
    """The Defaults named `name`, with every overlay it extends applied in order."""
    path = directory / f"{name}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise DefaultsError(f"No Defaults named {name!r} in {directory}.") from error
    if not isinstance(data, dict) or "version" not in data or "values" not in data:
        raise DefaultsError(f"{path.name} needs a `version` and `values`.")
    entries = {key: dict(entry) for key, entry in data["values"].items()}
    parent = data.get("extends")
    if parent is None:
        return Defaults(str(data["version"]), entries)
    base = load(str(parent), directory)
    unknown = sorted(set(entries) - set(base.entries))
    if unknown:
        raise DefaultsError(f"{path.name} overrides values {base.version} does not have: {unknown}.")
    merged = {key: {**entry, **entries.get(key, {})} for key, entry in base.entries.items()}
    return Defaults(f"{base.version}+{name}.{data['version']}", merged)
