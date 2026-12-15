# Inventory Lens

Inventory Lens is an inventory-segmentation consultant for Analysts at third-party logistics (3PL) warehouses. Point it at your WMS exports and it profiles them with a deterministic engine, then guides you through Discovery towards a Segmentation Plan for slotting, Cycle Counts and Pick-Face Replenishment. Every number comes from the engine, never from the LLM (see [ADR-0001](docs/adr/0001-deterministic-computation-llm-interprets.md)).

It runs inside [Claude Code](https://claude.com/claude-code) as a plugin: you talk to Claude, and Claude uses the Inventory Lens engine to measure your data.

> **Status:** version 0.4.1. You can run Discovery end to end and run ABC (by units picked, Hits, cube moved or value), XYZ, VED, FSN and HML, with Combined Segmentations such as ABC-XYZ, at the Segmentation Level you choose. The other Segmentation Methods are still to come.
>
> New in 0.4.0: every Confirmation now happens in a dialog the Inventory Lens engine shows you, outside the chat: you tick **Confirm** and accept it. A host that cannot show these dialogs cannot confirm anything. See [Confirming in a dialog](#confirming-in-a-dialog). On Windows, the Weekly Check can look in an Export Folder once a week for your newer exports, measure them and let you know; nothing changes until you confirm. See [The Weekly Check](#the-weekly-check). When days are missing between your data and a file you append, the engine reports them. 0.4.1: the Weekly Check tells you when it runs an older Inventory Lens engine than the plugin and offers to set it again, it waits for an export that is still being saved, and Inventory Lens now writes the Workspace files so that the Weekly Check and your own work in the Workspace never overwrite each other.

## Install

Do this once. You need three things: Claude Code, uv, and your WMS exports.

### 1. Install Claude Code

Claude Code needs a Claude subscription or Anthropic Console account. Follow the [Claude Code setup guide](https://code.claude.com/docs/en/setup), or in a terminal:

| System | Open | Run |
| --- | --- | --- |
| macOS | Terminal (press Cmd+Space, type "Terminal") | `curl -fsSL https://claude.ai/install.sh \| bash` |
| Linux | Your terminal | `curl -fsSL https://claude.ai/install.sh \| bash` |
| Windows | PowerShell (Start menu, type "PowerShell") | `irm https://claude.ai/install.ps1 \| iex` |

Close the terminal and open it again, then check with `claude --version`.

### 2. Install uv

uv is a small tool that fetches the right version of Python and the engine the first time Inventory Lens starts. You never set up Python yourself.

| System | Run in the terminal |
| --- | --- |
| macOS or Linux | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Windows (PowerShell) | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

Close the terminal and open it again, then check with `uvx --version`. [More ways to install uv](https://docs.astral.sh/uv/getting-started/installation/).

### 3. Add the plugin

Open a terminal in the folder where you keep your work for this organization (the Workspace will be created inside it), start Claude Code with `claude`, and type these two lines, one at a time:

```
/plugin marketplace add ducdeb3rry/inventory-lens
/plugin install inventory-lens@inventory-lens
```

Then quit Claude Code (type `/exit`) and start it again with `claude`. The first start takes a minute: uv downloads the engine and its parts. Type `/mcp` to check that `inventory-lens` is listed as connected.

### 4. Allow the engine's tools once (optional)

Claude Code asks your permission the first time Claude uses each tool, and the Inventory Lens engine has many tools, so a first Discovery stops to ask you up to about 17 times. Claude Code works this way for every plugin, and a plugin cannot approve its own tools.

The engine's tools only read the Data Sources you give them and write inside your Workspace. If you are happy with that, you can allow them all at once. Open the file `.claude/settings.json` in your home folder (`~/.claude/settings.json` on macOS and Linux, `%USERPROFILE%\.claude\settings.json` on Windows; create it if it is missing) and add the `permissions` part below. If the file already has other settings, add it alongside them, inside the outer braces:

```json
{
  "permissions": {
    "allow": ["mcp__plugin_inventory-lens_inventory-lens__*"],
    "ask": ["mcp__plugin_inventory-lens_inventory-lens__run_segmentation"]
  }
}
```

The `allow` line allows every engine tool. The `ask` line keeps one exception: Claude Code still asks you before every Segmentation Run, as well as Claude asking you first. Leave it out if you do not want that extra check.

You can do the same inside Claude Code instead: type `/permissions`, choose **Allow**, add the rule `mcp__plugin_inventory-lens_inventory-lens__*`, and save it to your user settings. To go back to being asked, remove the rule the same way.

To update later, run `claude plugin marketplace update inventory-lens` and then `claude plugin update inventory-lens@inventory-lens` in the terminal, and restart Claude Code.

## The one-time notice

Before it profiles anything, Inventory Lens shows you this notice, and it does not go on until you agree:

> Inventory Lens runs its calculations locally, but every tool result it returns is sent to the LLM used by your MCP host (for example, Claude Code). That includes Data Source file names, column names, inferred types, row counts, date ranges and missing-value rates, and in later steps item codes, Client names, descriptions and class results. Raw files are never uploaded as a whole. Every tool result is also appended to llm_log.jsonl in this Workspace, so you can review exactly what was sent to the LLM. Acknowledge this notice before any Data Source is profiled.

In plain words: your files stay on your computer and the engine reads them there. What the engine reports about them (names, counts, dates, and later item codes, Client names and results) is passed to the LLM so it can explain it to you, and a copy of everything passed is kept in `llm_log.jsonl` in your Workspace so you can read it. Check that your organization allows this before you agree, especially for Client names and item descriptions.

To acknowledge it, read it when Claude shows it and answer that you agree; Inventory Lens then shows it to you once more in a dialog (see [Confirming in a dialog](#confirming-in-a-dialog)), and your accepting that is the acknowledgement. It is recorded once in `workspace.yaml`; you are not asked again for that Workspace. If you say no, Discovery stops and nothing is profiled.

## Confirming in a dialog

Nothing is confirmed on your behalf. Whenever a step needs your Confirmation, Claude first shows you its proposal in the chat and asks; once you agree, the Inventory Lens engine opens a dialog in Claude Code, outside the chat, that shows exactly what you are confirming as the engine holds it (the Field Mapping with its evidence, the Data Landscape Summary with every measure, each Criticality Rule with the number of Items it matches, the plan's choices, and so on). Tick **Confirm** and accept it to confirm. Decline it, or close it, and nothing changes: say in the chat what is wrong. Where the dialog offers a field to correct, such as how you resolved a Discrepancy, what you accept there is what is recorded.

Your answer goes from Claude Code straight to the engine, never through Claude, so Claude cannot confirm for you even by mistake. The engine records how each Confirmation was given (`confirmed_via: elicitation`, beside its time) where the Workspace keeps it. These steps each open a dialog: agreeing to the notice, confirming the Field Mapping, a Data Update, the Criticality Rules, VED classes, how a Discrepancy was resolved, an Interview Topic answered from your data, the Data Landscape and the Segmentation Plan, setting or removing the Weekly Check, and asking for a Segmentation Run.

- **Hooks count as you.** If you set up an Elicitation hook in Claude Code on your own computer to answer these dialogs automatically, its answers count as yours: the engine cannot tell them apart. Set one up only if you mean every answer it gives.
- **Hosts without dialogs are refused.** The dialogs use MCP elicitation (form mode). In an MCP host that cannot show them, or that runs without anyone to answer (such as `claude -p`), every Confirmation is refused with the reason, and nothing falls back to letting the AI confirm. Use Claude Code in an interactive session to confirm.
- Workspaces from 0.3.0 and earlier open as before, and the Confirmations they hold stand as they are; they just have no `confirmed_via`.

## Your first Discovery

Have your WMS exports ready: an Item Master (one row per Item) and the Movements (receipts, picks, moves, adjustments, returns), as CSV, Parquet or Excel files (.xlsx, .xlsm). Stock Snapshots and Locations help but are optional. Headers in English and Vietnamese are recognized.

Start Claude Code in your work folder and say, for example: "Start Inventory Lens Discovery." Claude follows these steps and stops to ask you at each decision. You can talk in your own language; everything written to the Workspace is in English, except `classes.xlsx`, which is written in the Output Language you choose (English or Vietnamese).

1. **Create the Workspace.** Claude first looks for an existing Workspace in the folder you started in (and up to three folders down). If there is none, it asks where the new one should live and which organization it is for; the default is an `inventory-lens/` folder in the folder you started in. Everything Discovery produces is saved there, so you can stop at any point and carry on in a later session (see [Coming back later](#coming-back-later)).
2. **Acknowledge the notice** (above).
3. **Register your Data Sources.** Give Claude the paths of your files. Each CSV or Parquet file is one Data Source; each sheet of an Excel workbook is its own Data Source, named `<workbook>.<sheet>`. Each is stored with a fingerprint, so Inventory Lens can tell later if a file changed.
4. **Profiling.** Claude profiles each Data Source and tells you what it found: the number of rows, each column's inferred type, date ranges and missing-value rates, and which columns are mostly empty.
5. **Field Mapping.** Claude proposes which column supplies each field of the Canonical Model (Item Master, Movements, and optionally Stock Snapshots and Locations), including which of your WMS movement codes mean receipt, pick, internal move, adjustment or return. The Site (warehouse, distribution center or store) of a Movement is never taken from a bin or slot column: a bin or slot is a Location. The engine checks the mapping and shows the evidence: how many values fit each field, how many dates parse (and when a date could be read two ways, Claude asks which), how many Movements have a mapped Movement Type, how many Movements and Items are found in the Item Master, and which item codes more than one Client uses (an Item is its Client together with its item code, so those stay separate Items). **Confirmation:** you confirm the mapping or correct it. Only picks count as demand by default, so check the movement codes carefully. Once it is confirmed, Claude also reports the data issues found in the Movements: returns, negative quantities, outliers, internal moves, adjustments, and New and Obsolete Items.
6. **Interview.** Claude asks only what Profiling could not answer, one Interview Topic at a time: your objectives, your operating model, the Target KPIs that matter to you (captured, never computed), your Client service commitments and your preferences. Where the data already answers a topic, Claude tells you what it inferred and you confirm it. You can say a topic does not apply to you. Your Client service commitments become Criticality Rules (such as "all of MEDILINK's Medical Items are Vital"); Claude proposes a VED class for each Item no rule covers, from its description and category, and you confirm or correct every one. Discovery cannot be completed while any topic is uncovered.
7. **Discrepancies.** If something you said conflicts with what the data measures (for example three years of history stated against 153 days in the files), Claude shows you the Discrepancy. The measured value is the one used. You check it (a file may be missing) and say how it is resolved; if data is missing you register it and profile again.
8. **Confirm the Data Landscape.** Claude shows the Data Landscape Summary as measured: each Data Source and mapped part, the Movements, picks, dates, history, Clients, Items and the data issues, and each Discrepancy with its resolution. You confirm it, and Discovery is then complete. No Segmentation Plan is drafted before this.
9. **Feasibility and the Discovery Report.** Claude gives a Feasibility Verdict for ABC, XYZ, VED, FSN and HML (Feasible, Feasible with Caveats, or Infeasible with the reason), measured from the data only, and writes the Discovery Report to `discovery_report.md`: the Data Landscape, data quality, every Discrepancy and its resolution, each Feasibility Verdict, the recommended methods and the Defaults version. The engine writes every number in it; anything the LLM adds to explain it sits in sections headed "Narrative".
10. **Draft and confirm the Segmentation Plan.** Claude drafts a Segmentation Plan in which every choice has its reasoning and source: the methods, their Cut-offs and Look-back Windows, the Segmentation Level, the Combined Segmentations, a Data Treatment for each kind of data issue, and the New and Obsolete Lifecycle Classes. It also names the Defaults version used, the Data Sources' fingerprints, and any method left out and who left it out. Ask for changes in your own words (the Segmentation Level, ABC's Basis, Cut-offs, Look-back Windows, XYZ's Demand Period, which Combined Segmentations to produce, which Movement Types count as demand), or edit `segmentation_plan.yaml` yourself; every change is checked and one that cannot be used is rejected with the reason. You can Override an Infeasible method by giving your reason; it is recorded in the plan. Nothing is run until you confirm the plan, and a plan edited after you confirmed it must be confirmed again.
11. **Run it, when you ask.** A Segmentation Run happens only when you explicitly ask for one ("run the segmentation"), and the engine then asks you in a dialog to confirm the run. Claude reports the Class Summary: for each method the Items per class, for each Combined Segmentation its grid, and how many Items are New or Obsolete. If your Data Sources changed since the plan was drafted, the plan is a Stale Plan and the run is refused until you profile again and draft a new plan.
12. **Class Policies.** Every run also gives every class and Combined Segmentation cell, and the New and Obsolete Lifecycle Classes, a Class Policy from the Policy Library in the Defaults: its Storage Zone, Cycle Count frequency, Pick Face, Pick-Face Replenishment and review of slow and non-moving stock, each value with its source. Claude may add Advice for your organization; it is always labelled as Advice, never contains a policy number, and is saved to `class_policies.md` only when you ask.

### Coming back later

Start Claude Code in the same folder and say what you want, in your own words and your own language: "I'm back, let's continue", "run the segmentation", "show me last week's results". Claude finds your Workspace, tells you how far it has got, and carries on from the first step not yet done. It never redoes a finished step (Profiling, the Interview, a Confirmation) unless you ask.

If you keep one Workspace per organization in the same folder, Claude lists them, each with its organization, when it was last used and how far it has got, and asks which one you mean. Claude never creates a new Workspace unless you ask for one, and never creates one inside or around an existing Workspace: if you ask for that, Claude tells you where the existing one is and asks you for another folder, such as one next to it (for example `inventory-lens/acme/` beside `inventory-lens/beta/`).

Each Segmentation Run is kept in its own folder under `runs/` in the Workspace, together with the plan it used, so you can ask Claude about past runs at any time: what a run found, which Items (or Stocking Points) are in a class or a Combined Segmentation cell, such as BOREAL's AY Items, what class an Item is in, the New or Obsolete Items, and what to do with them. Every count and every list of Items comes from the engine, a page of 50 at a time with the total; Claude's own suggestions are labelled as Advice.

### Bringing newer files

When you have a newer export, say for the same warehouse, give Claude the new files and ask it to bring your Workspace up to date. Before anything changes, the engine measures each new file against the Data Source it would replace: whether the columns are the same, how many Clients and Items the two have in common, and whether the dates are the same, overlapping or newer. From those measurements Claude proposes either a Data Update of this organization's data or, when the files look like another organization's, a new Workspace of their own; you decide. A Data Update keeps what you told Inventory Lens (the Interview, Criticality Rules, Discrepancy resolutions, the VED classes you confirmed, your own choices in the Segmentation Plan) and every past Segmentation Run, which stays readable and comparable. What depends on the data is done again: Profiling of the new files, your Confirmation of the Field Mapping (the earlier one is proposed again when the columns are the same), VED classes for new Items, the Data Landscape, and the plan. This works whether the newer export is in a file of its own or was written over the old file: when you confirm the Field Mapping, the Workspace keeps a compact record of what each mapped Data Source held, and the new file is measured against that. A Workspace whose Field Mapping was confirmed with version 0.2.0 or earlier has no such record, so a file overwritten there cannot be measured: Claude tells you so and offers a fresh round of Profiling instead.

Movements and Stock Snapshots can instead take the next period's file beside the ones you already have, such as the next month's Movements, appended rather than replacing them; the Item Master and Locations are always replaced. Claude measures both ways and proposes, and you choose. If the new file covers days the others already cover, the engine shows the overlap: the days, the rows of each file on those days, and how many rows look identical. You then either keep the newer file (the one added to the Workspace later) for those days or cancel; both are never kept, and no duplicate is removed for you. The newer file wins on its whole date range, from its first date to its last. An appended file must have every column the Field Mapping uses, otherwise it is refused: export it again with the same headers, or replace the Data Source instead.

### The Weekly Check

On Windows, Inventory Lens can look for your newer exports by itself once a week. Exports usually arrive by email, so you first set up a mail rule that saves their attachments into one folder: the **Export Folder**. Each Workspace has at most one, and it is never the Workspace folder itself. Inventory Lens never reads your mailbox.

For example, in classic Outlook for Windows, a rule alone cannot save attachments, so use a small macro. Press Alt+F11, open **ThisOutlookSession** and paste:

```vba
Public Sub SaveWmsExport(item As Outlook.MailItem)
    Dim attachment As Outlook.Attachment
    For Each attachment In item.Attachments
        attachment.SaveAsFile "C:\Users\you\Documents\WMS exports\" & attachment.FileName
    Next
End Sub
```

Then under **Rules > Manage Rules & Alerts > New Rule**, choose "Apply rule on messages I receive", pick the condition that matches your export mails (such as "from" your WMS's address, or "with specific words in the subject"), and for the action "run a script" with `SaveWmsExport`. (If "run a script" is missing, your administrator has turned it off; Power Automate's "Save Outlook email attachments to a folder" templates do the same.) Any mail program that saves attachments into a folder works.

Then ask Claude, in your own words: "Check my export folder every Monday morning." Claude asks for the Export Folder and the day and time (Monday at 08:00 unless you choose otherwise), and the engine asks you to confirm in a dialog. It then creates a Windows Task Scheduler task, under **Task Scheduler Library > Inventory Lens**, that runs the **Weekly Check** at that time, as you and only while you are logged on, or at the next start if the computer was off. It runs `uvx --from inventory-lens==<version> inventory-lens-weekly-check <your Workspace>`, the same version of the engine the plugin uses (a console window may flash briefly while it runs). On macOS and Linux it cannot be scheduled, and Claude says so.

Each week the Weekly Check looks for files in the Export Folder it has not seen before, measures each against every Data Source with the same columns (replacing it, and for Movements and Stock Snapshots appending beside them), exactly as Claude measures a new file you bring, and shows you a Windows notification when something is waiting. It involves no AI and changes nothing in your Workspace: it never registers a file, confirms anything or runs a Segmentation Run. The next time you open the Workspace, Claude shows you the measurements and proposes what to do, and nothing is updated until you confirm it in the dialog. A file whose columns match none of your Data Sources is noted as unmatched, and the same file is never measured twice, even saved again under another name. A file saved to the Export Folder less than five minutes before the check starts may still be being written by your mail rule: it is left alone, noted as not measured, and looked at again the next time. Only the latest file measured for a Data Source waits, but every new export not yet confirmed stays listed with its first and last date: if you skip a week and two exports for the same Data Source are waiting, Claude tells you before proposing anything and offers to take them oldest first, so no week is left out. When days are missing between the current data and an appended file (an export that never arrived), the measurement reports them as a `gap`, with the longest run of missing days already in the current data beside it, and Claude asks you whether an export is missing if the gap is longer than any before it; the engine only reports it, and you decide.

Ask Claude to show the Weekly Check (it also checks that the scheduled task is still there), to change the folder, day or time, or to remove it; changing and removing open the dialog too. After you upgrade the plugin, the scheduled task keeps running the version it was set with until you set it again: Claude tells you both versions when they differ and offers to set it again with the same folder, day and time, and nothing changes until you confirm it in the dialog.

#### With the Inventory Lens app

In the Inventory Lens desktop app, the Weekly Check has its own section on the **Data** tab. It shows the Export Folder, the day and time, whether the scheduled task is still on this computer, and every Weekly Check so far. You can set it there (the Export Folder, the day and the time), change it or remove it. The engine then shows its dialog as a card in that section, and also under **Pending Confirmations**. Only your ticking **Confirm** and accepting it changes anything. If you decline or cancel, nothing changes. You can also ask in the chat, as with Claude.

If you agreed to the app's Start-menu shortcut, clicking the Weekly Check's notification, or its **Open in Inventory Lens** button, opens the app on that Workspace. The Data tab comes first and shows the measurements waiting. In the chat, the app's LLM explains them and proposes what to do, and nothing is updated until you confirm it. The notification starts the same app version as the Start-menu shortcut, through a second shortcut that the Weekly Check writes in the app's settings folder (`%APPDATA%\Inventory Lens\Open`), one for each Workspace. If the app's shortcut is missing (you use only the plugin, or you said no to the shortcut), the notification opens nothing, as before. The app only ever opens an existing Workspace this way: it never creates one, and it confirms nothing by itself.

The Segmentation Level sets what is ranked together: Items warehouse-wide (the default, with the Class Summary broken down by Client), Items within each Client, or Stocking Points (each Item at each Site, which needs Movements that name their Site).

The starting values come from the versioned [Defaults](src/inventory_lens/defaults/base.yaml); each one cites a source or says it is a convention (see [the research](docs/research/3pl-defaults.md)).

Inventory Lens supports up to about 50,000 Items and 10,000,000 Movements. A Data Source with more rows than that is still profiled, and the profile reports its size and the limit. Items are identified by their Client together with their item code, so they are counted once the Field Mapping says which columns hold those; more Items than the limit are reported the same way.

Every tool result the engine returns is appended to `llm_log.jsonl` in the Workspace, so you can check exactly what was sent to the LLM.

## Where the files land

Everything is in your Workspace folder (by default `inventory-lens/` in the folder you started Claude Code in):

* `discovery_report.md`: the Discovery Report.
* `segmentation_plan.yaml`: the Segmentation Plan, which you can edit.
* `runs/<NNNN>/classes.xlsx` and `classes.csv`: each Item's class in every method, from a Segmentation Run. `class_summary.yaml` and `class_policies.md` sit beside them.
* `llm_log.jsonl`: everything the engine sent to the LLM.

## Workspace layout

| File | Holds |
| --- | --- |
| `workspace.yaml` | Format version, the organization it is for (when you named it), whether the notice was acknowledged, whether Discovery is complete, any Data Update in progress, and the Weekly Check you set: its Export Folder, day, time and scheduled task |
| `weekly_check.yaml` | What each Weekly Check did and when: each new file it found in the Export Folder, measured (and against which Data Sources), unmatched (with its columns) or not measured (with the reason), whether the notification was shown, and whether clicking it opens the app (and if not, why) |
| `data_sources.yaml` | Registered Data Sources with their fingerprints |
| `snapshots/<name>/` | What each mapped Data Source held when the Field Mapping was confirmed, to measure a newer export against: `snapshot.yaml` (its file, fingerprint, rows, columns, and per part of the Canonical Model its Clients and first and last dates) and `<part>.items.csv.gz` (its Items, one Client and item code per row; `<part>.locations.csv.gz` for Locations) |
| `data_updates.yaml` | Each Data Update you confirmed: the Data Source, the file it replaced and the file it reads now, with the measurements |
| `proposals/data_updates.yaml` | The last measurement of a new file for each Data Source, by Claude or by the Weekly Check, waiting for your Confirmation |
| `proposals/plan_before_data_update.yaml` | The Segmentation Plan as it was before a Data Update, until a plan is drafted from the new data, which carries your choices over |
| `profiles/<name>.yaml` | The latest Profiling result for each Data Source |
| `proposals/field_mapping.yaml` | The last validated Field Mapping, waiting for your Confirmation |
| `proposals/data_landscape.yaml` | The last Data Landscape Summary, waiting for your Confirmation |
| `data_landscape.yaml` | The confirmed Field Mapping, with its evidence and the fingerprints of the Data Sources it was checked against, and the Data Landscape Summary you confirmed |
| `interview.yaml` | The Interview: each Interview Topic's status with its answers or reason, the Target KPIs, the Criticality Rules, each Item's VED label or proposal with its source and status, and every Discrepancy with its statement, measured value and resolution |
| `feasibility.yaml` | The latest Feasibility Verdicts, with each Method Requirement checked |
| `discovery_report.md` | The Discovery Report, as last rendered |
| `discovery_report_narrative.yaml` | The LLM's narrative for the Discovery Report, by section, kept apart from what the engine computes |
| `segmentation_plan.yaml` | The Segmentation Plan: draft or confirmed, every choice with its reasoning and source (the Defaults, or "Analyst" for a value you changed), any override of an Infeasible verdict with your reason, and for each method left out, who left it out (your reason for one you left out is kept whatever its verdict becomes) |
| `runs/<NNNN>/` | One Segmentation Run: `classes.csv`, `classes.xlsx` (each Item's class in every method and joint class in every Combined Segmentation, with readable headers, percentages and a Glossary Sheet in the Workspace's Output Language), `class_summary.yaml` (with each method's Feasibility Verdict at run time and any override, and a grid for each Combined Segmentation), a frozen `plan.yaml` and `run.yaml` (with the overrides it ran under and the Policy Library version), `class_policies.yaml` (every Class Policy with its sources, as the Policy Library gave it), `class_policies.md` (the Class Policies rendered, with any Advice in its own labelled sections) and `advice.yaml` (the LLM's Advice, kept apart) |
| `llm_log.jsonl` | Every tool response sent to the LLM |
| `chat/<session>.jsonl` | Only with the Inventory Lens desktop app: each conversation, one file per session, so you can close the app and carry on. Each message as it was sent to the LLM or came back from it, and each call's tokens and estimated cost. It never holds your API keys |
| `.workspace.lock` | An empty file that Inventory Lens and the Weekly Check lock while they write the Workspace, so that neither loses the other's changes. Every file is written whole or not at all. Leave it alone: it is safe to delete when nothing is running |

## Maintaining

### The gate

```bash
uv sync
uv run mypy
uv run pytest -m "not packaging"   # Seam 1: the engine's MCP tools, in process
uv run pytest -m packaging         # builds the wheel and launches the plugin's config through uvx
```

Tests drive the engine's MCP tools through an in-process MCP client and assert only on tool results and Workspace files (Seam 1). They run against Synthetic Organizations, generated deterministically from a seed in `tests/synthetic/`. CI runs the gate on every pull request.

### Headless eval

Seam 2 runs the real plugin headless against the Synthetic Organizations with a simulated Analyst. It spends Claude and Gemini usage, so it runs only on demand: the **Headless Interview eval** workflow in GitHub Actions (`workflow_dispatch`), or `uv run python tests/run_headless_eval.py --help` locally. It needs the repository secrets `INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN` and `INVENTORY_LENS_EVAL_GEMINI_API_KEY`. Scenarios in `tests/headless_eval/scenarios/` start part-way: `resume-mid-discovery` replays an earlier session into a Workspace, then an Analyst comes back without the slash command, and the run is also graded on resuming (the existing Workspace opened, none created, no finished step redone). `look-up-after-run` replays an earlier session through a Segmentation Run, then the Analyst asks which of a Client's Items are in an ABC-XYZ cell; the answer is graded against the engine's own lookup (its total, exactly the Items it found, and no run file read directly). The eval always runs this checkout's engine, built as a wheel, not the version on PyPI.

The eval drives the plugin through the **Claude Agent SDK** (`claude-agent-sdk`, a dev dependency), with the Claude Code CLI the SDK bundles. It gives the plugin the same plugin folder, skill, model, engine tools and isolated HOME as an Analyst's Claude Code, and opens one SDK client per Analyst turn, resuming the session by its id. When the engine asks the host to show the Analyst a dialog (MCP elicitation, form mode; see ADR-0006), the simulated Analyst answers it in character from its Persona Sheet: it accepts, declines, or accepts with the fields filled in to correct what the dialog shows. The answer goes to the engine and never into the plugin's conversation. The transcript shows each dialog and its answer, and the report lists them for each run. The Python SDK has no elicitation callback, so the harness itself answers the `elicitation` request that Claude Code sends the SDK process. `--driver claude-p` drives headless `claude -p` instead, with the `claude` CLI on PATH; it cannot answer dialogs.

A full run costs about \$35 of Claude usage, so the eval avoids runs that cannot have changed. **Workers should run `uv run python tests/run_headless_eval.py --auto`** (add `--dry-run` to see the selection without spending anything):

- Every run has an **exact fingerprint**: a hash of the skills, the engine source, the plugin manifest and dependencies, the eval harness and data generator, the run's own folder under `tests/headless_eval/organizations/` or `scenarios/`, and the two model ids. The package's own version is excluded, so a release bump invalidates nothing. The **surface fingerprint** covers only what the model sees: the skills, the server's instructions, each tool's name, description and input schema, and the manifest.
- Each run that scores 100% is appended to the **ledger**, `tests/headless_eval/ledger/<run>.jsonl` (exact and surface fingerprints, commit, date, scores, usage). Commit the new lines with your change; both sides of a merge conflict are kept.
- `--auto [--base <ref>]` (default `origin/main`) skips runs with a ledger pass for their exact fingerprint; runs nothing if the surface is unchanged from the base and no organization's own files changed (the engine is deterministic, so Seam 1 covers it); and otherwise runs the sentinels (`SENTINELS` in `tests/headless_eval/config.py`) plus every organization or scenario whose own folder changed. `--org` and `--scenario` still run exactly what they name, and the selection, with the reason for every skip, is printed before anything runs.
- `--all` runs only the runs with no ledger pass yet; `--force` runs them all.
- `--jobs N` (1 to 4, default 1) runs N runs side by side, for every selection (`--dry-run` shows N). It changes wall-clock time, not usage: **it spends the same usage faster, so it reaches the 5-hour limit sooner**; leave it at 1 unless you want the answer sooner. Every run has its own project, home, temporary and output folders (the wheel and plugin copy are built once and shared read-only); progress lines are prefixed `[run]`; each attempt's folder has a `run.log`; and the report is written after all runs finish, in selection order. A transient rate-limit or overload error (Claude or the Analyst's Gemini) waits and retries with a bounded delay and is not a failed run. A usage limit stops new runs, lets running ones finish, and lists the rest as not started in the report: they are not in the ledger and not failures, so `--auto` picks them up again.
- A failed run is retried once automatically and both results are reported, so flakiness shows apart from a regression; a pass on retry is recorded with `retried: true`.
- The report gives each run's plugin turns, cost (the list-price equivalent Claude Code reports, not a charge; each turn counts its increase in the session's running `total_cost_usd`, which runs on across resumed turns with either driver) and tokens, and the totals for the invocation.
- **Release gate:** `python3 scripts/check_eval_ledger.py` passes only when every organization and scenario has a ledger pass on the current code, and lists what is missing with the command that runs it. `scripts/release-wizard.sh` runs it and refuses to tag on failure.

### Releasing

The plugin launches the engine with `uvx --from inventory-lens==<version> inventory-lens-mcp`, so the PyPI package and the plugin share one version, kept the same in `pyproject.toml`, `uv.lock`, `.claude-plugin/plugin.json` and the pin in `plugin.json` (`python3 scripts/check_release_version.py` checks them). The packaging tests build the wheel and point the pin at it, so they pass before a version is published.

1. Change the version in all four places in one commit (`uv lock` updates `uv.lock`), and merge it to `main`.
2. Push the tag `v<version>` on that commit straight away: until the release publishes, the default branch's plugin pins a version PyPI does not have yet, and the engine cannot start from it.
3. The **Release** workflow (`.github/workflows/release.yml`) runs on that tag only: it checks the tag against the version, runs the gate, builds, publishes to PyPI through Trusted Publishing (no stored token) and creates the GitHub Release.

If a release fails *before* PyPI has the version (check https://pypi.org/project/inventory-lens/), fix `main`, delete the tag (`git push --delete origin v<version>` and `git tag -d v<version>`) and tag the fixed `main` commit again with the same version. If PyPI already has the version, it can never be uploaded again: bump the version and release that.

The parts only a person can do (the PyPI account and its pending Trusted Publisher, the `pypi` GitHub environment, and pushing the tag) are in an interactive walkthrough that checks what it can and never asks for a secret:

```bash
scripts/release-wizard.sh          # walk through every step
scripts/release-wizard.sh --check  # only report the automatic checks
```

To try the plugin from a checkout before a version is published, build the wheel (`uv build --wheel`) and serve it with `UV_FIND_LINKS=dist claude --plugin-dir .`.

Vocabulary is defined in [CONTEXT.md](CONTEXT.md) and decisions in [docs/adr/](docs/adr/).

## License

MIT
