"""Driving the plugin through the Claude Agent SDK, with the simulated Analyst answering the
engine's dialogs (MCP elicitation, form mode). Nothing here calls a model.

The SDK runs as it does in the eval, but over a scripted stand-in for the Claude Code CLI:
on the Analyst's message it calls a test-only MCP tool that asks for a Confirmation, and
passes the tool's dialog to the SDK as the CLI does, as an `elicitation` control request.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import subprocess
import sys
import time
import urllib.request
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Annotated, Any

import anyio
import pytest
from claude_agent_sdk import ClaudeAgentOptions, Transport
from mcp import Client
from mcp.server.elicitation import ElicitationResult
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import ElicitRequestParams, ElicitResult
from pydantic import BaseModel

from headless_eval import agent_sdk, sheets
from headless_eval.agent_sdk import AgentSdk, bundled_cli, require_posix, write_launcher
from headless_eval.analyst import END, SimulatedAnalyst
from headless_eval.dialogs import AnsweredDialog, Dialog, DialogAnswer, fit_to_schema
from headless_eval.plugin import ClaudeCode, PluginError, TurnResult
from headless_eval.report import as_dict, as_markdown
from headless_eval.runner import CLAUDE_P, Caps, make_plugin, run_organization

SESSION = "session-1"
QUESTION = "Inventory Lens measured 3 Sites. Is that right?"
CORRECTION = "Four Sites: Binh Duong was left out of the export."


class SiteCount(BaseModel):
    confirmed: bool
    correction: str = ""


def _ask() -> Elicit[SiteCount]:
    return Elicit(QUESTION, SiteCount)


def probe_server() -> MCPServer:
    """A test-only MCP server whose one tool asks the Analyst to confirm, as the engine's
    confirming tools will (#72), and says what answer reached it."""
    server = MCPServer("probe")

    @server.tool()
    async def confirm_sites(
            answer: Annotated[ElicitationResult[SiteCount], Resolve(_ask)]) -> str:
        """Ask the Analyst to confirm the number of Sites."""
        data = getattr(answer, "data", None)
        return json.dumps({"action": answer.action,
                           "content": data.model_dump() if data is not None else None})

    return server


Play = Callable[["FakeCli", str], Coroutine[Any, Any, None]]


class FakeCli(Transport):
    """Stands in for the Claude Code CLI behind the SDK: answers `initialize`, and on each
    user message plays a scripted turn. It records every message the SDK writes to it."""

    def __init__(self, play: Play) -> None:
        self.play = play
        self.written: list[dict[str, Any]] = []
        self.engine_received: list[str] = []
        self._send, self._receive = anyio.create_memory_object_stream[dict[str, Any]](100)
        self._responses: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._ready = False

    async def connect(self) -> None:
        self._ready = True

    def is_ready(self) -> bool:
        return self._ready

    async def end_input(self) -> None:
        return None

    async def close(self) -> None:
        self._ready = False
        for task in self._tasks:
            task.cancel()
        self._send.close()

    def emit(self, message: dict[str, Any]) -> None:
        self._send.send_nowait(message)

    async def write(self, data: str) -> None:
        for line in data.splitlines():
            if not line.strip():
                continue
            message = json.loads(line)
            self.written.append(message)
            if message.get("type") == "control_request":
                self.emit({"type": "control_response", "response": {
                    "subtype": "success", "request_id": message["request_id"], "response": {}}})
            elif message.get("type") == "control_response":
                response = message["response"]
                self._responses.pop(response["request_id"]).set_result(response)
            elif message.get("type") == "user":
                text = message["message"]["content"]
                self._tasks.append(asyncio.get_running_loop().create_task(
                    self.play(self, text if isinstance(text, str) else json.dumps(text))))

    async def read_messages(self) -> AsyncIterator[dict[str, Any]]:
        async with self._receive:
            async for message in self._receive:
                yield message

    async def ask(self, server: str, params: ElicitRequestParams) -> ElicitResult:
        """Pass an MCP server's dialog to the SDK, as the CLI does in print mode."""
        request_id = f"elicit-{len(self._responses) + len(self.written)}"
        self._responses[request_id] = asyncio.get_running_loop().create_future()
        self.emit({"type": "control_request", "request_id": request_id, "request": {
            "subtype": "elicitation", "mcp_server_name": server, "message": params.message,
            "mode": "form", "requested_schema": getattr(params, "requested_schema", None)}})
        response = await self._responses[request_id]
        if response["subtype"] != "success":
            return ElicitResult(action="cancel")
        answer = response["response"]
        return ElicitResult(action=answer["action"], content=answer.get("content"))


def _assistant(content: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "assistant", "session_id": SESSION,
            "message": {"model": "m", "role": "assistant", "content": content}}


def _result(text: str, total_cost: float, is_error: bool = False) -> dict[str, Any]:
    return {"type": "result", "subtype": "error_during_execution" if is_error else "success",
            "duration_ms": 1, "duration_api_ms": 1, "is_error": is_error, "num_turns": 1,
            "session_id": SESSION, "result": text, "total_cost_usd": total_cost,
            "usage": {"input_tokens": 10, "output_tokens": 5}}


async def _confirming_turn(cli: FakeCli, text: str) -> None:
    """The model calls the probe tool; the tool's dialog goes to the SDK; the model sees
    only the tool's result, then replies."""
    cli.emit({"type": "system", "subtype": "init", "session_id": SESSION})
    cli.emit(_assistant([{"type": "tool_use", "id": "t1", "name": "mcp__probe__confirm_sites",
                          "input": {}}]))
    async with Client(probe_server(),
                      elicitation_callback=lambda ctx, params: cli.ask("probe", params)) as client:
        called = await client.call_tool("confirm_sites", {})
    received = " ".join(getattr(block, "text", "") for block in called.content)
    cli.engine_received.append(received)
    cli.emit({"type": "user", "session_id": SESSION, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "Recorded."}]}})
    cli.emit(_assistant([{"type": "text", "text": "Thanks, noted."}]))
    cli.emit(_result("Thanks, noted.", 0.10))


class ScriptedAnalyst:
    def __init__(self, answer: DialogAnswer) -> None:
        self.answer = answer
        self.dialogs: list[Dialog] = []

    def answer_dialog(self, dialog: Dialog) -> DialogAnswer:
        self.dialogs.append(dialog)
        return self.answer


def _sdk(tmp_path: Path, play: Play, analyst: ScriptedAnalyst | None = None,
         clis: list[FakeCli] | None = None,
         options: list[ClaudeAgentOptions] | None = None) -> AgentSdk:
    made = clis if clis is not None else []
    seen = options if options is not None else []

    def transport(opts: ClaudeAgentOptions) -> Transport:
        seen.append(opts)
        made.append(FakeCli(play))
        return made[-1]

    return AgentSdk(project_dir=tmp_path, home=tmp_path / "home", model="m", env={},
                    max_agent_turns=5, plugin_dir=tmp_path / "plugin",
                    answer_dialog=(analyst or ScriptedAnalyst(DialogAnswer("decline")))
                    .answer_dialog, transport=transport)


def test_an_engine_dialog_reaches_the_analyst_and_its_answer_goes_back_to_the_engine(
        tmp_path: Path) -> None:
    analyst = ScriptedAnalyst(DialogAnswer("accept", {"confirmed": False,
                                                      "correction": CORRECTION}))
    clis: list[FakeCli] = []
    plugin = _sdk(tmp_path, _confirming_turn, analyst, clis)

    result = plugin.send("The export is in data/.", timeout=60)

    # The Analyst saw the dialog's message and its fields ...
    (dialog,) = analyst.dialogs
    assert (dialog.server, dialog.message) == ("probe", QUESTION)
    assert set(dialog.properties) == {"confirmed", "correction"}
    assert dialog.required == ("confirmed",)
    # ... and the engine received its answer, correction included.
    (received,) = clis[0].engine_received
    assert json.loads(received) == {
        "action": "accept", "content": {"confirmed": False, "correction": CORRECTION}}
    # The plugin's model never had the answer as its own input: the only user message the
    # harness wrote was the Analyst's chat message.
    users = [m for m in clis[0].written if m.get("type") == "user"]
    assert [m["message"]["content"] for m in users] == ["The export is in data/."]
    assert CORRECTION not in json.dumps([m for m in clis[0].written
                                         if m.get("type") != "control_response"])
    # The turn reports the dialog, and its stream file records it.
    assert result.reply == "Thanks, noted." and not result.is_error
    assert result.dialogs == [AnsweredDialog(dialog, analyst.answer)]
    assert [e["answer"] for e in result.stream if e.get("type") == "elicitation"] == [
        {"action": "accept", "content": {"confirmed": False, "correction": CORRECTION}}]
    assert not any(e.get("type", "").startswith("control_") for e in result.stream)


def test_a_declined_dialog_goes_back_to_the_engine_as_declined(tmp_path: Path) -> None:
    clis: list[FakeCli] = []
    plugin = _sdk(tmp_path, _confirming_turn, ScriptedAnalyst(DialogAnswer("decline")), clis)

    result = plugin.send("Hello", timeout=60)

    assert json.loads(clis[0].engine_received[0]) == {"action": "decline", "content": None}
    assert result.dialogs[0].answer.action == "decline"


def test_the_sdk_loads_the_plugin_as_the_harness_does_and_resumes_the_session(
        tmp_path: Path) -> None:
    async def reply(cli: FakeCli, text: str) -> None:
        cli.emit(_result("ok", 0.1))

    seen: list[ClaudeAgentOptions] = []
    plugin = _sdk(tmp_path, reply, options=seen)
    plugin.send("one", timeout=60)
    plugin.send("two", timeout=60)

    first, second = seen
    assert first.plugins == [{"type": "local", "path": str(tmp_path / "plugin")}]
    assert first.tools == ["Skill"]
    assert first.allowed_tools == [agent_sdk.ENGINE_TOOLS]
    assert first.setting_sources == []
    assert first.system_prompt == {"type": "preset", "preset": "claude_code"}
    assert (first.model, first.max_turns, first.cwd) == ("m", 5, tmp_path)
    assert (first.session_id, first.resume) == (plugin.session_id, None)
    assert (second.session_id, second.resume) == (None, plugin.session_id)
    # As `claude -p` does, the first turn waits for the engine to connect, however long
    # uvx takes to start it.
    assert first.env["MCP_CONNECTION_NONBLOCKING"] == "0"
    assert int(first.env["MCP_CONNECT_TIMEOUT_MS"]) >= 60_000


def test_each_sdk_turn_is_costed_by_its_increase_in_the_sessions_running_total(
        tmp_path: Path) -> None:
    """The SDK's `total_cost_usd` includes the resumed session's earlier spend, as with
    `claude -p` (#70)."""
    totals = iter([0.10, 0.25, 0.60])

    async def reply(cli: FakeCli, text: str) -> None:
        cli.emit(_result("ok", next(totals)))

    plugin = _sdk(tmp_path, reply)
    costs = [plugin.send("hi", timeout=60).usage.cost_usd for _ in range(3)]

    assert [round(cost, 4) for cost in costs] == [0.10, 0.15, 0.35]


def test_a_transient_error_from_the_sdk_backs_off_and_retries_under_a_new_session(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    replies = iter([("API Error: 529 Overloaded", True), ("Hello", False)])

    async def reply(cli: FakeCli, text: str) -> None:
        answer, is_error = next(replies)
        cli.emit(_result(answer, 0.05, is_error))

    seen: list[ClaudeAgentOptions] = []
    plugin = _sdk(tmp_path, reply, options=seen)
    result = plugin.send("hi", timeout=10_000)

    assert (result.reply, result.is_error) == ("Hello", False)
    assert len(sleeps) == 1
    assert len({options.session_id for options in seen}) == 2


def test_a_usage_limit_from_the_sdk_is_returned_as_an_error_and_not_retried(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    async def reply(cli: FakeCli, text: str) -> None:
        cli.emit(_result("Claude AI usage limit reached", 0.0, is_error=True))

    result = _sdk(tmp_path, reply).send("hi", timeout=10_000)

    assert result.is_error and sleeps == []


def test_a_turn_that_runs_past_its_time_raises_a_timeout(tmp_path: Path) -> None:
    async def stall(cli: FakeCli, text: str) -> None:
        await asyncio.sleep(30)

    with pytest.raises(TimeoutError):
        _sdk(tmp_path, stall).send("hi", timeout=0.5)


# --- The clean environment ------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="the launcher is a POSIX shell script; the headless eval runs on Linux or macOS")
def test_the_launcher_gives_claude_only_the_clean_environment(tmp_path: Path) -> None:
    """The SDK passes the calling process's whole environment to the CLI; the launcher
    keeps only the clean environment's names and the SDK's own."""
    printer = tmp_path / "fake-claude"
    printer.write_text("#!/bin/sh\nenv\n")
    printer.chmod(printer.stat().st_mode | stat.S_IEXEC)
    launcher = write_launcher(tmp_path / "run", str(printer),
                              ["HOME", "PATH", "CLAUDE_CODE_OAUTH_TOKEN"])
    inherited = {"PATH": os.environ["PATH"], "HOME": "/home/x", "CLAUDE_CODE_OAUTH_TOKEN": "t",
                 "ANTHROPIC_API_KEY": "leak", "CLAUDE_CODE_SESSION_ID": "leak",
                 "CLAUDE_AGENT_SDK_VERSION": "1", "CLAUDE_CODE_ENTRYPOINT": "sdk-py",
                 "CLAUDE_CODE_SDK_READS_SESSION_STATE": "1", "PWD": "/project"}

    done = subprocess.run([str(launcher), "--version"], env=inherited, capture_output=True,
                          text=True, check=True)

    env = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    assert "leak" not in env.values()
    assert {"HOME", "PATH", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_AGENT_SDK_VERSION",
            "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SDK_READS_SESSION_STATE", "PWD"} <= set(env)
    assert all(f'"{name}=' in launcher.read_text() for name in agent_sdk.SDK_ENVIRONMENT)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "t"
    assert "t" not in launcher.read_text().split()  # no value is written to disk


# --- The simulated Analyst answering a dialog ------------------------------------------


def test_the_analyst_answers_a_dialog_in_character_and_remembers_it(
        monkeypatch: pytest.MonkeyPatch) -> None:
    bodies: list[dict[str, Any]] = []
    replies = iter([
        json.dumps({"action": "accept",
                    "content": {"confirmed": "false", "correction": CORRECTION, "x": 1}}),
        "Yes, go on.",
    ])

    class Response(io.BytesIO):
        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def urlopen(request: urllib.request.Request, timeout: float) -> Response:
        assert isinstance(request.data, bytes)
        bodies.append(json.loads(request.data))
        text = next(replies)
        return Response(json.dumps(
            {"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    analyst = SimulatedAnalyst("Persona: we run four Sites.", "Hello", "model", "key")
    dialog = Dialog("inventory-lens", QUESTION, SiteCount.model_json_schema())

    answer = analyst.answer_dialog(dialog)
    analyst.answer("Anything else?")

    assert answer == DialogAnswer("accept", {"confirmed": False, "correction": CORRECTION})
    asked = bodies[0]["contents"][-1]["parts"][0]["text"]
    assert QUESTION in asked and "confirmed (boolean; required)" in asked
    assert bodies[0]["generationConfig"]["responseMimeType"] == "application/json"
    # The dialog and the answer stay in the Analyst's conversation, so it stays consistent.
    later = [part["parts"][0]["text"] for part in bodies[1]["contents"]]
    assert QUESTION in later[0] and CORRECTION in later[1]
    assert "responseMimeType" not in bodies[1]["generationConfig"]


def test_field_values_are_fitted_to_the_dialogs_schema() -> None:
    schema = {"type": "object", "properties": {
        "confirmed": {"type": "boolean"}, "sites": {"type": "integer"},
        "share": {"type": "number"}, "note": {"type": "string", "default": ""}}}

    assert fit_to_schema({"confirmed": "yes", "sites": "4", "share": "0.5", "extra": 1},
                         schema) == {"confirmed": True, "sites": 4, "share": 0.5, "note": ""}
    assert fit_to_schema({"confirmed": False, "sites": 4.0, "note": 3}, schema) == {
        "confirmed": False, "sites": 4, "note": "3"}


def test_an_answer_carries_content_back_only_when_accepted() -> None:
    assert DialogAnswer("accept", {"a": 1}).as_response() == {
        "action": "accept", "content": {"a": 1}}
    assert DialogAnswer("decline", {"a": 1}).as_response() == {"action": "decline"}


# --- The transcript, the grader and the report ------------------------------------------


class DialogTurnPlugin:
    """A plugin whose one turn asked the Analyst a dialog."""

    def __init__(self, answered: AnsweredDialog) -> None:
        self.answered = answered

    def send(self, message: str, timeout: float) -> TurnResult:
        return TurnResult("Noted the four Sites.", False,
                          [{"type": "result", "total_cost_usd": 0.1}], "", dialogs=[self.answered])


class EndingAnalyst:
    def answer(self, consultant: str) -> str:
        return END

    def answer_dialog(self, dialog: Dialog) -> DialogAnswer:
        raise AssertionError("the plugin answers dialogs itself in this test")


def test_each_dialog_and_its_answer_is_in_the_transcript_and_recorded_by_the_grader(
        tmp_path: Path) -> None:
    sheet = sheets.load("clean-baseline-3pl")
    answered = AnsweredDialog(
        Dialog("plugin_inventory-lens_inventory-lens", QUESTION, SiteCount.model_json_schema()),
        DialogAnswer("accept", {"confirmed": False, "correction": CORRECTION}))
    project = tmp_path / "project"
    project.mkdir()

    outcome = run_organization(sheet, tmp_path, DialogTurnPlugin(answered), EndingAnalyst(),
                               Caps(3, 3, 60), project)

    transcript = (tmp_path / "transcript.md").read_text(encoding="utf-8")
    assert QUESTION in transcript and CORRECTION in transcript
    assert transcript.index(QUESTION) < transcript.index("Noted the four Sites.")
    assert outcome.score.dialogs == (answered,)
    markdown = as_markdown([outcome], {})
    assert "Dialogs answered: 1" in markdown and QUESTION in markdown
    (organization,) = as_dict([outcome], {})["organizations"]
    assert organization["dialogs"] == [{
        "server": "plugin_inventory-lens_inventory-lens", "message": QUESTION,
        "fields": ["confirmed", "correction"], "action": "accept",
        "content": {"confirmed": False, "correction": CORRECTION}}]


def test_the_agent_sdk_is_the_default_driver_and_claude_p_stays_behind_a_flag(
        tmp_path: Path) -> None:
    parent = {"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "leak"}
    caps = Caps(1, 7, 60)

    sdk = make_plugin(tmp_path / "project", tmp_path / "a", "m", parent, "token", None, caps)
    claude_p = make_plugin(tmp_path / "project", tmp_path / "b", "m", parent, "token", None,
                           caps, driver=CLAUDE_P)

    assert isinstance(sdk, AgentSdk) and isinstance(claude_p, ClaudeCode)
    assert set(sdk.env) == set(claude_p.env)  # the same clean environment
    assert sdk.launcher is not None and sdk.launcher.parent == tmp_path / "a"
    assert "CLAUDE_CODE_OAUTH_TOKEN" in sdk.launcher.read_text()
    assert "ANTHROPIC_API_KEY" not in sdk.launcher.read_text()
    assert sdk.answer_dialog(Dialog("s", "Confirm?")) == DialogAnswer("decline")


# --- The wrapper alone, over a scripted CLI -------------------------------------------


class ScriptedCli(Transport):
    """A CLI that sends the given messages, and records what is written back to it."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = messages
        self.written: list[dict[str, Any]] = []

    async def connect(self) -> None:
        return None

    def is_ready(self) -> bool:
        return True

    async def end_input(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def write(self, data: str) -> None:
        self.written += [json.loads(line) for line in data.splitlines() if line.strip()]

    async def read_messages(self) -> AsyncIterator[dict[str, Any]]:
        for message in self.messages:
            yield message


def _elicitation(**request: Any) -> dict[str, Any]:
    return {"type": "control_request", "request_id": "e1", "request": {
        "subtype": "elicitation", "mcp_server_name": "inventory-lens", "message": QUESTION,
        "mode": "form", "requested_schema": SiteCount.model_json_schema(), **request}}


async def _through(cli: ScriptedCli, answer: Callable[[Dialog], DialogAnswer]
                   ) -> tuple[agent_sdk.DialogAnsweringTransport, list[dict[str, Any]]]:
    wrapper = agent_sdk.DialogAnsweringTransport(cli, answer)
    passed = [message async for message in wrapper.read_messages()]
    return wrapper, passed


@pytest.mark.parametrize("answer", [
    DialogAnswer("accept", {"confirmed": False, "correction": CORRECTION}),
    DialogAnswer("decline"),
    DialogAnswer("cancel"),
])
def test_the_wrapper_returns_each_answer_to_the_cli_and_nothing_to_the_sdk(
        answer: DialogAnswer) -> None:
    cli = ScriptedCli([_elicitation(), _result("ok", 0.1)])

    wrapper, passed = anyio.run(_through, cli, lambda dialog: answer)

    assert cli.written == [{"type": "control_response", "response": {
        "subtype": "success", "request_id": "e1", "response": answer.as_response()}}]
    assert [m["type"] for m in passed] == ["result"]  # the SDK never sees the dialog
    assert [d.answer for d in wrapper.dialogs] == [answer]


@pytest.mark.parametrize("request_change", [
    {"mode": "url", "url": "https://example.com/confirm"},
    {"message": None},
    {"mcp_server_name": None},
    {"requested_schema": "confirmed: bool"},
    {"requested_schema": {"type": "array"}},
])
def test_a_dialog_the_harness_does_not_recognise_fails_the_turn_loudly(
        request_change: dict[str, Any]) -> None:
    cli = ScriptedCli([_elicitation(**request_change), _result("ok", 0.1)])
    asked: list[Dialog] = []

    def answer(dialog: Dialog) -> DialogAnswer:
        asked.append(dialog)
        return DialogAnswer("accept")

    with pytest.raises(agent_sdk.DialogError, match="does not recognise"):
        anyio.run(_through, cli, answer)

    assert asked == [] and cli.written == []  # never answered, never silently cancelled


def test_a_dialog_without_a_request_id_fails_the_turn_loudly() -> None:
    message = _elicitation()
    del message["request_id"]

    with pytest.raises(agent_sdk.DialogError, match="request id"):
        anyio.run(_through, ScriptedCli([message]), lambda dialog: DialogAnswer("decline"))


def test_an_analyst_that_cannot_answer_fails_the_turn_loudly(tmp_path: Path) -> None:
    def broken(dialog: Dialog) -> DialogAnswer:
        raise RuntimeError("Gemini returned 400")

    async def turn(cli: FakeCli, text: str) -> None:
        cli.emit(_elicitation())
        await asyncio.sleep(30)  # a CLI waiting on the answer

    plugin = _sdk(tmp_path, turn)
    plugin.answer_dialog = broken

    with pytest.raises(agent_sdk.DialogError, match="Gemini returned 400"):
        plugin.send("hi", timeout=60)


def test_a_reply_that_is_not_an_answer_fails_the_turn_loudly() -> None:
    cli = ScriptedCli([_elicitation()])

    with pytest.raises(agent_sdk.DialogError, match="not an answer"):
        anyio.run(_through, cli, lambda dialog: DialogAnswer("maybe"))
    assert cli.written == []


def test_the_launcher_lives_in_the_runs_folder_only_until_the_run_ends(tmp_path: Path) -> None:
    plugin = make_plugin(tmp_path / "project", tmp_path / "run", "m", {"PATH": "/usr/bin"},
                         "token", None, Caps(1, 1, 60))

    assert isinstance(plugin, AgentSdk) and plugin.launcher is not None
    assert plugin.launcher.parent == tmp_path / "run" and plugin.launcher.is_file()
    plugin.close()
    assert not plugin.launcher.exists()


@pytest.mark.parametrize(("platform", "name"), [("linux", "claude"), ("darwin", "claude"),
                                                ("win32", "claude.exe")])
def test_the_bundled_cli_is_found_under_the_name_the_sdk_gives_it_on_each_platform(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, name: str) -> None:
    bundled = tmp_path / "_bundled"
    bundled.mkdir()
    (bundled / name).write_text("")
    monkeypatch.setattr(agent_sdk.claude_agent_sdk, "__file__", str(tmp_path / "__init__.py"))

    assert bundled_cli(platform) == str(bundled / name)


def test_the_bundled_cli_falls_back_to_path_and_then_fails_plainly(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_sdk.claude_agent_sdk, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(agent_sdk.shutil, "which", lambda name: "/bin/claude")
    assert bundled_cli("win32") == "/bin/claude"
    monkeypatch.setattr(agent_sdk.shutil, "which", lambda name: None)
    with pytest.raises(PluginError, match="no Claude Code CLI"):
        bundled_cli("win32")


def test_the_agent_sdk_driver_refuses_plainly_on_windows() -> None:
    with pytest.raises(PluginError, match="Linux or macOS"):
        require_posix("win32")
    require_posix("linux")
    require_posix("darwin")
