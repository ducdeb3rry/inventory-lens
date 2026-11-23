"""Seam 1 harness: drive the engine's MCP tools in-process.

Tests use only `engine.call` / `engine.call_error` (and `engine.server_info`, what the engine
reported on `initialize`) and read Workspace files from disk.
They never import engine internals other than the server factory.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import Implementation

from inventory_lens.server import create_server


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


@dataclass(frozen=True)
class Described:
    instructions: str
    tools: dict[str, str]


class Engine:
    def __init__(self, client: Client) -> None:
        self._client = client

    @property
    def server_info(self) -> Implementation:
        """The `serverInfo` the engine reported on `initialize`."""
        info = self._client.server_info
        assert info is not None, "the engine reported no serverInfo on initialize"
        return info

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = await self._client.call_tool(tool, arguments)
        assert not result.is_error, f"{tool} failed: {_text(result)}"
        assert result.structured_content is not None
        return dict(result.structured_content)

    async def describe(self) -> Described:
        """The server's instructions and each tool's description, as a host sees them."""
        listed = await self._client.list_tools()
        tools = listed if isinstance(listed, list) else listed.tools
        return Described(self._client.instructions or "",
                         {tool.name: tool.description or "" for tool in tools})

    async def call_error(self, tool: str, **arguments: Any) -> str:
        result = await self._client.call_tool(tool, arguments)
        assert result.is_error, f"{tool} unexpectedly succeeded: {result.structured_content}"
        return _text(result)


async def acknowledged_workspace(
    engine: Engine, tmp_path: Path, output_language: str | None = "english"
) -> str:
    """Open a Workspace in `tmp_path` and acknowledge its notice, ready for Profiling, with
    its Output Language set (so that a Segmentation Run does not ask for it), unless
    `output_language` is None."""
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True)
    await engine.call("acknowledge_notice", workspace=workspace)
    if output_language is not None:
        await engine.call("set_output_language", workspace=workspace, language=output_language)
    return workspace


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


INTERVIEW_TOPICS = (
    "objectives", "operating_model", "target_kpis", "client_service_commitments", "preferences",
)


async def complete_discovery(engine: Engine, workspace: str) -> None:
    """Confirm the Data Landscape as measured and complete Discovery with every Interview
    Topic marked not applicable, for tests that need recommendations."""
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    for topic in INTERVIEW_TOPICS:
        await engine.call(
            "set_interview_topic_status", workspace=workspace, topic=topic,
            status="not_applicable", reason="Not relevant for this test.",
        )
    await engine.call("complete_discovery", workspace=workspace)


@asynccontextmanager
async def new_session() -> AsyncIterator[Engine]:
    """A fresh engine, as a later host session would start it."""
    async with Client(create_server()) as client:
        yield Engine(client)


@pytest.fixture
async def engine() -> AsyncIterator[Engine]:
    async with new_session() as session:
        yield session
