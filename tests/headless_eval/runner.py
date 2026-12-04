"""One organization's headless Interview, end to end: generate its Data Sources, hold the
conversation between the plugin and the simulated Analyst within the caps, and grade it.

Everything lands in the organization's run folder: the project the plugin worked in (with
its Workspace), `transcript.md`, each plugin turn's raw stream, and `turn_ends.json`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from headless_eval.agent_sdk import AgentSdk, bundled_cli, write_launcher
from headless_eval.analyst import END
from headless_eval.dialogs import DECLINE, AnsweredDialog, Dialog, DialogAnswer
from headless_eval.grader import Conversation, Resumed, find_workspace, grade, read_log
from headless_eval.plugin import (
    PLUGIN_ROOT, SKILL, ClaudeCode, TurnResult, Usage, clean_environment)
from headless_eval.report import RunOutcome
from headless_eval.resume import log_length, replay_earlier_session
from headless_eval.sheets import (
    CompareExpected, DataUpdateExpected, LookUpExpected, PersonaSheet)
from synthetic import generate


@dataclass(frozen=True)
class Caps:
    max_analyst_turns: int
    max_agent_turns: int
    timeout_seconds: float


class Analyst(Protocol):
    def answer(self, consultant: str) -> str: ...

    def answer_dialog(self, dialog: Dialog) -> DialogAnswer: ...


class Plugin(Protocol):
    def send(self, message: str, timeout: float) -> TurnResult: ...


def run_organization(
    sheet: PersonaSheet, folder: Path, plugin: Plugin, analyst: Analyst, caps: Caps,
    project_dir: Path,
) -> RunOutcome:
    started = time.monotonic()
    transcript = folder / "transcript.md"
    turn_ends: list[int] = []
    resumed = resumed_from(sheet, project_dir)
    # A fresh start names the skill, as the README tells a new Analyst to; an Analyst
    # coming back just says what they want, with no slash command.
    opening = sheet.opening_message(project_dir / "data")
    message = opening if resumed else f"{SKILL} {opening}"
    ended = "turn cap"
    analyst_turns = 0
    plugin_seconds: list[float] = []
    analyst_seconds: list[float] = []
    usage = Usage()
    replies: list[str] = []
    host_tool_inputs: list[str] = []
    analyst_messages: list[str] = [opening]
    dialogs: list[AnsweredDialog] = []
    _append(transcript, f"# {sheet.organization}\n")
    try:
        while True:
            remaining = caps.timeout_seconds - (time.monotonic() - started)
            if remaining <= 0:
                ended = "time cap"
                break
            _append(transcript, f"\n## Analyst ({analyst_turns})\n\n{message}\n")
            sent = time.monotonic()
            result = plugin.send(message, timeout=remaining)
            plugin_seconds.append(time.monotonic() - sent)
            usage += result.usage
            turn = len(turn_ends)
            _write_stream(folder / f"plugin_turn_{turn:02d}.jsonl", result)
            turn_ends.append(_log_length(project_dir))
            replies.append(result.reply)
            host_tool_inputs += _host_tool_inputs(result)
            dialogs += result.dialogs
            for answered in result.dialogs:
                _append(transcript, _dialog_entry(turn, answered))
            _append(transcript, f"\n## Plugin ({turn})\n\n"
                    f"_tools: {', '.join(_tools(result)) or 'none'}_\n\n{result.reply}\n")
            if result.is_error:
                # Such as a usage limit: the Analyst must never be handed it as a reply.
                ended = f"error: plugin: {result.reply or 'the turn failed'}"[:300]
                break
            if isinstance(sheet.expected, DataUpdateExpected):
                # The Workspace starts with a confirmed plan: the scenario ends once the
                # Field Mapping is confirmed again on the updated data.
                if _remapped(project_dir, resumed):
                    ended = "Field Mapping confirmed again"
                    break
            elif isinstance(sheet.expected, (LookUpExpected, CompareExpected)):
                if _answered(project_dir, resumed, ANSWERING_TOOL[type(sheet.expected)]):
                    ended = "question answered"
                    break
            elif _plan_confirmed(project_dir):
                ended = "plan confirmed"
                break
            if analyst_turns >= caps.max_analyst_turns:
                ended = "turn cap"
                break
            asked = time.monotonic()
            message = analyst.answer(result.reply)
            analyst_seconds.append(time.monotonic() - asked)
            analyst_turns += 1
            analyst_messages.append(message)
            if message.strip() == END:
                ended = "Analyst ended"
                _append(transcript, f"\n## Analyst ({analyst_turns})\n\n{END}\n")
                break
    except TimeoutError:
        ended = "time cap"
    except Exception as error:  # report it and grade what was done
        ended = f"error: {type(error).__name__}: {error}"[:300]
    (folder / "turn_ends.json").write_text(json.dumps(turn_ends))
    workspace = find_workspace(project_dir)
    # The earlier session's log entries count as turn 0, before the conversation.
    graded_ends = [resumed.log_entries, *turn_ends] if resumed else turn_ends
    score = grade(sheet.organization, workspace, sheet.expected, graded_ends, resumed,
                  Conversation(tuple(replies), tuple(host_tool_inputs),
                               tuple(analyst_messages), tuple(dialogs)))
    return RunOutcome(sheet.organization, ended, analyst_turns,
                      time.monotonic() - started, str(transcript), score,
                      tuple(plugin_seconds), tuple(analyst_seconds), usage)


def prepare_project(sheet: PersonaSheet, folder: Path) -> Path:
    """The project folder the plugin works in, holding the organization's Data Sources,
    and for a scenario that resumes, the Workspace its earlier session left."""
    project = folder / "project"
    if sheet.earlier_session is not None:
        replay_earlier_session(sheet.earlier_session, project, sheet.seed, sheet.generator)
    else:
        generate(sheet.generator, project / "data", seed=sheet.seed)
    return project


def resumed_from(sheet: PersonaSheet, project_dir: Path) -> Resumed | None:
    """Where a resumed conversation starts, read from the Workspace the earlier session
    left before any plugin turn; None for a fresh start."""
    earlier = sheet.earlier_session
    if earlier is None:
        return None
    workspace = (project_dir / str(earlier["workspace"])).resolve()
    return Resumed(
        workspace=workspace,
        project_dir=project_dir,
        log_entries=log_length(workspace),
        finished_steps=tuple(earlier.get("finished_steps") or ()),
        answered_topics=tuple(earlier.get("answered_topics") or ()),
        next_step=tuple(earlier.get("next_step") or ()),
    )


def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def _dialog_entry(turn: int, answered: AnsweredDialog) -> str:
    """A dialog the engine asked during a plugin turn, and the Analyst's answer, which went
    to the engine and not into the plugin's conversation."""
    quoted = "\n".join(f"> {line}" if line else ">"
                       for line in answered.dialog.message.strip().splitlines())
    return (f"\n## Dialog (during plugin turn {turn}, from {answered.dialog.server})\n\n"
            f"{quoted}\n\nFields:\n{answered.dialog.describe_fields()}\n\n"
            f"Analyst's answer, to the engine: **{answered.answer.describe()}**\n")


def _write_stream(path: Path, result: TurnResult) -> None:
    path.write_text("".join(json.dumps(event, ensure_ascii=False) + "\n"
                            for event in result.stream), encoding="utf-8")
    if result.stderr.strip():
        path.with_suffix(".stderr.txt").write_text(result.stderr, encoding="utf-8")


def _tools(result: TurnResult) -> list[str]:
    names = []
    for event in result.stream:
        if event.get("type") != "assistant":
            continue
        for block in event["message"]["content"]:
            if block.get("type") == "tool_use":
                names.append(str(block["name"]).rsplit("__", 1)[-1])
    return names


def _host_tool_inputs(result: TurnResult) -> list[str]:
    """The input of each call to one of the host's own tools, not the engine's, as JSON."""
    inputs = []
    for event in result.stream:
        if event.get("type") != "assistant":
            continue
        for block in event["message"]["content"]:
            if block.get("type") == "tool_use" and not str(block["name"]).startswith("mcp__"):
                inputs.append(json.dumps({"tool": block["name"], "input": block.get("input")},
                                         ensure_ascii=False))
    return inputs


# The tool that answers the question of a look-up or a Run Comparison scenario.
ANSWERING_TOOL = {LookUpExpected: "look_up_items", CompareExpected: "compare_segmentation_runs"}


def _answered(project_dir: Path, resumed: Resumed | None, tool: str) -> bool:
    """Whether `tool` has answered in this conversation: the question is answered."""
    workspace = find_workspace(project_dir)
    if workspace is None:
        return False
    start = resumed.log_entries if resumed else 0
    return any(e.ok and e.tool == tool for e in read_log(workspace, [])[start:])


def _remapped(project_dir: Path, resumed: Resumed | None) -> bool:
    """Whether the Field Mapping was confirmed again after a Data Update in this
    conversation."""
    workspace = find_workspace(project_dir)
    if workspace is None:
        return False
    start = resumed.log_entries if resumed else 0
    done = [e.tool for e in read_log(workspace, [])[start:] if e.ok]
    return ("confirm_data_update" in done
            and "confirm_field_mapping" in done[done.index("confirm_data_update"):])


def _log_length(project_dir: Path) -> int:
    workspace = find_workspace(project_dir)
    log = workspace / "llm_log.jsonl" if workspace else None
    if log is None or not log.is_file():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.strip())


def _plan_confirmed(project_dir: Path) -> bool:
    workspace = find_workspace(project_dir)
    plan = workspace / "segmentation_plan.yaml" if workspace else None
    if plan is None or not plan.is_file():
        return False
    data: Any = yaml.safe_load(plan.read_text(encoding="utf-8"))
    return isinstance(data, dict) and data.get("status") == "confirmed"


# How the plugin is driven: through the Claude Agent SDK, whose host answers the engine's
# dialogs with the simulated Analyst, or with `claude -p`, which cannot answer them.
AGENT_SDK = "agent-sdk"
CLAUDE_P = "claude-p"
DRIVERS = (AGENT_SDK, CLAUDE_P)


def make_plugin(project_dir: Path, folder: Path, model: str, parent: Mapping[str, str],
                token: str, uv_cache: str | None, caps: Caps,
                plugin_dir: Path | None = None, *, driver: str = AGENT_SDK,
                answer_dialog: Callable[[Dialog], DialogAnswer] | None = None,
                ) -> ClaudeCode | AgentSdk:
    """Claude Code for this organization, with its own isolated HOME and temporary folder
    (so runs side by side share no path but the plugin copy and the uv cache). Through the
    Agent SDK, `answer_dialog` answers the engine's dialogs; without one each is declined."""
    home = folder / "home"
    home.mkdir(parents=True, exist_ok=True)
    temporary = folder / "tmp"
    temporary.mkdir(exist_ok=True)
    env = clean_environment(parent, home, token)
    env["TMPDIR"] = str(temporary)
    if uv_cache:
        env["UV_CACHE_DIR"] = uv_cache
    if driver == CLAUDE_P:
        return ClaudeCode(project_dir=project_dir, home=home, model=model, env=env,
                          max_agent_turns=caps.max_agent_turns,
                          plugin_dir=plugin_dir or PLUGIN_ROOT)
    if driver != AGENT_SDK:
        raise ValueError(f"unknown driver {driver!r}; choose one of {', '.join(DRIVERS)}")
    return AgentSdk(project_dir=project_dir, home=home, model=model, env=env,
                    max_agent_turns=caps.max_agent_turns,
                    answer_dialog=answer_dialog or _decline,
                    plugin_dir=plugin_dir or PLUGIN_ROOT,
                    launcher=write_launcher(folder, bundled_cli(), list(env)))


def _decline(dialog: Dialog) -> DialogAnswer:
    return DialogAnswer(DECLINE)
