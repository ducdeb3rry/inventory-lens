from datetime import date, datetime
from pathlib import Path

import duckdb
import openpyxl
import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate

pytestmark = pytest.mark.anyio

# Hand-checkable: 4 rows; quantity and unit_cost each miss 1 value, note misses 3.
HAND_CSV = """date,item_code,quantity,unit_cost,note
2025-01-03,A1,5,1.50,
2025-01-01,A2,,2.25,urgent
2025-02-10,A1,3,,
2025-01-15,A3,7,0.99,
"""
HAND_COLUMNS = [
    {
        "name": "date",
        "type": "date",
        "missing_rate": 0.0,
        "date_range": {"min": "2025-01-01", "max": "2025-02-10"},
    },
    {"name": "item_code", "type": "text", "missing_rate": 0.0},
    {"name": "quantity", "type": "integer", "missing_rate": 0.25},
    {"name": "unit_cost", "type": "decimal", "missing_rate": 0.25},
    {"name": "note", "type": "text", "missing_rate": 0.75},
]


def _as_parquet(csv_path: Path) -> Path:
    """Write the same data as `csv_path` to a Parquet file beside it."""
    parquet_path = csv_path.with_suffix(".parquet")
    with duckdb.connect() as con:
        con.read_csv(str(csv_path), header=True, sample_size=-1).write_parquet(str(parquet_path))
    return parquet_path


async def _profile(engine: Engine, workspace: str, path: Path, name: str) -> dict[str, object]:
    await engine.call("register_data_source", workspace=workspace, path=str(path), name=name)
    profile = await engine.call("profile_data_source", workspace=workspace, name=name)
    return {
        key: value for key, value in profile.items() if key not in ("data_source", "fingerprint")
    }


async def test_a_parquet_file_is_registered_as_a_parquet_data_source(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text(HAND_CSV)
    parquet_path = _as_parquet(csv_path)
    workspace = await acknowledged_workspace(engine, tmp_path)

    result = await engine.call("register_data_source", workspace=workspace, path=str(parquet_path))

    [record] = result["data_sources"]
    assert record["name"] == "movements"
    assert record["format"] == "parquet"
    assert record["fingerprint"].startswith("sha256:")


async def test_a_parquet_file_profiles_with_the_same_results_as_the_equivalent_csv(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text(HAND_CSV)
    parquet_path = _as_parquet(csv_path)
    workspace = await acknowledged_workspace(engine, tmp_path)

    from_csv = await _profile(engine, workspace, csv_path, "from_csv")
    from_parquet = await _profile(engine, workspace, parquet_path, "from_parquet")

    assert from_parquet["row_count"] == 4
    assert from_parquet["columns"] == HAND_COLUMNS
    assert from_parquet == from_csv


async def test_the_clean_baseline_3pl_as_parquet_profiles_like_its_csv(
    engine: Engine, tmp_path: Path
) -> None:
    organization = generate("clean-baseline-3pl", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)

    for name, csv_path in organization.data_sources.items():
        from_csv = await _profile(engine, workspace, csv_path, f"{name}_csv")
        from_parquet = await _profile(engine, workspace, _as_parquet(csv_path), f"{name}_parquet")
        assert from_parquet == from_csv, name


# --- Excel workbooks ------------------------------------------------------------------

def _workbook(path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    """Write an .xlsx workbook with one sheet per entry, each a header row then data."""
    workbook = openpyxl.Workbook()
    for index, (title, rows) in enumerate(sheets.items()):
        sheet = workbook.create_sheet(title, index)
        for row in rows:
            sheet.append(row)
    del workbook[workbook.sheetnames[-1]]  # the default sheet every new workbook has
    workbook.save(path)
    return path


HAND_SHEET: list[list[object]] = [
    ["date", "item_code", "quantity", "unit_cost", "note"],
    [date(2025, 1, 3), "A1", 5, 1.50, None],
    [date(2025, 1, 1), "A2", None, 2.25, "urgent"],
    [date(2025, 2, 10), "A1", 3, None, None],
    [date(2025, 1, 15), "A3", 7, 0.99, None],
]


async def test_each_sheet_of_a_workbook_is_registered_as_its_own_data_source(
    engine: Engine, tmp_path: Path
) -> None:
    workbook = _workbook(
        tmp_path / "wms_export.xlsx",
        {"Items": [["item_code"], ["A1"]], "Movements 2025": [["item_code", "qty"], ["A1", 2]]},
    )
    workspace = await acknowledged_workspace(engine, tmp_path)

    result = await engine.call("register_data_source", workspace=workspace, path=str(workbook))

    registered = [
        (record["name"], record["format"], record["sheet"]) for record in result["data_sources"]
    ]
    assert registered == [
        ("wms_export.Items", "excel", "Items"),
        ("wms_export.Movements 2025", "excel", "Movements 2025"),
    ]
    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert recorded == {"data_sources": result["data_sources"]}


async def test_a_sheet_profiles_with_the_same_results_as_the_equivalent_csv(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text(HAND_CSV)
    workbook = _workbook(tmp_path / "export.xlsx", {"Notes": [["x"], [1]], "Moves": HAND_SHEET})
    workspace = await acknowledged_workspace(engine, tmp_path)

    from_csv = await _profile(engine, workspace, csv_path, "from_csv")
    await engine.call("register_data_source", workspace=workspace, path=str(workbook))
    from_sheet = await engine.call("profile_data_source", workspace=workspace, name="export.Moves")

    assert from_sheet["data_source"] == "export.Moves"
    assert from_sheet["row_count"] == 4
    assert from_sheet["columns"] == HAND_COLUMNS
    assert {key: from_sheet[key] for key in from_csv} == from_csv
    stored_file = tmp_path / "inventory-lens" / "profiles" / "export.Moves.yaml"
    stored = yaml.safe_load(stored_file.read_text())
    assert stored == from_sheet


async def test_a_sheet_column_type_is_inferred_from_every_row_not_the_first(
    engine: Engine, tmp_path: Path
) -> None:
    workbook = _workbook(
        tmp_path / "export.xlsx",
        {
            "Mixed": [
                ["item_code", "quantity", "picked_at", "empty"],
                [1001, 4, datetime(2025, 3, 1, 0, 0), None],
                ["A-77", 2.5, datetime(2025, 3, 2, 14, 30), None],
                [None, 1, datetime(2025, 2, 28, 9, 15), None],
            ]
        },
    )
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(workbook))

    profile = await engine.call("profile_data_source", workspace=workspace, name="export.Mixed")

    assert profile["row_count"] == 3
    assert profile["columns"] == [
        {"name": "item_code", "type": "text", "missing_rate": round(1 / 3, 6)},
        {"name": "quantity", "type": "decimal", "missing_rate": 0.0},
        {
            "name": "picked_at",
            "type": "datetime",
            "missing_rate": 0.0,
            "date_range": {"min": "2025-02-28T09:15:00", "max": "2025-03-02T14:30:00"},
        },
        {"name": "empty", "type": "text", "missing_rate": 1.0},
    ]


async def test_an_empty_sheet_profiles_as_having_no_rows_or_columns(
    engine: Engine, tmp_path: Path
) -> None:
    workbook = _workbook(tmp_path / "export.xlsx", {"Blank": []})
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(workbook))

    profile = await engine.call("profile_data_source", workspace=workspace, name="export.Blank")

    assert profile["row_count"] == 0
    assert profile["columns"] == []


async def test_registering_a_workbook_again_drops_sheets_it_no_longer_has(
    engine: Engine, tmp_path: Path
) -> None:
    path = tmp_path / "export.xlsx"
    _workbook(path, {"Items": [["item_code"], ["A1"]], "Old": [["x"], [1]]})
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(path))
    _workbook(path, {"Items": [["item_code"], ["A1"]], "New": [["x"], [2]]})

    await engine.call("register_data_source", workspace=workspace, path=str(path))

    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert [source["name"] for source in recorded["data_sources"]] == ["export.Items", "export.New"]


async def test_a_workbook_whose_sheet_clashes_with_a_registered_name_registers_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    other = tmp_path / "other.csv"
    other.write_text("x\n1\n")
    workbook = _workbook(tmp_path / "export.xlsx", {"A": [["x"], [1]], "B": [["x"], [2]]})
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(other), name="export.B")

    error = await engine.call_error("register_data_source", workspace=workspace, path=str(workbook))

    assert "already registered" in error
    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert [source["name"] for source in recorded["data_sources"]] == ["export.B"]
