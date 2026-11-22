from pathlib import Path

import pytest
import yaml

from conftest import Engine

pytestmark = pytest.mark.anyio

SMALL_CSV = b"item_code,quantity\nA1,5\n"
SMALL_CSV_SHA256 = "a4bb403727b46a145c9063690b679bf7f71dd8c3dfff4c19dd7ec11ed7c84bfd"


async def test_registering_a_csv_records_it_in_the_workspace_with_a_fingerprint(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    csv_path = tmp_path / "exports" / "movements.csv"
    csv_path.parent.mkdir()
    csv_path.write_bytes(SMALL_CSV)
    await engine.call("open_workspace", workspace=workspace, create=True)

    result = await engine.call(
        "register_data_source", workspace=workspace, path=str(csv_path)
    )

    expected = {
        "name": "movements",
        "path": str(csv_path),
        "format": "csv",
        "fingerprint": f"sha256:{SMALL_CSV_SHA256}",
        "size_bytes": len(SMALL_CSV),
    }
    assert result["data_sources"] == [expected]
    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert recorded == {"data_sources": [expected]}


async def test_a_second_file_cannot_take_the_name_of_a_registered_data_source(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    first, second = tmp_path / "jan" / "movements.csv", tmp_path / "feb" / "movements.csv"
    for file in (first, second):
        file.parent.mkdir()
        file.write_bytes(SMALL_CSV)
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("register_data_source", workspace=workspace, path=str(first))

    error = await engine.call_error("register_data_source", workspace=workspace, path=str(second))

    assert "already registered" in error
    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert [source["path"] for source in recorded["data_sources"]] == [str(first)]


async def test_a_file_of_an_unsupported_format_is_refused_with_the_supported_formats(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    notes = tmp_path / "notes.txt"
    notes.write_text("not data")
    await engine.call("open_workspace", workspace=workspace, create=True)

    error = await engine.call_error("register_data_source", workspace=workspace, path=str(notes))

    assert "not a supported Data Source" in error
    for extension in (".csv", ".parquet", ".xlsx"):
        assert extension in error


@pytest.mark.parametrize("name", ["../../escaped", "profiles/nested", "..\\escaped", ".hidden"])
async def test_a_data_source_name_cannot_point_outside_the_workspace(
    engine: Engine, tmp_path: Path, name: str
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    csv_path = tmp_path / "movements.csv"
    csv_path.write_bytes(SMALL_CSV)
    await engine.call("open_workspace", workspace=workspace, create=True)

    error = await engine.call_error(
        "register_data_source", workspace=workspace, path=str(csv_path), name=name
    )

    assert "name" in error.lower()
    recorded = yaml.safe_load((tmp_path / "inventory-lens" / "data_sources.yaml").read_text())
    assert recorded == {"data_sources": []}
