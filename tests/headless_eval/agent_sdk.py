"""The plugin side through the Claude Agent SDK (the default driver): the same plugin, skill,
model and isolated HOME as `claude -p`, one SDK client per turn, resumed by session id, and
the engine's dialogs (MCP elicitation, form mode) answered by the simulated Analyst.

In print mode Claude Code passes the dialog to the SDK process as an `elicitation` control
request and waits for the answer, `{action, content}`, which it returns to the engine's MCP
server. The Python SDK refuses that request, so `DialogAnsweringTransport` sits between it
and the CLI and answers it (see the class for why). The answer goes to the engine only:
nothing is written into the model's conversation.

Tested with claude-agent-sdk 0.2.189, which bundles Claude Code CLI 2.1.332 (both pinned
through uv.lock).

The SDK starts the CLI with the calling process's whole environment under the options' own
variables, and has no way to remove one. The CLI is therefore started through a small
generated launcher that keeps only the clean environment's names and the SDK's own, so
nothing else leaks in, as with `claude -p`. The launcher is a POSIX shell script: the SDK
driver runs on Linux and macOS, and `require_posix` refuses it elsewhere.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
import claude_agent_sdk
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ClaudeSDKError, Transport
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

from headless_eval.dialogs import ACTIONS, AnsweredDialog, Dialog, DialogAnswer
from headless_eval.plugin import (
    ENGINE_TOOLS, PLUGIN_ROOT, PluginError, Session, TurnResult, reply_of)

__all__ = ["ENGINE_TOOLS", "SDK_ENVIRONMENT", "AgentSdk", "DialogAnsweringTransport",
           "DialogError", "bundled_cli", "require_posix", "write_launcher"]

# Settings for the CLI under the SDK. It connects MCP servers without waiting for them, so
# a first turn could start before uvx has the engine running and find no engine tools;
# `claude -p` waits, as Claude Code's own plugin eval makes it do with these two.
SDK_ENVIRONMENT = {"MCP_CONNECTION_NONBLOCKING": "0", "MCP_CONNECT_TIMEOUT_MS": "180000"}
# The variables the SDK itself sets for the CLI, kept beside the clean environment's.
SDK_VARIABLES = ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_SDK_VERSION",
                 "CLAUDE_CODE_SDK_READS_SESSION_STATE", "PWD", *SDK_ENVIRONMENT)
# Messages the stream files leave out: the control protocol, and token-by-token deltas,
# which `claude -p --output-format stream-json` does not write either.
_UNRECORDED = ("control_request", "control_response", "control_cancel_request",
               "stream_event")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

AnswerDialog = Callable[[Dialog], DialogAnswer]
MakeTransport = Callable[[ClaudeAgentOptions], Transport]


def bundled_cli(platform: str = sys.platform) -> str:
    """The Claude Code CLI the SDK ships with (its version is locked with the SDK in
    uv.lock), else the one on PATH. The SDK's wheels name it `_bundled/claude.exe` on
    Windows and `_bundled/claude` elsewhere (its `_find_bundled_cli`)."""
    name = "claude.exe" if platform == "win32" else "claude"
    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / name
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("claude")
    if found is None:
        raise PluginError("no Claude Code CLI: the Agent SDK has none bundled and "
                          "`claude` is not on PATH")
    return found


def require_posix(platform: str = sys.platform) -> None:
    """Refuse plainly where the launcher (a shell script) cannot run: the headless eval
    runs on Linux or macOS."""
    if platform == "win32":
        raise PluginError("the headless eval runs on Linux or macOS, not Windows")


def write_launcher(folder: Path, claude: str, names: list[str]) -> Path:
    """A launcher in `folder` that runs `claude` with only the variables `names` and the
    SDK's own. It names variables, never their values, so no secret is written to disk."""
    keep = sorted({*names, *SDK_VARIABLES})
    bad = [name for name in keep if not _NAME.match(name)]
    if bad:
        raise PluginError(f"not a variable name: {', '.join(bad)}")
    env = shutil.which("env") or "/usr/bin/env"
    variables = " ".join(f'${{{name}+"{name}=${name}"}}' for name in keep)
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / "claude-clean"
    launcher.write_text(
        "#!/bin/sh\n"
        "# Written by the headless eval: Claude Code with the clean environment only.\n"
        f"exec {shlex.quote(env)} -i {variables} {shlex.quote(claude)} \"$@\"\n",
        encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


class DialogError(PluginError):
    """An engine dialog the harness could not answer: a shape it does not recognise, or no
    answer from the Analyst. The run fails with it, never with a silent cancel, which would
    read as the Analyst declining and be graded as such."""


class DialogAnsweringTransport(Transport):
    """The SDK's transport to the CLI, with the engine's dialogs answered on the way: each
    `elicitation` control request goes to `answer` and its answer straight back to the CLI,
    and never reaches the SDK. Every other message passes through unchanged and is recorded
    in `stream`, with each dialog and its answer, as the turn's stream file.

    This answers the same wire message as the TypeScript SDK's `onElicitation` callback
    (https://code.claude.com/docs/en/agent-sdk/typescript). The Python SDK does not expose
    it yet: its hooks table lists Elicitation as TypeScript only
    (https://code.claude.com/docs/en/agent-sdk/hooks), and Claude Code ignores a Python
    callback hook's answer to one in print mode. Replace this class with the official Python
    API when the SDK gains one."""

    def __init__(self, inner: Transport, answer: AnswerDialog) -> None:
        self.inner = inner
        self.answer = answer
        self.stream: list[dict[str, Any]] = []
        self.dialogs: list[AnsweredDialog] = []
        self.error: DialogError | None = None  # why a dialog could not be answered

    async def connect(self) -> None:
        await self.inner.connect()

    async def write(self, data: str) -> None:
        await self.inner.write(data)

    async def close(self) -> None:
        await self.inner.close()

    def is_ready(self) -> bool:
        return self.inner.is_ready()

    async def end_input(self) -> None:
        await self.inner.end_input()

    async def read_messages(self) -> AsyncIterator[dict[str, Any]]:
        async for message in self.inner.read_messages():
            request = message.get("request")
            if (message.get("type") == "control_request" and isinstance(request, dict)
                    and request.get("subtype") == "elicitation"):
                try:
                    await self._answer(message.get("request_id"), request)
                except DialogError as error:
                    self.error = error  # the turn raises it, whatever the SDK makes of it
                    raise
                continue
            if message.get("type") not in _UNRECORDED:
                self.stream.append(message)
            yield message

    async def _answer(self, request_id: Any, request: dict[str, Any]) -> None:
        dialog = _dialog_of(request_id, request)
        try:
            answer = await anyio.to_thread.run_sync(self.answer, dialog)
        except Exception as error:
            raise DialogError(f"the Analyst could not answer the dialog "
                              f"{dialog.message[:200]!r}: {type(error).__name__}: {error}") from error
        if not isinstance(answer, DialogAnswer) or answer.action not in ACTIONS:
            raise DialogError(f"not an answer to the dialog {dialog.message[:200]!r}: {answer!r}")
        self.dialogs.append(AnsweredDialog(dialog, answer))
        self.stream.append({"type": "elicitation", "mcp_server_name": dialog.server,
                            "message": dialog.message, "requested_schema": dialog.schema,
                            "answer": answer.as_response()})
        await self.inner.write(json.dumps({"type": "control_response", "response": {
            "subtype": "success", "request_id": request_id,
            "response": answer.as_response()}}) + "\n")


def _dialog_of(request_id: Any, request: dict[str, Any]) -> Dialog:
    """The dialog an `elicitation` control request carries, or a DialogError when it is not
    the shape this harness answers: a request id, a server, a message, and a form (the
    simulated Analyst cannot open a URL) whose fields are a JSON Schema object."""
    schema = request.get("requested_schema")
    problems = [
        what for what, bad in (
            ("a request id", not isinstance(request_id, str) or not request_id),
            ("a server name", not isinstance(request.get("mcp_server_name"), str)),
            ("a message", not isinstance(request.get("message"), str)),
            ("form mode", request.get("mode", "form") != "form"),
            ("fields as a JSON Schema object", not isinstance(schema, dict)
             or schema.get("type", "object") != "object"
             or not isinstance(schema.get("properties", {}), dict)),
        ) if bad]
    if problems:
        raise DialogError(f"an elicitation request this harness does not recognise (it needs "
                          f"{', '.join(problems)}): {json.dumps(request)[:500]}")
    assert isinstance(schema, dict)
    return Dialog(server=request["mcp_server_name"], message=request["message"],
                  schema=schema)


@dataclass
class AgentSdk(Session):
    """One Claude Code conversation in `project_dir`, driven through the Agent SDK."""

    project_dir: Path
    home: Path
    model: str
    env: dict[str, str]
    max_agent_turns: int
    answer_dialog: AnswerDialog
    plugin_dir: Path = PLUGIN_ROOT
    # How the SDK reaches the CLI; tests replace it. None starts the CLI through the launcher.
    transport: MakeTransport | None = None
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    turns: int = 0
    session_cost: float = 0.0
    launcher: Path | None = None

    def close(self) -> None:
        """Remove the launcher: it exists only for the run's lifetime."""
        if self.launcher is not None:
            self.launcher.unlink(missing_ok=True)

    def options(self) -> ClaudeAgentOptions:
        """The plugin, skill, model, tools and settings `claude -p` is given, and this
        session: started under its id on the first turn, resumed after."""
        session: dict[str, Any] = (
            {"session_id": self.session_id} if self.turns == 0 else {"resume": self.session_id})
        return ClaudeAgentOptions(
            model=self.model,
            cwd=self.project_dir,
            env={**self.env, **SDK_ENVIRONMENT},
            cli_path=self.launcher,
            plugins=[{"type": "local", "path": str(self.plugin_dir)}],
            tools=["Skill"],
            allowed_tools=[ENGINE_TOOLS],
            setting_sources=[],
            # Claude Code's own system prompt, as in `claude -p`; the SDK's default is none.
            system_prompt={"type": "preset", "preset": "claude_code"},
            max_turns=self.max_agent_turns,
            **session,
        )

    def _make_transport(self, options: ClaudeAgentOptions) -> Transport:
        if self.transport is not None:
            return self.transport(options)
        if self.launcher is None:
            raise PluginError("AgentSdk needs a launcher (see make_plugin)")
        return SubprocessCLITransport(prompt=_no_prompt(), options=options)

    def _send_once(self, message: str, timeout: float) -> TurnResult:
        options = self.options()
        stderr: list[str] = []
        options.stderr = stderr.append
        transport = DialogAnsweringTransport(self._make_transport(options), self.answer_dialog)
        problem: BaseException | None = None
        try:
            anyio.run(self._turn, options, transport, message, timeout)
        except TimeoutError as error:
            raise TimeoutError(f"the plugin turn took longer than {timeout:.0f}s") from error
        except Exception as error:  # such as an error result's non-zero exit
            if transport.error is None and not isinstance(error, ClaudeSDKError):
                raise
            problem = error
        self.turns += 1
        if transport.error is not None:
            raise transport.error
        stream = transport.stream
        results = [event for event in stream if event.get("type") == "result"]
        if not results:
            detail = str(problem) if problem else "".join(stderr).strip()
            raise PluginError(f"the Agent SDK turn ended with no result: {detail[-2000:]}")
        reply, is_error = reply_of(results[-1], stream)
        return TurnResult(reply, is_error, stream, "\n".join(stderr), dialogs=transport.dialogs)

    @staticmethod
    async def _turn(options: ClaudeAgentOptions, transport: Transport, message: str,
                    timeout: float) -> None:
        with anyio.fail_after(max(timeout, 0.001)):
            async with ClaudeSDKClient(options, transport=transport) as client:
                await client.query(message)
                async for _ in client.receive_response():
                    pass


async def _no_prompt() -> AsyncIterator[dict[str, Any]]:
    """The transport's prompt stream: empty, as ClaudeSDKClient sends each message itself."""
    return
    yield {}  # pragma: no cover - makes this an async generator
