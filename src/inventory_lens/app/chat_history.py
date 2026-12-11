"""The app's chats, kept in the Workspace (ADR-0007), so the Analyst can close the app and
carry on where they left off.

Each session is one file, `chat/<session id>.jsonl` in the Workspace, of readable JSON lines:

- first, the session itself: `{"type": "session", "id", "started_at", "provider", "model",
  "app_version"}`;
- then, in order, each message as it was sent to or received from the model:
  `{"type": "message", "at", "message": {...}}`. The model's own messages are kept exactly
  as LiteLLM returned them, Gemini's thought signatures included, because a resumed
  conversation must send them back unchanged;
- after each model call, its usage and estimated cost: `{"type": "usage", "at", "model",
  "usage": {...}, "cost_usd"}`.

The file is rewritten whole at each change (written atomically, so a reader never sees half
of it) under the Workspace's write lock, which the engine and the Weekly Check share. A
session belongs to one provider and model; when the Workspace's choice changes, a new session
starts and the old file stays as it was. No API key is ever written here: the messages are
what the model was sent and what it answered, and the app never puts a key in one.

`llm_log.jsonl` stays the engine's own record of every tool result it returned for the LLM;
the chat holds the conversation around them.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from inventory_lens.app.prices import Usage
from inventory_lens.workspace import Workspace
from inventory_lens.workspace_files import write_atomically

FOLDER = "chat"
_NAME = re.compile(r"^\d{8}T\d{12}Z-[0-9a-f]{6}$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id() -> str:
    """A session id that sorts by when it started, to the microsecond."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-" + secrets.token_hex(3)


@dataclass
class Spend:
    """One model call's usage and its estimated cost (None when the model has no price)."""

    at: str
    model: str
    usage: Usage
    cost_usd: float | None


@dataclass
class ChatSession:
    """One chat with the model in a Workspace: its messages, oldest first, and what each
    model call used and cost."""

    workspace: Path
    id: str
    provider: str
    model: str
    app_version: str
    started_at: str = field(default_factory=_now)
    messages: list[dict[str, Any]] = field(default_factory=list)
    spend: list[Spend] = field(default_factory=list)
    # The file's lines after the first, in the order things happened.
    records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def path(self) -> Path:
        return self.workspace / FOLDER / f"{self.id}.jsonl"

    @property
    def cost_usd(self) -> float:
        """The session's estimated cost so far, in US$: every priced call added up."""
        return sum(entry.cost_usd for entry in self.spend if entry.cost_usd is not None)

    @property
    def unpriced_calls(self) -> int:
        return sum(1 for entry in self.spend if entry.cost_usd is None)

    @property
    def usage(self) -> Usage:
        """Every call's tokens added up."""
        total = Usage()
        for entry in self.spend:
            u = entry.usage
            total = Usage(total.input_tokens + u.input_tokens,
                          total.cached_tokens + u.cached_tokens,
                          total.cache_write_tokens + u.cache_write_tokens,
                          total.output_tokens + u.output_tokens,
                          total.thinking_tokens + u.thinking_tokens)
        return total

    def add_message(self, message: dict[str, Any], at: str | None = None,
                    **notes: Any) -> None:
        """Add a message; `notes` are kept beside it in the file (such as how a tool call
        went, `tool_state`) and never sent to the model."""
        self.messages.append(message)
        self.records.append({"type": "message", "at": at or _now(), **notes,
                             "message": message})

    def add_spend(self, model: str, usage: Usage, cost_usd: float | None,
                  at: str | None = None) -> None:
        spent = Spend(at or _now(), model, usage, cost_usd)
        self.spend.append(spent)
        self.records.append({"type": "usage", "at": spent.at, "model": model,
                             "usage": usage.as_dict(), "cost_usd": cost_usd})

    def lines(self) -> list[dict[str, Any]]:
        """The session as the file's lines."""
        head = {"type": "session", "id": self.id, "started_at": self.started_at,
                "provider": self.provider, "model": self.model,
                "app_version": self.app_version}
        return [head, *self.records]

    def save(self) -> None:
        """Write the session's file whole, atomically and under the Workspace's lock."""
        text = "".join(json.dumps(line, ensure_ascii=False, default=str) + "\n"
                       for line in self.lines())
        with Workspace(self.workspace).locked():
            write_atomically(self.path, text)


def _session_files(workspace: Path) -> list[Path]:
    folder = workspace / FOLDER
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("*.jsonl") if _NAME.match(path.stem))


def load(path: Path) -> ChatSession | None:
    """The session in `path`, or None when the file is not a chat session the app can read.
    A line it cannot read is skipped, so one damaged line loses only itself."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    lines: list[dict[str, Any]] = []
    for raw in text.splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict):
            lines.append(line)
    if not lines or lines[0].get("type") != "session":
        return None
    head = lines[0]
    session = ChatSession(
        workspace=path.parent.parent, id=str(head.get("id") or path.stem),
        provider=str(head.get("provider") or ""), model=str(head.get("model") or ""),
        app_version=str(head.get("app_version") or ""),
        started_at=str(head.get("started_at") or ""))
    for line in lines[1:]:
        at = str(line.get("at") or "")
        if line.get("type") == "message" and isinstance(line.get("message"), dict):
            notes = {key: value for key, value in line.items()
                     if key not in ("type", "at", "message")}
            session.add_message(dict(line["message"]), at, **notes)
        elif line.get("type") == "usage":
            cost = line.get("cost_usd")
            session.add_spend(str(line.get("model") or ""), Usage.from_dict(line.get("usage")),
                              float(cost) if isinstance(cost, (int, float))
                              and not isinstance(cost, bool) else None, at)
    return session


def latest(workspace: Path, provider: str, model: str) -> ChatSession | None:
    """The Workspace's most recent session, when it is with `provider` and `model`: the one
    the app resumes. None when there is none, or the latest is with another model."""
    for path in reversed(_session_files(workspace)):
        session = load(path)
        if session is not None:
            return session if (session.provider, session.model) == (provider, model) else None
    return None


def sessions(workspace: Path) -> list[dict[str, Any]]:
    """Every session kept in the Workspace, newest first, as the page lists them."""
    found = []
    for path in reversed(_session_files(workspace)):
        session = load(path)
        if session is not None:
            found.append({"id": session.id, "started_at": session.started_at,
                          "provider": session.provider, "model": session.model,
                          "messages": len(session.messages), "cost_usd": session.cost_usd})
    return found
