"""The app's own agent loop (ADR-0007): the Interview, run by the Workspace's model over the
engine's tools, in the Chat tab.

- The engine is started over stdio with the official MCP client, the way the plugin's host
  starts it, but for the Workspace's vendor (engine_process.py), so its notice names that
  vendor. Every tool call the model makes goes through it, so the engine's `llm_log.jsonl`
  records exactly what the model was sent.
- The system prompt is the server's instructions, a short preamble for what is particular
  to this host, and the body of the one SKILL.md both hosts share (frontmatter removed).
- Each reply is streamed to the page as it comes. The model's tool calls, several in one
  reply included, are run on the engine in order, and each result (an engine error too) is
  returned to the model with its call's id before the model is called again.
- Confirmation (ADR-0006): when a tool asks for the Analyst's Confirmation, the engine's
  dialog is shown in the page as a Confirm card, under the tool call that asked it and under
  Pending Confirmations, and answered there. The model never sees the card or its answer,
  only the tool's result as the engine returns it. A dialog the card cannot show is refused
  loudly: the chat says so, and nothing is confirmed.
- The chat is kept in the Workspace (chat_history.py) after every message, so the Analyst
  can close the app and resume. Each call's estimated cost is added to the session's, shown
  in the page and never capped (prices.py).
- Context: the system prompt and the tools are never trimmed. When a session grows long,
  the oldest tool results are taken out of what is sent first, then, if that is not enough,
  the oldest exchanges; the saved chat keeps everything.
"""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import secrets
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import Client, MCPError, StdioServerParameters
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult, ErrorData

from inventory_lens.app import llm, prices
from inventory_lens.app.chat_history import ChatSession, latest, new_id
from inventory_lens.app.engine_host import CHAT, Dialogs, UnknownDialog, refusal

# At most this many model calls answer one message from the Analyst, so a model that keeps
# calling tools without end is stopped. Not a spending cap: the Analyst carries on with a
# new message.
MAX_CALLS_PER_TURN = 60
# What is sent to the model, beyond the system prompt and the tools, is kept under about
# this many characters (some 100,000 tokens). Trimming goes in steps of TRIM_STEP tool
# results or exchanges, so that what is sent stays the same from call to call between
# steps, and the vendor's prompt cache keeps working.
CONTEXT_CHARACTERS = 360_000
TRIM_STEP = 8
KEEP_RECENT = 12  # the most recent messages, never trimmed
TRIMMED = ("[This earlier tool result was taken out to keep the conversation within its "
           "limit. Call the tool again if you need it.]")
NOT_RUN = "Not run: the Analyst stopped the reply before this tool call ran."
NOT_ANSWERED = ("No result: the engine stopped before answering this tool call. It may or "
                "may not have run; check with a reading tool before calling it again.")

LANGUAGE_NAMES = {"en": "English", "vi": "Vietnamese"}
# How long the engine may take to start before the chat says it could not.
ENGINE_START_TIMEOUT = 120.0


# --- the system prompt -------------------------------------------------------------------


def skill_text() -> str:
    """The Discovery SKILL.md the plugin also uses: packaged into the wheel from
    skills/discovery/SKILL.md, or read from the checkout when running from source."""
    packaged = importlib.resources.files("inventory_lens.app").joinpath("discovery/SKILL.md")
    if packaged.is_file():
        return packaged.read_text(encoding="utf-8")
    checkout = Path(__file__).resolve().parents[3] / "skills" / "discovery" / "SKILL.md"
    return checkout.read_text(encoding="utf-8")


def skill_body(text: str | None = None) -> str:
    """SKILL.md without its frontmatter."""
    text = skill_text() if text is None else text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2]
    return text.strip()


def preamble(folder: Path, workspace: Path, language: str) -> str:
    """What is particular to this host, before the shared instructions."""
    shown = LANGUAGE_NAMES.get(language, "English")
    return (
        "## This host: the Inventory Lens app\n\n"
        "You are the assistant in the Inventory Lens desktop app, talking with the Analyst "
        "in its Chat tab. You have only the Inventory Lens engine's tools, named as listed "
        "(no prefix): no file, shell or web tools. Wherever the instructions below say the "
        "Analyst's project folder or the working directory, it is "
        f"`{folder}`.\n\n"
        f"- The Analyst opened the Workspace `{workspace}` in the app. At the start of a "
        "session, call find_workspaces with the project folder and open that Workspace "
        "with open_workspace, as step 1 says, without asking which one to open. The app "
        "creates Workspaces and switches between them itself: never call open_workspace "
        "with `create`.\n"
        "- When a tool asks for the Analyst's Confirmation, the engine's dialog appears in "
        "the app's window and the Analyst answers it there; you see only the tool's result.\n"
        "- The app's Data tab shows the Workspace's status, Segmentation Runs and Run "
        "Comparisons from the engine; you may point the Analyst to it.\n"
        f"- The app's screens are in {shown}. Talk in the Analyst's language: {shown} until "
        "they write in another.\n"
        "- Write plain Markdown: short paragraphs, lists and tables. No HTML."
    )


def system_prompt(instructions: str, folder: Path, workspace: Path, language: str,
                  skill: str | None = None) -> str:
    """The server's instructions, the app's preamble, then SKILL.md's body."""
    return "\n\n".join(part for part in (
        instructions.strip(), preamble(folder, workspace, language), skill_body(skill))
        if part)


# --- the engine ----------------------------------------------------------------------------

Elicit = Callable[[ElicitRequestParams], Awaitable[ElicitResult | ErrorData]]


class EngineUnavailable(Exception):
    """The engine could not be started."""


class Engine:
    """The engine for one vendor, over stdio, with the official MCP client. A background
    task holds the connection open until `close`; closing it ends the engine, even in the
    middle of a tool call."""

    def __init__(self, vendor: str, elicit: Elicit,
                 server: StdioServerParameters | None = None) -> None:
        self.vendor = vendor
        self._elicit = elicit
        self._server = server or StdioServerParameters(
            command=sys.executable,
            args=["-m", "inventory_lens.app.engine_process", "--vendor", vendor])
        self._client: Client | None = None
        self._ready: asyncio.Future[None] | None = None
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.instructions = ""
        self.tools: list[Any] = []

    async def start(self) -> None:
        self._ready = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._serve())
        try:
            await asyncio.wait_for(asyncio.shield(self._ready), ENGINE_START_TIMEOUT)
        except asyncio.TimeoutError:
            await self.close()
            raise EngineUnavailable("The engine did not start in time.") from None

    async def _serve(self) -> None:
        assert self._ready is not None
        try:
            async with Client(self._server, elicitation_callback=self._dialog) as client:
                self.instructions = client.instructions or ""
                listed = await client.list_tools()
                self.tools = list(listed.tools)
                self._client = client
                self._ready.set_result(None)
                await self._stop.wait()
        except BaseException as error:  # noqa: BLE001 - told to the one waiting to start
            if not self._ready.done():
                self._ready.set_exception(EngineUnavailable(str(error) or type(error).__name__))
            if isinstance(error, asyncio.CancelledError):
                raise
        finally:
            self._client = None

    async def _dialog(self, context: ClientRequestContext,
                      params: ElicitRequestParams) -> ElicitResult | ErrorData:
        return await self._elicit(params)

    @property
    def running(self) -> bool:
        return self._client is not None and self._task is not None and not self._task.done()

    async def call(self, tool: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Run one tool call: (the result as the model is sent it, whether it is an error).
        The result is the engine's response as it logged it: its structured content as
        JSON, or its error message."""
        client = self._client
        if client is None:
            raise EngineUnavailable("The engine is not running.")
        try:
            result = await client.call_tool(tool, arguments)
        except MCPError as error:
            return str(error), True
        if result.is_error:
            return _text(result), True
        if result.structured_content is not None:
            return json.dumps(result.structured_content, ensure_ascii=False), False
        return _text(result), False

    async def close(self) -> None:
        self._stop.set()
        task = self._task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001 - it is being ended
                    pass


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


# --- what is sent: the context ---------------------------------------------------------------


def _size(message: dict[str, Any]) -> int:
    return len(json.dumps(message, ensure_ascii=False, default=str))


def for_model(messages: list[dict[str, Any]], limit: int = CONTEXT_CHARACTERS
              ) -> list[dict[str, Any]]:
    """The conversation as sent to the model: whole while it fits in `limit` characters;
    otherwise with the oldest tool results replaced by a note, then the oldest exchanges
    left out, a step at a time. The most recent messages are always sent whole."""
    total = sum(_size(message) for message in messages)
    if total <= limit:
        return messages
    sent = list(messages)
    recent = max(len(sent) - KEEP_RECENT, 0)
    old_results = [index for index in range(recent) if sent[index].get("role") == "tool"
                   and sent[index].get("content") != TRIMMED]
    while total > limit and old_results:
        for index in old_results[:TRIM_STEP]:
            before = _size(sent[index])
            sent[index] = {**sent[index], "content": TRIMMED}
            total += _size(sent[index]) - before
        old_results = old_results[TRIM_STEP:]
    while total > limit:
        starts = [index for index, message in enumerate(sent) if message.get("role") == "user"]
        keep_from = max(len(sent) - KEEP_RECENT, 0)
        later = [index for index in starts[1:] if index <= keep_from]
        if not later:
            break
        cut = later[min(TRIM_STEP, len(later)) - 1]
        total -= sum(_size(message) for message in sent[:cut])
        sent = sent[cut:]
    return sent


# --- what the page shows -----------------------------------------------------------------


def _content_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text") or "") for part in content
                       if isinstance(part, dict) and part.get("type") == "text")
    return ""


def _tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    calls = message.get("tool_calls")
    return [call for call in calls if isinstance(call, dict)] if isinstance(calls, list) else []


def _call_name(call: dict[str, Any]) -> str:
    function = call.get("function")
    return str(function.get("name") or "") if isinstance(function, dict) else ""


def shown_reply(message: dict[str, Any]) -> dict[str, Any]:
    """An assistant message as the page shows it: its text and the tools it called."""
    return {"role": "assistant", "text": _content_text(message),
            "tools": [{"id": str(call.get("id") or ""), "name": _call_name(call),
                       "state": "running"} for call in _tool_calls(message)]}


def shown_session(session: ChatSession) -> list[dict[str, Any]]:
    """The session's messages as the page shows them: the Analyst's, the model's text, and
    each tool call with how it went. Tool results themselves are not shown."""
    items: list[dict[str, Any]] = []
    chips: dict[str, dict[str, Any]] = {}
    for record in session.records:
        if record.get("type") != "message":
            continue
        message = record["message"]
        role = message.get("role")
        if role == "user":
            items.append({"role": "user", "text": _content_text(message)})
        elif role == "assistant":
            item = shown_reply(message)
            for chip in item["tools"]:
                chips[chip["id"]] = chip
            items.append(item)
        elif role == "tool":
            chip = chips.get(str(message.get("tool_call_id") or ""))
            if chip is not None:
                chip["state"] = str(record.get("tool_state") or "done")
    return items


def shown_cost(session: ChatSession | None) -> dict[str, Any]:
    if session is None:
        return {"usd": 0.0, "calls": 0, "unpriced_calls": 0, "input_tokens": 0,
                "cached_tokens": 0, "output_tokens": 0}
    usage = session.usage
    return {"usd": round(session.cost_usd, 6), "calls": len(session.spend),
            "unpriced_calls": session.unpriced_calls, "input_tokens": usage.input_tokens,
            "cached_tokens": usage.cached_tokens, "output_tokens": usage.output_tokens}


# --- the events the page follows ---------------------------------------------------------


class Feed:
    """What happened in the chat, in order, for the page to follow: each event has a
    sequence number, and the page asks for those after the last it saw."""

    KEEP = 5000

    def __init__(self) -> None:
        self.id = secrets.token_urlsafe(8)
        self.events: list[dict[str, Any]] = []
        self.last = 0
        self._changed = asyncio.Event()

    def emit(self, kind: str, **data: Any) -> None:
        self.last += 1
        self.events.append({"seq": self.last, "type": kind, **data})
        del self.events[:-self.KEEP]
        self._changed.set()

    async def after(self, seq: int, timeout: float) -> list[dict[str, Any]]:
        """The events after `seq`, waiting up to `timeout` seconds for one."""
        if self.last <= seq:
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), timeout)
            except asyncio.TimeoutError:
                pass
        return [event for event in self.events if event["seq"] > seq]


# --- one turn of the loop -------------------------------------------------------------------


@dataclass
class Turn:
    """Answers one message from the Analyst: model calls and tool calls until the model
    replies without calling a tool."""

    session: ChatSession
    model: llm.Model
    price_model: str  # the app's model id, for the price table
    engine: Engine
    system: str
    feed: Feed
    save: Callable[[], Awaitable[None]]
    partial: list[str] = field(default_factory=list)
    running: str | None = None  # the id of the tool call running on the engine

    @property
    def tools(self) -> list[dict[str, Any]]:
        return llm.tools_for(self.engine.tools)

    async def run(self, text: str) -> None:
        self.session.add_message({"role": "user", "content": text})
        await self.save()
        self.feed.emit("user", item={"role": "user", "text": text})
        tools = self.tools
        for _ in range(MAX_CALLS_PER_TURN):
            self.partial.clear()
            reply = await self.model.complete(
                self.system, for_model(self.session.messages), tools,
                on_text=self._text, on_retry=self._retry)
            cost = prices.cost(self.price_model, reply.usage)
            self.session.add_message(reply.message)
            self.session.add_spend(self.price_model, reply.usage, cost)
            await self.save()
            self.partial.clear()
            self.feed.emit("reply", item=shown_reply(reply.message))
            self.feed.emit("cost", cost=shown_cost(self.session))
            calls = _tool_calls(reply.message)
            if not calls:
                return
            for call in calls:
                await self._run(call)
        self.feed.emit("limit", calls=MAX_CALLS_PER_TURN)

    def _text(self, delta: str) -> None:
        self.partial.append(delta)
        self.feed.emit("text", text=delta)

    def _retry(self, wait: float, code: str) -> None:
        self.partial.clear()
        self.feed.emit("retry", wait=wait, code=code)

    async def _run(self, call: dict[str, Any]) -> None:
        call_id = str(call.get("id") or "")
        name = _call_name(call)
        function = call.get("function")
        raw = function.get("arguments") if isinstance(function, dict) else None
        try:
            arguments = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            # Never reaches the engine, so nothing is logged: the model is told why.
            result, is_error = (f"The arguments for {name} were not a JSON object, so the "
                                "tool was not called. Send them as a JSON object."), True
        else:
            self.running = call_id
            try:
                result, is_error = await self.engine.call(name, arguments)
            finally:
                self.running = None
        state = "error" if is_error else "done"
        self.session.add_message({"role": "tool", "tool_call_id": call_id, "content": result},
                                 tool_state=state)
        await self.save()
        self.feed.emit("tool", id=call_id, name=name, state=state)

    def unanswered_calls(self) -> list[dict[str, Any]]:
        """The tool calls of the last reply that have no result yet."""
        answered = {str(message.get("tool_call_id")) for message in self.session.messages
                    if message.get("role") == "tool"}
        for message in reversed(self.session.messages):
            if message.get("role") == "assistant":
                return [call for call in _tool_calls(message)
                        if str(call.get("id") or "") not in answered]
        return []


# --- the chat, as the app holds it ------------------------------------------------------------

ModelFactory = Callable[[str, str, str], llm.Model]  # (provider id, LiteLLM model, key)
EngineFactory = Callable[[str, Elicit], Engine]  # (vendor, dialogs)


def litellm_model(provider: str, model: str, key: str) -> llm.Model:
    return llm.LiteLLMModel(provider, model, key)


@dataclass
class Chat:
    """The chat for the Workspace open in the app: its session (resumed from the Workspace
    when there is one with the same provider and model), the engine it talks to, the turn
    running, if any, and the events the page follows."""

    dialogs: Dialogs
    app_version: str
    model_factory: ModelFactory = litellm_model
    engine_factory: EngineFactory = Engine
    session: ChatSession | None = None
    feed: Feed = field(default_factory=Feed)
    _engine: Engine | None = None
    _task: asyncio.Task[None] | None = None
    _turn: Turn | None = None

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def current(self, workspace: Path, provider: str, model: str) -> ChatSession:
        """The session for `workspace` with `provider` and `model`: the one held, the latest
        one kept in the Workspace, or a new one (written once it has a message)."""
        held = self.session
        if held is not None and (held.workspace, held.provider, held.model) == (
                workspace, provider, model):
            return held
        found = latest(workspace, provider, model)
        self.session = found or ChatSession(workspace, new_id(), provider, model,
                                            self.app_version)
        self.feed = Feed()
        return self.session

    def view(self, workspace: Path | None, provider: str | None, model: str | None
             ) -> dict[str, Any]:
        """The chat as the page draws it, and where its events are."""
        session = None
        if workspace is not None and provider is not None and model is not None:
            session = self.current(workspace, provider, model)
        turn = self._turn
        return {"feed": self.feed.id, "cursor": self.feed.last, "busy": self.busy,
                "session": session.id if session is not None else None,
                "started_at": session.started_at if session is not None else None,
                "items": shown_session(session) if session is not None else [],
                "partial": "".join(turn.partial) if turn is not None and self.busy else "",
                "cost": shown_cost(session), "dialogs": self.dialogs.pending(CHAT)}

    async def send(self, workspace: Path, provider: str, vendor: str, model: str,
                   litellm_name: str, key: str, text: str, language: str) -> None:
        """Start answering the Analyst's `text`; the page follows it through the feed."""
        session = self.current(workspace, provider, model)
        self._task = asyncio.create_task(self._answer(
            session, vendor, model, litellm_name, key, text, language))

    async def _engine_for(self, vendor: str) -> Engine:
        engine = self._engine
        if engine is not None and engine.vendor == vendor and engine.running:
            return engine
        if engine is not None:
            await engine.close()
        self._engine = None
        engine = self.engine_factory(vendor, self._dialog)
        await engine.start()
        self._engine = engine
        return engine

    async def _dialog(self, params: ElicitRequestParams) -> ElicitResult | ErrorData:
        """The chat's engine asks for the Analyst's Confirmation: the page shows the dialog
        as a Confirm card under the tool call that asked it, and the answer goes back to the
        engine only. A dialog the card cannot show is refused, and the chat says so."""
        shown: dict[str, Any] = {}
        feed = self.feed
        turn = self._turn

        def on_shown(dialog: dict[str, Any]) -> None:
            shown.update(dialog)
            feed.emit("dialog", dialog=dialog)

        try:
            return await self.dialogs.ask(params, on_shown, origin=CHAT,
                                          tool=turn.running if turn is not None else None)
        except UnknownDialog as error:
            feed.emit("dialog_refused", reason=str(error))
            return refusal(error)
        finally:
            if shown:
                feed.emit("dialog_closed", id=shown["id"])

    async def _answer(self, session: ChatSession, vendor: str, model: str,
                      litellm_name: str, key: str, text: str, language: str) -> None:
        feed = self.feed
        turn: Turn | None = None
        try:
            try:
                engine = await self._engine_for(vendor)
            except EngineUnavailable as error:
                feed.emit("error", code="engine", reason=str(error))
                return
            await asyncio.to_thread(llm.load)  # slow the first time: off the event loop
            system = system_prompt(engine.instructions, session.workspace.parent,
                                   session.workspace, language)
            turn = Turn(session, self.model_factory(session.provider, litellm_name, key),
                        model, engine, system, feed, lambda: _save(session))
            self._turn = turn
            await turn.run(text)
        except asyncio.CancelledError:
            self.dialogs.close(CHAT)
            await _close_unanswered(turn, NOT_RUN, "not_run")
            feed.emit("stopped")
        except llm.ProviderError as error:
            feed.emit("error", code=error.code, reason=llm.scrub(str(error), key))
        except Exception as error:  # noqa: BLE001 - shown in the page, the app carries on
            # The engine ended in the middle of a call (or something unforeseen): every
            # call still waiting gets a result, so the conversation stays one the vendor
            # takes, and the engine is started afresh for the next message.
            await _close_unanswered(turn, NOT_ANSWERED, "error")
            await self.close_engine()
            feed.emit("error", code="engine" if isinstance(error, EngineUnavailable)
                      or isinstance(error, (OSError, EOFError)) else "failed",
                      reason=llm.scrub(str(error) or type(error).__name__, key))
        finally:
            self._turn = None
            feed.emit("idle", cost=shown_cost(session))

    async def stop(self) -> None:
        """Stop the running turn. The engine is ended too, even in the middle of a tool
        call, and started again for the next message."""
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except BaseException:  # noqa: BLE001 - it was stopped
            pass
        await self.close_engine()

    async def close_engine(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            await engine.close()

    async def reset(self) -> None:
        """Forget the session held (another Workspace, provider or model): stop any turn and
        end the engine. The session's file stays in its Workspace."""
        await self.stop()
        await self.close_engine()
        self.session = None
        self.feed = Feed()

    async def new_session(self, workspace: Path, provider: str, model: str) -> None:
        """Start a new session; the one before stays in the Workspace."""
        await self.stop()
        self.session = ChatSession(workspace, new_id(), provider, model, self.app_version)
        self.feed = Feed()


async def _close_unanswered(turn: Turn | None, note: str, state: str) -> None:
    """Give each tool call of the last reply still without a result `note` as its result."""
    if turn is None:
        return
    unanswered = turn.unanswered_calls()
    for call in unanswered:
        call_id = str(call.get("id") or "")
        turn.session.add_message({"role": "tool", "tool_call_id": call_id, "content": note},
                                 tool_state=state)
        turn.feed.emit("tool", id=call_id, name=_call_name(call), state=state)
    if unanswered:
        await turn.save()


async def _save(session: ChatSession) -> None:
    await asyncio.to_thread(session.save)
