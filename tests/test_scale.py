from pathlib import Path

import pytest

from conftest import Engine
from synthetic import generate

pytestmark = pytest.mark.anyio


async def _workspace(engine: Engine, tmp_path: Path) -> str:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace)
    await engine.call("acknowledge_notice", workspace=workspace)
    return workspace


async def test_a_data_source_within_the_supported_scale_says_so(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text("item_code,quantity\nA1,5\nA2,3\n")
    workspace = await _workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")

    assert profile["scale"] == {"within_supported_scale": True, "max_rows": 10_000_000}


async def test_movements_above_the_supported_scale_are_reported_with_the_size_and_the_limit(
    engine: Engine, tmp_path: Path
) -> None:
    # The organization's spec: 10,500,000 Movements over 2024-2025, 60,000 Items.
    organization = generate("above-supported-scale", tmp_path / "data", seed=1)
    workspace = await _workspace(engine, tmp_path)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    movements = await engine.call("profile_data_source", workspace=workspace, name="movements")

    # The profile is still reported in full rather than failing.
    assert movements["row_count"] == 10_500_000
    assert movements["columns"][0]["date_range"] == {"min": "2024-01-01", "max": "2025-12-31"}
    scale = movements["scale"]
    assert scale["within_supported_scale"] is False
    assert scale["max_rows"] == 10_000_000
    assert "10,500,000 rows" in scale["report"]
    assert "10,000,000" in scale["report"]

    items = await engine.call("profile_data_source", workspace=workspace, name="item_master")
    assert items["row_count"] == 60_000
