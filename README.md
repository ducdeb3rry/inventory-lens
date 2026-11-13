# Inventory Lens

Inventory Lens is an inventory-segmentation consultant for Analysts at third-party logistics (3PL) warehouses. Point it at your WMS exports and it profiles them with a deterministic engine, then guides you through Discovery towards a Segmentation Plan for slotting, Cycle Counts and Pick-Face Replenishment. Every number comes from the engine, never from the LLM (see [ADR-0001](docs/adr/0001-deterministic-computation-llm-interprets.md)).

> **Status:** first segmentation end to end. You can create a Workspace, register CSV, Parquet and Excel Data Sources, profile them, confirm a Field Mapping onto the Canonical Model, get a Feasibility Verdict for ABC, XYZ, FSN and HML, confirm a drafted Segmentation Plan, change it (through Inventory Lens or by editing the file), and run ABC (by units picked, Hits, cube moved or value), XYZ, FSN and HML at the Segmentation Level you choose (Items warehouse-wide, Items within each Client, or Stocking Points: each Item at each Site), with Combined Segmentations such as ABC-XYZ. The Interview and the other Segmentation Methods are still to come.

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
4. profile each one: row count, columns, inferred types, date ranges and missing-value rates,
5. propose a Field Mapping of your columns onto the Canonical Model (Item Master, Movements, and optionally Stock Snapshots and Locations), including your WMS movement codes onto Movement Types, and, if your Movements name it, the Site (warehouse, distribution center or store) each happened at, which is never taken from a bin or slot column. Headers in English and Vietnamese are recognized. The engine checks the mapping and shows you the evidence: how many values fit each field, how many dates parse, how many Movements have a mapped Movement Type, how many Movements and Items are found in the Item Master, and which item codes more than one Client uses. You confirm it or correct it. Once it is confirmed, the profile of your Movements also counts the data issues detected: returns, negative quantities, outliers, internal moves, adjustments, and New and Obsolete Items,
6. interview you, in your own language, only about what Profiling could not answer: your objectives, your operating model, the Target KPIs that matter to you, your Client service commitments, and your preferences. Each Interview Topic is covered, inferred from data (which you confirm), or not applicable when you say it does not apply. Answers are written to the Workspace in English, and Discovery cannot be completed while any topic is uncovered. If you stop midway, the Interview carries on from where you left off in a later session. Your Client service commitments become Criticality Rules (such as "all of MEDILINK's Medical Items are Vital"), which the engine applies to every Item they match; the LLM proposes a VED class for each Item no rule covers, from its description and category (never its Handling Attributes), and you confirm or correct every proposal. Every VED class records its source: a rule, your label, or a proposal you confirmed,
7. show you every Discrepancy between what you said and what the data measures, for example three years of history stated against 153 days in the files. The measured value is the one used; you check it and say how it is resolved, and each Discrepancy is kept with its resolution,
8. summarize the Data Landscape as measured (each Data Source, the Movements, picks, dates, history, Clients, Items and the data issues detected) for you to confirm. Discovery is complete once you confirm it and every Interview Topic is settled; no Segmentation Plan is drafted before then,
9. give a Feasibility Verdict for ABC, XYZ, VED, FSN and HML (Feasible, Feasible with Caveats, or Infeasible with the reason), measured from the data only. Once Discovery is complete it writes the Discovery Report, in English Markdown: the Data Landscape you confirmed, data quality, every Discrepancy and how you resolved it, the Feasibility Verdict of every Segmentation Method, the recommended methods and the Defaults version. The engine renders these sections, so they come out the same every time from the same Workspace; anything the LLM writes to explain them sits in separate sections headed "Narrative",
10. draft a Segmentation Plan in which every choice comes with its reasoning and source, including a Data Treatment for every kind of data issue (only picks count as demand by default) and the Cut-offs for the New and Obsolete Lifecycle Classes, the version of the Defaults it uses, and the fingerprints of the Data Sources; you confirm it,
11. change the plan when you ask, such as the Segmentation Level, ABC's Basis (units picked, Hits, cube moved or value, each feasible only when the data holds what it needs), ABC's, XYZ's, FSN's or HML's Cut-offs, their Look-back Windows, XYZ's Demand Period (week or month), which Combined Segmentations to produce, or which Movement Types count as demand, each change with your reasoning. You can also edit `segmentation_plan.yaml` yourself. Every change is checked, and one that cannot be used (unknown parameters, Cut-offs that do not rise from A to B below 100%) is rejected with the reason; a plan edited by hand is checked before it is confirmed or run, and confirmed again if you edit it after confirming; when you resume, Inventory Lens tells you if the confirmed plan was edited since. Feasibility is checked again with the changed plan. A method that is Infeasible stays out unless you override the verdict, giving your reason; the override is kept in the plan and shown in the run's outputs,
12. only when you ask for it, perform a Segmentation Run, warehouse-wide unless you changed the plan. The plan's Data Treatments are applied and New and Obsolete Items given their Lifecycle Class first, which keeps them out of ABC, XYZ and FSN. Then: ABC by units picked over the last 52 weeks of Movements, XYZ by the coefficient of variation of weekly units picked over the same 52 weeks, FSN by the share of the last 26 weeks with a pick, VED by the classes you confirmed (VED is Infeasible while any Item has none; under your override, an Item with no confirmed class is left without a VED class, never given one), HML by unit price (or unit cost) when the Item Master has one, and ABC-XYZ's joint classes (such as AX) with their grid in the Class Summary. Each run is kept in its own folder. The Segmentation Level sets what is ranked together:
    - Items warehouse-wide (the default): every Item against all the others. The Class Summary breaks each class and grid cell down by Client, with the share of the Client's own Items in it and the Client's share of all Items in it.
    - Items within each Client: each Client's Items against each other, with each Client's own Class Summary.
    - Stocking Points: each Item at each Site against the other Stocking Points of the same Site, with each Site's own Class Summary; a Stocking Point has its Item's VED class. New and Obsolete are judged per Stocking Point, so an Item newly stocked at one Site is New there only. This level needs Movements that name their Site; picks that name none are left out, with a caveat in the Feasibility Verdict,
13. give every class and Combined Segmentation cell in the run, and the New and Obsolete Lifecycle Classes, a Class Policy from the Policy Library in the Defaults: its Storage Zone, Cycle Count frequency, event-triggered Cycle Counts, Pick Face, Pick-Face Replenishment, and review of slow and non-moving stock, each value with its source. A cell's policy is put together by a rule in the Policy Library (for example, FSN N's reserve Storage Zone overrules the ABC class's). The Class Policies are frozen with the run, so a past run keeps the policy it was given after the Defaults change. The LLM may add Advice for your organization, which is stored apart and shown only in sections labelled as Advice; the engine refuses Advice that carries a number.

The starting values come from the versioned [Defaults](src/inventory_lens/defaults/base.yaml); each one cites a source or says it is a convention (see [the research](docs/research/3pl-defaults.md)). The plugin does not pre-approve the run tool, so unless you allow it yourself, Claude Code asks your permission before every Segmentation Run.

Inventory Lens supports up to about 50,000 Items and 10,000,000 Movements. A Data Source with more rows than that is still profiled, and the profile reports its size and the limit. Items are identified by their Client together with their item code, so they are counted once the Field Mapping says which columns hold those; more Items than the limit are reported the same way.

Every tool result the engine returns is appended to `llm_log.jsonl` in the Workspace, so you can check exactly what was sent to the LLM.

## Workspace layout

| File | Holds |
| --- | --- |
| `workspace.yaml` | Format version, whether the notice was acknowledged, and whether Discovery is complete |
| `data_sources.yaml` | Registered Data Sources with their fingerprints |
| `profiles/<name>.yaml` | The latest Profiling result for each Data Source |
| `proposals/field_mapping.yaml` | The last validated Field Mapping, waiting for your Confirmation |
| `proposals/data_landscape.yaml` | The last Data Landscape Summary, waiting for your Confirmation |
| `data_landscape.yaml` | The confirmed Field Mapping, with its evidence and the fingerprints of the Data Sources it was checked against, and the Data Landscape Summary you confirmed |
| `interview.yaml` | The Interview: each Interview Topic's status with its answers or reason, the Target KPIs, the Criticality Rules, each Item's VED label or proposal with its source and status, and every Discrepancy with its statement, measured value and resolution |
| `feasibility.yaml` | The latest Feasibility Verdicts, with each Method Requirement checked |
| `discovery_report.md` | The Discovery Report, as last rendered |
| `discovery_report_narrative.yaml` | The LLM's narrative for the Discovery Report, by section, kept apart from what the engine computes |
| `segmentation_plan.yaml` | The Segmentation Plan: draft or confirmed, every choice with its reasoning and source (the Defaults, or "Analyst" for a value you changed), any override of an Infeasible verdict with your reason, and for each method left out, who left it out (your reason for one you left out is kept whatever its verdict becomes) |
| `runs/<NNNN>/` | One Segmentation Run: `classes.csv`, `classes.xlsx` (each Item's class in every method and joint class in every Combined Segmentation), `class_summary.yaml` (with each method's Feasibility Verdict at run time and any override, and a grid for each Combined Segmentation), a frozen `plan.yaml` and `run.yaml` (with the overrides it ran under and the Policy Library version), `class_policies.yaml` (every Class Policy with its sources, as the Policy Library gave it), `class_policies.md` (the Class Policies rendered, with any Advice in its own labelled sections) and `advice.yaml` (the LLM's Advice, kept apart) |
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
