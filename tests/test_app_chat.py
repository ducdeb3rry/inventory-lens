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
