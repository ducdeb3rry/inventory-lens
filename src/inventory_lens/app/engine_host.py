"""The app as the engine's host: it runs an engine tool and shows the engine's dialogs in the
page, so the Analyst's answer goes from the page to the engine, never through an LLM
(ADR-0006).

The engine is started in-process for the Workspace's LLM vendor (`create_server(vendor)`), so
its notice names that vendor. A tool call that asks for the Analyst's Confirmation pauses on
the engine's dialog: the page is given the dialog exactly as the engine wrote it, and the call
carries on only once the Analyst answers it there (accept, decline or close). One call runs at
a time.
"""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult

from inventory_lens import server as engine

ACTIONS = ("accept", "decline", "cancel")


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


@dataclass
class _Dialog:
    id: str
    message: str
    schema: dict[str, Any]
    answer: asyncio.Future[ElicitResult]

    def shown(self) -> dict[str, Any]:
        """The dialog as the page shows it: the engine's message and its form's fields."""
        fields = []
        for name, spec in (self.schema.get("properties") or {}).items():
            spec = dict(spec)
            fields.append({"name": str(name), "type": spec.get("type"),
                           "title": spec.get("title") or str(name),
                           "description": spec.get("description") or "",
                           "default": spec.get("default")})
        return {"id": self.id, "message": self.message, "fields": fields}

    def content(self, given: object) -> dict[str, Any]:
        """The Analyst's answers to the form's fields, typed as the form asks."""
        given = given if isinstance(given, dict) else {}
        content: dict[str, Any] = {}
        for name, spec in (self.schema.get("properties") or {}).items():
            kind = dict(spec).get("type")
            value = given.get(name, dict(spec).get("default"))
            if kind == "boolean":
                content[str(name)] = value is True
            elif value is not None:
                content[str(name)] = str(value)
        return content


@dataclass
class EngineHost:
    """Runs one engine tool at a time for the page, holding the dialog it waits on."""

    _task: asyncio.Task[dict[str, Any]] | None = None
    _dialog: _Dialog | None = None
    _changed: asyncio.Event = field(default_factory=asyncio.Event)

    def pending(self) -> dict[str, Any] | None:
        """The dialog waiting for the Analyst, if any, as the page shows it."""
        dialog = self._dialog
        return dialog.shown() if dialog is not None and not dialog.answer.done() else None

    async def run(self, tool: str, arguments: dict[str, Any], vendor: str | None) -> dict[str, Any]:
        """Start `tool` on an engine for `vendor`, and return once it asks the Analyst
        something (`dialog`) or is done (`result` or `error`). While a call is running, this
        returns where that call is instead of starting another."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(
                self._call(tool, arguments, vendor))
        return await self._next()

    async def answer(self, dialog_id: object, action: object,
                     content: object) -> dict[str, Any]:
        """The Analyst's answer to the dialog `dialog_id`, from the page; returns where the
        call is next, as `run` does."""
        dialog = self._dialog
        if dialog is None or dialog.id != dialog_id or dialog.answer.done():
            return {"error": "no_dialog"}
        if action not in ACTIONS:
            return {"error": "bad_answer"}
        if action == "accept":
            dialog.answer.set_result(ElicitResult(action="accept",
                                                  content=dialog.content(content)))
        else:
            dialog.answer.set_result(ElicitResult(action=action))  # type: ignore[arg-type]
        return await self._next()

    async def _call(self, tool: str, arguments: dict[str, Any],
                    vendor: str | None) -> dict[str, Any]:
        try:
            async with Client(engine.create_server(vendor),
                              elicitation_callback=self._elicit) as client:
                result = await client.call_tool(tool, arguments)
        except Exception as error:  # noqa: BLE001 - reported to the page, never raised there
            return {"error": str(error) or type(error).__name__}
        finally:
            self._changed.set()
        if result.is_error:
            return {"error": _text(result)}
        return {"result": dict(result.structured_content or {})}

    async def _elicit(self, context: ClientRequestContext,
                      params: ElicitRequestParams) -> ElicitResult:
        answer: asyncio.Future[ElicitResult] = asyncio.get_running_loop().create_future()
        self._dialog = _Dialog(secrets.token_urlsafe(12), params.message,
                               dict(getattr(params, "requested_schema", {}) or {}), answer)
        self._changed.set()
        try:
            return await answer
        finally:
            self._dialog = None

    async def _next(self) -> dict[str, Any]:
        task = self._task
        assert task is not None
        while True:
            shown = self.pending()
            if shown is not None:
                return {"dialog": shown}
            if task.done():
                return task.result()
            self._changed.clear()
            waiting = asyncio.ensure_future(self._changed.wait())
            await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
            waiting.cancel()
