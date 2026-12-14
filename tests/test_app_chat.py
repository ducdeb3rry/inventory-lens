"""The app's agent loop (#91, ADR-0007): the Workspace's model over the engine's tools, in the
Chat tab, with the chat kept in the Workspace and each session's estimated cost.

The model is a fake that plays scripted replies and keeps every request it gets; everything
else is real: the app's server on 127.0.0.1 spoken to as the page speaks to it, and the
engine the chat starts over stdio for the Workspace's vendor. So these tests see what the
model would be sent, what the page would show and what lands in the Workspace."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult

from inventory_lens import server as engine
from inventory_lens.app import agent, chat_history, llm, prices, web
from inventory_lens.app.prices import Usage
from synthetic import generate
from test_app_server import Running, app  # noqa: F401 - the running app, as a fixture

PASSWORD = "a long enough password"
GEMINI_KEY = "AIzaSyTEST-GEMINI-KEY-abcdefghijklmnop"
CLAUDE_KEY = "sk-ant-api03-THIS-IS-A-TEST-KEY-0123456789"
SIGNATURE = "CiQB0e2Kb3J0aG91Z2h0LXNpZ25hdHVyZS1rZXB0LWV4YWN0bHk="

Step = dict[str, Any] | Exception | Callable[[list[dict[str, Any]]], dict[str, Any]]


@dataclass
class FakeModel:
    """Plays the model: each call takes the next scripted reply (an assistant message, an
    error to raise, or a function of the messages sent), streams its text in pieces, and
    reports the scripted usage. Every request is kept as it was sent."""

    script: list[Step]
    usage: list[Usage] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    hold: asyncio.Event | None = None  # when set, a call waits for it

    async def complete(self, system: str, messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]], on_text: llm.TextSink,
                       on_retry: llm.RetrySink) -> llm.Reply:
        self.requests.append({"system": system, "messages": copy.deepcopy(messages),
                              "tools": tools})
        if self.hold is not None:
            await self.hold.wait()
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        message = step(messages) if callable(step) else step
        text = message.get("content")
        if isinstance(text, str):
            for start in range(0, len(text), 5):
                on_text(text[start:start + 5])
        usage = self.usage.pop(0) if self.usage else Usage(1000, 0, 0, 50, 10)
        return llm.Reply({"role": "assistant", **copy.deepcopy(message)}, usage)


def call(call_id: str, tool: str, **arguments: Any) -> dict[str, Any]:
    return {"id": call_id, "type": "function",
            "function": {"name": tool, "arguments": json.dumps(arguments)}}


def calling(*calls: dict[str, Any], text: str | None = None) -> dict[str, Any]:
    return {"content": text, "tool_calls": list(calls)}


def saying(text: str) -> dict[str, Any]:
    return {"content": text}


@pytest.fixture(autouse=True)
def quick_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page's wait for new events, shortened so a test never waits on an idle chat."""
    monkeypatch.setattr(web, "EVENTS_WAIT", 1.0)


def use_model(app: Running, model: FakeModel) -> None:
    def factory(provider: str, name: str, key: str) -> llm.Model:
        model.keys.append(key)
        return model
    app.state.the_chat.model_factory = factory


def ready_workspace(app: Running, provider: str = "gemini", data: str | None = None) -> Path:
    """A Workspace open in the app, with a provider and model chosen, its key set and the
    notice naming its vendor agreed to in the engine's dialog: the chat is ready."""
    folder = app.tmp / "project"
    folder.mkdir(exist_ok=True)
    if data is not None:
        generate(data, folder / "data", seed=1)
    created = app.call("create", {"workspace": str(folder / "inventory-lens"),
                                  "organization": "Acme 3PL"})
    model = {"gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-5-5"}[provider]
    app.call("llm", {"provider": provider, "model": model})
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    app.call("keys-set", {"provider": provider,
                          "key": GEMINI_KEY if provider == "gemini" else CLAUDE_KEY})
    asked = app.call("notice")
    app.call("dialog", {"id": asked["dialog"]["id"], "action": "accept",
                        "content": {"confirm": True}})
    assert app.call("chat")["llm"]["ready"] is True
    return Path(created["workspace"]["workspace"])


def send(app: Running, text: str) -> dict[str, Any]:
    sent = app.call("chat-send", {"text": text})
    assert "error" not in sent, sent
    return sent


def until_idle(app: Running, seen: dict[str, Any] | None = None,
               answer: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
               timeout: float = 60) -> list[dict[str, Any]]:
    """Follow the chat's events as the page does until the turn is over; `answer` answers
    each engine dialog as the Analyst would in the page."""
    view = seen or app.call("chat")["chat"]
    cursor, events = view["cursor"], []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = app.call("chat-events", {"feed": view["feed"], "after": cursor})
        assert "reset" not in got, got
        for event in got["events"]:
            cursor = event["seq"]
            events.append(event)
            if event["type"] == "dialog" and answer is not None:
                given = answer(event["dialog"])
                if given is not None:
                    assert app.call("dialog", {"id": event["dialog"]["id"], **given}).get(
                        "answered") is True
            if event["type"] == "idle":
                return events
    raise AssertionError(f"the turn did not end: {events}")


def log_entries(workspace: Path) -> list[dict[str, Any]]:
    path = workspace / "llm_log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def chat_files(workspace: Path) -> list[Path]:
    return sorted((workspace / "chat").glob("*.jsonl"))


# --- a tool call goes through the engine, and its result back to the model --------------------


def test_the_models_tool_calls_run_on_the_engine_and_their_results_go_back(app: Running) -> None:
    workspace = ready_workspace(app)
    folder = workspace.parent
    model = FakeModel([
        # Two calls in one reply (parallel tool calls): both run, in order, before the
        # model is called again, each result with its own call's id.
        calling(call("c1", "find_workspaces", folder=str(folder)),
                call("c2", "open_workspace", workspace=str(workspace)),
                text="I'll look for your Workspace."),
        saying("Found **Acme 3PL**. Shall we start?"),
    ])
    use_model(app, model)

    view = send(app, "Hello, let's start.")["chat"]
    events = until_idle(app, view)

    assert [event["type"] for event in events if event["type"] != "text"] == [
        "user", "reply", "cost", "tool", "tool", "reply", "cost", "idle"]
    assert [(e["id"], e["state"]) for e in events if e["type"] == "tool"] == [
        ("c1", "done"), ("c2", "done")]
    streamed = "".join(e["text"] for e in events if e["type"] == "text")
    assert streamed == "I'll look for your Workspace.Found **Acme 3PL**. Shall we start?"

    second = model.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "tool", "tool"]
    found, opened = second[2], second[3]
    assert (found["tool_call_id"], opened["tool_call_id"]) == ("c1", "c2")
    found_result = json.loads(found["content"])
    assert [w["organization"] for w in found_result["workspaces"]] == ["Acme 3PL"]
    opened_result = json.loads(opened["content"])
    # The engine was started for the Workspace's vendor: its notice names Google.
    assert "Google" in opened_result["notice"]
    assert opened_result["notice_acknowledged"] is True

    # llm_log.jsonl holds exactly what the model was sent, and nothing it was not: not the
    # notice the Analyst agreed to from the setup card, which went to no LLM.
    entries = log_entries(workspace)
    assert [entry["tool"] for entry in entries] == ["open_workspace"]  # find_workspaces is
    # about no Workspace, so it has nowhere to be logged, as in the plugin
    assert entries[0]["response"] == opened_result
    assert entries[0]["is_error"] is False

    shown = app.call("chat")["chat"]
    assert [item["role"] for item in shown["items"]] == ["user", "assistant", "assistant"]
    assert [tool["state"] for tool in shown["items"][1]["tools"]] == ["done", "done"]
    assert shown["busy"] is False


def test_the_system_prompt_is_the_instructions_the_app_preamble_and_skill_md(app: Running) -> None:
    workspace = ready_workspace(app)
    model = FakeModel([saying("Hello.")])
    use_model(app, model)
    until_idle(app, send(app, "Hi")["chat"])

    system = model.requests[0]["system"]
    assert system.startswith(engine.INSTRUCTIONS)
    preamble = system.index("## This host: the Inventory Lens app")
    skill = agent.skill_body()
    assert system.endswith(skill)
    assert preamble < system.index(skill)
    assert "\nname: discovery" not in system  # the frontmatter is left out
    assert str(workspace.parent) in system and str(workspace) in system
    # Every engine tool is offered, in the shape LiteLLM sends each vendor.
    names = {tool["function"]["name"] for tool in model.requests[0]["tools"]}
    assert "find_workspaces" in names and "confirm_field_mapping" in names
    assert len(names) == 39


def test_an_engine_error_reaches_the_model_as_the_tool_result(app: Running) -> None:
    workspace = ready_workspace(app)
    missing = workspace.parent / "missing.csv"
    model = FakeModel([
        calling(call("c1", "register_data_source", workspace=str(workspace),
                     path=str(missing))),
        calling(call("c2", "profile_data_source", workspace=str(workspace)),  # no `name`
                call("c3", "no_such_tool")),
        saying("That file is not there."),
    ])
    use_model(app, model)

    events = until_idle(app, send(app, "Register missing.csv")["chat"])

    assert [(e["id"], e["state"]) for e in events if e["type"] == "tool"] == [
        ("c1", "error"), ("c2", "error"), ("c3", "error")]
    refused = model.requests[1]["messages"][-1]
    assert refused["role"] == "tool" and refused["tool_call_id"] == "c1"
    logged = log_entries(workspace)[-1]
    assert logged["tool"] == "register_data_source" and logged["is_error"] is True
    # The engine's own words, as MCP hands every host a tool's error.
    assert refused["content"] == f"Error executing tool register_data_source: {logged['response']}"
    assert "missing.csv" in refused["content"]
    # A call the engine rejects before running it (a missing argument, an unknown tool)
    # reaches the model as an error too, and the turn carries on.
    last = model.requests[2]["messages"]
    assert [m["tool_call_id"] for m in last[-2:]] == ["c2", "c3"]
    assert all(m["content"] for m in last[-2:])
    assert app.call("chat")["chat"]["items"][-1]["text"] == "That file is not there."


def test_arguments_that_are_not_json_never_reach_the_engine(app: Running) -> None:
    workspace = ready_workspace(app)
    bad = {"id": "c1", "type": "function",
           "function": {"name": "open_workspace", "arguments": "{not json"}}
    model = FakeModel([calling(bad), saying("Sorry.")])
    use_model(app, model)
    events = until_idle(app, send(app, "Open it")["chat"])
    assert [e["state"] for e in events if e["type"] == "tool"] == ["error"]
    assert "not a JSON object" in model.requests[1]["messages"][-1]["content"]
    assert log_entries(workspace) == []


# --- the chat is kept in the Workspace, and resumed -------------------------------------------


def _signed(call_id: str, tool: str, **arguments: Any) -> dict[str, Any]:
    """A tool call as LiteLLM returns Gemini's: its thought signature in the id and in
    provider_specific_fields."""
    made = call(f"{call_id}__thought__{SIGNATURE}", tool, **arguments)
    made["provider_specific_fields"] = {"thought_signature": SIGNATURE}
    return made


def test_the_chat_is_written_to_the_workspace_and_resumed_after_a_restart(app: Running) -> None:
    workspace = ready_workspace(app)
    signed = _signed("c1", "open_workspace", workspace=str(workspace))
    reply = {**calling(signed), "provider_specific_fields": {"thought_signatures": [SIGNATURE]}}
    model = FakeModel([reply, saying("Opened.")])
    use_model(app, model)
    until_idle(app, send(app, "Open my Workspace")["chat"])

    (saved,) = chat_files(workspace)
    lines = [json.loads(line) for line in saved.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["type"] == "session"
    assert (lines[0]["provider"], lines[0]["model"]) == ("gemini", "gemini-3.8-flash")
    assert [line["type"] for line in lines[1:]] == [
        "message", "message", "usage", "message", "message", "usage"]
    # The model's message is kept exactly as returned, its thought signature included.
    assert lines[2]["message"] == {"role": "assistant", **reply}

    # The app is closed and opened again: the chat is read back from the Workspace.
    restarted = web.AppState(token="t", port=1, version="9.9.9",
                             settings=app.state.settings, start_folder=str(app.tmp),
                             settings_path=app.state.settings_path)
    restarted.workspace = str(workspace)
    resumed = restarted.the_chat.view(workspace, "gemini", "gemini-3.8-flash")
    assert resumed["items"] == app.call("chat")["chat"]["items"]
    assert resumed["session"] == saved.stem

    # Resuming sends the earlier conversation back exactly as it was, signatures and all.
    app.state.the_chat.session = None  # as after a restart: read from the file again
    later = FakeModel([saying("Carrying on.")])
    use_model(app, later)
    until_idle(app, send(app, "Where were we?")["chat"])
    sent = later.requests[0]["messages"]
    assert sent[:-1] == model.requests[1]["messages"] + [{"role": "assistant",
                                                          "content": "Opened."}]
    assert sent[1]["tool_calls"][0]["provider_specific_fields"] == {
        "thought_signature": SIGNATURE}
    assert len(chat_files(workspace)) == 1  # the same session, carried on


def test_a_new_conversation_or_another_model_starts_a_new_session(app: Running) -> None:
    workspace = ready_workspace(app)
    use_model(app, FakeModel([saying("One."), saying("Two.")]))
    until_idle(app, send(app, "First")["chat"])
    started = app.call("chat-new")["chat"]
    assert started["items"] == []
    until_idle(app, send(app, "Second")["chat"])
    assert len(chat_files(workspace)) == 2

    # Another model: a new session, which only starts once the notice and key are there.
    app.call("llm", {"provider": "anthropic", "model": "claude-sonnet-5-5"})
    assert app.call("chat")["chat"]["items"] == []
    assert app.call("chat-send", {"text": "Hi"})["error"] == "not_ready"
    # Back to Gemini: its latest session is resumed.
    app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    assert app.call("chat")["chat"]["items"][-1]["text"] == "Two."


def test_a_damaged_line_in_a_saved_chat_loses_only_itself(tmp_path: Path) -> None:
    session = chat_history.ChatSession(tmp_path, chat_history.new_id(), "gemini",
                                       "gemini-3.8-flash", "9.9.9")
    session.add_message({"role": "user", "content": "Hello"})
    session.add_spend("gemini-3.8-flash", Usage(10, 0, 0, 5, 0), 0.0001)
    session.save()
    session.path.write_text(session.path.read_text(encoding="utf-8") + "{half a line\n",
                            encoding="utf-8")
    loaded = chat_history.load(session.path)
    assert loaded is not None
    assert loaded.messages == [{"role": "user", "content": "Hello"}]
    assert loaded.cost_usd == pytest.approx(0.0001)


# --- the cost --------------------------------------------------------------------------------


def test_the_sessions_cost_adds_up_from_each_calls_usage(app: Running) -> None:
    workspace = ready_workspace(app)
    usage = [Usage(24_000, 0, 0, 400, 300), Usage(25_000, 22_000, 0, 120, 80)]
    model = FakeModel([calling(call("c1", "open_workspace", workspace=str(workspace))),
                       saying("Done.")], usage=list(usage))
    use_model(app, model)
    events = until_idle(app, send(app, "Open it")["chat"])

    expected = sum(prices.cost("gemini-3.8-flash", u) or 0 for u in usage)
    flash = prices.price("gemini-3.8-flash")
    assert flash is not None
    by_hand = ((24_000 * flash.input + 400 * flash.output)
               + (3_000 * flash.input + 22_000 * flash.cached_input + 120 * flash.output)
               ) / 1_000_000
    assert expected == pytest.approx(by_hand)
    shown = app.call("chat")["chat"]["cost"]
    assert shown["usd"] == pytest.approx(expected)
    assert (shown["calls"], shown["input_tokens"], shown["cached_tokens"],
            shown["output_tokens"]) == (2, 49_000, 22_000, 520)
    assert events[-1]["cost"]["usd"] == pytest.approx(expected)
    (saved,) = chat_files(workspace)
    spent = [json.loads(line) for line in saved.read_text().splitlines()
             if json.loads(line)["type"] == "usage"]
    assert sum(line["cost_usd"] for line in spent) == pytest.approx(expected)


def test_prices_are_dated_and_thinking_is_billed_as_output() -> None:
    december = prices.price("gemini-3.8-flash", date(2026, 12, 31))
    january = prices.price("gemini-3.8-flash", date(2027, 1, 1))
    assert december is not None and january is not None
    assert (december.input, december.output, december.cached_input) == (0.75, 3.75, 0.075)
    assert (january.input, january.output, january.cached_input) == (1.50, 7.50, 0.15)
    # Output tokens include thinking: 1,000 output tokens, 800 of them thinking, cost
    # 1,000 tokens at the output price.
    thinking = Usage(0, 0, 0, 1000, 800)
    assert prices.cost("gemini-3.8-flash", thinking, date(2026, 12, 1)) == pytest.approx(
        1000 * 3.75 / 1_000_000)
    # Claude: cache reads and writes at their own prices.
    claude = Usage(30_000, 20_000, 5_000, 100, 0)
    assert prices.cost("claude-sonnet-5-5", claude) == pytest.approx(
        (5_000 * 2.00 + 20_000 * 0.10 + 5_000 * 2.50 + 100 * 10.00) / 1_000_000)
    assert prices.cost("no-such-model", claude) is None
    for provider in agent_providers():
        for model in provider.models:
            assert prices.price(model.id) is not None, model.id


def agent_providers() -> Any:
    from inventory_lens.app import providers
    return providers.PROVIDERS


# --- Confirmation only in the engine's dialog, in the page (ADR-0006) ---------------------------

MAPPING: dict[str, Any] = {
    "item_master": {"data_source": "item_master", "columns": {
        "client": "client", "item_code": "item_code", "description": "description",
        "category": "category", "handling_attributes": "handling"}},
    "movements": {"data_source": "movements", "columns": {
        "date": "movement_date", "client": "client", "item_code": "item_code",
        "movement_type": "movement_type", "quantity": "quantity", "order_ref": "order_ref"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"}},
}


def mapped(workspace: Path) -> None:
    """The Field Mapping validated and waiting for the Analyst's Confirmation, set up through
    the engine directly (no model, nothing logged)."""

    async def accept(context: ClientRequestContext, params: ElicitRequestParams) -> ElicitResult:
        return ElicitResult(action="accept", content={"confirm": True})

    async def setup() -> None:
        async with Client(engine.create_server("Google", llm_log=False),
                          elicitation_callback=accept) as client:
            for path in sorted((workspace.parent / "data").iterdir()):
                result = await client.call_tool(
                    "register_data_source", {"workspace": str(workspace), "path": str(path)})
                assert not result.is_error, result
            result = await client.call_tool(
                "validate_field_mapping", {"workspace": str(workspace), "mapping": MAPPING})
            assert not result.is_error, result

    asyncio.run(setup())


def test_a_confirmation_is_asked_in_the_page_and_the_model_sees_only_the_result(
        app: Running) -> None:
    workspace = ready_workspace(app, data="criticality-rules")
    mapped(workspace)
    model = FakeModel([calling(call("c1", "confirm_field_mapping", workspace=str(workspace))),
                       saying("The Field Mapping is confirmed.")])
    use_model(app, model)
    shown: list[dict[str, Any]] = []

    def analyst(dialog: dict[str, Any]) -> dict[str, Any]:
        shown.append(dialog)
        assert app.call("state")["dialogs"] == [dialog]  # a reloaded page shows it too
        assert app.call("chat")["chat"]["dialogs"] == [dialog]
        return {"action": "accept", "content": {"confirm": True}}

    events = until_idle(app, send(app, "Yes, confirm the mapping.")["chat"], answer=analyst)

    (dialog,) = shown
    assert "Field Mapping" in dialog["message"]
    assert [e["type"] for e in events if e["type"].startswith("dialog")] == [
        "dialog", "dialog_closed"]
    assert [e["state"] for e in events if e["type"] == "tool"] == ["done"]
    result = json.loads(model.requests[1]["messages"][-1]["content"])
    assert result["confirmed_via"] == "elicitation"
    # The model never sees the dialog, only the tool's result.
    for request in model.requests:
        assert dialog["message"] not in json.dumps(request)
        assert dialog["id"] not in json.dumps(request)
    assert app.call("state")["dialogs"] == []


def test_a_declined_confirmation_reaches_the_model_as_a_refusal_and_changes_nothing(
        app: Running) -> None:
    workspace = ready_workspace(app, data="criticality-rules")
    mapped(workspace)
    model = FakeModel([calling(call("c1", "confirm_field_mapping", workspace=str(workspace))),
                       saying("Nothing was confirmed. What is wrong?")])
    use_model(app, model)
    events = until_idle(app, send(app, "Confirm it")["chat"],
                        answer=lambda dialog: {"action": "decline"})
    assert [e["state"] for e in events if e["type"] == "tool"] == ["error"]
    refusal = model.requests[1]["messages"][-1]["content"]
    assert "declined" in refusal.lower() or "not confirmed" in refusal.lower(), refusal
    assert not (workspace / "field_mapping.yaml").exists() or "confirmed" not in (
        workspace / "field_mapping.yaml").read_text()


# --- stopping ------------------------------------------------------------------------------------


def test_stop_ends_the_reply_and_closes_an_open_dialog(app: Running) -> None:
    workspace = ready_workspace(app, data="criticality-rules")
    mapped(workspace)
    model = FakeModel([calling(call("c1", "confirm_field_mapping", workspace=str(workspace)),
                               call("c2", "open_workspace", workspace=str(workspace))),
                       saying("Back again.")])
    use_model(app, model)
    view = send(app, "Confirm it")["chat"]
    cursor, deadline = view["cursor"], time.monotonic() + 30
    while not app.call("state")["dialogs"]:
        assert time.monotonic() < deadline, "no dialog was shown"
        time.sleep(0.1)

    assert app.call("chat-stop") == {"stopped": True}

    shown = app.call("chat")["chat"]
    assert shown["busy"] is False
    assert app.call("state")["dialogs"] == []
    assert [t["state"] for t in shown["items"][-1]["tools"]] == ["not_run", "not_run"]
    events = app.call("chat-events", {"feed": view["feed"], "after": cursor})["events"]
    assert "stopped" in [e["type"] for e in events]
    # Every call got a result, so the next message carries on with a valid conversation.
    until_idle(app, send(app, "Never mind, carry on.")["chat"])
    sent = model.requests[1]["messages"]
    assert [m.get("tool_call_id") for m in sent if m["role"] == "tool"] == ["c1", "c2"]
    assert sent[-3]["content"] == agent.NOT_RUN


def test_only_one_reply_at_a_time(app: Running) -> None:
    ready_workspace(app)
    model = FakeModel([saying("Slow.")], hold=asyncio.Event())
    use_model(app, model)
    send(app, "First")
    assert app.call("chat-send", {"text": "Second"})["error"] == "chat_busy"
    assert app.call("chat-new").get("chat", {}).get("busy") is False  # stops it
    assert app.call("chat")["chat"]["busy"] is False


# --- keys never leave the key file -----------------------------------------------------------------


def test_the_api_key_never_reaches_the_chat_file_the_log_or_the_page(app: Running) -> None:
    workspace = ready_workspace(app)
    model = FakeModel([
        calling(call("c1", "open_workspace", workspace=str(workspace))),
        llm.ProviderError("key", f"AuthenticationError: invalid key {GEMINI_KEY} given"),
    ])
    use_model(app, model)
    answers = [send(app, "Hello")]
    events = until_idle(app, answers[0]["chat"])
    assert model.keys == [GEMINI_KEY]  # the model was given the Analyst's key
    (error,) = [e for e in events if e["type"] == "error"]
    assert error["code"] == "key"
    answers += [app.call(name) for name in ("state", "chat")]
    assert GEMINI_KEY not in json.dumps(events) + json.dumps(answers)
    for path in workspace.rglob("*"):
        if path.is_file():
            assert GEMINI_KEY not in path.read_text(encoding="utf-8", errors="replace"), path


def test_a_model_error_ends_the_turn_and_the_next_message_carries_on(app: Running) -> None:
    ready_workspace(app)
    model = FakeModel([llm.ProviderError("busy", "503 UNAVAILABLE"), saying("Back.")])
    use_model(app, model)
    events = until_idle(app, send(app, "Hello")["chat"])
    assert [(e["code"], e["reason"]) for e in events if e["type"] == "error"] == [
        ("busy", "503 UNAVAILABLE")]
    until_idle(app, send(app, "Hello again")["chat"])
    assert [m["content"] for m in model.requests[1]["messages"]] == ["Hello", "Hello again"]


# --- what is sent when the conversation grows long -------------------------------------------------


def _exchange(index: int, size: int) -> list[dict[str, Any]]:
    return [{"role": "user", "content": f"question {index}"},
            {"role": "assistant", "content": None,
             "tool_calls": [call(f"c{index}", "look_up_items")]},
            {"role": "tool", "tool_call_id": f"c{index}", "content": "x" * size},
            {"role": "assistant", "content": f"answer {index}"}]


def test_old_tool_results_are_trimmed_first_and_recent_messages_never() -> None:
    messages = [m for index in range(20) for m in _exchange(index, 1000)]
    assert agent.for_model(messages, limit=10**9) is messages
    sent = agent.for_model(messages, limit=15_000)
    assert len(sent) == len(messages)  # nothing left out: only old results trimmed
    trimmed = [m for m in sent if m.get("content") == agent.TRIMMED]
    assert trimmed and all(m["role"] == "tool" for m in trimmed)
    assert sent[-agent.KEEP_RECENT:] == messages[-agent.KEEP_RECENT:]
    assert sum(len(json.dumps(m)) for m in sent) <= 15_000
    # Trimming goes by steps, so what is sent stays the same while the chat grows a little.
    assert agent.for_model(messages + _exchange(20, 10), limit=15_000)[:40] == sent[:40]
    assert messages[2]["content"] == "x" * 1000  # the saved chat keeps everything


def test_when_trimming_results_is_not_enough_the_oldest_exchanges_are_left_out() -> None:
    messages = [m for index in range(30) for m in _exchange(index, 10)]
    sent = agent.for_model(messages, limit=3_000)
    assert sent[0]["role"] == "user"
    assert len(sent) < len(messages)
    assert sent[-agent.KEEP_RECENT:] == messages[-agent.KEEP_RECENT:]
    calls = {c["id"] for m in sent for c in m.get("tool_calls", [])}
    assert {m["tool_call_id"] for m in sent if m["role"] == "tool"} == calls
