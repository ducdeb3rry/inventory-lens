"""The one-time notice names the LLM vendor when the host gives one (the app, ADR-0007), is
asked again when a Workspace's vendor changes, and is exactly as it always was for a host
that gives none (the Claude Code plugin)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, decline, new_session

pytestmark = pytest.mark.anyio

# The plugin's notice, word for word as it was before vendors were named (0.4.1). It must
# never change by accident: the plugin's Analysts agreed to this text.
PLUGIN_NOTICE = (
    "Inventory Lens runs its calculations locally, but every tool result it returns is "
    "sent to the LLM used by your MCP host (for example, Claude Code). That includes Data "
    "Source file names, column names, inferred types, row counts, date ranges and "
    "missing-value rates, and in later steps item codes, Client names, descriptions and "
    "class results. Raw files are never uploaded as a whole. Every tool result is also "
    "appended to llm_log.jsonl in this Workspace, so you can review exactly what was sent "
    "to the LLM. Acknowledge this notice before any Data Source is profiled."
)
# SHA-256 of notice.NOTICE as released in 0.4.1 (main at 2dd6c6f).
PLUGIN_NOTICE_SHA256 = "cf3efa7d2a5df2669f8b393f26f52576442b08ec7822062d4c144956a639729b"
CLOSING = ("Tick confirm and accept if this is right. If anything is wrong, decline and say "
           "in the chat what to correct: nothing is confirmed until you accept here.")


def _plugin_dialog(root: str) -> str:
    return (f"Inventory Lens: agree to this notice for the Workspace at {root}.\n\n"
            f"{PLUGIN_NOTICE}\n\nDecline if you do not agree: then no Data Source is "
            f"profiled.\n\n{CLOSING}")


def _notice_record(workspace: str) -> dict[str, Any]:
    state = yaml.safe_load((Path(workspace) / "workspace.yaml").read_text(encoding="utf-8"))
    return dict(state["notice"])


def _csv(tmp_path: Path) -> str:
    path = tmp_path / "items.csv"
    path.write_text("item_code,description\nA1,Widget\n", encoding="utf-8")
    return str(path)


async def test_the_plugins_notice_and_its_dialog_are_byte_for_byte_as_before(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    opened = await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)

    assert opened["notice"] == PLUGIN_NOTICE
    assert hashlib.sha256(opened["notice"].encode("utf-8")).hexdigest() == PLUGIN_NOTICE_SHA256
    assert engine.dialogs[-1].message == _plugin_dialog(opened["workspace"])
    assert set(_notice_record(workspace)) == {"acknowledged", "acknowledged_at",
                                              "confirmed_via"}


async def test_the_notice_names_the_vendor_the_host_gives(tmp_path: Path) -> None:
    workspace = str(tmp_path / "inventory-lens")
    async with new_session(vendor="Google") as app:
        opened = await app.call("open_workspace", workspace=workspace, create=True)
        acknowledged = await app.call("acknowledge_notice", workspace=workspace)
        dialog = app.dialogs[-1].message

    assert "sent to Google," in opened["notice"]
    assert "MCP host" not in opened["notice"]
    assert "exactly what was sent to Google" in opened["notice"]
    assert opened["notice"] in dialog
    assert acknowledged["notice_acknowledged"] is True
    assert _notice_record(workspace)["vendor"] == "Google"


async def test_a_vendor_change_asks_for_the_notice_again(tmp_path: Path) -> None:
    workspace = str(tmp_path / "inventory-lens")
    async with new_session(vendor="Anthropic") as app:
        await app.call("open_workspace", workspace=workspace, create=True)
        await app.call("acknowledge_notice", workspace=workspace)
        await app.call("register_data_source", workspace=workspace, path=_csv(tmp_path),
                       name="items")
        await app.call("profile_data_source", workspace=workspace, name="items")

    async with new_session(vendor="Google") as app:
        reopened = await app.call("open_workspace", workspace=workspace)
        refused = await app.call_error("profile_data_source", workspace=workspace,
                                       name="items")
        found = await app.call("find_workspaces", folder=str(tmp_path))
        assert reopened["notice_acknowledged"] is False
        assert "Google" in reopened["notice"]
        assert "names Google" in refused
        assert found["workspaces"][0]["progress"]["notice_acknowledged"] is False

        await app.call("acknowledge_notice", workspace=workspace)
        assert "Google" in app.dialogs[-1].message
        await app.call("profile_data_source", workspace=workspace, name="items")
        assert _notice_record(workspace)["vendor"] == "Google"

    async with new_session(vendor="Anthropic") as app:
        back = await app.call("open_workspace", workspace=workspace)
        assert back["notice_acknowledged"] is False


async def test_the_same_vendor_is_not_asked_again(tmp_path: Path) -> None:
    workspace = str(tmp_path / "inventory-lens")
    async with new_session(vendor="Google") as app:
        await app.call("open_workspace", workspace=workspace, create=True)
        await app.call("acknowledge_notice", workspace=workspace)
        first = _notice_record(workspace)
    async with new_session(vendor="Google") as app:
        reopened = await app.call("open_workspace", workspace=workspace)
    assert reopened["notice_acknowledged"] is True
    assert _notice_record(workspace) == first


async def test_the_plugin_still_counts_any_acknowledgement(tmp_path: Path) -> None:
    """For the plugin nothing changed: a Workspace acknowledged once stays acknowledged,
    whichever host it was acknowledged in."""
    workspace = str(tmp_path / "inventory-lens")
    async with new_session(vendor="Google") as app:
        await app.call("open_workspace", workspace=workspace, create=True)
        await app.call("acknowledge_notice", workspace=workspace)
    recorded = _notice_record(workspace)

    async with new_session() as plugin:
        reopened = await plugin.call("open_workspace", workspace=workspace)
        await plugin.call("acknowledge_notice", workspace=workspace)
        assert reopened["notice"] == PLUGIN_NOTICE
        assert reopened["notice_acknowledged"] is True
        await plugin.call("register_data_source", workspace=workspace, path=_csv(tmp_path),
                          name="items")
        await plugin.call("profile_data_source", workspace=workspace, name="items")
    assert _notice_record(workspace) == recorded


async def test_a_notice_acknowledged_in_the_plugin_is_asked_again_naming_the_vendor(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)

    async with new_session(vendor="OpenAI") as app:
        reopened = await app.call("open_workspace", workspace=workspace)
        assert reopened["notice_acknowledged"] is False
        await app.call("acknowledge_notice", workspace=workspace)
        assert (await app.call("open_workspace", workspace=workspace))["notice_acknowledged"]
    assert _notice_record(workspace)["vendor"] == "OpenAI"


async def test_a_declined_notice_records_nothing_for_the_new_vendor(tmp_path: Path) -> None:
    workspace = str(tmp_path / "inventory-lens")
    async with new_session(vendor="Anthropic") as app:
        await app.call("open_workspace", workspace=workspace, create=True)
        await app.call("acknowledge_notice", workspace=workspace)
    async with new_session(vendor="Google") as app:
        app.answer_dialogs(decline())
        await app.call_error("acknowledge_notice", workspace=workspace)
        assert (await app.call("open_workspace", workspace=workspace))[
            "notice_acknowledged"] is False
    assert _notice_record(workspace)["vendor"] == "Anthropic"
