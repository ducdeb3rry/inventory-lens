from pathlib import Path

import pytest
import yaml

from conftest import Engine

pytestmark = pytest.mark.anyio

# Hand-checkable: 4 rows; quantity and unit_cost each miss 1 value, note misses 3.
HAND_CSV = """date,item_code,quantity,unit_cost,note
2025-01-03,A1,5,1.50,
2025-01-01,A2,,2.25,urgent
2025-02-10,A1,3,,
2025-01-15,A3,7,0.99,
"""


async def _registered(engine: Engine, tmp_path: Path, content: str, *, acknowledge: bool) -> str:
    workspace = str(tmp_path / "inventory-lens")
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text(content)
    await engine.call("open_workspace", workspace=workspace, create=True)
    if acknowledge:
        await engine.call("acknowledge_notice", workspace=workspace)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))
    return workspace


async def test_profiling_a_csv_reports_rows_columns_types_date_ranges_and_missing_rates(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, HAND_CSV, acknowledge=True)

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")

    assert profile["data_source"] == "movements"
    assert profile["row_count"] == 4
    assert profile["columns"] == [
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
    stored = yaml.safe_load((Path(workspace) / "profiles" / "movements.yaml").read_text())
    assert stored == profile


async def test_profiling_is_refused_until_the_notice_is_acknowledged(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, HAND_CSV, acknowledge=False)

    error = await engine.call_error("profile_data_source", workspace=workspace, name="movements")

    assert "acknowledge" in error.lower()
    assert not (Path(workspace) / "profiles").exists()


async def test_a_csv_that_cannot_be_read_is_reported_and_logged_instead_of_failing_silently(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    csv_path = tmp_path / "legacy.csv"
    csv_path.write_bytes(b"item_code,description\nA1,\xe0\xb4 bad\n")  # not UTF-8
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))

    error = await engine.call_error("profile_data_source", workspace=workspace, name="legacy")

    assert "legacy.csv" in error
    assert "utf-8" in error.lower()
    last = (Path(workspace) / "llm_log.jsonl").read_text().splitlines()[-1]
    assert '"is_error": true' in last


async def test_timestamps_with_offsets_are_profiled_with_their_range_in_utc(
    engine: Engine, tmp_path: Path
) -> None:
    content = "picked_at,quantity\n2025-01-01 23:30:00+07,1\n2025-03-02 08:00:00+00,2\n"
    workspace = await _registered(engine, tmp_path, content, acknowledge=True)

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")

    assert profile["columns"][0] == {
        "name": "picked_at",
        "type": "datetime",
        "missing_rate": 0.0,
        "date_range": {"min": "2025-01-01T16:30:00+00:00", "max": "2025-03-02T08:00:00+00:00"},
    }


async def test_a_profile_carries_the_fingerprint_of_the_file_it_actually_read(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, HAND_CSV, acknowledge=True)
    edited = b"item_code,quantity\nA1,5\n"
    (tmp_path / "movements.csv").write_bytes(edited)

    profile = await engine.call("profile_data_source", workspace=workspace, name="movements")

    # sha256 of `edited`, computed once by hand with sha256sum.
    expected = "sha256:a4bb403727b46a145c9063690b679bf7f71dd8c3dfff4c19dd7ec11ed7c84bfd"
    assert profile["row_count"] == 1
    assert profile["fingerprint"] == expected
