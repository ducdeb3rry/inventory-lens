"""Seam 1 harness: drive the engine's MCP tools in-process.

Tests use only `engine.call` / `engine.call_error` (and `engine.server_info`, what the engine
reported on `initialize`) and read Workspace files from disk.
They never import engine internals other than the server factory.

The client answers the engine's dialogs (MCP elicitation, form mode) as the Analyst would
in the host: by default it accepts each with its `confirm` box ticked and every other field
as the dialog fills it in. A test scripts the next answers with `engine.answer_dialogs`
(`accept(...)`, `decline()`, `cancel()`) and reads every dialog shown in `engine.dialogs`.
`new_session(elicitation=False)` is a host that cannot show dialogs at all, and
`new_session(protocol="legacy")` one that negotiates a protocol before 2026-07-28.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult, ErrorData, Implementation

from inventory_lens.server import create_server


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


@dataclass(frozen=True)
class Described:
    instructions: str
    tools: dict[str, str]


@dataclass(frozen=True)
class Dialog:
    """A dialog the engine asked the host to show the Analyst."""

    message: str
    schema: dict[str, Any]

    @property
    def fields(self) -> dict[str, dict[str, Any]]:
        return {str(name): dict(spec)
                for name, spec in (self.schema.get("properties") or {}).items()}


Answer = Callable[[Dialog], ElicitResult]


def accept(**content: Any) -> Answer:
    """Accept the dialog: its `confirm` box ticked unless `content` says otherwise, each
    other field as the dialog fills it in (its default), and `content` over both."""
    def answer(dialog: Dialog) -> ElicitResult:
        filled = {name: spec["default"] for name, spec in dialog.fields.items()
                  if "default" in spec}
        if "confirm" in dialog.fields:
            filled["confirm"] = True
        return ElicitResult(action="accept", content={**filled, **content})
    return answer


def decline() -> Answer:
    return lambda dialog: ElicitResult(action="decline")


def cancel() -> Answer:
    return lambda dialog: ElicitResult(action="cancel")


@dataclass
class Dialogs:
    """The Analyst's side of the engine's dialogs: answers scripted in order, then accept."""

    shown: list[Dialog] = field(default_factory=list)
    scripted: list[Answer] = field(default_factory=list)

    async def __call__(
        self, context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult | ErrorData:
        dialog = Dialog(params.message, dict(getattr(params, "requested_schema", {}) or {}))
        self.shown.append(dialog)
        answer = self.scripted.pop(0) if self.scripted else accept()
        return answer(dialog)


class Engine:
    def __init__(self, client: Client, dialogs: Dialogs | None = None) -> None:
        self._client = client
        self._dialogs = dialogs

    @property
    def dialogs(self) -> list[Dialog]:
        """Every dialog the engine showed the Analyst in this session, in order."""
        assert self._dialogs is not None, "this host cannot show dialogs"
        return self._dialogs.shown

    def answer_dialogs(self, *answers: Answer) -> None:
        """Answer the next dialogs with `answers`, in order; later ones are accepted."""
        assert self._dialogs is not None, "this host cannot show dialogs"
        self._dialogs.scripted.extend(answers)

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
async def new_session(
    elicitation: bool = True, protocol: str = "auto", vendor: str | None = None
) -> AsyncIterator[Engine]:
    """A fresh engine, as a later host session would start it: by default a host that
    shows the engine's dialogs, on the latest protocol, and gives no LLM vendor (as the
    plugin). Without `elicitation` the host declares no elicitation capability; `protocol`
    "legacy" negotiates 2025-11-25 or older with an `initialize` handshake; `vendor` is the
    LLM vendor a host such as the app sends tool results to."""
    dialogs = Dialogs() if elicitation else None
    async with Client(create_server(vendor), mode=protocol,
                      elicitation_callback=dialogs) as client:
        yield Engine(client, dialogs)


@pytest.fixture
async def engine() -> AsyncIterator[Engine]:
    async with new_session() as session:
        yield session
