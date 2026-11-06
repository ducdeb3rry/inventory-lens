from pathlib import Path

import pytest
import yaml

from conftest import Engine

pytestmark = pytest.mark.anyio


async def test_opening_a_new_workspace_writes_its_layout_with_the_notice_unacknowledged(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = tmp_path / "inventory-lens"

    result = await engine.call("open_workspace", workspace=str(workspace))

    assert result["created"] is True
    assert result["notice_acknowledged"] is False
    assert "sent to the LLM" in result["notice"]
    state = yaml.safe_load((workspace / "workspace.yaml").read_text())
    assert state["notice"]["acknowledged"] is False
    assert yaml.safe_load((workspace / "data_sources.yaml").read_text()) == {"data_sources": []}


async def test_acknowledging_the_notice_is_remembered_when_the_workspace_is_reopened(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace)

    acknowledged = await engine.call("acknowledge_notice", workspace=workspace)
    reopened = await engine.call("open_workspace", workspace=workspace)

    assert acknowledged["notice_acknowledged"] is True
    assert reopened["created"] is False
    assert reopened["notice_acknowledged"] is True
