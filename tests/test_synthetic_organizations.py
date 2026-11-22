from pathlib import Path

import pytest

from conftest import Engine
from synthetic import ORGANIZATIONS, generate

pytestmark = pytest.mark.anyio


def _contents(directory: Path) -> dict[str, bytes]:
    return {file.name: file.read_bytes() for file in sorted(directory.iterdir())}


@pytest.mark.parametrize("organization", sorted(ORGANIZATIONS))
def test_the_generator_is_deterministic_for_a_seed(tmp_path: Path, organization: str) -> None:
    generate(organization, tmp_path / "first", seed=7)
    generate(organization, tmp_path / "second", seed=7)
    generate(organization, tmp_path / "other", seed=8)

    assert _contents(tmp_path / "first") == _contents(tmp_path / "second")
    assert _contents(tmp_path / "first") != _contents(tmp_path / "other")


async def test_the_clean_baseline_3pl_profiles_as_specified(
    engine: Engine, tmp_path: Path
) -> None:
    # Spec of the clean baseline 3PL: 3 Clients x 40 Items, 5,400 Hits and 600 receipts
    # over calendar 2025, nothing missing.
    organization = generate("clean-baseline-3pl", tmp_path / "data", seed=1)
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))

    items = await engine.call("profile_data_source", workspace=workspace, name="item_master")
    movements = await engine.call("profile_data_source", workspace=workspace, name="movements")

    assert items["row_count"] == 120
    assert [(c["name"], c["type"]) for c in items["columns"]] == [
        ("client", "text"),
        ("item_code", "text"),
        ("description", "text"),
        ("category", "text"),
        ("unit_cost", "decimal"),
    ]
    assert movements["row_count"] == 6000
    assert [(c["name"], c["type"]) for c in movements["columns"]] == [
        ("movement_date", "date"),
        ("client", "text"),
        ("item_code", "text"),
        ("movement_type", "text"),
        ("quantity", "integer"),
        ("order_ref", "text"),
        ("order_line", "integer"),
    ]
    assert movements["columns"][0]["date_range"] == {"min": "2025-01-01", "max": "2025-12-31"}
    for column in items["columns"] + movements["columns"]:
        assert column["missing_rate"] == 0.0, column["name"]
