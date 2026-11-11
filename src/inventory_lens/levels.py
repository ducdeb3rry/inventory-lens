"""Segmentation Levels: what a Segmentation Run classes, and across what scope.

A level names the columns that identify what is classed (an Item, or a Stocking Point:
an Item at one Site) and the column, if any, whose values split the run into scopes (each
Client, or each Site). The run classes each scope's Items or Stocking Points against each
other with the unchanged Segmentation Methods, which read the canonical views narrowed to
the scope (see `treatments.keep_out`): no method knows about levels.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

import duckdb

from inventory_lens.measurements import Measurements
from inventory_lens.defaults import Defaults
from inventory_lens.methods import CAVEAT, MET, UNMET, Method, Requirement

ITEM = ("client", "item_code")


@dataclass(frozen=True)
class Level:
    name: str  # as the Segmentation Plan gives it
    keys: tuple[str, ...]  # the columns that identify what is classed, in order
    scope: str | None  # the column whose values split the run, or None for one scope
    # Added to every method's Method Requirements at this level.
    requirements: tuple[Requirement, ...] = ()
    stocking_points: bool = False  # what is classed: Stocking Points, else Items
    by_client: bool = False  # the Class Summary breaks each class down by Client

    @property
    def scopes_key(self) -> str | None:
        """The Class Summary's key for each scope's own summary."""
        return {"client": "clients", "site": "sites"}.get(self.scope or "")

    def key(self, client: str, item_code: str, scope: str | None) -> tuple[str, ...]:
        """What identifies one thing classed in `scope`, from its Item."""
        values = {"client": client, "item_code": item_code}
        return tuple(values.get(key, scope or "") for key in self.keys)

    def scope_of(self, key: tuple[str, ...]) -> str | None:
        """The scope of the thing `key` identifies."""
        return key[self.keys.index(self.scope)] if self.scope else None


NO_SITE = (
    "The Field Mapping maps no site for the Movements, so there are no Stocking Points to "
    "class: a Stocking Point is an Item at one Site, such as a warehouse, distribution "
    "center or store. A bin or slot (the Movements' location) is not a site. Map the "
    "column that names each Movement's Site, if a Data Source has one."
)


def _sites(measured: Measurements, _: Defaults) -> tuple[str, str]:
    if "site" not in measured.mapped_fields.get("movements", ()):
        return UNMET, NO_SITE
    if measured.unsited_picks:
        return CAVEAT, (
            f"{measured.unsited_picks:,} of the {measured.pick_movements:,} pick Movements "
            "name no site, so they belong to no Stocking Point and are left out."
        )
    return MET, f"Every pick Movement names its site, of {measured.sites:,} sites."


ITEMS_WAREHOUSE_WIDE = Level("items_warehouse_wide", ITEM, None, by_client=True)
ITEMS_WITHIN_EACH_CLIENT = Level("items_within_each_client", ITEM, "client")
STOCKING_POINTS = Level(
    "stocking_points", (*ITEM, "site"), "site",
    requirements=(Requirement(
        "sites", "Movements name the Site of each pick, so that Stocking Points can be "
        "classed.", _sites,
    ),),
    stocking_points=True,
)

LEVELS = {level.name: level for level in (ITEMS_WAREHOUSE_WIDE, ITEMS_WITHIN_EACH_CLIENT,
                                          STOCKING_POINTS)}


def unmapped(name: str, movement_fields: Iterable[str]) -> str | None:
    """Why level `name` cannot be applied to data whose Movements map `movement_fields`,
    or None: Stocking Points need the Movements' Site. No Override can make up for it."""
    if LEVELS[name].stocking_points and "site" not in set(movement_fields):
        return NO_SITE
    return None


def at_level(method: Method, level: Level) -> Method:
    """`method` with the Method Requirements the level adds."""
    if not level.requirements:
        return method
    return replace(method, requirements=method.requirements + level.requirements)


def scopes(con: duckdb.DuckDBPyConnection, level: Level, has_item_master: bool) -> list[str | None]:
    """The level's scopes in the canonical views on `con`, in order: one, None, for a level
    with no scope; else each value of its scope column in the Movements (and, for Clients,
    the Item Master)."""
    if level.scope is None:
        return [None]
    sources = [f"SELECT {level.scope} AS value FROM movements"]
    if has_item_master and level.scope in ITEM:
        sources.append(f"SELECT {level.scope} AS value FROM item_master")
    return [
        str(value) for (value,) in con.execute(
            f"SELECT DISTINCT value FROM ({' UNION '.join(sources)}) "
            "WHERE value IS NOT NULL ORDER BY value"
        ).fetchall()
    ]


def named(summary: Any, level: Level) -> Any:
    """`summary` with what it counts named for the level: at the Stocking Point level, its
    Items are Stocking Points (items becomes stocking_points, item_share
    stocking_point_share, and items_... stocking_points_...)."""
    if not level.stocking_points:
        return summary
    if isinstance(summary, list):
        return [named(item, level) for item in summary]
    if not isinstance(summary, dict):
        return summary
    return {_renamed(key): named(value, level) for key, value in summary.items()}


def _renamed(key: str) -> str:
    if key == "items" or key.startswith("items_"):
        return "stocking_points" + key[len("items"):]
    if key.startswith("item_"):
        return "stocking_point_" + key[len("item_"):]
    return key
