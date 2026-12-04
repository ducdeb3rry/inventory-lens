"""Resuming: replay an earlier session through the engine, so that a conversation starts
with a Workspace part-way through Discovery, or after a Segmentation Run, as an Analyst
coming back would find it.

The earlier session runs in-process against this checkout's engine, with no model: it
does exactly what the scenario's `earlier_session.yaml` says, through the MCP tools, and the
Analyst of that session accepts every dialog the engine shows them (ADR-0006), as they gave
each Confirmation then.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult, ErrorData

from inventory_lens.server import create_server
from synthetic import generate, generate_later_export


def replay_earlier_session(earlier: dict[str, Any], project: Path, seed: int,
                           data: str) -> Path:
    """Generate `data`'s Data Sources under `project/data` and replay `earlier` into a
    Workspace in `project`. Returns the Workspace. A `later_export`, the files the Analyst
    brings to the resumed session, is generated afterwards into its `folder` under
    `project/data`."""
    organization = generate(data, project / "data", seed=seed)
    workspace = project / str(earlier["workspace"])
    anyio.run(_replay, earlier, workspace, organization.data_sources)
    later = earlier.get("later_export")
    if later:
        generate_later_export(later["data"], project / "data" / later["folder"], seed=seed)
    return workspace


async def _accept(
    context: ClientRequestContext, params: ElicitRequestParams
) -> ElicitResult | ErrorData:
    """The earlier session's Analyst accepts the engine's dialog, its confirm box ticked and
    every other field as the dialog fills it in."""
    schema = dict(getattr(params, "requested_schema", {}) or {})
    content = {name: spec["default"] for name, spec in (schema.get("properties") or {}).items()
               if isinstance(spec, dict) and "default" in spec}
    return ElicitResult(action="accept", content={**content, "confirm": True})


async def _replay(earlier: dict[str, Any], workspace: Path, sources: dict[str, Path]) -> None:
    path = str(workspace)
    async with Client(create_server(), elicitation_callback=_accept) as client:
        async def call(tool: str, **arguments: Any) -> None:
            result = await client.call_tool(tool, arguments)
            if result.is_error:
                text = " ".join(getattr(block, "text", "") for block in result.content)
                raise RuntimeError(f"the earlier session's {tool} failed: {text}")

        await call("open_workspace", workspace=path, create=True,
                   organization=earlier.get("organization"))
        await call("acknowledge_notice", workspace=path)
        for source in sources.values():
            await call("register_data_source", workspace=path, path=str(source))
        for name in sources:
            await call("profile_data_source", workspace=path, name=name)
        await call("validate_field_mapping", workspace=path, mapping=earlier["field_mapping"])
        await call("confirm_field_mapping", workspace=path)
        for answer in earlier.get("interview_answers") or []:
            await call("record_interview_answer", workspace=path, topic=answer["topic"],
                       answer=answer["answer"],
                       **({"target_kpis": answer["target_kpis"]} if "target_kpis" in answer
                          else {}))
        for status in earlier.get("topic_statuses") or []:
            await call("set_interview_topic_status", workspace=path, topic=status["topic"],
                       status=status["status"], reason=status["reason"])
        if not earlier.get("segmentation_run"):
            return
        # Carried on to a Segmentation Run: every Confirmation as the Analyst gave it.
        await call("summarize_data_landscape", workspace=path)
        await call("confirm_data_landscape", workspace=path)
        await call("complete_discovery", workspace=path)
        await call("check_feasibility", workspace=path)
        await call("draft_segmentation_plan", workspace=path)
        await call("confirm_segmentation_plan", workspace=path)
        # The Analyst's choice of language for classes.xlsx, asked before any run.
        await call("set_output_language", workspace=path,
                   language=earlier.get("output_language", "english"))
        await call("run_segmentation", workspace=path)
        # Later runs, each after the Analyst changed the plan and confirmed it again.
        for later in earlier.get("later_runs") or []:
            await call("update_segmentation_plan", workspace=path, changes=later["changes"])
            await call("confirm_segmentation_plan", workspace=path)
            await call("run_segmentation", workspace=path)


def log_length(workspace: Path) -> int:
    log = workspace / "llm_log.jsonl"
    if not log.is_file():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.strip())
