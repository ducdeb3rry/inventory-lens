"""Data Treatments and Lifecycle Classes: what the Segmentation Plan may say about them,
and the one step that applies them ahead of every Segmentation Method.

The step works on the canonical views that `canonical.load` created. `apply` replaces
the `movements` view by the Movements as the plan's Data Treatments leave them, and
assigns each Item its Lifecycle Class; `keep_out` then sets the `movements` and
`item_master` views a method classes from, leaving out the Items with a Lifecycle Class
when the plan keeps them out of that method. Methods read those views as before and need
no change.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

import duckdb

from inventory_lens.data_issues import is_demand, lifecycle_classes, outlier_cap
from inventory_lens.methods import REGISTRY, Accepts, one_of, shown

EXCLUDED, COUNTED = "excluded", "counted_as_demand"
NETTED, ABSOLUTE = "netted", "absolute"
CAPPED, KEPT = "capped", "kept"

# The Data Treatments of the Movement Types that are not demand unless the plan says so,
# with their Movement Type. Their treatment and demand.movement_types always agree.
MOVEMENT_TYPE_TREATMENTS = {
    "returns": "return", "internal_moves": "internal_move", "adjustments": "adjustment",
}


def _multiple(value: Any) -> str | None:
    """The outlier Cut-off is a number of times the median, above 1."""
    if (
        isinstance(value, (int, float)) and not isinstance(value, bool)
        and math.isfinite(value) and value > 1
    ):
        return None
    return f"{shown(value)} must be a number above 1, such as 10 (times the median)."


def _whole_days(value: Any) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return None
    return f"{shown(value)} must be a whole number of days, at least 1."


def _methods(value: Any) -> str | None:
    """A list of distinct Segmentation Methods, possibly empty."""
    if not isinstance(value, list):
        return f"{shown(value)} must be a list of Segmentation Methods, such as [ABC]."
    for name in value:
        if name not in REGISTRY:
            return (
                f"{shown(name)} is not a Segmentation Method. Methods: {', '.join(REGISTRY)}."
            )
    if len(set(value)) < len(value):
        return "names a Segmentation Method more than once."
    return None


# Each Data Treatment in plan order, one for each kind of data issue Profiling detects,
# with the values it accepts. Plan keys are the Defaults keys.
DATA_TREATMENTS: dict[str, Accepts] = {
    "returns": one_of(EXCLUDED, COUNTED),
    "negative_quantities": one_of(NETTED, EXCLUDED, ABSOLUTE),
    "outliers": one_of(CAPPED, KEPT, EXCLUDED),
    "outliers.median_multiple": _multiple,
    "internal_moves": one_of(EXCLUDED, COUNTED),
    "adjustments": one_of(EXCLUDED, COUNTED),
}

# The Lifecycle Class choices in plan order: the Cut-offs, and the methods that Items with
# a Lifecycle Class are kept out of.
LIFECYCLE_CLASSES: dict[str, Accepts] = {
    "lifecycle.new_days": _whole_days,
    "lifecycle.obsolete_days": _whole_days,
    "lifecycle.kept_out_of": _methods,
}


def apply(con: duckdb.DuckDBPyConnection, parameters: dict[str, Any]) -> None:
    """Apply the Data Treatments in `parameters` (a plan's values, see
    `plans.parameters`) to the canonical `movements` on `con`, and assign Lifecycle
    Classes to the treated Movements' Items in the table `lifecycle_classes`.

    Movement Types count as demand as demand.movement_types says, which the Data
    Treatments of returns, internal moves and adjustments agree with. Of the Movements
    that count as demand, a negative quantity is netted (kept as it is), excluded, or
    taken as its absolute value; then a quantity above the Item's outlier Cut-off (the
    median multiple times the median of its picks above zero) is capped at that Cut-off,
    kept, or excluded."""
    demand = list(parameters["demand.movement_types"])
    picked = is_demand(demand)
    negative = parameters["negative_quantities"]
    quantity = "-quantity" if negative == ABSOLUTE else "quantity"
    con.execute("ALTER VIEW movements RENAME TO canonical_movements")
    # Every column of the canonical Movements is carried through; only the quantity, or
    # whether the Movement is kept at all, is treated.
    con.execute(
        "CREATE TEMP TABLE signed_movements AS SELECT * REPLACE ("
        f"CASE WHEN {picked} AND quantity < 0 THEN {quantity} ELSE quantity END AS quantity) "
        "FROM canonical_movements"
        + (f" WHERE NOT coalesce({picked} AND quantity < 0, false)" if negative == EXCLUDED else "")
    )
    outliers = parameters["outliers"]
    multiple = Decimal(str(parameters["outliers.median_multiple"]))
    outlier = f"coalesce({picked} AND quantity > cap, false)"
    con.execute(
        f"CREATE TEMP TABLE treated_movements AS WITH caps AS "
        f"({outlier_cap('signed_movements', demand, multiple)}) "
        "SELECT signed_movements.* REPLACE ("
        + (f"CASE WHEN {outlier} THEN cap ELSE quantity END" if outliers == CAPPED else "quantity")
        + " AS quantity) FROM signed_movements LEFT JOIN caps USING (client, item_code)"
        + (f" WHERE NOT {outlier}" if outliers == EXCLUDED else "")
    )
    con.execute("CREATE TEMP VIEW movements AS SELECT * FROM treated_movements")
    if _has_view(con, "item_master"):
        con.execute("ALTER VIEW item_master RENAME TO canonical_item_master")
        con.execute("CREATE TEMP VIEW item_master AS SELECT * FROM canonical_item_master")
    con.execute(
        "CREATE TEMP TABLE lifecycle_classes AS " + lifecycle_classes(
            "treated_movements", demand, int(parameters["lifecycle.new_days"]),
            int(parameters["lifecycle.obsolete_days"]),
        )
    )


_UNCLASSED = (
    "NOT EXISTS (SELECT 1 FROM lifecycle_classes AS l "
    "WHERE l.client = m.client AND l.item_code = m.item_code)"
)


def _has_view(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    (found,) = con.execute(
        "SELECT count(*) FROM duckdb_views() WHERE temporary AND view_name = ?", [name]
    ).fetchall()[0]
    return bool(found)


def keep_out(
    con: duckdb.DuckDBPyConnection, parameters: dict[str, Any], method: str | None
) -> None:
    """Set the `movements` and `item_master` views on `con`, after `apply`, for `method`:
    without the Items that have a Lifecycle Class if the plan keeps them out of it, else
    (and for no method, None) with every Item. It may be called again for each method."""
    out = method is not None and method in parameters["lifecycle.kept_out_of"]
    where = f" WHERE {_UNCLASSED}" if out else ""
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW movements AS SELECT * FROM treated_movements AS m{where}"
    )
    if _has_view(con, "canonical_item_master"):
        con.execute(
            "CREATE OR REPLACE TEMP VIEW item_master AS "
            f"SELECT * FROM canonical_item_master AS m{where}"
        )


def lifecycle(con: duckdb.DuckDBPyConnection) -> dict[tuple[str, str], str]:
    """Each Item with a Lifecycle Class, after `apply`, with its class."""
    return {
        (str(client), str(item_code)): str(class_)
        for client, item_code, class_ in con.execute(
            "SELECT client, item_code, lifecycle_class FROM lifecycle_classes"
        ).fetchall()
    }
