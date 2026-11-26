"""Synthetic Organizations: seeded, deterministic Data Sources with known characteristics.

Each organization is generated from a seed so the same seed always gives byte-identical
files. Later organizations add their expected Feasibility Verdicts and Segmentation Plan.
"""

from __future__ import annotations

import csv
import random
from collections.abc import Callable, Sequence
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
    return _tidy_3pl(
        directory, rng, ITEMS_PER_CLIENT, HITS, RECEIPTS, FIRST_DAY, LAST_DAY,
        name="clean-baseline-3pl",
        description=(
            "A tidy 3PL export: 3 Clients with separate item code spaces, 40 Items each, "
            "5,400 Hits and 600 receipts over calendar 2025, with order references and "
            "unit costs and no missing values."
        ),
    )


# --- short history ------------------------------------------------------------------

SHORT_FIRST_DAY, SHORT_LAST_DAY = date(2025, 8, 1), date(2025, 12, 31)  # 153 days


def _short_history(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # Persona: the Analyst believes the WMS export holds three years of history.
    return _tidy_3pl(
        directory, rng, 20, 1500, 150, SHORT_FIRST_DAY, SHORT_LAST_DAY,
        name="short-history",
        description=(
            "A tidy 3PL export holding only five months of history: 3 Clients with 20 "
            "Items each, 1,500 Hits and 150 receipts from 2025-08-01 to 2025-12-31 "
            "(153 days), against an Analyst who states three years."
        ),
    )


def _tidy_3pl(
    directory: Path,
    rng: random.Random,
    items_per_client: int,
    total_hits: int,
    receipts: int,
    first_day: date,
    last_day: date,
    *,
    name: str,
    description: str,
    clients: dict[str, str] = CLIENTS,
) -> SyntheticOrganization:
    items = _TidyItems.drawn(rng, clients, items_per_client)
    return _tidy_files(directory, rng, items, total_hits, receipts, first_day, last_day,
                       name=name, description=description)


@dataclass
class _TidyItems:
    """A tidy Item Master as drawn: each Client's item codes, how popular each Item is, and
    its row (client, item_code, description, category, unit_cost)."""

    clients: dict[str, str]  # Client -> item code prefix
    by_client: dict[str, list[str]]
    popularity: dict[str, float]
    rows: list[list[object]]

    @classmethod
    def drawn(cls, rng: random.Random, clients: dict[str, str], per_client: int) -> _TidyItems:
        items = cls(clients, {client: [] for client in clients}, {}, [])
        for client in clients:
            items.add(rng, client, range(1, per_client + 1))
        return items

    def add(self, rng: random.Random, client: str, numbers: range) -> None:
        for number in numbers:
            code = f"{self.clients[client]}-{number:04d}"
            self.by_client[client].append(code)
            self.popularity[code] = rng.paretovariate(1.2)  # a few Items dominate the Hits
            self.rows.append([
                client,
                code,
                f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}",
                rng.choice(_CATEGORIES),
                f"{rng.uniform(0.5, 250):.2f}",
            ])


def _tidy_files(
    directory: Path,
    rng: random.Random,
    items: _TidyItems,
    total_hits: int,
    receipts: int,
    first_day: date,
    last_day: date,
    *,
    name: str,
    description: str,
) -> SyntheticOrganization:
    items_by_client, popularity, item_rows = items.by_client, items.popularity, items.rows
    clients = items.clients
    days = (last_day - first_day).days
    movements: list[_Movement] = []
    hits = order_number = 0
    while hits < total_hits:
        order_number += 1
        client = rng.choice(list(clients))
        # The first two orders pin the history to the first and last day.
        offset = {1: 0, 2: days}.get(order_number, rng.randint(0, days))
        day = first_day + timedelta(days=offset)
        codes = items_by_client[client]
        weights = [popularity[code] for code in codes]
        lines = min(rng.randint(1, 4), total_hits - hits)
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
    for number in range(1, receipts + 1):
        client, code = rng.choice(all_items)
        day = first_day + timedelta(days=rng.randint(0, days))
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
        name=name,
        description=description,
        data_sources={"item_master": item_master, "movements": movement_file},
    )


def _write(path: Path, header: list[str], rows: Sequence[Sequence[object]]) -> None:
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


# --- Vietnamese headers ---------------------------------------------------------------

# Spec: 2 Clients x 25 Items. 1,400 Movements over 2025 with dd/mm/yyyy dates, of which 7
# have the date "chưa rõ" (unknown). Movement codes and their counts:
VIETNAMESE_CODES = {"XUAT": 1200, "NHAP": 150, "CHUYEN": 40, "DIEUCHINH": 6, "TRAHANG": 4}
VIETNAMESE_BAD_DATES = 7
# Two item codes that the Item Master does not have, with their number of Movements.
VIETNAMESE_UNKNOWN_ITEMS = {("ANPHAT", "AP-901"): 8, ("BINHMINH", "BM-901"): 6}


def _vietnamese_headers(directory: Path, rng: random.Random) -> SyntheticOrganization:
    clients = {"ANPHAT": "AP", "BINHMINH": "BM"}
    items = [(client, f"{prefix}-{n:03d}") for client, prefix in clients.items() for n in range(1, 26)]
    item_rows = [
        [client, code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}",
         rng.choice(_CATEGORIES), rng.choice(["Cái", "Thùng", "Hộp"]), f"{rng.uniform(5, 900):.2f}"]
        for client, code in items
    ]
    codes = [code for code, count in VIETNAMESE_CODES.items() for _ in range(count)]
    known_rows = len(codes) - sum(VIETNAMESE_UNKNOWN_ITEMS.values())
    # Every Item moves at least once; the rest are drawn at random.
    references = items + [rng.choice(items) for _ in range(known_rows - len(items))]
    references += [item for item, count in VIETNAMESE_UNKNOWN_ITEMS.items() for _ in range(count)]
    rng.shuffle(codes)
    days = (LAST_DAY - FIRST_DAY).days
    rows: list[list[object]] = []
    for number, ((client, code), movement_code) in enumerate(zip(references, codes), start=1):
        day = FIRST_DAY + timedelta(days=rng.randint(0, days))
        rows.append([day.strftime("%d/%m/%Y"), client, code, movement_code,
                     rng.randint(1, 48), f"DH-{number:05d}", 1])
    rng.shuffle(rows)
    for row in rows[:VIETNAMESE_BAD_DATES]:
        row[0] = "chưa rõ"
    rows.sort(key=lambda row: str(row[5]))  # spread the unreadable dates through the file

    item_master = directory / "danh_muc_hang.csv"
    _write(item_master, ["Chủ hàng", "Mã hàng", "Tên hàng", "Nhóm hàng", "Đơn vị tính", "Đơn giá"],
           item_rows)
    movements = directory / "giao_dich_kho.csv"
    _write(movements, ["Ngày chứng từ", "Chủ hàng", "Mã hàng", "Loại giao dịch", "Số lượng",
                       "Số đơn hàng", "Dòng"], rows)
    return SyntheticOrganization(
        name="vietnamese-headers",
        description=(
            "A Vietnamese WMS export: 2 Clients x 25 Items, 1,400 Movements in 2025 with "
            "dd/mm/yyyy dates (7 unreadable) and Vietnamese movement codes, 14 of them for "
            "2 item codes missing from the Item Master."
        ),
        data_sources={"danh_muc_hang": item_master, "giao_dich_kho": movements},
    )


# --- several Clients sharing item codes ------------------------------------------------

# Spec: ACME stocks SKU-0001..0030, BOREAL SKU-0021..0040, CASCADE SKU-0026..0035. That is
# 60 Items but only 40 item codes, 15 of which (SKU-0021..0035) belong to more than one
# Client. 2,000 Movements, 5 of which are BOREAL picks of SKU-0005, a code only ACME stocks.
SHARED_CODE_RANGES = {"ACME": (1, 30), "BOREAL": (21, 40), "CASCADE": (26, 35)}
SHARED_MOVEMENTS = 2000
SHARED_MISMATCHED = 5


def _shared_item_codes(directory: Path, rng: random.Random) -> SyntheticOrganization:
    items = [
        (client, f"SKU-{n:04d}")
        for client, (first, last) in SHARED_CODE_RANGES.items()
        for n in range(first, last + 1)
    ]
    item_rows = [
        [client, code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
        for client, code in items
    ]
    known = SHARED_MOVEMENTS - SHARED_MISMATCHED
    references = items + [rng.choice(items) for _ in range(known - len(items))]
    references += [("BOREAL", "SKU-0005")] * SHARED_MISMATCHED
    days = (LAST_DAY - FIRST_DAY).days
    rows: list[list[object]] = []
    for number, (client, code) in enumerate(references, start=1):
        receipt = rng.random() < 0.1 and number <= known
        day = FIRST_DAY + timedelta(days=rng.randint(0, days))
        rows.append([day.isoformat(), client, code, "RECEIVE" if receipt else "PICK",
                     rng.randint(1, 30), f"ORD{number:06d}", 1])
    rows.sort(key=lambda row: (str(row[0]), str(row[5])))

    item_master = directory / "sku_list.csv"
    _write(item_master, ["Customer", "SKU", "Description", "Category"], item_rows)
    movements = directory / "transactions.csv"
    _write(movements, ["Date", "Customer", "SKU", "Type", "Qty", "Order No", "Line"], rows)
    return SyntheticOrganization(
        name="shared-item-codes",
        description=(
            "3 Clients whose item codes overlap: 60 Items under 40 item codes, 15 codes "
            "shared, and 2,000 Movements of which 5 name a Client that does not stock the code."
        ),
        data_sources={"sku_list": item_master, "transactions": movements},
    )


# --- messy data -----------------------------------------------------------------------

# Spec: 2 Clients x 15 Items, Movements from 2024-01-01 to 2025-12-31 (731 days) with the
# codes PICK, RCV, MOVE, ADJ and RET. Each kind of data issue, with its count:
MESSY_RETURNS = 60  # RET, positive quantities
MESSY_INTERNAL_MOVES = 150  # MOVE, one of them for each Obsolete Item
MESSY_ADJUSTMENTS = 40  # ADJ, half of them negative (not picks, so not negative quantities)
MESSY_NEGATIVE_PICKS = 12  # PICK reversals of -1 to -3, on Steady Items
MESSY_OUTLIERS = 6  # PICK of 400 to 600, on Steady Items whose picks are otherwise 2 to 12
MESSY_PICKS = 3000  # ordinary picks of 2 to 12 units on Steady Items, so never outliers
MESSY_RECEIPTS = 200  # RCV on Steady Items, besides each New and Obsolete Item's receipt
# Items with a Lifecycle Class under the Defaults (New: first Movement less than 91 days
# before 2025-12-31; Obsolete: first Movement and last pick at least 365 days before it).
MESSY_NEW = {("DELTA", "DEL-0014"), ("DELTA", "DEL-0015"), ("EMBER", "EMB-0015")}
MESSY_OBSOLETE = {("DELTA", "DEL-0013"), ("EMBER", "EMB-0014")}
MESSY_FIRST_DAY, MESSY_LAST_DAY = date(2024, 1, 1), date(2025, 12, 31)


def _messy_data(directory: Path, rng: random.Random) -> SyntheticOrganization:
    clients = {"DELTA": "DEL", "EMBER": "EMB"}
    items = [(client, f"{prefix}-{n:04d}") for client, prefix in clients.items() for n in range(1, 16)]
    steady = [item for item in items if item not in MESSY_NEW | MESSY_OBSOLETE]
    weights = [rng.paretovariate(1.2) for _ in steady]
    item_rows = [
        [client, code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
        for client, code in items
    ]
    days = (MESSY_LAST_DAY - MESSY_FIRST_DAY).days

    def anyday() -> date:
        return MESSY_FIRST_DAY + timedelta(days=rng.randint(0, days))

    def steady_item() -> tuple[str, str]:
        return rng.choices(steady, weights)[0]

    # date, client, item_code, code, quantity
    rows: list[tuple[date, str, str, str, int]] = []
    # Every Steady Item is received in January 2024 and picked in December 2025, so it is
    # neither New nor Obsolete; the first two other picks pin the history to its first and
    # last day.
    for number in range(MESSY_RECEIPTS):
        if number < len(steady):
            day, item = MESSY_FIRST_DAY + timedelta(days=rng.randint(0, 30)), steady[number]
        else:
            day, item = anyday(), steady_item()
        rows.append((day, *item, "RCV", rng.randint(2, 40) * 12))
    for number in range(MESSY_PICKS):
        if number < len(steady):
            day, item = date(2025, 12, 1) + timedelta(days=rng.randint(0, 30)), steady[number]
        else:
            day = {len(steady): MESSY_FIRST_DAY, len(steady) + 1: MESSY_LAST_DAY}.get(number) or anyday()
            item = steady_item()
        rows.append((day, *item, "PICK", rng.randint(2, 12)))
    for _ in range(MESSY_NEGATIVE_PICKS):
        rows.append((anyday(), *steady_item(), "PICK", -rng.randint(1, 3)))
    # One outlier each on the most picked Steady Items, whose many ordinary picks keep the
    # median quantity between 2 and 12.
    busiest = sorted(steady, key=lambda item: -weights[steady.index(item)])
    for item in busiest[:MESSY_OUTLIERS]:
        rows.append((anyday(), *item, "PICK", rng.randint(400, 600)))
    for _ in range(MESSY_INTERNAL_MOVES - len(MESSY_OBSOLETE)):
        rows.append((anyday(), *steady_item(), "MOVE", rng.randint(1, 48)))
    for number in range(MESSY_ADJUSTMENTS):
        sign = -1 if number % 2 else 1
        rows.append((anyday(), *steady_item(), "ADJ", sign * rng.randint(1, 6)))
    for _ in range(MESSY_RETURNS):
        rows.append((anyday(), *steady_item(), "RET", rng.randint(1, 6)))
    # New Items: received from 2025-10-02 (90 days before the end), then picked.
    for client, code in sorted(MESSY_NEW):
        received = date(2025, 10, 2) + timedelta(days=rng.randint(0, 20))
        rows.append((received, client, code, "RCV", 240))
        for _ in range(rng.randint(8, 15)):
            rows.append((received + timedelta(days=rng.randint(1, 60)), client, code, "PICK",
                         rng.randint(2, 12)))
    # Obsolete Items: received in January 2024, picked until mid-2024 at the latest, and
    # only moved inside the warehouse since.
    for client, code in sorted(MESSY_OBSOLETE):
        rows.append((date(2024, 1, 2), client, code, "RCV", 120))
        for _ in range(rng.randint(10, 20)):
            rows.append((date(2024, 1, 3) + timedelta(days=rng.randint(0, 170)), client, code,
                         "PICK", rng.randint(2, 12)))
        rows.append((date(2025, 3, 1), client, code, "MOVE", 24))
    rows.sort(key=lambda row: (row[0], row[1], row[2], row[3]))

    item_master = directory / "items.csv"
    _write(item_master, ["client", "item_code", "description", "category"], item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["date", "client", "item_code", "code", "qty"],
           [[row[0].isoformat(), *row[1:]] for row in rows])
    return SyntheticOrganization(
        name="messy-data",
        description=(
            "A 3PL export with every kind of data issue: 2 Clients x 15 Items over 2024 and "
            f"2025, with {MESSY_RETURNS} returns, {MESSY_INTERNAL_MOVES} internal moves, "
            f"{MESSY_ADJUSTMENTS} adjustments, {MESSY_NEGATIVE_PICKS} picks with a negative "
            f"quantity and {MESSY_OUTLIERS} outlier picks mixed in with the picks, plus "
            f"{len(MESSY_NEW)} New and {len(MESSY_OBSOLETE)} Obsolete Items."
        ),
        data_sources={"items": item_master, "movements": movements},
    )


# --- small, with classes worked out by hand ----------------------------------------------

# One Client, ACME, and 7 Items. Every pick falls on the last day of a week counted back
# from the latest Movement, 2025-12-30: week w (w = 0 for the latest) ends on 2025-12-30
# minus 7w days. A receipt of each Item on 2025-01-01 makes the history 364 days, exactly
# the 52-week Look-back Window, so XYZ sees 52 whole weeks and FSN the latest 26.
HAND_LAST_DAY = date(2025, 12, 30)
HAND_FIRST_DAY = HAND_LAST_DAY - timedelta(days=363)
# Units picked in week w, for each Item.
HAND_WEEKLY_PICKS: dict[str, Callable[[int], int]] = {
    "STEADY": lambda w: 30,  # every week
    "LUMPY": lambda w: 300 if w % 13 == 0 else 0,  # weeks 0, 13, 26 and 39
    "FORTNIGHTLY": lambda w: 20 if w % 2 == 0 else 0,  # every other week
    "ALTERNATING": lambda w: 9 if w % 2 == 0 else 3,  # 9, 3, 9, 3, ...
    "DORMANT": lambda w: 50 if w in (30, 40) else 0,  # nothing in the last 26 weeks
    "ONE-OFF": lambda w: 10 if w == 3 else 0,
    "NEVER": lambda w: 0,  # in the Item Master, never picked
}


def _small_hand_checked(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # The seed only draws descriptions, order references and receipt quantities, none of
    # which change any class.
    item_rows = [
        ["ACME", code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
        for code in HAND_WEEKLY_PICKS
    ]
    first_order = rng.randrange(100_000)
    rows: list[list[object]] = []
    for code in HAND_WEEKLY_PICKS:
        rows.append([HAND_FIRST_DAY.isoformat(), "ACME", code, "RCV", rng.randint(1, 50) * 12, ""])
    for week in range(52):
        day = HAND_LAST_DAY - timedelta(days=7 * week)
        for code, picks in HAND_WEEKLY_PICKS.items():
            if picks(week):
                rows.append([day.isoformat(), "ACME", code, "PICK", picks(week), ""])
    rows.sort(key=lambda row: (str(row[0]), str(row[2])))
    for number, row in enumerate(rows, start=first_order):
        row[5] = f"SO-{number:06d}"

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category"], item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["movement_date", "client", "item_code", "movement_type", "quantity",
                       "order_ref"], rows)
    return SyntheticOrganization(
        name="small-hand-checked",
        description=(
            "One Client with 7 Items whose weekly picks over the 52 weeks to 2025-12-30 are "
            "chosen so that their ABC, XYZ, FSN and ABC-XYZ classes can be worked out by "
            "hand: steady, lumpy, fortnightly, alternating, dormant, one-off and never picked."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


# --- several sites and Clients, with classes worked out by hand at every level ------------

# Two Clients and two sites, SGN and HAN, over the same 52 weeks to 2025-12-30 as the
# small-hand-checked organization: week w (w = 0 for the latest) ends on 2025-12-30 minus
# 7w days, and every pick falls on that day. Units picked in week w, for each Item at each
# site; None is a pick whose Movement names no site (nor bin).
MULTI_SITE_WEEKLY_PICKS: dict[tuple[str, str], dict[str | None, Callable[[int], int]]] = {
    ("ACME", "A-FAST"): {
        "SGN": lambda w: 40,  # every week
        "HAN": lambda w: 10 if w <= 5 else 0,  # stocked at HAN only for the last 6 weeks
    },
    ("ACME", "A-MID"): {"SGN": lambda w: 20 if w % 2 == 0 else 0},  # every other week
    ("ACME", "A-LOOSE"): {None: lambda w: 50 if w == 30 else 0},  # once, at no site
    ("BOREAL", "B-BIG"): {"HAN": lambda w: 100},
    ("BOREAL", "B-SPLIT"): {  # 30 every week, from SGN in even weeks and HAN in odd ones
        "SGN": lambda w: 30 if w % 2 == 0 else 0,
        "HAN": lambda w: 30 if w % 2 == 1 else 0,
    },
    ("BOREAL", "B-MID"): {"HAN": lambda w: 12},
    ("BOREAL", "B-SMALL"): {"SGN": lambda w: 2},
    ("BOREAL", "B-NEVER"): {},  # in the Item Master, never moved
}
# One receipt, of B-BIG at HAN on the first day, makes the history 364 days: exactly the
# 52-week Look-back Window.
MULTI_SITE_RECEIPT = ("BOREAL", "B-BIG", "HAN")


def _multi_site(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # The seed only draws descriptions and bins, none of which change any class.
    item_rows = [
        [client, code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
        for client, code in MULTI_SITE_WEEKLY_PICKS
    ]

    def bin_at(site: str | None) -> str:
        # A bin inside the site, such as "A-03-2": a Location, never the site itself.
        if site is None:
            return ""
        return f"{rng.choice('ABCD')}-{rng.randint(1, 12):02d}-{rng.randint(1, 4)}"

    received = MULTI_SITE_RECEIPT
    rows: list[list[object]] = [
        [HAND_FIRST_DAY.isoformat(), *received, bin_at(received[2]), "RCV", 500],
    ]
    for week in range(52):
        day = HAND_LAST_DAY - timedelta(days=7 * week)
        for (client, code), sites in MULTI_SITE_WEEKLY_PICKS.items():
            for site, picks in sites.items():
                if picks(week):
                    rows.append([
                        day.isoformat(), client, code, site or "", bin_at(site), "PICK",
                        picks(week),
                    ])
    rows.sort(key=lambda row: (str(row[0]), str(row[1]), str(row[2]), str(row[3])))

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category"], item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["movement_date", "client", "item_code", "warehouse", "bin_location",
                       "movement_type", "quantity"], rows)
    return SyntheticOrganization(
        name="multi-site",
        description=(
            "Two Clients with 8 Items picked at two sites, SGN and HAN, over the 52 weeks to "
            "2025-12-30, with each Movement's site in a warehouse column and its bin in a "
            "bin_location column. The picks are chosen so that the classes at every "
            "Segmentation Level can be worked out by hand: one Item newly stocked at one "
            "site, one picked from both sites in turn, one picked at no named site, and one "
            "never moved."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


# --- no order references ------------------------------------------------------------------

# One Client, CASCADE, and 6 Items, with dimensions (cm) and unit prices in the Item Master
# but no order reference on any Movement. Every pick falls in the 52 weeks to 2025-12-30;
# a receipt of each Item on 2025-01-01 and of N1 on 2025-12-30 makes the history exactly
# that Look-back Window. Per Item: length, width, height, unit price (None when the Item
# Master leaves it blank) and the quantity of each of its pick Movements.
NO_REFS_LAST_DAY = date(2025, 12, 30)
NO_REFS_FIRST_DAY = NO_REFS_LAST_DAY - timedelta(days=363)
NO_REFS_ITEMS: dict[str, tuple[tuple[int, int, int] | None, str | None, list[int]]] = {
    "N1": ((10, 8, 5), "2.00", [10] * 20),  # Cube 400: 200 units, 80,000 cube, 400 value
    "N2": ((50, 40, 25), "12.00", [5] * 3),  # Cube 50,000: 15 units, 750,000 cube, 180 value
    "N3": ((10, 10, 5), "3.00", [10, 5, 5, 5, 5, 5, 5]),  # Cube 500: 40 units, 20,000, 120
    "N4": ((25, 10, 10), "5.00", [4] * 15),  # Cube 2,500: 60 units, 150,000 cube, 300 value
    "N5": ((100, 50, 50), "899.99", []),  # never picked
    "N6": (None, None, [4] * 5),  # no dimensions and no price: 20 units
}


def _no_order_references(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # Persona: the Analyst says "we always have order numbers"; the WMS export has none.
    # The seed only draws descriptions, categories, pick dates and receipt quantities, none
    # of which change any class.
    item_rows: list[list[object]] = []
    for code, (dimensions, price, _) in NO_REFS_ITEMS.items():
        item_rows.append([
            "CASCADE", code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}",
            rng.choice(_CATEGORIES), *(dimensions or ("", "", "")), price or "",
        ])
    rows: list[list[object]] = []
    for code in NO_REFS_ITEMS:
        rows.append([NO_REFS_FIRST_DAY.isoformat(), "CASCADE", code, "RCV", rng.randint(1, 50) * 12])
    rows.append([NO_REFS_LAST_DAY.isoformat(), "CASCADE", "N1", "RCV", rng.randint(1, 50) * 12])
    days = (NO_REFS_LAST_DAY - NO_REFS_FIRST_DAY).days
    for code, (_, _, quantities) in NO_REFS_ITEMS.items():
        for quantity in quantities:
            day = NO_REFS_FIRST_DAY + timedelta(days=rng.randint(1, days))
            rows.append([day.isoformat(), "CASCADE", code, "PICK", quantity])
    rows.sort(key=lambda row: (str(row[0]), str(row[2]), str(row[3]), str(row[4])))

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category", "length", "width",
                         "height", "unit_price"], item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["movement_date", "client", "item_code", "movement_type", "quantity"], rows)
    return SyntheticOrganization(
        name="no-order-references",
        description=(
            "One Client with 6 Items whose Movements carry no order reference, over the 52 "
            "weeks to 2025-12-30: 50 pick Movements, with dimensions and unit prices for 5 of "
            "the Items, chosen so that ABC by Hits, cube moved and value, and HML, can be "
            "worked out by hand."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


# --- no prices ----------------------------------------------------------------------------

# One Client, ACME, and 5 Items, with no unit price, unit cost or dimensions in the Item
# Master. Every pick carries an order reference and line. Per Item, its order lines, each
# as the quantities of the pick Movements that picked it. P1 is on two lines of one order;
# P4's one order line was picked in three Movements. History is the 52 weeks to 2025-12-30.
NO_PRICES_LAST_DAY = date(2025, 12, 30)
NO_PRICES_FIRST_DAY = NO_PRICES_LAST_DAY - timedelta(days=363)
NO_PRICES_ORDER_LINES: dict[str, list[list[int]]] = {
    "P1": [[50], [50]],  # 2 Hits, 100 units
    "P2": [[1]] * 12,  # 12 Hits, 12 units
    "P3": [[2]] * 5,  # 5 Hits, 10 units
    "P4": [[1, 1, 1]],  # 1 Hit, 3 pick Movements
    "P5": [],  # never picked
}


def _no_prices(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # Persona: the Analyst says "every Item has a price"; the Item Master has none.
    item_rows = [
        ["ACME", code, f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}", rng.choice(_CATEGORIES)]
        for code in NO_PRICES_ORDER_LINES
    ]
    order = rng.randrange(100_000)
    days = (NO_PRICES_LAST_DAY - NO_PRICES_FIRST_DAY).days
    rows: list[list[object]] = []
    for code in NO_PRICES_ORDER_LINES:
        rows.append([NO_PRICES_FIRST_DAY.isoformat(), "ACME", code, "RCV",
                     rng.randint(1, 50) * 12, f"PO-{order:06d}", 1])
        order += 1
    rows.append([NO_PRICES_LAST_DAY.isoformat(), "ACME", "P1", "RCV", 120, f"PO-{order:06d}", 1])
    order += 1
    for code, lines in NO_PRICES_ORDER_LINES.items():
        # P1's lines share one order; every other order line is an order of its own.
        shared = code == "P1"
        for number, picks in enumerate(lines, start=1):
            day = NO_PRICES_FIRST_DAY + timedelta(days=rng.randint(1, days))
            for quantity in picks:
                rows.append([day.isoformat(), "ACME", code, "PICK", quantity,
                             f"SO-{order:06d}", number if shared else 1])
            if not shared:
                order += 1
        if shared:
            order += 1
    rows.sort(key=lambda row: (str(row[0]), str(row[5]), str(row[6])))

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category"], item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["movement_date", "client", "item_code", "movement_type", "quantity",
                       "order_ref", "order_line"], rows)
    return SyntheticOrganization(
        name="no-prices",
        description=(
            "One Client with 5 Items and no unit price, unit cost or dimensions, whose picks "
            "all carry an order reference and line, over the 52 weeks to 2025-12-30: 20 "
            "order lines picked in 22 pick Movements, chosen so that ABC by Hits can be "
            "worked out by hand."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


# --- Client service commitments, for VED ---------------------------------------------------

# Two Clients with 8 Items in all. Each Item has a fixed description, category and Handling
# Attribute (blank for none), and is picked on the last day of chosen weeks, counted back
# from 2025-12-30 as in the small-hand-checked organization, so that its ABC class can be
# worked out by hand. A receipt of each Item on 2025-01-01 makes the history 364 days.
CRITICALITY_ITEMS: dict[tuple[str, str], tuple[str, str, str, Callable[[int], int]]] = {
    # (Client, item code): (description, category, Handling Attribute, units picked in week w)
    ("MEDILINK", "INSULIN-PEN"): ("Insulin pen, 3 ml", "Medical", "temperature-controlled",
                                  lambda w: 40),
    ("MEDILINK", "SYRINGE-5ML"): ("Syringe, 5 ml, sterile", "Medical", "", lambda w: 25),
    ("MEDILINK", "GLOVES-M"): ("Nitrile gloves, size M", "Consumables", "", lambda w: 10),
    ("MEDILINK", "OXYGEN-2L"): ("Oxygen cylinder, 2 l", "Medical", "hazardous",
                                lambda w: 6 if w % 4 == 0 else 0),  # 13 weeks
    ("HOMEWARE", "BLEACH-5L"): ("Bleach, 5 l", "Cleaning", "hazardous", lambda w: 15),
    ("HOMEWARE", "KETTLE"): ("Electric kettle", "Appliances", "", lambda w: 5),
    ("HOMEWARE", "CANDLE"): ("Scented candle", "Decor", "", lambda w: 3 if w == 5 else 0),
    ("HOMEWARE", "VASE"): ("Glass vase", "Decor", "fragile", lambda w: 0),  # never picked
}


def _criticality_rules(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # The seed only draws receipt quantities and order references, which change no class.
    item_rows = [
        [client, code, description, category, handling]
        for (client, code), (description, category, handling, _) in CRITICALITY_ITEMS.items()
    ]
    first_order = rng.randrange(100_000)
    rows: list[list[object]] = [
        [HAND_FIRST_DAY.isoformat(), client, code, "RCV", rng.randint(1, 50) * 12, ""]
        for client, code in CRITICALITY_ITEMS
    ]
    for week in range(52):
        day = HAND_LAST_DAY - timedelta(days=7 * week)
        for (client, code), (*_, picks) in CRITICALITY_ITEMS.items():
            if picks(week):
                rows.append([day.isoformat(), client, code, "PICK", picks(week), ""])
    rows.sort(key=lambda row: (str(row[0]), str(row[1]), str(row[2])))
    for number, row in enumerate(rows, start=first_order):
        row[5] = f"SO-{number:06d}"

    item_master = directory / "item_master.csv"
    _write(item_master, ["client", "item_code", "description", "category", "handling"],
           item_rows)
    movements = directory / "movements.csv"
    _write(movements, ["movement_date", "client", "item_code", "movement_type", "quantity",
                       "order_ref"], rows)
    return SyntheticOrganization(
        name="criticality-rules",
        description=(
            "Two Clients, MEDILINK (medical supplies) and HOMEWARE, with 8 Items whose "
            "categories suit Criticality Rules, some with Handling Attributes (hazardous, "
            "temperature-controlled, fragile), and weekly picks over the 52 weeks to "
            "2025-12-30 chosen so that their ABC classes can be worked out by hand."
        ),
        data_sources={"item_master": item_master, "movements": movements},
    )


# --- later exports: files an Analyst brings to an existing Workspace ---------------------

# A newer export of clean-baseline-3pl: a year of history half overlapping the earlier one,
# and two new Items per Client.
NEWER_FIRST_DAY, NEWER_LAST_DAY = date(2025, 7, 1), date(2026, 6, 30)
NEWER_ITEMS_PER_CLIENT = 2
# Another 3PL's export in the same shape as clean-baseline-3pl, for Clients of its own.
OTHER_CLIENTS = {"DELTA": "DEL", "EMBER": "EMB"}
OTHER_ITEMS_PER_CLIENT = 30


def _clean_baseline_3pl_newer(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # With the same seed, the earlier export's Items are drawn first, so they keep their
    # descriptions, categories and unit costs.
    items = _TidyItems.drawn(rng, CLIENTS, ITEMS_PER_CLIENT)
    new = range(ITEMS_PER_CLIENT + 1, ITEMS_PER_CLIENT + NEWER_ITEMS_PER_CLIENT + 1)
    for client in CLIENTS:
        items.add(rng, client, new)
    return _tidy_files(
        directory, rng, items, HITS, RECEIPTS, NEWER_FIRST_DAY, NEWER_LAST_DAY,
        name="clean-baseline-3pl-newer",
        description=(
            "A newer export of clean-baseline-3pl, with the same seed: the same 3 Clients and "
            "120 Items with the same attributes, 2 new Items per Client (126 in all), and "
            "5,400 Hits and 600 receipts from 2025-07-01 to 2026-06-30, in the same columns."
        ),
    )


def _another_3pl(directory: Path, rng: random.Random) -> SyntheticOrganization:
    return _tidy_3pl(
        directory, rng, OTHER_ITEMS_PER_CLIENT, 2000, 200, FIRST_DAY, LAST_DAY,
        name="another-3pl", clients=OTHER_CLIENTS,
        description=(
            "Another 3PL's export in clean-baseline-3pl's columns: 2 Clients of its own "
            "(DELTA and EMBER) with 30 Items each, 2,000 Hits and 200 receipts over calendar "
            "2025. No Client or Item in common with clean-baseline-3pl."
        ),
    )


# The next month's Movements of clean-baseline-3pl, exported on their own: January 2026.
NEXT_MONTH_FIRST_DAY, NEXT_MONTH_LAST_DAY = date(2026, 1, 1), date(2026, 1, 31)
NEXT_MONTH_HITS, NEXT_MONTH_RECEIPTS = 450, 50


def _clean_baseline_3pl_next_month(directory: Path, rng: random.Random) -> SyntheticOrganization:
    # With the same seed, the same Items are drawn, so the month's Movements are of the
    # earlier export's Items. Only the Movements are exported, under the month's name.
    items = _TidyItems.drawn(rng, CLIENTS, ITEMS_PER_CLIENT)
    written = _tidy_files(
        directory, rng, items, NEXT_MONTH_HITS, NEXT_MONTH_RECEIPTS, NEXT_MONTH_FIRST_DAY,
        NEXT_MONTH_LAST_DAY, name="clean-baseline-3pl-next-month", description="")
    written.data_sources["item_master"].unlink()
    movements = written.data_sources["movements"].replace(directory / "movements_2026_01.csv")
    return SyntheticOrganization(
        name="clean-baseline-3pl-next-month",
        description=(
            "The next month's Movements of clean-baseline-3pl, with the same seed, as a file "
            "of their own: the same 3 Clients and their Items, 450 Hits and 50 receipts from "
            "2026-01-01 to 2026-01-31, in the same columns, sharing no day with calendar 2025."
        ),
        data_sources={"movements": movements},
    )


# Exports an Analyst brings later to a Workspace made from a Synthetic Organization (a Data
# Update, or another organization's files). They have no Persona Sheet of their own.
LATER_EXPORTS: dict[str, Callable[[Path, random.Random], SyntheticOrganization]] = {
    "clean-baseline-3pl-newer": _clean_baseline_3pl_newer,
    "another-3pl": _another_3pl,
    "clean-baseline-3pl-next-month": _clean_baseline_3pl_next_month,
}


def generate_later_export(name: str, directory: Path, *, seed: int) -> SyntheticOrganization:
    """Write the named later export's Data Sources into `directory`."""
    try:
        builder = LATER_EXPORTS[name]
    except KeyError:
        raise ValueError(f"Unknown later export {name!r}; known: {sorted(LATER_EXPORTS)}")
    directory.mkdir(parents=True, exist_ok=True)
    return builder(directory, random.Random(seed))


ORGANIZATIONS: dict[str, Callable[[Path, random.Random], SyntheticOrganization]] = {
    "criticality-rules": _criticality_rules,
    "clean-baseline-3pl": _clean_baseline_3pl,
    "short-history": _short_history,
    "above-supported-scale": _above_supported_scale,
    "vietnamese-headers": _vietnamese_headers,
    "shared-item-codes": _shared_item_codes,
    "messy-data": _messy_data,
    "small-hand-checked": _small_hand_checked,
    "multi-site": _multi_site,
    "no-order-references": _no_order_references,
    "no-prices": _no_prices,
}
