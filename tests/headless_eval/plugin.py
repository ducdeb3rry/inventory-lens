"""The plugin side: Claude Code with the plugin loaded from this checkout, one process per
turn, resumed by session id. This module drives it headless with `claude -p`
(`--driver claude-p`); `agent_sdk` drives it through the Claude Agent SDK, which can answer
the engine's dialogs.

The process gets a clean environment: the subscription OAuth token from
`claude setup-token` as CLAUDE_CODE_OAUTH_TOKEN, an isolated HOME and config directory,
and only the variables needed to reach the network and run uv. Nothing else from the
calling environment, such as an ANTHROPIC_* variable or a host session's settings, leaks in.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Mapping
from dataclasses import asdict, astuple, dataclass, field
from pathlib import Path
from typing import Any

from headless_eval.dialogs import AnsweredDialog
from headless_eval.limits import TRANSIENT, backoff, classify

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
TOKEN_VARIABLE = "INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN"
# The engine's tools, as Claude Code names a plugin's MCP server tools.
ENGINE_TOOLS = "mcp__plugin_inventory-lens_inventory-lens__*"
SKILL = "/inventory-lens:discovery"
# A transient rate-limit or overload error is retried up to RETRIES times, each after a
# wait of at most MAX_BACKOFF_SECONDS; a usage limit is never retried.
RETRIES = 4
MAX_BACKOFF_SECONDS = 120

# Variables passed through unchanged: locale, temp dir, proxies and trust stores. All else
# is dropped.
_PASSED = {
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ",
    "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
}
_SECRET_WORDS = ("TOKEN", "PASSWORD", "SECRET", "KEY", "AUTH")


class PluginError(RuntimeError):
    """The plugin side could not run a turn."""


def plugin_from_checkout(folder: Path) -> Path:
    """A copy of the plugin in `folder` whose engine is this checkout's, built as a wheel.

    The plugin pins the engine to its published version on PyPI, so loading the checkout
    as it is would evaluate the released engine, not the one being changed. As in the
    packaging tests, the pin is pointed at a wheel built from the checkout."""
    engine = folder / "engine"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(engine), str(PLUGIN_ROOT)],
                   check=True, capture_output=True)
    (wheel,) = engine.glob("inventory_lens-*.whl")
    plugin = folder / "plugin"
    shutil.copytree(PLUGIN_ROOT / ".claude-plugin", plugin / ".claude-plugin")
    shutil.copytree(PLUGIN_ROOT / "skills", plugin / "skills")
    manifest_file = plugin / ".claude-plugin" / "plugin.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    pin = f"inventory-lens=={manifest['version']}"
    server = manifest["mcpServers"]["inventory-lens"]
    if pin not in server["args"]:
        raise PluginError(f"plugin.json does not launch the engine with {pin}")
    server["args"] = [str(wheel) if arg == pin else arg for arg in server["args"]]
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return plugin


def clean_environment(parent: Mapping[str, str], home: Path, token: str) -> dict[str, str]:
    """The environment for `claude -p`: the allow-listed variables of `parent`, uv's
    settings without credentials, an isolated HOME and the OAuth token."""
    env = {name: value for name, value in parent.items() if name in _PASSED}
    env.update({
        name: value for name, value in parent.items()
        if name.startswith("UV_") and not any(word in name for word in _SECRET_WORDS)
    })
    env.update({
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "CLAUDE_CODE_OAUTH_TOKEN": token,
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
    })
    return env


def oauth_token(parent: Mapping[str, str]) -> str:
    token = parent.get(TOKEN_VARIABLE, "").strip()
    if not token:
        raise PluginError(f"Set {TOKEN_VARIABLE} to a token from `claude setup-token`.")
    return token


@dataclass(frozen=True)
class Usage:
    """What plugin turns cost: `cost_usd` is the list-price equivalent Claude Code reports,
    not a charge against an API key. The `result` event's `total_cost_usd` runs on across
    `--resume`, so a turn's own cost is its increase over the session's previous total;
    the token counts in `usage` are already per turn."""

    plugin_turns: int = 0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(*(a + b for a, b in zip(
            astuple(self), astuple(other), strict=True)))

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "cost_usd": round(self.cost_usd, 4)}


def total_cost_of(stream: list[dict[str, Any]]) -> float:
    """The session's running `total_cost_usd` after this turn, 0 if it has no result."""
    results = [event for event in stream if event.get("type") == "result"]
    return float(results[-1].get("total_cost_usd") or 0) if results else 0.0


def usage_of(stream: list[dict[str, Any]], previous_cost: float = 0.0) -> Usage:
    """The usage of one plugin turn, from the stream's `result` event; `previous_cost` is
    the session's running total before this turn."""
    results = [event for event in stream if event.get("type") == "result"]
    if not results:
        return Usage()
    result = results[-1]
    tokens = result.get("usage") or {}
    return Usage(
        plugin_turns=1, cost_usd=total_cost_of(stream) - previous_cost,
        input_tokens=int(tokens.get("input_tokens") or 0),
        output_tokens=int(tokens.get("output_tokens") or 0),
        cache_creation_tokens=int(tokens.get("cache_creation_input_tokens") or 0),
        cache_read_tokens=int(tokens.get("cache_read_input_tokens") or 0),
    )


@dataclass
class TurnResult:
    reply: str
    is_error: bool
    stream: list[dict[str, Any]]
    stderr: str
    previous_cost: float = 0.0  # the session's running total before this turn
    dialogs: list[AnsweredDialog] = field(default_factory=list)  # answered during the turn

    @property
    def usage(self) -> Usage:
        return usage_of(self.stream, self.previous_cost)


class Session:
    """One plugin conversation, a turn at a time: what both drivers share. Each turn is
    retried on a transient error and costed by its increase in the session's running total.
    A driver supplies `_send_once`, which advances `turns`."""

    session_id: str
    turns: int
    session_cost: float  # `total_cost_usd` after the last turn of this session

    def _send_once(self, message: str, timeout: float) -> TurnResult:
        raise NotImplementedError

    def send(self, message: str, timeout: float) -> TurnResult:
        """Send the Analyst's message and wait for the plugin's reply. A transient
        rate-limit or overload error backs off and tries again within `timeout`, so it
        never counts as a failed run; the last error is returned if it does not clear."""
        deadline = time.monotonic() + timeout
        for attempt in range(RETRIES + 1):
            first_turn = self.turns == 0
            result = self._send_once(message, deadline - time.monotonic())
            wait = backoff(attempt, MAX_BACKOFF_SECONDS)
            if (not result.is_error or classify(result.reply) != TRANSIENT
                    or attempt == RETRIES or deadline - time.monotonic() <= wait):
                return self._costed(result)
            if first_turn:  # no session was started: begin again under a new id
                self.turns = 0
                self.session_cost = 0.0
                self.session_id = str(uuid.uuid4())
            time.sleep(wait)
        raise AssertionError("unreachable")

    def _costed(self, result: TurnResult) -> TurnResult:
        """Stamp the turn with the session's total before it, and advance that total when the
        turn reported one: a stream with no result leaves it as it was."""
        result.previous_cost = self.session_cost
        if any(event.get("type") == "result" for event in result.stream):
            self.session_cost = total_cost_of(result.stream)
        return result


@dataclass
class ClaudeCode(Session):
    """One headless Claude Code conversation in `project_dir`, driven with `claude -p`."""

    project_dir: Path
    home: Path
    model: str
    env: dict[str, str]
    max_agent_turns: int
    plugin_dir: Path = PLUGIN_ROOT
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    turns: int = 0
    session_cost: float = 0.0
    executable: str = "claude"

    def _send_once(self, message: str, timeout: float) -> TurnResult:
        claude = shutil.which(self.executable, path=self.env.get("PATH"))
        if claude is None:
            raise PluginError(f"{self.executable!r} is not on PATH")
        session = ["--session-id", self.session_id] if self.turns == 0 else ["--resume", self.session_id]
        command = [
            claude, "-p", message, *session,
            "--model", self.model,
            "--plugin-dir", str(self.plugin_dir),
            "--tools", "Skill",
            "--allowedTools", ENGINE_TOOLS,
            "--setting-sources", "",
            "--max-turns", str(self.max_agent_turns),
            "--output-format", "stream-json", "--verbose",
        ]
        try:
            done = subprocess.run(
                command, cwd=self.project_dir, env=self.env, capture_output=True, text=True,
                timeout=timeout, stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(f"the plugin turn took longer than {timeout:.0f}s") from error
        self.turns += 1
        stream = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        results = [event for event in stream if event.get("type") == "result"]
        if not results:
            raise PluginError(f"claude exited {done.returncode} with no result: "
                              f"{done.stderr.strip()[-2000:]}")
        reply, is_error = reply_of(results[-1], stream)
        return TurnResult(reply, is_error, stream, done.stderr)


def reply_of(result: dict[str, Any], stream: list[dict[str, Any]]) -> tuple[str, bool]:
    """The plugin's reply from a turn's `result` event, and whether the turn failed. A turn
    cut off at the agentic-step cap replies with its last text."""
    reply = str(result.get("result") or "")
    if result.get("subtype") == "error_max_turns" and not reply:
        reply = _last_text(stream)
    return reply, bool(result.get("is_error"))


def _last_text(stream: list[dict[str, Any]]) -> str:
    texts = [
        block["text"] for event in stream if event.get("type") == "assistant"
        for block in event["message"]["content"] if block.get("type") == "text"
    ]
    return texts[-1] if texts else ""


def default_uv_cache(parent: Mapping[str, str]) -> str | None:
    """The calling user's uv cache, so the isolated HOME does not rebuild the engine's
    environment from nothing on every run."""
    if "UV_CACHE_DIR" in parent:
        return parent["UV_CACHE_DIR"]
    uv = shutil.which("uv", path=parent.get("PATH"))
    if uv is None:
        return None
    done = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True,
                          env=dict(os.environ))
    return done.stdout.strip() or None
