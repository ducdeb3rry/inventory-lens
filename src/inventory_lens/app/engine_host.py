"""The app as the engine's host: it runs engine tools and shows the engine's dialogs in the
page, so the Analyst's answer goes from the page to the engine, never through an LLM
(ADR-0006).

The engine is started in-process for the Workspace's LLM vendor (`create_server(vendor)`), so
its notice names that vendor. A tool call that asks for the Analyst's Confirmation pauses on
the engine's dialog: the page is given the dialog exactly as the engine wrote it, and the call
carries on only once the Analyst answers it there (accept, decline or close). The model never
sees the dialog or the answer, only the tool's result.

`Dialogs` holds the one dialog waiting for the Analyst, for every engine the app runs: the
one `EngineHost` starts for a call the page makes itself (asking for the notice, from the
setup card) and the one the chat's agent loop talks to (agent.py). `EngineHost`'s engine
logs nothing to `llm_log.jsonl`, since what it returns goes to the page, not to an LLM.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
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


Shown = Callable[[dict[str, Any]], None]


@dataclass
class Dialogs:
    """The engine's dialog waiting for the Analyst, if any: one at a time, whichever engine
    the app runs asked for it."""

    _dialog: _Dialog | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)

    def pending(self) -> dict[str, Any] | None:
        """The dialog waiting for the Analyst, if any, as the page shows it."""
        dialog = self._dialog
        return dialog.shown() if dialog is not None and not dialog.answer.done() else None

    async def ask(self, params: ElicitRequestParams,
                  on_shown: Shown | None = None) -> ElicitResult:
        """Show the engine's dialog to the Analyst and wait for their answer. Another dialog
        already waiting is closed first (as if the Analyst closed it)."""
        earlier = self._dialog
        if earlier is not None and not earlier.answer.done():
            earlier.answer.set_result(ElicitResult(action="cancel"))
        answer: asyncio.Future[ElicitResult] = asyncio.get_running_loop().create_future()
        dialog = _Dialog(secrets.token_urlsafe(12), params.message,
                         dict(getattr(params, "requested_schema", {}) or {}), answer)
        self._dialog = dialog
        self.changed.set()
        if on_shown is not None:
            on_shown(dialog.shown())
        try:
            return await answer
        finally:
            if self._dialog is dialog:
                self._dialog = None
            self.changed.set()

    def answer(self, dialog_id: object, action: object, content: object) -> str | None:
        """The Analyst's answer to the dialog `dialog_id`, from the page: None once given to
        the engine, else why not (`no_dialog`, `bad_answer`)."""
        dialog = self._dialog
        if dialog is None or dialog.id != dialog_id or dialog.answer.done():
            return "no_dialog"
        if action not in ACTIONS:
            return "bad_answer"
        if action == "accept":
            dialog.answer.set_result(ElicitResult(action="accept",
                                                  content=dialog.content(content)))
        else:
            dialog.answer.set_result(ElicitResult(action=action))  # type: ignore[arg-type]
        return None

    def close(self) -> None:
        """Close the waiting dialog, as if the Analyst closed it."""
        dialog = self._dialog
        if dialog is not None and not dialog.answer.done():
            dialog.answer.set_result(ElicitResult(action="cancel"))


@dataclass
class EngineHost:
    """Runs one engine tool at a time for the page itself, whose result goes to the page and
    to no LLM, holding the dialog it waits on in `dialogs`."""

    dialogs: Dialogs = field(default_factory=Dialogs)
    _task: asyncio.Task[dict[str, Any]] | None = None

    def pending(self) -> dict[str, Any] | None:
        """The dialog waiting for the Analyst, if any, as the page shows it."""
        return self.dialogs.pending()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def run(self, tool: str, arguments: dict[str, Any], vendor: str | None) -> dict[str, Any]:
        """Start `tool` on an engine for `vendor`, and return once it asks the Analyst
        something (`dialog`) or is done (`result` or `error`). While a call is running, this
        returns where that call is instead of starting another."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(
                self._call(tool, arguments, vendor))
        return await self.next()

    async def answer(self, dialog_id: object, action: object,
                     content: object) -> dict[str, Any]:
        """The Analyst's answer to the dialog `dialog_id`, from the page; returns where the
        call is next, as `run` does."""
        refused = self.dialogs.answer(dialog_id, action, content)
        if refused is not None:
            return {"error": refused}
        return await self.next()

    async def _call(self, tool: str, arguments: dict[str, Any],
                    vendor: str | None) -> dict[str, Any]:
        try:
            async with Client(engine.create_server(vendor, llm_log=False),
                              elicitation_callback=self._elicit) as client:
                result = await client.call_tool(tool, arguments)
        except Exception as error:  # noqa: BLE001 - reported to the page, never raised there
            return {"error": str(error) or type(error).__name__}
        finally:
            self.dialogs.changed.set()
        if result.is_error:
            return {"error": _text(result)}
        return {"result": dict(result.structured_content or {})}

    async def _elicit(self, context: ClientRequestContext,
                      params: ElicitRequestParams) -> ElicitResult:
        return await self.dialogs.ask(params)

    async def next(self) -> dict[str, Any]:
        """Where the page's call is: its dialog, once it asks one, or its end."""
        task = self._task
        assert task is not None
        while True:
            shown = self.pending()
            if shown is not None:
                return {"dialog": shown}
            if task.done():
                return task.result()
            self.dialogs.changed.clear()
            waiting = asyncio.ensure_future(self.dialogs.changed.wait())
            await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
            waiting.cancel()
