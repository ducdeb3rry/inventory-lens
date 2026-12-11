"""Smoke session for the app's agent loop (#91): one real chat with a vendor's model, through
the app's own loop (app/agent.py), on a Synthetic Organization.

Not part of the package. For each model given, it makes a fresh Workspace over a Synthetic
Organization, sets it up as the Analyst would in the app (the model chosen, the notice
naming the vendor agreed to, the files registered as Data Sources), then sends the chat one
message asking to open the Workspace and profile one Data Source, and follows the chat's
events as the page would. The script stands in for the Analyst: it accepts any engine dialog
with confirm ticked (the model never sees one). It reports each model call's usage and
estimated cost, the tool calls and how they went, and checks the saved chat reads back.

Each call's estimated cost goes to a spend ledger in the output folder; no session starts once
the ledger, plus a margin for it, would pass `--cap` (US$). Keys come from the environment and
are never printed.

    uv run python scripts/app_smoke.py --model gemini-3.8-flash
    uv run python scripts/app_smoke.py --model claude-sonnet-5-5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from mcp import Client  # noqa: E402
from mcp.client.context import ClientRequestContext  # noqa: E402
from mcp.types import ElicitRequestParams, ElicitResult  # noqa: E402

from inventory_lens import server as engine  # noqa: E402
from inventory_lens.app import agent, chat_history, providers  # noqa: E402
from inventory_lens.app.engine_host import Dialogs  # noqa: E402
from inventory_lens.workspace import Workspace  # noqa: E402
from synthetic import generate  # noqa: E402

KEYS = {"gemini": "INVENTORY_LENS_EVAL_GEMINI_API_KEY",
        "anthropic": "INVENTORY_LENS_EVAL_ANTHROPIC_API_KEY",
        "openai": "INVENTORY_LENS_EVAL_OPENAI_API_KEY"}
MESSAGE = ("Hi, I'm back. Please open my Workspace and profile the movements Data Source, "
           "then tell me briefly what you found.")


def _model(model_id: str) -> tuple[providers.Provider, providers.Model]:
    for provider in providers.PROVIDERS:
        found = provider.model(model_id)
        if found is not None:
            return provider, found
    raise SystemExit(f"No model {model_id} in providers.py.")


async def _accept(context: ClientRequestContext, params: ElicitRequestParams) -> ElicitResult:
    return ElicitResult(action="accept", content={"confirm": True})


async def _set_up(folder: Path, provider: providers.Provider, model: providers.Model,
                  organization: str) -> Path:
    """The Workspace as the Analyst leaves it in the app before chatting: through the
    engine directly, with no model, nothing logged."""
    sources = generate(organization, folder / "data", seed=1).data_sources
    workspace = Workspace.create(str(folder / "inventory-lens"), "Smoke 3PL")
    workspace.record_llm_choice(provider.id, model.id)
    async with Client(engine.create_server(provider.vendor, llm_log=False),
                      elicitation_callback=_accept) as client:
        for tool, arguments in [("acknowledge_notice", {}), *[
                ("register_data_source", {"path": str(path)}) for path in sources.values()]]:
            result = await client.call_tool(tool, {"workspace": str(workspace.root),
                                                   **arguments})
            if result.is_error:
                raise SystemExit(f"Setup {tool} failed: {result.content}")
    return workspace.root


def _spent(ledger: Path) -> float:
    if not ledger.exists():
        return 0.0
    return sum(float(json.loads(line)["cost_usd"] or 0)
               for line in ledger.read_text().splitlines() if line)


async def smoke(model_id: str, out: Path, cap: float, margin: float, organization: str,
                calls: int) -> dict[str, Any]:
    provider, model = _model(model_id)
    key = os.environ.get(KEYS[provider.id], "").strip()
    if not key:
        raise SystemExit(f"Set {KEYS[provider.id]} to run the {model.label} smoke session.")
    ledger = out / "spend.jsonl"
    if _spent(ledger) + margin > cap:
        raise SystemExit(f"Stopping: ${_spent(ledger):.4f} spent; another session (up to "
                         f"${margin:.2f}) would pass the ${cap:.2f} cap.")
    agent.MAX_CALLS_PER_TURN = calls
    report: dict[str, Any] = {"model": model.label, "organization": organization}
    with tempfile.TemporaryDirectory(prefix="app-smoke-") as tmp:
        workspace = await _set_up(Path(tmp), provider, model, organization)
        dialogs = Dialogs()
        chat = agent.Chat(dialogs, "smoke")
        started = time.monotonic()
        await chat.send(workspace, provider.id, provider.vendor, model.id,
                        model.litellm_model, key, MESSAGE, "en")
        feed, cursor, events = chat.feed, 0, []
        while True:
            got = await feed.after(cursor, 30)
            for event in got:
                cursor = event["seq"]
                events.append(event)
                if event["type"] == "dialog":  # the script stands in for the Analyst
                    dialogs.answer(event["dialog"]["id"], "accept", {"confirm": True})
                if event["type"] not in ("text",):
                    print(json.dumps({k: v for k, v in event.items() if k != "item"})[:300],
                          flush=True)
            if any(event["type"] == "idle" for event in got):
                break
        await chat.close_engine()
        session = chat.session
        assert session is not None
        reread = chat_history.load(session.path)
        with ledger.open("a") as stream:
            for spent in session.spend:
                stream.write(json.dumps({"time": spent.at, "model": model.id,
                                         **spent.usage.as_dict(),
                                         "cost_usd": spent.cost_usd}) + "\n")
        log = workspace / "llm_log.jsonl"
        report.update({
            "seconds": round(time.monotonic() - started, 1),
            "model_calls": len(session.spend),
            "usage": [spent.usage.as_dict() for spent in session.spend],
            "cost_usd": round(session.cost_usd, 5),
            "tools": [(e["name"], e["state"]) for e in events if e["type"] == "tool"],
            "errors": [{"code": e["code"], "reason": e["reason"][:500]}
                       for e in events if e["type"] == "error"],
            "retries": [e["code"] for e in events if e["type"] == "retry"],
            "profiled": any(e["type"] == "tool" and e["name"] == "profile_data_source"
                            and e["state"] == "done" for e in events),
            "chat_reads_back": reread is not None and reread.messages == session.messages,
            "logged_tools": [json.loads(line)["tool"] for line in
                             log.read_text(encoding="utf-8").splitlines()]
            if log.exists() else [],
            "final_text": agent.shown_session(session)[-1].get("text", "")[:1500],
        })
        (out / f"smoke-{model.id}.json").write_text(json.dumps(
            {**report, "chat": session.lines()}, indent=1, ensure_ascii=False, default=str))
    report["spent_so_far_usd"] = round(_spent(ledger), 5)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--organization", default="clean-baseline-3pl")
    parser.add_argument("--calls", type=int, default=8, help="model calls at most")
    parser.add_argument("--cap", type=float, default=2.0, help="total spend cap, US$")
    parser.add_argument("--margin", type=float, default=0.5,
                        help="spend kept free for one session, US$")
    parser.add_argument("--out", type=Path, default=ROOT / ".app-smoke")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for model_id in args.model:
        print(json.dumps(asyncio.run(smoke(model_id, args.out, args.cap, args.margin,
                                           args.organization, args.calls)),
                         indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
