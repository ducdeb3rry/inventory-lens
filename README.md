# Inventory Lens

Inventory Lens is an inventory-segmentation consultant for Analysts at third-party logistics (3PL) warehouses. Point it at your WMS exports and it profiles them with a deterministic engine, then guides you through Discovery towards a Segmentation Plan for slotting, Cycle Counts and Pick-Face Replenishment. Every number comes from the engine, never from the LLM (see [ADR-0001](docs/adr/0001-deterministic-computation-llm-interprets.md)).

> **Status:** walking skeleton. You can create a Workspace, register CSV, Parquet and Excel Data Sources and profile them. Field Mapping, the Interview and Segmentation Runs are still to come.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It fetches the right Python and the engine's dependencies the first time the plugin starts, so there is no Python environment to set up yourself.

In Claude Code 2.1.275 or later:

```
/plugin install inventory-lens --marketplace ducdeb3rry/inventory-lens
```

On older versions, add the marketplace first:

```
/plugin marketplace add ducdeb3rry/inventory-lens
/plugin install inventory-lens@inventory-lens
```

## Use

Ask Claude Code to start Inventory Lens Discovery. It will:

1. create a Workspace (by default `inventory-lens/` in your project),
2. show you a one-time notice about what is sent to the LLM, which you must acknowledge before any Data Source is profiled,
3. register your exports as Data Sources, each with a fingerprint: CSV and Parquet files, and Excel workbooks (.xlsx, .xlsm), where each sheet becomes its own Data Source,
4. profile each one: row count, columns, inferred types, date ranges and missing-value rates.

Inventory Lens supports up to about 50,000 Items and 10,000,000 Movements. A Data Source with more rows than that is still profiled, and the profile reports its size and the limit.

Every tool result the engine returns is appended to `llm_log.jsonl` in the Workspace, so you can check exactly what was sent to the LLM.

## Workspace layout

| File | Holds |
| --- | --- |
| `workspace.yaml` | Format version and whether the notice was acknowledged |
| `data_sources.yaml` | Registered Data Sources with their fingerprints |
| `profiles/<name>.yaml` | The latest Profiling result for each Data Source |
| `llm_log.jsonl` | Every tool response sent to the LLM |

## Develop

```bash
uv sync
uv run mypy
uv run pytest -m "not packaging"   # Seam 1
uv run pytest -m packaging         # the plugin launches the engine through uvx
```

Tests drive the engine's MCP tools through an in-process MCP client and assert only on tool results and Workspace files (Seam 1). They run against Synthetic Organizations, generated deterministically from a seed in `tests/synthetic/`.

Vocabulary is defined in [CONTEXT.md](CONTEXT.md) and decisions in [docs/adr/](docs/adr/).

## License

MIT
