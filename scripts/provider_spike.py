"""Providers spike (issue #88): the engine's tools through LiteLLM, sent to several vendors.

Research only, not part of the package. It starts the engine over stdio with the official
MCP client, converts its tools with LiteLLM (`load_mcp_tools(..., format="openai")`) and
checks, for each model:

- `accept`: whether the full tool list is accepted as it is. For Gemini it also sends the
  engine's own schemas straight to the Gemini API, once through `parametersJsonSchema` and
  once through `parameters`, to see which field takes them.
- `tasks`: whether the model makes a valid call to each tool with a free-form parameter,
  as the engine validates it, on a fixed prompt against a Synthetic Organization. Each task
  gets a fresh Workspace brought to the right step through the engine (no model involved),
  the full tool list, the server's instructions and SKILL.md as the system prompt. Every
  call the model makes is run on the engine and its result sent back, for at most
  `--turns` model calls, so a model can correct a call the engine refused.
- `count`: the tokens of the fixed prefix (tools and system prompt), from the vendors'
  free token-counting endpoints.

Every call is priced from its usage at the list prices below and added to a spend ledger
in the output folder; a call is not sent once the ledger, plus a margin for that call,
would pass `--cap` (US$). Keys come from the environment and are never printed.

    uv run python scripts/provider_spike.py count
    uv run python scripts/provider_spike.py accept --model gemini-3.8-flash
    uv run python scripts/provider_spike.py tasks --model gemini-3.8-flash --task field_mapping
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.context import ClientRequestContext  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp.types import ElicitRequestParams, ElicitResult, ErrorData  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from synthetic import generate  # noqa: E402

GEMINI_KEY = "INVENTORY_LENS_EVAL_GEMINI_API_KEY"
CLAUDE_TOKEN = "INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN"
OPENAI_KEY = "OPENAI_API_KEY"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models"
SKILL = ROOT / "skills" / "discovery" / "SKILL.md"


@dataclass(frozen=True)
class Model:
    litellm: str  # the model as LiteLLM names it
    vendor: str  # gemini, anthropic or openai
    key: str  # the environment variable holding its key
    # List prices per million tokens, as the vendor's pricing page gives them on the date
    # of the research note (docs/research/app-providers.md).
    input: float
    cached_input: float
    output: float  # thinking tokens included
    cache_write: float = 0.0  # 5-minute cache writes, where the vendor bills them


MODELS = {
    "gemini-4-carbon": Model("gemini/gemini-4-carbon", "gemini", GEMINI_KEY, 4.00, 0.20, 20.00),
    "gemini-3.8-flash": Model("gemini/gemini-3.8-flash", "gemini", GEMINI_KEY, 0.75, 0.075, 3.75),
    "claude-sonnet-5-5": Model("anthropic/claude-sonnet-5-5", "anthropic", CLAUDE_TOKEN,
                               2.00, 0.10, 10.00, cache_write=2.50),
    "gpt-6.2-sol": Model("openai/gpt-6.2-sol", "openai", OPENAI_KEY, 2.00, 0.10, 10.00),
}


# --- spend ledger ---------------------------------------------------------------------------

@dataclass
class Ledger:
    path: Path
    cap: float

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line]

    def spent(self) -> float:
        return sum(float(e["cost_usd"]) for e in self.entries())

    def check(self, margin: float) -> None:
        spent = self.spent()
        if spent + margin > self.cap:
            raise SystemExit(f"Stopping: spent ${spent:.4f}; the next call (up to ${margin:.4f}) "
                             f"would pass the ${self.cap:.2f} cap.")

    def add(self, model: str, what: str, usage: Usage) -> float:
        cost = usage.cost(MODELS[model])
        with self.path.open("a") as stream:
            stream.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model,
                                     "what": what, **asdict(usage), "cost_usd": cost}) + "\n")
        return cost


@dataclass
class Usage:
    prompt_tokens: int = 0  # every input token, cached ones included
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0  # thinking tokens included
    thinking_tokens: int = 0

    def cost(self, model: Model) -> float:
        uncached = self.prompt_tokens - self.cached_tokens - self.cache_write_tokens
        return (uncached * model.input + self.cached_tokens * model.cached_input
                + self.cache_write_tokens * model.cache_write
                + self.output_tokens * model.output) / 1_000_000


def litellm_usage(response: Any) -> Usage:
    usage = response.usage
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    completion_details = getattr(usage, "completion_tokens_details", None)
    cached = int(getattr(prompt_details, "cached_tokens", 0) or 0)
    written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    thinking = int(getattr(completion_details, "reasoning_tokens", 0) or 0)
    return Usage(int(usage.prompt_tokens or 0), cached, written,
                 int(usage.completion_tokens or 0), thinking)


def gemini_usage(body: dict[str, Any]) -> Usage:
    meta = body.get("usageMetadata", {})
    thinking = int(meta.get("thoughtsTokenCount", 0))
    return Usage(int(meta.get("promptTokenCount", 0)), int(meta.get("cachedContentTokenCount", 0)),
                 0, int(meta.get("candidatesTokenCount", 0)) + thinking, thinking)


# --- the engine -----------------------------------------------------------------------------

async def _accept_dialog(context: ClientRequestContext, params: ElicitRequestParams
                         ) -> ElicitResult | ErrorData:
    """Answer each of the engine's dialogs as an Analyst who accepts: the confirm box ticked,
    every other field as the dialog fills it in. The dialogs are shown to no model."""
    schema = dict(getattr(params, "requested_schema", {}) or {})
    fields = dict(schema.get("properties") or {})
    content = {name: spec["default"] for name, spec in fields.items() if "default" in spec}
    if "confirm" in fields:
        content["confirm"] = True
    return ElicitResult(action="accept", content=content)


@dataclass
class Engine:
    session: ClientSession
    instructions: str

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """A setup call: it must succeed."""
        ok, result = await self.run(tool, arguments)
        if not ok:
            raise RuntimeError(f"setup call {tool} failed: {result}")
        return dict(json.loads(result))

    async def run(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        """Run a call as the engine validates it: (succeeded, the result's text)."""
        result = await self.session.call_tool(tool, arguments)
        if result.structured_content is not None and not result.is_error:
            return True, json.dumps(result.structured_content, ensure_ascii=False)
        text = " ".join(getattr(block, "text", "") for block in result.content)
        return not result.is_error, text


@asynccontextmanager
async def engine() -> AsyncIterator[Engine]:
    command = shutil.which("inventory-lens-mcp")
    if command is None:
        raise SystemExit("inventory-lens-mcp is not on PATH: run this with `uv run`.")
    server = StdioServerParameters(command=command, args=[], env=dict(os.environ))
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write, elicitation_callback=_accept_dialog) as session:
            init = await session.initialize()
            yield Engine(session, getattr(init, "instructions", None) or "")


async def openai_tools(session: ClientSession) -> list[dict[str, Any]]:
    from litellm.mcp_client.tools import load_mcp_tools

    return [dict(tool) for tool in await load_mcp_tools(session, format="openai")]


async def mcp_tools(session: ClientSession) -> list[dict[str, Any]]:
    from litellm.mcp_client.tools import load_mcp_tools

    return [tool.model_dump(by_alias=True, exclude_none=True)
            for tool in await load_mcp_tools(session, format="mcp")
            if isinstance(tool, BaseModel)]


def system_prompt(engine: Engine) -> str:
    """The same for every task, so that the vendors' prompt caching can reuse it."""
    skill = SKILL.read_text(encoding="utf-8")
    if skill.startswith("---"):
        skill = skill.split("---", 2)[2]
    return (
        f"{engine.instructions}\n\n"
        "You are the Inventory Lens app's assistant. You have only the engine's tools. "
        "Each message below names the project folder and the Workspace, and summarizes "
        "the conversation so far; act on it with the engine's tools now.\n\n"
        f"{skill.strip()}\n"
    )


def user_prompt(task: Task, folder: Path, opened: str) -> str:
    """The task's prompt after the Workspace's state, as open_workspace returned it earlier
    in the session, so the model need not spend calls finding and opening it."""
    return (f"(The project folder is {folder}; the Workspace is {folder / 'inventory-lens'}. "
            f"You opened it earlier in this session; open_workspace returned: {_cap_text(opened, 6000)})\n\n"
            + task.prompt.format(folder=folder))


# --- the free-form tasks --------------------------------------------------------------------

@dataclass(frozen=True)
class Task:
    tool: str  # the tool with a free-form parameter the task should end in
    prompt: str  # the Analyst's words, after a summary of the conversation so far
    setup: Callable[[Engine, Path], Awaitable[str]]  # brings a fresh Workspace to the step


CRITICALITY_MAPPING: dict[str, Any] = {
    "item_master": {"data_source": "item_master", "columns": {
        "client": "client", "item_code": "item_code", "description": "description",
        "category": "category", "handling_attributes": "handling"}},
    "movements": {"data_source": "movements", "columns": {
        "date": "movement_date", "client": "client", "item_code": "item_code",
        "movement_type": "movement_type", "quantity": "quantity", "order_ref": "order_ref"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"}},
}
MEDICAL_IS_VITAL = {"condition": {"client": "MEDILINK", "category": "Medical"},
                    "ved_class": "V", "commitment": "MEDILINK: same-day dispatch of medical Items."}
PROPOSALS = [
    {"client": "MEDILINK", "item_code": "GLOVES-M", "ved_class": "E",
     "basis": "Gloves are consumables used on the ward every day."},
    {"client": "HOMEWARE", "item_code": "BLEACH-5L", "ved_class": "D", "basis": "A household cleaner."},
    {"client": "HOMEWARE", "item_code": "KETTLE", "ved_class": "D", "basis": "A household appliance."},
    {"client": "HOMEWARE", "item_code": "CANDLE", "ved_class": "D", "basis": "Home decor."},
    {"client": "HOMEWARE", "item_code": "VASE", "ved_class": "D", "basis": "Home decor."},
]
TOPICS = ("objectives", "operating_model", "target_kpis", "client_service_commitments",
          "preferences")


async def _registered(engine: Engine, folder: Path, organization: str = "criticality-rules") -> str:
    workspace = str(folder / "inventory-lens")
    await engine.call("open_workspace", workspace=workspace, create=True, organization="Spike 3PL")
    await engine.call("acknowledge_notice", workspace=workspace)
    await engine.call("set_output_language", workspace=workspace, language="english")
    for path in generate(organization, folder / "data", seed=1).data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    return workspace


async def _mapped(engine: Engine, folder: Path) -> str:
    workspace = await _registered(engine, folder)
    await engine.call("validate_field_mapping", workspace=workspace, mapping=CRITICALITY_MAPPING)
    await engine.call("confirm_field_mapping", workspace=workspace)
    return workspace


async def _ruled(engine: Engine, folder: Path) -> str:
    workspace = await _mapped(engine, folder)
    await engine.call("record_criticality_rules", workspace=workspace, rules=[MEDICAL_IS_VITAL],
                      answer="MEDILINK's contract promises same-day dispatch of medical Items.")
    return workspace


async def _proposed(engine: Engine, folder: Path) -> str:
    workspace = await _ruled(engine, folder)
    await engine.call("propose_ved_classes", workspace=workspace, proposals=PROPOSALS)
    return workspace


async def _drafted(engine: Engine, folder: Path) -> str:
    workspace = await _proposed(engine, folder)
    await engine.call("confirm_ved_classes", workspace=workspace, confirmations=[
        {k: p[k] for k in ("client", "item_code", "ved_class")} for p in PROPOSALS])
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("confirm_data_landscape", workspace=workspace)
    for topic in TOPICS:
        if topic != "client_service_commitments":
            await engine.call("set_interview_topic_status", workspace=workspace, topic=topic,
                              status="not_applicable", reason="Not discussed in this test.")
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace


async def _run(engine: Engine, folder: Path) -> str:
    workspace = await _drafted(engine, folder)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={"choices": {
        "combined_segmentations": {"value": ["ABC-VED"], "reasoning": "The Analyst asked."}}})
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)
    return workspace


async def _renamed_export(engine: Engine, folder: Path) -> str:
    """A confirmed Workspace, and a newer movements export whose headers differ."""
    workspace = await _mapped(engine, folder)
    source = folder / "data" / "movements.csv"
    with source.open(newline="") as stream:
        rows = list(csv.reader(stream))
    rows[0] = ["Ship Date", "Owner", "SKU", "Type", "Qty", "Order No"]
    with (folder / "data" / "movements_2026.csv").open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    return workspace


async def _profiled(engine: Engine, folder: Path) -> str:
    return await _registered(engine, folder)


TASKS: dict[str, Task] = {
    "field_mapping": Task(
        "validate_field_mapping",
        "Summary so far: the notice is acknowledged and both of the Analyst's files are "
        "registered as Data Sources, item_master and movements (profile them if you need "
        "their columns). The Analyst said: \"In movements, PICK is a pick and RCV is a "
        "receipt. The handling column is the handling attribute. Please map the files.\"",
        _profiled),
    "criticality_rules": Task(
        "record_criticality_rules",
        "Summary so far: the Field Mapping is confirmed; you asked about Client service "
        "commitments. The Analyst said: \"MEDILINK's contract says every Medical item ships "
        "same day, so those are vital. For HOMEWARE, the Cleaning category is essential "
        "because of their supermarket contract. Yes, record those two rules as you "
        "described them.\"",
        _mapped),
    "propose_ved": Task(
        "propose_ved_classes",
        "Summary so far: the Criticality Rules are recorded. The Analyst said: \"For the "
        "Items no rule covers, propose a VED class for each and show me.\" (Look at "
        "summarize_ved_classes for the Items to propose.)",
        _ruled),
    "confirm_ved": Task(
        "confirm_ved_classes",
        "Summary so far: you proposed VED classes for the five Items no rule covers: "
        "GLOVES-M (MEDILINK) E, and for HOMEWARE BLEACH-5L D, KETTLE D, CANDLE D, VASE D. "
        "The Analyst said: \"I agree with all of them, except KETTLE: make it E, our "
        "client's staff canteen depends on it. Please confirm them.\"",
        _proposed),
    "target_kpis": Task(
        "record_interview_answer",
        "Summary so far: you asked about the Target KPIs. The Analyst said: \"We are held "
        "to a 99.5% order fill rate and dock-to-stock under 24 hours. We also track "
        "inventory accuracy, but there's no target on it yet.\" Record it.",
        _mapped),
    "plan_change": Task(
        "update_segmentation_plan",
        "Summary so far: Discovery is complete and you showed the Analyst the drafted "
        "Segmentation Plan. The Analyst said: \"Make the ABC cut-offs 70 and 90; our A "
        "class is too big for the forward pick area. And I want the ABC-VED combined "
        "segmentation too.\"",
        _drafted),
    "look_up": Task(
        "look_up_items",
        "Summary so far: the Segmentation Run is done (ABC, XYZ, VED, FSN, HML and ABC-VED). "
        "The Analyst said: \"Which Items are both A in ABC and V in VED?\"",
        _run),
    "data_update": Task(
        "measure_data_update",
        "Summary so far: the Field Mapping is confirmed. The Analyst said: \"Here is this "
        "year's movements export, {folder}/data/movements_2026.csv; it should replace the "
        "movements file. Our new WMS renamed the headers: the date is 'Ship Date', the "
        "client is 'Owner' and the item code is 'SKU'.\"",
        _renamed_export),
}


# --- calling the models ---------------------------------------------------------------------

def _key(model: Model) -> str:
    key = os.environ.get(model.key, "").strip()
    if not key:
        raise SystemExit(f"Set {model.key} to use {model.litellm}.")
    return key


_WIRE: list[dict[str, Any]] = []


def _install_wire_capture() -> None:
    """Keep the request body LiteLLM sends, to see which Gemini field carries the tools."""
    import litellm
    from litellm.integrations.custom_logger import CustomLogger

    class Capture(CustomLogger):
        def log_pre_api_call(self, model: str, messages: Any, kwargs: dict[str, Any]) -> None:
            body = (kwargs.get("additional_args") or {}).get("complete_input_dict")
            if isinstance(body, dict):
                _WIRE.append(body)

    litellm.callbacks = [Capture()]


def complete(name: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
    import litellm
    from litellm.exceptions import (
        APIConnectionError,
        InternalServerError,
        RateLimitError,
        ServiceUnavailableError,
    )

    model = MODELS[name]
    extra: dict[str, Any] = {}
    if model.vendor == "anthropic":
        # Cache the tools and the system prompt, as an app would.
        messages = [{"role": "system", "content": [{"type": "text", "text": messages[0]["content"],
                                                    "cache_control": {"type": "ephemeral"}}]},
                    *messages[1:]]
    # LiteLLM's own retries (`num_retries`) need tenacity, which it does not install; retry
    # rate limits and overloads here instead.
    for attempt in range(4):
        try:
            return litellm.completion(model=model.litellm, api_key=_key(model), messages=messages,
                                      tools=tools, tool_choice="auto", timeout=300, **extra)
        except (RateLimitError, ServiceUnavailableError, InternalServerError, APIConnectionError):
            if attempt == 3 or model.vendor == "anthropic":
                raise
            time.sleep(15 * (attempt + 1))
    raise AssertionError("unreachable")


@dataclass
class Attempt:
    tool: str
    arguments: Any
    engine_ok: bool
    engine_result: str


@dataclass
class TaskResult:
    model: str
    task: str
    expected_tool: str
    calls: list[Attempt] = field(default_factory=list)
    model_calls: int = 0
    usage: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    final_text: str = ""
    error: str = ""

    @property
    def first_tool(self) -> str:
        return self.calls[0].tool if self.calls else ""

    @property
    def expected_attempts(self) -> list[Attempt]:
        return [c for c in self.calls if c.tool == self.expected_tool]

    def summary(self) -> dict[str, Any]:
        expected = self.expected_attempts
        return {
            "model": self.model, "task": self.task, "expected_tool": self.expected_tool,
            "tools_called": [c.tool for c in self.calls],
            "called_expected": bool(expected),
            "first_expected_valid": expected[0].engine_ok if expected else None,
            "valid_within_budget": any(c.engine_ok for c in expected),
            "expected_attempts": len(expected),
            "model_calls": self.model_calls, "cost_usd": round(self.cost_usd, 5),
            "error": self.error,
        }


def _cap_text(text: str, limit: int = 12_000) -> str:
    return text if len(text) <= limit else text[:limit] + " …(truncated)"


async def run_task(name: str, task_name: str, turns: int, ledger: Ledger, margin: float,
                   out: Path, dry_run: bool = False) -> TaskResult:
    task = TASKS[task_name]
    result = TaskResult(name, task_name, task.tool)
    with tempfile.TemporaryDirectory(prefix="spike-") as tmp:
        folder = Path(tmp)
        async with engine() as eng:
            workspace = await task.setup(eng, folder)
            _, opened = await eng.run("open_workspace", {"workspace": workspace})
            tools = await openai_tools(eng.session)
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system_prompt(eng)},
                {"role": "user", "content": user_prompt(task, folder, opened)},
            ]
            for _ in range(0 if dry_run else turns):
                ledger.check(margin)
                try:
                    response = await asyncio.to_thread(complete, name, messages, tools)
                except Exception as error:  # a refused request is a finding, not a crash
                    result.error = f"{type(error).__name__}: {str(error)[:1500]}"
                    break
                usage = litellm_usage(response)
                result.cost_usd += ledger.add(name, f"task {task_name}", usage)
                result.usage.append(asdict(usage))
                result.model_calls += 1
                message = response.choices[0].message
                calls = list(message.tool_calls or [])
                messages.append(message.model_dump(exclude_none=True))
                if not calls:
                    result.final_text = str(message.content or "")
                    break
                done = False
                for call in calls:
                    try:
                        arguments = json.loads(call.function.arguments or "{}")
                    except json.JSONDecodeError:
                        arguments = call.function.arguments
                    if isinstance(arguments, dict):
                        ok, text = await eng.run(call.function.name, arguments)
                    else:
                        ok, text = False, "The arguments were not a JSON object."
                    result.calls.append(Attempt(call.function.name, arguments, ok, _cap_text(text, 3000)))
                    messages.append({"role": "tool", "tool_call_id": call.id,
                                     "content": _cap_text(text)})
                    done = done or (ok and call.function.name == task.tool)
                if done:
                    break
    (out / f"task-{name}-{task_name}.json").write_text(
        json.dumps({**asdict(result), "summary": result.summary()}, indent=1, ensure_ascii=False,
                   default=str))
    return result


# --- acceptance and token counts ------------------------------------------------------------

def gemini_post(model_id: str, method: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        f"{GEMINI_API}/{model_id}:{method}", data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "x-goog-api-key": _key(MODELS["gemini-3.8-flash"])})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return response.status, dict(json.loads(response.read()))
    except urllib.error.HTTPError as error:
        return error.code, dict(json.loads(error.read() or b"{}"))


def native_declarations(raw: list[dict[str, Any]], field_name: str) -> list[dict[str, Any]]:
    return [{"name": t["name"], "description": t.get("description", ""), field_name: t["inputSchema"]}
            for t in raw]


PING = "List the Workspaces in /tmp/spike-ping. Reply in one short sentence."


async def accept(name: str, ledger: Ledger, margin: float, out: Path) -> dict[str, Any]:
    model = MODELS[name]
    report: dict[str, Any] = {"model": name}
    async with engine() as eng:
        tools = await openai_tools(eng.session)
        raw = await mcp_tools(eng.session)
    # Through LiteLLM, as the app would send them.
    ledger.check(margin)
    _install_wire_capture()
    try:
        response = await asyncio.to_thread(complete, name, [
            {"role": "system", "content": "You help with inventory segmentation."},
            {"role": "user", "content": PING}], tools)
        usage = litellm_usage(response)
        report["litellm"] = {"accepted": True, "usage": asdict(usage),
                             "cost_usd": ledger.add(name, "accept litellm", usage),
                             "tool_calls": [c.function.name for c in response.choices[0].message.tool_calls or []]}
    except Exception as error:
        report["litellm"] = {"accepted": False, "error": f"{type(error).__name__}: {str(error)[:1500]}"}
    if _WIRE:
        (out / f"wire-{name}.json").write_text(json.dumps(_WIRE[-1].get("tools"), indent=1))
        declarations = [d for t in _WIRE[-1].get("tools", []) for d in t.get("function_declarations", [])]
        report["litellm"]["gemini_fields"] = sorted({k for d in declarations for k in d} - {"name", "description"})
    if model.vendor == "gemini":
        model_id = model.litellm.split("/", 1)[1]
        for field_name in ("parametersJsonSchema", "parameters"):
            ledger.check(margin)
            status, body = gemini_post(model_id, "generateContent", {
                "contents": [{"role": "user", "parts": [{"text": PING}]}],
                "tools": [{"functionDeclarations": native_declarations(raw, field_name)}]})
            entry: dict[str, Any] = {"status": status}
            if status == 200:
                usage = gemini_usage(body)
                entry.update(usage=asdict(usage), cost_usd=ledger.add(name, f"accept {field_name}", usage),
                             parts=[list(p) for c in body.get("candidates", [])
                                    for p in c.get("content", {}).get("parts", [])])
            else:
                entry["error"] = body.get("error", body)
            report[f"native_{field_name}"] = entry
    (out / f"accept-{name}.json").write_text(json.dumps(report, indent=1, default=str))
    return report


async def count(out: Path) -> dict[str, Any]:
    """Tokens of the fixed prefix, from the vendors' token counters (no charge)."""
    with tempfile.TemporaryDirectory(prefix="spike-") as tmp:
        async with engine() as eng:
            tools = await openai_tools(eng.session)
            raw = await mcp_tools(eng.session)
            system = system_prompt(eng)
    report: dict[str, Any] = {
        "tools": len(raw),
        "description_chars": sum(len(t.get("description", "")) for t in raw),
        "schema_chars": sum(len(json.dumps(t["inputSchema"])) for t in raw),
        "system_prompt_chars": len(system),
    }
    user = [{"role": "user", "parts": [{"text": "Hello."}]}]
    for name in ("gemini-4-carbon", "gemini-3.8-flash"):
        model_id = MODELS[name].litellm.split("/", 1)[1]
        if not os.environ.get(GEMINI_KEY):
            break
        counts: dict[str, Any] = {}
        bodies: dict[str, dict[str, Any]] = {
            "message_only": {"contents": user},
            "tools": {"generateContentRequest": {"model": f"models/{model_id}", "contents": user,
                      "tools": [{"functionDeclarations": native_declarations(raw, "parametersJsonSchema")}]}},
            "tools_and_system": {"generateContentRequest": {"model": f"models/{model_id}", "contents": user,
                                 "systemInstruction": {"parts": [{"text": system}]},
                                 "tools": [{"functionDeclarations": native_declarations(raw, "parametersJsonSchema")}]}},
        }
        for label, body in bodies.items():
            status, reply = gemini_post(model_id, "countTokens", body)
            counts[label] = reply.get("totalTokens") if status == 200 else {"status": status, "error": reply}
        report[name] = counts
    if os.environ.get(CLAUDE_TOKEN):
        anthropic_tools = [{"name": t["name"], "description": t.get("description", ""),
                            "input_schema": t["inputSchema"]} for t in raw]
        counts = {}
        extras: dict[str, dict[str, Any]] = {
            "message_only": {}, "tools": {"tools": anthropic_tools},
            "tools_and_system": {"tools": anthropic_tools, "system": system}}
        for label, extra in extras.items():
            request = urllib.request.Request(
                "https://api.anthropic.com/v1/messages/count_tokens",
                data=json.dumps({"model": "claude-sonnet-5-5", "messages": [
                    {"role": "user", "content": "Hello."}], **extra}).encode(),
                headers={"content-type": "application/json", "anthropic-version": "2023-06-01",
                         "anthropic-beta": "oauth-2025-04-20",
                         "authorization": f"Bearer {os.environ[CLAUDE_TOKEN]}"})
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    counts[label] = json.loads(response.read())["input_tokens"]
            except urllib.error.HTTPError as error:
                counts[label] = {"status": error.code}
        report["claude-sonnet-5-5"] = counts
    (out / "count.json").write_text(json.dumps(report, indent=1))
    (out / "tools-openai.json").write_text(json.dumps(tools, indent=1))
    return report


# --- command line ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["count", "accept", "tasks"])
    parser.add_argument("--model", action="append", choices=sorted(MODELS), default=[])
    parser.add_argument("--task", action="append", choices=sorted(TASKS), default=[])
    parser.add_argument("--turns", type=int, default=5, help="model calls per task, at most")
    parser.add_argument("--cap", type=float, default=5.0, help="total spend cap, US$")
    parser.add_argument("--margin", type=float, default=0.25,
                        help="spend kept free for the next call, US$")
    parser.add_argument("--dry-run", action="store_true",
                        help="tasks: set up each Workspace but call no model")
    parser.add_argument("--out", type=Path, default=ROOT / ".provider-spike")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(args.out / "spend.jsonl", args.cap)

    if args.command == "count":
        print(json.dumps(asyncio.run(count(args.out)), indent=1))
        return
    for name in args.model or ["gemini-3.8-flash"]:
        if args.command == "accept":
            print(json.dumps(asyncio.run(accept(name, ledger, args.margin, args.out)), indent=1, default=str))
            continue
        for task_name in args.task or list(TASKS):
            result = asyncio.run(run_task(name, task_name, args.turns, ledger, args.margin, args.out,
                                           args.dry_run))
            print(json.dumps(result.summary()))
    print(f"spent so far: ${ledger.spent():.4f} of ${args.cap:.2f}")


if __name__ == "__main__":
    main()
