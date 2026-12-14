"""Confirm cards (#92, ADR-0006): the app shows each of the engine's dialogs as a Confirm card,
in the chat under the tool call that asked it and under Pending Confirmations, and its answer
goes to the engine only, never to the model.

Against the real engine, on both shapes of its dialog (protocol 2026-07-28's input-required
results and the older `elicitation/create`): every confirming tool's dialog becomes a card
with the engine's message exactly as sent; Accept with the "Confirm" box ticked confirms;
Accept without it, Decline and Cancel do not; a text field (a Discrepancy's resolution)
reaches the engine as the Analyst wrote it. Through the whole app, the model's messages never
hold the card or its answer, only the confirming tool's result. A dialog the card cannot
show is refused loudly, and each dialog is answered once, by its id.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import (
    ElicitRequestFormParams, ElicitRequestParams, ElicitRequestURLParams, ElicitResult, ErrorData,
)

from conftest import Engine
from inventory_lens import server as engine_server
from inventory_lens.app import agent
from inventory_lens.app.engine_host import CHAT, PAGE, Dialogs, UnknownDialog, form_of
from test_app_chat import (  # noqa: F401 - the page's quick event waits, as a fixture
    MAPPING, FakeModel, call, calling, quick_events, ready_workspace, saying, send,
    until_idle, use_model,
)
from test_app_server import Running, app  # noqa: F401 - the running app, as a fixture
from test_confirmation import GATED, Gated, _baseline, _files
from test_weekly_check import _exports, _with_weekly_check, windows  # noqa: F401

pytestmark = pytest.mark.anyio


async def _set_weekly_check(engine: Engine, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    workspace = await _baseline(engine, tmp_path)
    return workspace, {"export_folder": str(_exports(tmp_path))}


async def _remove_weekly_check(engine: Engine, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    workspace, _ = await _with_weekly_check(engine, tmp_path)
    return workspace, {}


# Every tool that asks for the Analyst's Confirmation: test_confirmation's, and the Weekly
# Check's two, on a Windows computer whose Task Scheduler is recorded.
CONFIRMING = [*GATED, Gated("set_weekly_check", _set_weekly_check),
              Gated("remove_weekly_check", _remove_weekly_check)]
CONFIRMING_IDS = [gated.tool for gated in CONFIRMING]
WINDOWS_ONLY = {"set_weekly_check", "remove_weekly_check"}


@pytest.fixture
def confirming(request: pytest.FixtureRequest) -> Gated:
    gated: Gated = request.param
    if gated.tool in WINDOWS_ONLY:
        request.getfixturevalue("windows")
    return gated


@dataclass
class Asked:
    """One confirming call made through the app's own chat dialogs: the card the page was
    given, the message the engine sent, and the tool's result."""

    card: dict[str, Any]
    sent: str
    result: Any


AnswerCard = Callable[[dict[str, Any]], tuple[str, dict[str, Any]]]


async def through_a_card(tool: str, arguments: dict[str, Any], answer: AnswerCard,
                         protocol: str = "auto") -> Asked:
    """Call `tool` on a fresh engine whose dialogs go through the app's chat (`Chat._dialog`
    into `Dialogs`), and answer its card with `answer`, through `Dialogs.answer` as the
    page's call does."""
    dialogs = Dialogs()
    chat = agent.Chat(dialogs, "test")
    sent: list[str] = []

    async def callback(context: ClientRequestContext,
                       params: ElicitRequestParams) -> ElicitResult | ErrorData:
        sent.append(params.message)
        return await chat._dialog(params)

    cards: list[dict[str, Any]] = []

    async def analyst() -> None:
        while not dialogs.pending():
            await asyncio.sleep(0.01)
        (card,) = dialogs.pending()
        cards.append(card)
        action, content = answer(card)
        assert dialogs.answer(card["id"], action, content) is None
        # Answered once: the same card cannot be answered again.
        assert dialogs.answer(card["id"], "accept", {"confirm": True}) == "no_dialog"

    # The engine as the setup's host started it (no vendor), so its notice still stands.
    async with Client(engine_server.create_server(None, llm_log=False), mode=protocol,
                      elicitation_callback=callback) as client:
        answering = asyncio.create_task(analyst())
        result = await client.call_tool(tool, arguments)
        if not answering.done():
            answering.cancel()
            raise AssertionError(f"{tool} showed no card: {_text(result)}")
        await answering
    (card,) = cards
    (message,) = sent
    assert dialogs.pending() == []
    assert [event["type"] for event in chat.feed.events] == ["dialog", "dialog_closed"]
    return Asked(card, message, result)


def _text(result: Any) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)


def ticked(card: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Accept with the Confirm box ticked and every other field as the card fills it in."""
    content = {field["name"]: field["default"] for field in card["fields"]
               if field["default"] is not None}
    return "accept", {**content, "confirm": True}


# --- every confirming tool's dialog is a card ---------------------------------------------------


@pytest.mark.parametrize("protocol", ["auto", "legacy"], ids=["2026-07-28", "elicitation-create"])
@pytest.mark.parametrize("confirming", CONFIRMING, ids=CONFIRMING_IDS, indirect=True)
async def test_every_confirming_tools_dialog_is_a_card_and_accept_with_the_tick_confirms(
    engine: Engine, tmp_path: Path, confirming: Gated, protocol: str
) -> None:
    workspace, arguments = await confirming.setup(engine, tmp_path)
    before = _files(workspace)

    asked = await through_a_card(confirming.tool, {"workspace": workspace, **arguments},
                                 ticked, protocol)

    card = asked.card
    assert card["message"] == asked.sent  # exactly as the engine sent it
    assert card["origin"] == CHAT
    fields = {field["name"]: field for field in card["fields"]}
    assert fields["confirm"]["type"] == "boolean"
    assert fields["confirm"]["default"] is False  # the Analyst ticks it
    assert {field["type"] for field in card["fields"]} <= {"boolean", "string"}
    assert not asked.result.is_error, _text(asked.result)
    confirmed = dict(asked.result.structured_content or {})
    if "confirmed_via" in confirmed:
        assert confirmed["confirmed_via"] == "elicitation"
    assert _files(workspace) != before


@pytest.mark.parametrize("answer", [
    lambda card: ("accept", {**ticked(card)[1], "confirm": False}),
    lambda card: ("accept", {}),
    lambda card: ("decline", {"confirm": True}),
    lambda card: ("cancel", {"confirm": True}),
], ids=["accept-unticked", "accept-untouched", "decline", "cancel"])
@pytest.mark.parametrize("confirming", CONFIRMING, ids=CONFIRMING_IDS, indirect=True)
async def test_accept_without_the_tick_decline_and_cancel_confirm_nothing(
    engine: Engine, tmp_path: Path, confirming: Gated, answer: AnswerCard
) -> None:
    workspace, arguments = await confirming.setup(engine, tmp_path)
    before = _files(workspace)

    asked = await through_a_card(confirming.tool, {"workspace": workspace, **arguments}, answer)

    assert asked.result.is_error
    assert "nothing changed" in _text(asked.result).lower()
    assert _files(workspace) == before


@pytest.mark.parametrize("protocol", ["auto", "legacy"], ids=["2026-07-28", "elicitation-create"])
async def test_a_text_field_on_the_card_reaches_the_engine_as_the_analyst_wrote_it(
    engine: Engine, tmp_path: Path, protocol: str
) -> None:
    (gated,) = [gated for gated in CONFIRMING if gated.tool == "resolve_discrepancy"]
    workspace, arguments = await gated.setup(engine, tmp_path)
    own_words = "Checked with IT: our 2024 export was never sent, only 2025 is in the files."

    def analyst(card: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        (resolution,) = [field for field in card["fields"] if field["name"] == "resolution"]
        assert resolution["type"] == "string"
        assert resolution["default"] == arguments["resolution"]  # the consultant's wording
        return "accept", {"confirm": True, "resolution": own_words}

    asked = await through_a_card("resolve_discrepancy", {"workspace": workspace, **arguments},
                                 analyst, protocol)

    assert not asked.result.is_error, _text(asked.result)
    interview = yaml.safe_load((Path(workspace) / "interview.yaml").read_text(encoding="utf-8"))
    (stored,) = interview["discrepancies"]
    assert (stored["resolution"], stored["status"]) == (own_words, "resolved")


# --- through the whole app: the model never sees the card -----------------------------------------


def discrepancy_open(workspace: Path) -> None:
    """The Field Mapping confirmed and one Discrepancy recorded, through the engine directly
    (no model, nothing logged)."""

    async def accept(context: ClientRequestContext, params: ElicitRequestParams) -> ElicitResult:
        return ElicitResult(action="accept", content={"confirm": True})

    async def setup() -> None:
        async with Client(engine_server.create_server("Google", llm_log=False),
                          elicitation_callback=accept) as client:
            for path in sorted((workspace.parent / "data").iterdir()):
                result = await client.call_tool(
                    "register_data_source", {"workspace": str(workspace), "path": str(path)})
                assert not result.is_error, result
            for tool, arguments in (
                    ("validate_field_mapping", {"mapping": MAPPING}),
                    ("confirm_field_mapping", {}),
                    ("record_discrepancy", {"measure": "history_days",
                                            "statement": "We keep two years of history."})):
                result = await client.call_tool(tool, {"workspace": str(workspace), **arguments})
                assert not result.is_error, result

    asyncio.run(setup())


def test_in_the_app_the_card_and_its_answer_never_reach_the_model(app: Running) -> None:
    workspace = ready_workspace(app, data="criticality-rules")
    discrepancy_open(workspace)
    consultant = "The Analyst said two years; the files hold one."
    own_words = "My own words: the 2024 export was never sent to Inventory Lens."
    model = FakeModel([
        calling(call("c1", "resolve_discrepancy", workspace=str(workspace), discrepancy=1,
                      resolution=consultant)),
        saying("The Discrepancy is resolved."),
    ])
    use_model(app, model)
    shown: list[dict[str, Any]] = []

    def analyst(card: dict[str, Any]) -> dict[str, Any]:
        shown.append(card)
        # The same card, open in the chat and under Pending Confirmations.
        assert app.call("chat")["chat"]["dialogs"] == [card]
        assert app.call("state")["dialogs"] == [card]
        return {"action": "accept", "content": {"confirm": True, "resolution": own_words}}

    events = until_idle(app, send(app, "I checked, please resolve it.")["chat"], answer=analyst)

    (card,) = shown
    assert (card["origin"], card["tool"]) == ("chat", "c1")  # under the call that asked it
    assert "We keep two years of history." in card["message"]
    assert [e["type"] for e in events if e["type"].startswith("dialog")] == [
        "dialog", "dialog_closed"]
    # Answered in one place, it is closed everywhere, and cannot be answered again.
    assert app.call("state")["dialogs"] == []
    assert app.call("chat")["chat"]["dialogs"] == []
    assert app.call("dialog", {"id": card["id"], "action": "accept",
                               "content": {"confirm": True}})["error"] == "no_dialog"
    interview = yaml.safe_load((workspace / "interview.yaml").read_text(encoding="utf-8"))
    assert interview["discrepancies"][0]["resolution"] == own_words
    # The model's messages hold nothing of the card: not its message, not its id; and the
    # Analyst's answer only inside the confirming tool's own result, as the engine returned it.
    (result,) = [m for m in model.requests[1]["messages"] if m["role"] == "tool"]
    assert result["tool_call_id"] == "c1"
    for request in model.requests:
        sent = json.dumps(request, ensure_ascii=False)
        assert card["message"] not in sent and card["id"] not in sent
        for message in request["messages"]:
            if own_words in json.dumps(message, ensure_ascii=False):
                assert message.get("role") == "tool", message
    assert own_words in result["content"]
    assert "elicitation" in result["content"]  # how the engine says it was confirmed


def test_a_chats_card_closes_when_the_chat_stops_and_the_notices_is_answered_by_its_id(
        app: Running) -> None:
    """Changing the model stops the chat, which closes its card (the engine is told the
    Analyst closed it); the page's own call then shows the notice's card, which only its
    own id answers."""
    workspace = ready_workspace(app, data="criticality-rules")
    discrepancy_open(workspace)
    model = FakeModel([
        calling(call("c1", "resolve_discrepancy", workspace=str(workspace), discrepancy=1,
                      resolution="Checked.")),
        saying("Stopped."),
    ])
    use_model(app, model)
    send(app, "Resolve it")
    deadline = time.monotonic() + 30
    while not app.call("state")["dialogs"]:
        assert time.monotonic() < deadline, "no card was shown"
        time.sleep(0.05)
    app.call("llm", {"provider": "anthropic", "model": "claude-sonnet-5-5"})  # stops the chat
    assert app.call("state")["dialogs"] == []
    notice = app.call("notice")["dialog"]
    assert notice["origin"] == PAGE
    assert app.call("state")["dialogs"] == [notice]
    assert app.call("dialog", {"id": notice["id"] + "x", "action": "decline"})["error"] == \
        "no_dialog"
    assert app.call("dialog", {"id": notice["id"], "action": "cancel"})["error"]
    assert app.call("state")["dialogs"] == []


# --- the cards as Dialogs holds them ------------------------------------------------------------


def _form(**properties: dict[str, Any]) -> ElicitRequestFormParams:
    return ElicitRequestFormParams(message="Inventory Lens: confirm this.", requested_schema={
        "type": "object", "properties": properties})


CONFIRM = {"type": "boolean", "title": "Confirm", "default": False}


async def test_several_cards_are_open_at_once_and_each_is_answered_once_by_its_id() -> None:
    dialogs = Dialogs()
    notice = asyncio.create_task(dialogs.ask(_form(confirm=CONFIRM), origin=PAGE))
    chat = asyncio.create_task(dialogs.ask(_form(confirm=CONFIRM), origin=CHAT, tool="c7"))
    while len(dialogs.pending()) < 2:
        await asyncio.sleep(0)
    first, second = dialogs.pending()
    assert (first["origin"], second["origin"], second["tool"]) == (PAGE, CHAT, "c7")
    assert dialogs.pending(CHAT) == [second]

    assert dialogs.answer("not-a-card", "accept", {"confirm": True}) == "no_dialog"
    assert dialogs.answer(second["id"], "press", {}) == "bad_answer"
    assert dialogs.answer(second["id"], "accept", {"confirm": "yes", "extra": 1}) is None
    assert dialogs.answer(second["id"], "decline", {}) == "no_dialog"
    answered = await chat
    assert (answered.action, answered.content) == ("accept", {"confirm": False})
    assert dialogs.pending() == [first]

    dialogs.close(CHAT)  # stopping the chat leaves the page's own card open
    assert dialogs.pending() == [first]
    dialogs.close()
    assert (await notice).action == "cancel"
    assert dialogs.pending() == []


@pytest.mark.parametrize("params", [
    ElicitRequestURLParams(message="Open this page", url="https://example.com/confirm",
                           elicitation_id="e1"),
    _form(confirm=CONFIRM, count={"type": "number"}),
    _form(confirm=CONFIRM, choice={"type": "string", "enum": ["a", "b"]}),
    _form(confirm=CONFIRM, when={"type": "string", "oneOf": [{"const": "a"}]}),
    ElicitRequestFormParams(message="", requested_schema={"type": "object", "properties": {
        "confirm": CONFIRM}}),
    ElicitRequestFormParams(message="Confirm", requested_schema={"type": "array"}),
], ids=["url-mode", "number", "enum", "one-of", "no-message", "not-an-object"])
async def test_a_dialog_the_card_cannot_show_is_refused_loudly(params: ElicitRequestParams) -> None:
    with pytest.raises(UnknownDialog):
        form_of(params)
    dialogs = Dialogs()
    chat = agent.Chat(dialogs, "test")

    answer = await chat._dialog(params)

    # The engine is told the app refused the dialog (never a cancel, which would read as
    # the Analyst closing it), the chat says so, and no card was shown.
    assert isinstance(answer, ErrorData)
    assert "cannot show" in answer.message and "Nothing was confirmed" in answer.message
    assert [event["type"] for event in chat.feed.events] == ["dialog_refused"]
    assert dialogs.pending() == []


async def test_the_card_shows_the_engines_message_and_fields_as_sent() -> None:
    message = "Inventory Lens: confirm this.\n\n  - kept exactly, spaces and all  \n"
    dialogs = Dialogs()
    asking = asyncio.create_task(dialogs.ask(ElicitRequestFormParams(
        message=message, requested_schema={"type": "object", "properties": {
            "confirm": {**CONFIRM, "description": "Tick to confirm."},
            "resolution": {"type": "string", "title": "Resolution", "default": "As written"}}}),
        origin=CHAT))
    while not dialogs.pending():
        await asyncio.sleep(0)
    (card,) = dialogs.pending()
    assert card["message"] == message
    assert card["fields"] == [
        {"name": "confirm", "type": "boolean", "title": "Confirm",
         "description": "Tick to confirm.", "default": False},
        {"name": "resolution", "type": "string", "title": "Resolution", "description": "",
         "default": "As written"}]
    dialogs.answer(card["id"], "accept", {"confirm": True})
    assert (await asking).content == {"confirm": True, "resolution": "As written"}


def test_the_page_draws_cards_in_the_chat_and_under_pending_confirmations() -> None:
    page = (Path(agent.__file__).with_name("page.html")).read_text(encoding="utf-8")
    assert 'id="pending-cards"' in page and 'id="notice-cards"' in page
    assert "<dialog" not in page  # no modal: the card is the one way to answer
    for place in ('cardIn("pending"', 'cardIn("chat"', 'cardIn("setup"'):
        assert place in page
    assert 'call("dialog", {id, action, content})' in page

