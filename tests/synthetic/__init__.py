"""Synthetic Organizations: seeded, deterministic Data Sources with known characteristics.

Each organization is generated from a seed so the same seed always gives byte-identical
files. Later organizations add their expected Feasibility Verdicts and Segmentation Plan.
"""

from __future__ import annotations

import csv
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb


@dataclass(frozen=True)
class SyntheticOrganization:
    name: str
    description: str
    data_sources: dict[str, Path]


def generate(name: str, directory: Path, *, seed: int) -> SyntheticOrganization:
    """Write the named Synthetic Organization's Data Sources into `directory`."""
    try:
        builder = ORGANIZATIONS[name]
    except KeyError:
        raise ValueError(f"Unknown Synthetic Organization {name!r}; known: {sorted(ORGANIZATIONS)}")
    directory.mkdir(parents=True, exist_ok=True)
    return builder(directory, random.Random(seed))


# --- clean baseline 3PL -------------------------------------------------------------

CLIENTS = {"ACME": "ACM", "BOREAL": "BOR", "CASCADE": "CAS"}
ITEMS_PER_CLIENT = 40
HITS = 5400  # order lines picked
RECEIPTS = 600
FIRST_DAY, LAST_DAY = date(2025, 1, 1), date(2025, 12, 31)

_CATEGORIES = ["Apparel", "Electronics", "Home", "Personal Care", "Grocery", "Toys"]
_ADJECTIVES = ["Compact", "Deluxe", "Classic", "Organic", "Portable", "Heavy-duty", "Mini"]
_NOUNS = ["Kettle", "Jacket", "Charger", "Shampoo", "Blender", "Notebook", "Lamp", "Puzzle"]

# movement_date, client, item_code, movement_type, quantity, order_ref, order_line
_Movement = tuple[date, str, str, str, int, str, int]


def _clean_baseline_3pl(directory: Path, rng: random.Random) -> SyntheticOrganization:
    items_by_client: dict[str, list[str]] = {}
    popularity: dict[str, float] = {}
    item_rows: list[list[object]] = []
    for client, prefix in CLIENTS.items():
        codes = [f"{prefix}-{number:04d}" for number in range(1, ITEMS_PER_CLIENT + 1)]
        items_by_client[client] = codes
        for code in codes:
            popularity[code] = rng.paretovariate(1.2)  # a few Items dominate the Hits
            item_rows.append([
                client,
                code,
                f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}",
                rng.choice(_CATEGORIES),
                f"{rng.uniform(0.5, 250):.2f}",
            ])

    days = (LAST_DAY - FIRST_DAY).days
    movements: list[_Movement] = []
    hits = order_number = 0
    while hits < HITS:
        order_number += 1
        client = rng.choice(list(CLIENTS))
        # The first two orders pin the history to the full calendar year.
        offset = {1: 0, 2: days}.get(order_number, rng.randint(0, days))
        day = FIRST_DAY + timedelta(days=offset)
        codes = items_by_client[client]
        weights = [popularity[code] for code in codes]
        lines = min(rng.randint(1, 4), HITS - hits)
        chosen: list[str] = []
        while len(chosen) < lines:
            candidate = rng.choices(codes, weights)[0]
            if candidate not in chosen:
                chosen.append(candidate)
        for line, code in enumerate(chosen, start=1):
            movements.append(
                (day, client, code, "PICK", rng.randint(1, 24), f"SO-{order_number:06d}", line)
            )
        hits += lines
    all_items = [(client, code) for client, codes in items_by_client.items() for code in codes]
    for number in range(1, RECEIPTS + 1):
        client, code = rng.choice(all_items)
        day = FIRST_DAY + timedelta(days=rng.randint(0, days))
        movements.append((day, client, code, "RCV", rng.randint(2, 40) * 12, f"PO-{number:06d}", 1))
    movements.sort(key=lambda row: (row[0], row[1], row[5], row[6]))

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category", "unit_cost"], item_rows)
    movement_file = directory / "movements.csv"
    _write(
        movement_file,
        ["movement_date", "client", "item_code", "movement_type", "quantity", "order_ref",
         "order_line"],
        [[row[0].isoformat(), *row[1:]] for row in movements],
    )
    return SyntheticOrganization(
        name="clean-baseline-3pl",
        description=(
            "A tidy 3PL export: 3 Clients with separate item code spaces, 40 Items each, "
            "5,400 Hits and 600 receipts over calendar 2025, with order references and "
            "unit costs and no missing values."
        ),
        data_sources={"item_master": item_master, "movements": movement_file},
    )


def _write(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


# --- above the supported scale --------------------------------------------------------

LARGE_ITEMS = 60_000  # above the supported scale of about 50,000 Items
LARGE_MOVEMENTS = 10_500_000  # above the supported scale of about 10,000,000 Movements


def _above_supported_scale(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # Python cannot write ten million rows quickly, so DuckDB generates the Movements from
    # arithmetic on the row number, offset by values drawn from the seed. One thread keeps
    # the Parquet file byte-identical between runs.
    item_offset, day_offset, quantity_offset = (rng.randrange(1_000_000) for _ in range(3))
    clients = ["NORTHWIND", "SOUTHGATE"]
    item_master = directory / "item_master.csv"
    _write(
        item_master,
        ["client", "item_code", "description", "category"],
        [
            [clients[number % 2], f"IT-{number:05d}",
             f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
            for number in range(LARGE_ITEMS)
        ],
    )
    movements = directory / "movements.parquet"
    item = f"(i * 104729 + {item_offset}) % {LARGE_ITEMS}"
    with duckdb.connect() as con:
        con.execute("SET threads = 1")
        con.execute(f"""
            COPY (
                SELECT
                    DATE '2024-01-01' + CAST((i * 7919 + {day_offset}) % 731 AS INTEGER)
                        AS movement_date,
                    CASE WHEN {item} % 2 = 0 THEN '{clients[0]}' ELSE '{clients[1]}' END
                        AS client,
                    'IT-' || lpad(CAST({item} AS VARCHAR), 5, '0') AS item_code,
                    CASE WHEN i % 17 = 0 THEN 'RCV' ELSE 'PICK' END AS movement_type,
                    CAST(1 + (i * 31 + {quantity_offset}) % 24 AS BIGINT) AS quantity,
                    'SO-' || CAST(i // 3 AS VARCHAR) AS order_ref,
                    CAST(1 + i % 3 AS BIGINT) AS order_line
                FROM range({LARGE_MOVEMENTS}) AS rows(i)
                ORDER BY i
            ) TO '{movements}' (FORMAT parquet)
        """)
    return SyntheticOrganization(
        name="above-supported-scale",
        description=(
            f"A 3PL export larger than Inventory Lens supports: {LARGE_ITEMS:,} Items for 2 "
            f"Clients in a CSV Item Master, and {LARGE_MOVEMENTS:,} Movements over 2024 and "
            "2025 in Parquet."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


ORGANIZATIONS: dict[str, Callable[[Path, random.Random], SyntheticOrganization]] = {
    "clean-baseline-3pl": _clean_baseline_3pl,
    "above-supported-scale": _above_supported_scale,
}
