from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate

pytestmark = pytest.mark.anyio


async def test_a_data_source_within_the_supported_scale_says_so(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text("item_code,quantity\nA1,5\nA2,3\n")
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")

    # Items cannot be counted until Field Mapping says which columns identify them.
    assert profile["scale"] == {
        "within_row_limit": True,
        "max_rows": 10_000_000,
        "max_items": 50_000,
        "items_checked": False,
    }


async def test_movements_above_the_supported_scale_are_reported_with_the_size_and_the_limit(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: 10,500,000 Movements over 2024-2025, 60,000 Items.
    organization = generate("above-supported-scale", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    movements = await engine.call("profile_data_source", workspace=workspace, name="movements")

    # The profile is still reported in full rather than failing.
    assert movements["row_count"] == 10_500_000
    assert movements["columns"][0]["date_range"] == {"min": "2024-01-01", "max": "2025-12-31"}
    scale = movements["scale"]
    assert scale["within_row_limit"] is False
    assert scale["max_rows"] == 10_000_000
    assert "10,500,000 rows" in scale["report"]
    assert "10,000,000" in scale["report"]

    items = await engine.call("profile_data_source", workspace=workspace, name="item_master")
    assert items["row_count"] == 60_000
    # 60,000 Items is above the Item limit, but Profiling must not claim either way.
    assert items["scale"]["items_checked"] is False
    assert "within_supported_scale" not in items["scale"]


ABOVE_SCALE_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref", "order_line": "order_line"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}


async def test_items_above_the_supported_scale_are_reported_once_field_mapping_identifies_them(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: 60,000 Items, against a supported scale of 50,000.
    organization = generate("above-supported-scale", tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    validated = await engine.call(
        "validate_field_mapping", workspace=workspace, mapping=ABOVE_SCALE_MAPPING
    )

    items = validated["evidence"]["items"]
    assert {key: items[key] for key in ("count", "max_items", "within_item_limit")} == {
        "count": 60_000, "max_items": 50_000, "within_item_limit": False,
    }
    assert "60,000 Items" in items["report"]
    assert "50,000" in items["report"]

    await engine.call("confirm_field_mapping", workspace=workspace)
    profile = await engine.call("profile_data_source", workspace=workspace, name="item_master")

    scale = profile["scale"]
    assert scale["items_checked"] is True
    assert scale["item_count"] == 60_000
    assert scale["within_item_limit"] is False
    assert scale["within_row_limit"] is True
    assert "60,000 Items" in scale["report"]
    stored = yaml.safe_load((Path(workspace) / "profiles" / "item_master.yaml").read_text())
    assert stored["scale"] == scale


async def test_confirming_a_field_mapping_checks_the_item_limit_in_the_stored_profiles(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "moves.csv"
    # Hand-checkable: 3 Items, since A1 belongs to two Clients.
    csv_path.write_text(
        "date,client,sku,type,qty\n"
        "2025-01-01,ACME,A1,PICK,5\n"
        "2025-01-02,BOREAL,A1,PICK,3\n"
        "2025-01-03,ACME,A2,PICK,1\n"
        "2025-01-04,ACME,A1,PICK,2\n"
    )
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))
    await engine.call("profile_data_source", workspace=workspace, name="moves")
    mapping = {"movements": {
        "data_source": "moves",
        "columns": {"date": "date", "client": "client", "item_code": "sku",
                    "movement_type": "type", "quantity": "qty"},
        "movement_types": {"PICK": "pick"},
    }}
    await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)

    await engine.call("confirm_field_mapping", workspace=workspace)

    stored = yaml.safe_load((Path(workspace) / "profiles" / "moves.yaml").read_text())
    assert stored["scale"] == {
        "within_row_limit": True,
        "max_rows": 10_000_000,
        "max_items": 50_000,
        "items_checked": True,
        "item_count": 3,
        "within_item_limit": True,
    }
