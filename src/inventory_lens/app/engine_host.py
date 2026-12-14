"""The app as the engine's host: it runs engine tools and shows the engine's dialogs in the
page as Confirm cards, so the Analyst's answer goes from the page to the engine, never through
an LLM (ADR-0006).

The engine is started in-process for the Workspace's LLM vendor (`create_server(vendor)`), so
its notice names that vendor. A tool call that asks for the Analyst's Confirmation pauses on
the engine's dialog: the page is given the dialog exactly as the engine wrote it, and the call
carries on only once the Analyst answers it there (accept, decline or cancel). The model never
sees the dialog or the answer, only the tool's result.

`Dialogs` holds every dialog the engine is waiting on now, for every engine the app runs: the
one `EngineHost` starts for a call the page makes itself (asking for the notice, from the
setup card) and the one the chat's agent loop talks to (agent.py). The page shows each as a
Confirm card, where it was asked and under Pending Confirmations, and it is answered once,
by its id. `EngineHost`'s engine logs nothing to `llm_log.jsonl`, since what it returns goes
to the page, not to an LLM.

Both shapes of the engine's dialog reach `Dialogs.ask` the same way: the official MCP client
answers protocol 2026-07-28's input-required results and the older `elicitation/create`
requests through one elicitation callback. A dialog the card cannot show as the engine meant
it (URL mode, or a field that is not a tick box or a line of text) is refused loudly with
`UnknownDialog`: never shown half, and never answered as if the Analyst had closed it.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestFormParams, ElicitRequestParams, ElicitResult, ErrorData

from inventory_lens import server as engine

ACTIONS = ("accept", "decline", "cancel")
# Where a dialog was asked: by the chat's engine, or by a call the page made itself.
CHAT = "chat"
PAGE = "page"
FIELD_TYPES = ("boolean", "string")
# The longest text the Analyst can give in a text field.
MAX_TEXT = 20_000
# The JSON-RPC error code for a dialog the app refuses to show (invalid params).
INVALID_PARAMS = -32602


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


class UnknownDialog(Exception):
    """A dialog the app cannot show as a Confirm card."""


def form_of(params: ElicitRequestParams) -> tuple[str, dict[str, Any]]:
    """The engine's message and its form's fields, or UnknownDialog when the dialog is not
    one a Confirm card shows as the engine meant it: form mode, a message, and fields that
    are each a tick box (boolean) or a line of text (string, with no list of choices)."""
    if not isinstance(params, ElicitRequestFormParams):
        raise UnknownDialog(f"the engine asked for a dialog in {getattr(params, 'mode', None)!r} "
                            "mode; the app shows only form dialogs")
    if not isinstance(params.message, str) or not params.message.strip():
        raise UnknownDialog("the engine's dialog has no message")
    raw = params.requested_schema
    if not isinstance(raw, dict) or raw.get("type", "object") != "object" \
            or not isinstance(raw.get("properties", {}), dict):
        raise UnknownDialog("the engine's dialog has no form the app can show")
    fields: dict[str, Any] = {}
    for name, spec in (raw.get("properties") or {}).items():
        spec = dict(spec) if isinstance(spec, dict) else None
        if spec is None or spec.get("type") not in FIELD_TYPES or any(
                key in spec for key in ("enum", "oneOf", "anyOf", "enumNames", "items")):
            raise UnknownDialog(f"the engine's dialog has a field {name!r} that is neither a "
                                "tick box nor a line of text")
        fields[str(name)] = spec
    return params.message, {**raw, "properties": fields}


def refusal(error: UnknownDialog) -> ErrorData:
    """What the engine is told when the app refuses its dialog."""
    return ErrorData(code=INVALID_PARAMS, message=(
        f"The Inventory Lens app cannot show this dialog: {error}. Nothing was confirmed."))


@dataclass
class _Dialog:
    id: str
    message: str
    schema: dict[str, Any]
    answer: asyncio.Future[ElicitResult]
    origin: str
    tool: str | None = None  # the chat's tool call that asked it, if any
    call: str | None = None  # the engine tool the page's own call runs, if any

    def shown(self) -> dict[str, Any]:
        """The dialog as the page shows it: the engine's message exactly as it sent it, its
        form's fields, where it was asked, in the chat the tool call that asked it, and for
        the page's own call the engine tool it runs (`call`), so that the card is drawn
        where the Analyst asked for it."""
        fields = []
        for name, spec in (self.schema.get("properties") or {}).items():
            spec = dict(spec)
            fields.append({"name": str(name), "type": spec.get("type"),
                           "title": spec.get("title") or str(name),
                           "description": spec.get("description") or "",
                           "default": spec.get("default")})
        return {"id": self.id, "message": self.message, "fields": fields,
                "origin": self.origin, "tool": self.tool, "call": self.call}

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
                content[str(name)] = str(value)[:MAX_TEXT]
        return content


Shown = Callable[[dict[str, Any]], None]


@dataclass
class Dialogs:
    """The engine's dialogs waiting for the Analyst now, in the order they were asked,
    whichever engine the app runs asked for them. Each is answered once, by its id, and
    only while the engine is waiting on it."""

    _open: dict[str, _Dialog] = field(default_factory=dict)
    changed: asyncio.Event = field(default_factory=asyncio.Event)

    def pending(self, origin: str | None = None) -> list[dict[str, Any]]:
        """The dialogs waiting for the Analyst (those asked from `origin`, if given), as the
        page shows them."""
        return [dialog.shown() for dialog in self._open.values()
                if not dialog.answer.done() and origin in (None, dialog.origin)]

    def origin_of(self, dialog_id: object) -> str | None:
        dialog = self._open.get(dialog_id) if isinstance(dialog_id, str) else None
        return dialog.origin if dialog is not None and not dialog.answer.done() else None

    async def ask(self, params: ElicitRequestParams, on_shown: Shown | None = None, *,
                  origin: str = PAGE, tool: str | None = None,
                  call: str | None = None) -> ElicitResult:
        """Show the engine's dialog to the Analyst and wait for their answer. UnknownDialog
        when it is not a dialog a Confirm card can show."""
        message, schema = form_of(params)
        answer: asyncio.Future[ElicitResult] = asyncio.get_running_loop().create_future()
        dialog = _Dialog(secrets.token_urlsafe(12), message, schema, answer, origin, tool, call)
        self._open[dialog.id] = dialog
        self.changed.set()
        if on_shown is not None:
            on_shown(dialog.shown())
        try:
            return await answer
        finally:
            self._open.pop(dialog.id, None)
            self.changed.set()

    def answer(self, dialog_id: object, action: object, content: object) -> str | None:
        """The Analyst's answer to the dialog `dialog_id`, from the page: None once given to
        the engine, else why not (`no_dialog`, `bad_answer`)."""
        dialog = self._open.get(dialog_id) if isinstance(dialog_id, str) else None
        if dialog is None or dialog.answer.done():
            return "no_dialog"
        if action not in ACTIONS:
            return "bad_answer"
        if action == "accept":
            dialog.answer.set_result(ElicitResult(action="accept",
                                                  content=dialog.content(content)))
        else:
            dialog.answer.set_result(ElicitResult(action=action))  # type: ignore[arg-type]
        return None

    def close(self, origin: str | None = None) -> None:
        """Close the waiting dialogs (those asked from `origin`, if given), as if the
        Analyst cancelled them."""
        for dialog in list(self._open.values()):
            if origin in (None, dialog.origin) and not dialog.answer.done():
                dialog.answer.set_result(ElicitResult(action="cancel"))


@dataclass
class EngineHost:
    """Runs one engine tool at a time for the page itself, whose result goes to the page and
    to no LLM, holding the dialog it waits on in `dialogs`."""

    dialogs: Dialogs = field(default_factory=Dialogs)
    _task: asyncio.Task[dict[str, Any]] | None = None
    _tool: str | None = None

    def pending(self) -> dict[str, Any] | None:
        """The dialog the page's own call is waiting on, if any, as the page shows it."""
        waiting = self.dialogs.pending(PAGE)
        return waiting[0] if waiting else None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def tool(self) -> str | None:
        """The engine tool the page's call runs now, if one is running."""
        return self._tool if self.running else None

    async def run(self, tool: str, arguments: dict[str, Any], vendor: str | None) -> dict[str, Any]:
        """Start `tool` on an engine for `vendor`, and return once it asks the Analyst
        something (`dialog`) or is done (`result` or `error`). While a call is running, this
        returns where that call is instead of starting another."""
        if self._task is None or self._task.done():
            self._tool = tool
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
                      params: ElicitRequestParams) -> ElicitResult | ErrorData:
        try:
            return await self.dialogs.ask(params, origin=PAGE, call=self._tool)
        except UnknownDialog as error:
            return refusal(error)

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
