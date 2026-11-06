"""Seam 1 harness: drive the engine's MCP tools in-process.

Tests use only `engine.call` / `engine.call_error` and read Workspace files from disk.
They never import engine internals other than the server factory.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client

from inventory_lens.server import create_server


class Engine:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = await self._client.call_tool(tool, arguments)
        text = " ".join(getattr(block, "text", "") for block in result.content)
        assert not result.is_error, f"{tool} failed: {text}"
        assert result.structured_content is not None
        return dict(result.structured_content)

    async def call_error(self, tool: str, **arguments: Any) -> str:
        result = await self._client.call_tool(tool, arguments)
        assert result.is_error, f"{tool} unexpectedly succeeded: {result.structured_content}"
        return " ".join(getattr(block, "text", "") for block in result.content)

    async def tool_names(self) -> list[str]:
        listed = await self._client.list_tools()
        tools = listed if isinstance(listed, list) else listed.tools
        return sorted(tool.name for tool in tools)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def engine() -> AsyncIterator[Engine]:
    async with Client(create_server()) as client:
        yield Engine(client)
