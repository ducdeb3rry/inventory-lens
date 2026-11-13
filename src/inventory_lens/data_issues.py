"""The data issues Profiling detects in the Movements, through the confirmed Field Mapping:
returns, negative quantities, outliers, internal moves and adjustments, and the Items
that are New or Obsolete. Each is counted deterministically (ADR-0001); the Segmentation
Plan gives each kind of data issue a Data Treatment, and each Item a Lifecycle Class.

The SQL here reads the canonical `movements` view, or a table made from it, and needs its
columns client, item_code, date, quantity and movement_type; any others are left alone."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens import sql

NEW, OBSOLETE = "New", "Obsolete"

# Each data issue: what it counts, in the order the profile and the summary list them.
DESCRIPTIONS = {
    "returns": "Movements of Movement Type return.",
    "negative_quantities": "Picks (Movements that count as demand) with a quantity below zero.",
    "outliers": (
        "Picks whose quantity is more than the outlier Cut-off (10 times by default) times the "
        "median quantity of the Item's picks."
    ),
    "internal_moves": "Movements of Movement Type internal move.",
    "adjustments": "Movements of Movement Type adjustment.",
    "new_items": (
        "Items whose first Movement is less than the New Cut-off (91 days by default) before "
        "the latest Movement date."
    ),
    "obsolete_items": (
        "Items with no pick in the last Obsolete Cut-off days (365 by default) and whose first "
        "Movement is at least that long before the latest Movement date."
    ),
}


@dataclass(frozen=True)
class DataIssues:
    returns: int
    negative_quantities: int
    outliers: int
    internal_moves: int
    adjustments: int
    new_items: int
    obsolete_items: int

    def profile(self) -> dict[str, Any]:
        """Each data issue with its count and what it counts."""
        return {
            name: {"count": count, "description": DESCRIPTIONS[name]}
            for name, count in asdict(self).items()
        }


def _types(demand: list[str]) -> str:
    """`demand` Movement Types as a SQL list of literals."""
    return "[" + ", ".join(sql.literal(type_) for type_ in demand) + "]::VARCHAR[]"


def is_demand(demand: list[str]) -> str:
    """A SQL condition: the Movement counts as demand."""
    return f"list_contains({_types(demand)}, movement_type)"


def outlier_cap(table: str, demand: list[str], multiple: Decimal) -> str:
    """A query giving each Item's outlier Cut-off in `table`: `multiple` times the median
    quantity of its picks above zero. A pick above it is an outlier."""
    return (
        f"SELECT client, item_code, CAST({sql.number(multiple)} * median(quantity) "
        "AS DECIMAL(38, 6)) AS cap "
        f"FROM {table} WHERE {is_demand(demand)} AND quantity > 0 GROUP BY ALL"
    )


ITEM = ("client", "item_code")


def lifecycle_classes(
    table: str, demand: list[str], new_days: int, obsolete_days: int,
    keys: tuple[str, ...] = ITEM,
) -> str:
    """A query giving each Item in `table` with a Lifecycle Class, and the class; or, with
    other `keys` than the Item's, each thing they identify, such as a Stocking Point (an
    Item at a Site), judged from its own Movements.

    An Item is New when its first Movement, of any Movement Type, is fewer than `new_days`
    days before the latest Movement date; this tells only when the data begin at least
    `new_days` days before it, since otherwise every Item's first Movement is recent. An
    Item is Obsolete when its first Movement is at least `obsolete_days` days before the
    latest Movement date and it has no pick (Movement that counts as demand) in those
    days. New is assigned first. The latest Movement date, and when the data begin, are
    those of all of `table`."""
    columns = ", ".join(keys)
    known = " AND ".join(f"{key} IS NOT NULL" for key in keys)
    return (
        "WITH span AS (SELECT min(date) AS first_day, max(date) AS last_day "
        f"FROM {table}), "
        f"items AS (SELECT {columns}, min(date) AS first_movement, "
        f"max(date) FILTER ({is_demand(demand)}) AS last_pick FROM {table} "
        f"WHERE {known} AND date IS NOT NULL GROUP BY ALL) "
        f"SELECT {columns}, CASE "
        f"WHEN last_day - first_day >= {new_days} AND last_day - first_movement < {new_days} "
        f"THEN '{NEW}' "
        f"WHEN last_day - first_movement >= {obsolete_days} AND (last_pick IS NULL "
        f"OR last_day - last_pick >= {obsolete_days}) THEN '{OBSOLETE}' "
        "END AS lifecycle_class FROM items, span WHERE lifecycle_class IS NOT NULL"
    )


def detect(
    con: duckdb.DuckDBPyConnection,
    demand: list[str],
    multiple: Decimal,
    new_days: int,
    obsolete_days: int,
) -> DataIssues:
    """Count the data issues in the canonical `movements` on `con`, as they are before any
    Data Treatment, with `demand` as the Movement Types that count as demand."""
    row = con.execute(
        "SELECT count(*) FILTER (movement_type = 'return'), "
        f"count(*) FILTER ({is_demand(demand)} AND quantity < 0), "
        "count(*) FILTER (movement_type = 'internal_move'), "
        "count(*) FILTER (movement_type = 'adjustment') FROM movements"
    ).fetchall()[0]
    (outliers,) = con.execute(
        f"WITH caps AS ({outlier_cap('movements', demand, multiple)}) "
        "SELECT count(*) FROM movements JOIN caps USING (client, item_code) "
        f"WHERE {is_demand(demand)} AND quantity > cap"
    ).fetchall()[0]
    classes = dict(con.execute(
        "SELECT lifecycle_class, count(*) FROM "
        f"({lifecycle_classes('movements', demand, new_days, obsolete_days)}) GROUP BY ALL"
    ).fetchall())
    return DataIssues(
        returns=int(row[0]),
        negative_quantities=int(row[1]),
        outliers=int(outliers),
        internal_moves=int(row[2]),
        adjustments=int(row[3]),
        new_items=int(classes.get(NEW, 0)),
        obsolete_items=int(classes.get(OBSOLETE, 0)),
    )
