import json
from pathlib import Path

import pytest

from conftest import Engine

pytestmark = pytest.mark.anyio


async def test_every_tool_response_is_appended_to_the_log_of_data_sent_to_the_llm(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    csv_path = tmp_path / "movements.csv"
    csv_path.write_text("item_code,quantity\nA1,5\n")

    responses = [
        await engine.call("open_workspace", workspace=workspace, create=True),
        await engine.call("register_data_source", workspace=workspace, path=str(csv_path)),
    ]
    refusal = await engine.call_error("profile_data_source", workspace=workspace, name="movements")
    responses += [
        await engine.call("acknowledge_notice", workspace=workspace),
        await engine.call("profile_data_source", workspace=workspace, name="movements"),
    ]

    lines = (Path(workspace) / "llm_log.jsonl").read_text().splitlines()
    entries = [json.loads(line) for line in lines]
    assert [entry["tool"] for entry in entries] == [
        "open_workspace",
        "register_data_source",
        "profile_data_source",
        "acknowledge_notice",
        "profile_data_source",
    ]
    assert [entry["is_error"] for entry in entries] == [False, False, True, False, False]
    successes = [entry["response"] for entry in entries if not entry["is_error"]]
    assert successes == responses
    assert entries[2]["response"] in refusal
    assert entries[1]["arguments"] == {"workspace": workspace, "path": str(csv_path)}
