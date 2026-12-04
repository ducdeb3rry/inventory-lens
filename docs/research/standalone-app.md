# Research: a standalone app with a Chat tab, a Data tab, several model providers and a weekly run

- Date: 2026-11-30
- Question (from the owner): "Is it possible to make this project an HTML app, or any app, that has tabs to switch between the chat and the data, and uses an API to connect to the AI model (not just Claude models but other suppliers as well)? The app would run automatically every week: retrieve the data, have the AI analyze it, and refresh."
- Decision context: [ADR-0001](../adr/0001-deterministic-computation-llm-interprets.md) (the engine computes, the LLM interprets), [ADR-0002](../adr/0002-mcp-server-engine-host-neutral-interview.md) (the engine is an MCP server, the Interview is host-neutral, the model comes from the host), [ADR-0004](../adr/0004-data-update-keeps-one-organization-per-workspace.md) and [ADR-0005](../adr/0005-movements-and-stock-snapshots-take-several-data-sources.md) (a Data Update happens only on the Analyst's Confirmation).
- Repo state read: `main` at 666cde2 (v0.3.0). No code was changed for this note.

## Short answer

Yes, it is possible, and most of the engine can be reused as it is. The engine is already a standard stdio MCP server. Any MCP client can launch it and call its 36 tools. The Anthropic and OpenAI APIs take those tools as function definitions as they are, in non-strict mode. Gemini's documented schema subset cannot express 8 of their parameters, unless its JSON Schema field accepts them, which I could not verify (section 2). There are three workable routes:

1. **Route A: an existing open-source chat app, plus a Data view.** LibreChat (MIT) already supports many providers, launches stdio MCP servers, can pause chosen tool calls for human approval, and has experimental weekly Scheduled Chats. We would add a small read-only Data view next to it. This keeps ADR-0002: LibreChat becomes "the first additional host".
2. **Route B: our own local web app.** A Python backend (the engine is Python) holds an MCP client, an agent loop over a provider-neutral layer, a Chat tab and a Data tab. This gives the most control, and it is the only route where Confirmations can be buttons the LLM cannot press. But it reverses ADR-0002, which rejected "our own agent loop on LiteLLM" (docs/adr/0002-mcp-server-engine-host-neutral-interview.md:7).
3. **Route C: keep the host, add a Data view and an engine-only weekly step.** The weekly task runs no LLM. It finds the new export and measures it. The Analyst then confirms in whatever host they use. This is the smallest change. On its own it adds no new providers, so it pairs with A or B for that.

The hard part is not the app. It is the word "automatically". Today nothing changes in a Workspace, and no Segmentation Run happens, without the Analyst's explicit Confirmation (skills/discovery/SKILL.md:19-21; ADR-0004; ADR-0005). That rule is enforced in the skill's prose, not by the engine: every `confirm_*` tool takes only `workspace` (src/inventory_lens/server.py:260, :661, :841), so the engine cannot tell whether a person agreed. An unattended LLM that holds those tools can confirm for itself. Section 5 sets out the options. Each one either keeps a person in the loop every week, or changes an ADR.

---

## Scope and source-access notes

This note covers what it would take to give Inventory Lens its own app: a Chat tab for the Interview, a Data tab for the Workspace and its Segmentation Runs, any of several model providers, and a weekly run. It does not choose a route; it lays out the routes and the decisions behind them.

Sources are official specs, official SDK docs and READMEs, and first-party API references, opened on 2026-11-30. Most pages were read through a fetch tool that summarizes, and some only up to their first 100,000 characters. Quotation marks mark only wording I saw verbatim, mostly from pages I received in full (the MCP specification and extension pages, Anthropic's docs and pricing, the Agent Skills pages, and Microsoft's Task Scheduler page). Everything else is paraphrased and cited. Where a page did not say something, I say "not verified" rather than fill the gap.

Three checks were run here, not read:

- I connected to the engine with the official MCP Python SDK (2.3.0, the version in `uv.lock`) and listed its tools. That is the source of the tool counts and schema details below.
- I sent the engine a modern `server/discover` request (section 1).
- I read per-turn Claude Code streams from an earlier eval run (dated 2026-11-21, not in the ledger) to check how the eval counts cost (section 6).

The owner's words "refresh" and "the chat" are quoted once. From here on this note uses the glossary: Data Update, not refresh; Interview, not chat (the "Chat tab" is only the name of a screen).

---

## 1. Reusing the engine as it is

### What the engine is today

- The engine is a Python `MCPServer` from the official MCP Python SDK v2 (`mcp>=2.3,<3`, pyproject.toml:9). `main()` calls `create_server().run()` (src/inventory_lens/server.py:1925-1926), which uses stdio. The installed SDK's `run()` also accepts `"sse"` and `"streamable-http"` (`.venv/.../mcp/server/mcpserver/server.py:404-419`), so an HTTP mode would be a small change.
- Claude Code launches it as `uvx --from inventory-lens==0.3.0 inventory-lens-mcp` (.claude-plugin/plugin.json:18-25).
- It exposes **36 tools**. Each takes local paths (`workspace`, `path`), reads Data Sources and writes inside the Workspace. Every response, success or error, goes into the Workspace's `llm_log.jsonl` (server.py:49-68; workspace.py:674-686).
- Its `instructions` field tells the host to follow "the Inventory Lens Discovery instructions" (server.py:33-40). The instructions themselves are in `skills/discovery/SKILL.md`, not in the server.

### What a custom host needs (MCP spec and SDKs)

- **Transport.** In stdio, "the client launches the MCP server as a subprocess", and messages are newline-delimited JSON-RPC on stdin and stdout. The spec also says "Clients SHOULD support stdio whenever possible" ([MCP transports, 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)).
- **Handshake.** In the 2025-11-25 revision, the client must first send `initialize`, then `notifications/initialized` ([MCP lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)). The current revision is **2026-07-28**, which drops the handshake. It calls 2025-11-25 and earlier "legacy", and it defines a "dual-era" client that probes with `server/discover` on stdio and falls back to `initialize` ([MCP versioning](https://modelcontextprotocol.io/specification/versioning); [2026-07-28 versioning and compatibility](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)). The engine is dual-era. When I connected with the SDK's `ClientSession.initialize()`, it answered with protocol `2025-11-25`. When I sent a modern `server/discover` request, it answered with `supportedVersions: ["2026-07-28"]`, and a modern `tools/list` returned all 36 tools. So a legacy client and a modern client can both reach it. I did not test a full modern session end to end.
- **Tools.** The client sends `tools/list`, then `tools/call` with `name` and `arguments`. A tool error comes back as a result with `isError: true`, and "Clients SHOULD provide tool execution errors to language models". The engine relies on this: it turns every `EngineError` into a `ToolError` (server.py:57-60). Tools may return `structuredContent` that matches an `outputSchema` ([MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). All 36 engine tools declare an output schema, a free-form object.
- **Human in the loop.** The tools spec says "there SHOULD always be a human in the loop with the ability to deny tool invocations", and asks clients to "Present confirmation prompts to the user for operations" ([MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). Section 5 builds on this.
- **Python SDK.** `Client` can also launch a local server as a stdio subprocess. `list_tools()` returns `.tools`, and `call_tool(name, arguments)` returns a `CallToolResult` with `content`, `structured_content` and `is_error` ([Python SDK client docs](https://py.sdk.modelcontextprotocol.io/client/); [python-sdk README](https://github.com/modelcontextprotocol/python-sdk)). I confirmed this works here: `stdio_client` + `ClientSession` listed all 36 tools. Note that v2 uses snake_case fields (`server_info`, `input_schema`), while older examples use camelCase.
- **TypeScript SDK.** v2 is `@modelcontextprotocol/client`. `new StdioClientTransport({command, args})`, then `client.connect(transport)`, which spawns the server process and runs the handshake. Then `listTools()` and `callTool()`. The guide notes that each tool's `name`, `description` and `inputSchema` map directly onto the tool definitions that tool-calling LLM APIs accept ([TypeScript SDK README](https://github.com/modelcontextprotocol/typescript-sdk); [first-client guide](https://raw.githubusercontent.com/modelcontextprotocol/typescript-sdk/main/docs/get-started/first-client.md)).

**Conclusion:** a custom host needs no engine change. It launches the same `uvx` command, lists the tools, passes them to the model, and relays calls and results. Two limits follow from the engine's design. **The engine must run on the machine that holds the files**, because its tools take local paths. And **every hosted "remote MCP" feature is ruled out unless we add an HTTP mode and expose it**, because those features need a URL (section 2).

---

## 2. Model APIs with tool calling, and how MCP tools plug in

### The engine's schemas, as served

The 36 input schemas use only these JSON Schema constructs: `type`, `properties`, `required`, `title`, `default`, `items`, `anyOf: [T, {type: null}]` for optional values, and `additionalProperties`, either `true` or `{type: string}`. The tool descriptions total 34,152 characters. The schemas are about 12 KB as JSON. SKILL.md is 40,107 bytes. All of these are re-sent with every model call (see section 6).

The constructs that matter for provider limits are:

- **Free-form objects** (`additionalProperties: true`, no `properties`): `validate_field_mapping.mapping`, `update_segmentation_plan.changes`, and the array items of `record_criticality_rules.rules`, `propose_ved_classes.proposals`, `confirm_ved_classes.confirmations` and `record_interview_answer.target_kpis`.
- **String maps** (`additionalProperties: {type: string}`): `look_up_items.classes` and `measure_data_update.columns`.
- **Optional parameters with defaults**: for example, seven of `look_up_items`'s eight parameters, and seven of `compare_segmentation_runs`'s eight.

Example, as the engine serves it (abridged):

```json
{"name": "look_up_items", "inputSchema": {"type": "object", "required": ["workspace"],
  "properties": {"workspace": {"type": "string"},
    "classes": {"anyOf": [{"type": "object", "additionalProperties": {"type": "string"}}, {"type": "null"}], "default": null},
    "page": {"type": "integer", "default": 1}}}}
```

### Per provider

| Provider | How MCP tools get in | Schema fit for these tools | Notes |
|---|---|---|---|
| **Anthropic Messages API** | Our own MCP client converts the tools. The SDK has helpers for this: `pip install "anthropic[mcp]"`, `async_mcp_tool(tool, mcp_client)` with a stdio `ClientSession` ([MCP connector, client-side helpers](https://platform.claude.com/docs/en/agents-and-tools/mcp-connector)). The hosted **MCP connector** is ruled out: "The server must be publicly exposed through HTTP … Local STDIO servers cannot be connected directly" (same page, Limitations). | Non-strict tools take any JSON Schema `input_schema` ([Define tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)). `strict: true` is optional. It would reject our free-form objects and string maps, because `additionalProperties` must be `false` ([structured outputs, JSON Schema limitations](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)). | Use non-strict. The engine already validates inputs and returns errors the model can act on. Forced `tool_choice` (`any`, `tool`) returns 400 on Sonnet 5.5 and Opus 5.5 ([Define tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)); we do not need it. |
| **OpenAI API** (Responses / Chat Completions) | Our own MCP client passes the tools as functions. The hosted **MCP tool** takes a `server_url` for a server on the public Internet, or a Secure MCP Tunnel for private servers. By default it asks for approval before any data is shared with the server ([MCP and connectors guide](https://developers.openai.com/api/docs/guides/tools-connectors-mcp)). | Strict mode requires `additionalProperties: false` on every object and every field in `required`. If `strict` is omitted, the Responses API tries to make the schema strict, and falls back to non-strict calling when it cannot ([function calling](https://developers.openai.com/api/docs/guides/function-calling)). Our free-form objects and optional parameters cannot be strict. | The guide suggests fewer than 20 functions at the start of a turn (same page). We have 36. Tool search is the suggested fix and needs a recent model. |
| **OpenAI Agents SDK** (Python) | `MCPServerStdio` spawns the process and keeps its pipes open. Tools can be filtered by name. `require_approval` (`always`, `never`, per-tool, or a callable) works on local stdio servers too ([Agents SDK, MCP](https://openai.github.io/openai-agents-python/mcp/)). | `convert_schemas_to_strict` is best-effort: a schema that cannot be converted is used as it is (same page). | Non-OpenAI models work via Chat Completions-compatible clients or beta LiteLLM and Any-LLM adapters, with caveats: many providers do not support the Responses API, and some stream unreliable tool-call deltas ([Agents SDK, models](https://openai.github.io/openai-agents-python/models/)). |
| **Google Gemini API** | The `google-genai` Python SDK can take an MCP `ClientSession` as a tool and call it with automatic function calling. The README marks built-in MCP support as experimental ([python-genai README](https://github.com/googleapis/python-genai)). The Interactions API's remote MCP works only with Streamable HTTP servers, and server names must not contain `-` ([function calling](https://aistudio.google.com/docs/function-calling)). Our server is `inventory-lens`. | `parameters` is an OpenAPI subset. Its `Schema` has `anyOf`, `nullable`, `default` (accepted and ignored) and `title`, but the reference lists no `additionalProperties` field ([API reference, FunctionDeclaration and Schema](https://aistudio.google.com/api-reference/caching)). So our free-form objects and string maps cannot be expressed that way. `parametersJsonSchema` takes JSON Schema, but the page does not list which keywords it supports: **not verified** for `additionalProperties: true`. | The guide says tool selection gets less accurate as the number of tools grows, and suggests tool retrieval past about 20 to 30 tools. Large or deeply nested schemas can be rejected with `400 INVALID_ARGUMENT` ([function calling](https://aistudio.google.com/docs/function-calling)). |
| **LiteLLM** (Python SDK and proxy) | `litellm.mcp_client.load_mcp_tools(..., format="openai")` converts MCP tools to OpenAI format, so one tool definition serves every backend LiteLLM supports. The proxy's MCP gateway supports stdio only with `LITELLM_ENABLE_MCP_STDIO=true` ([LiteLLM MCP](https://docs.litellm.ai/docs/mcp)). | Passes OpenAI-format schemas on. What each backend then accepts is that backend's limit (rows above). | ADR-0002 named this option and rejected it for v1 (docs/adr/0002-mcp-server-engine-host-neutral-interview.md:7). |
| **Vercel AI SDK** (TypeScript) | `createMCPClient` with stdio through `StdioMCPTransport` from `@ai-sdk/mcp/mcp-stdio`. The page says stdio is for local servers only. `tools()` adapts MCP tools to AI SDK tools ([AI SDK MCP tools](https://ai-sdk.dev/docs/ai-sdk-core/mcp-tools)). | Not documented on that page. | It is TypeScript, while the engine is Python; this matters for Route B (section 4). |
| **OpenRouter** | No MCP support on its tool-calling page. It standardizes tool calling across models and providers; not all models support tools ([OpenRouter tool calling](https://openrouter.ai/docs/guides/features/tool-calling)). | Per model. | A single key and bill for many models. We would still need our own MCP client and loop. |

**What this means for the engine.** With non-strict tool calling, Anthropic and OpenAI take the schemas as they are. For Gemini this depends on `parametersJsonSchema`, which is not verified. The real risks are elsewhere: (a) 36 tools is above what OpenAI and Google suggest, and (b) weaker schema enforcement means the model will sometimes send a malformed `mapping` or `changes`. The engine refuses those, and the model has to retry. If we ever want strict mode, the fix belongs in the engine (ADR-0002:13): typed `properties` instead of free-form objects. That is a schema change on 8 parameters.

---

## 3. Existing open-source chat apps ("don't build the chat, add a data tab")

| App | Providers | MCP client | Human approval of tool calls | Scheduling | License |
|---|---|---|---|---|---|
| **LibreChat** | Anthropic, OpenAI (including the Responses API), Azure, Google, Vertex AI, Bedrock, any OpenAI-compatible API, OpenRouter, DeepSeek, Mistral, Ollama and others ([README](https://github.com/danny-avila/LibreChat)) | Yes. `type: stdio` servers with `command`, `args`, `env`, defined only in `librechat.yaml` (the admin API rejects process-backed servers); the docs say stdio suits local, single-user setups ([mcpServers config](https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/mcp_servers); [MCP feature](https://www.librechat.ai/docs/features/mcp)) | Yes. `endpoints.agents.toolApproval` with `allow`, `deny` and `ask` glob lists; MCP tools are `mcp:<server>:<tool>`; deny wins ([agents config](https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/agents)) | **Scheduled Chats**: a saved agent runs a fixed prompt hourly, daily, weekly or on cron. A run that needs approval shows "Needs approval" until the person opens it. The docs mark it experimental and off by default, and they describe the development version ([Scheduled Chats](https://www.librechat.ai/docs/features/scheduled_chats)) | MIT ([LICENSE](https://raw.githubusercontent.com/danny-avila/LibreChat/main/LICENSE)) |
| **Open WebUI** | Ollama and OpenAI-compatible APIs ([README](https://github.com/open-webui/open-webui)) | Native MCP since v0.6.31, Streamable HTTP only. stdio servers go through the `mcpo` proxy. Only admins add servers ([Open WebUI MCP](https://docs.openwebui.com/features/extensibility/mcp/)) | Not verified | Not verified | **Open WebUI License**, not a stock open-source license. Clause 4 forbids altering or removing the Open WebUI branding unless the deployment has no more than 50 end users in any rolling 30 days, or there is written permission or an enterprise license ([LICENSE](https://raw.githubusercontent.com/open-webui/open-webui/main/LICENSE)) |

LibreChat fits better. It launches our stdio server as it is, it can gate exactly the tools that need a person (for example `ask: ['mcp:inventory-lens:confirm_*', 'mcp:inventory-lens:run_segmentation', ...]`), and its Scheduled Chats come close to "every week". Open WebUI would need `mcpo` or an HTTP mode for the engine, and its license limits rebranding.

**How a Data tab could be added.** Neither app has a documented way to add a deterministic data screen. These are the options I found:

- **LibreChat Artifacts are written by the model.** An agent builds the React components or HTML pages ([Artifacts](https://www.librechat.ai/docs/features/artifacts)). Any number in an artifact would be LLM-written, which breaks ADR-0001 and SKILL.md:12-13. **Not suitable for the Data tab.**
- **MCP Apps** let a server's tool declare a `ui://` HTML resource. The host renders it in a sandboxed iframe, and "Your app can call any tool on the MCP server" ([MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview)). The numbers would then come from engine tools. But the hosts listed as supporting MCP Apps are Claude, Claude Desktop, VS Code GitHub Copilot, Microsoft 365 Copilot, Goose, Postman, MCPJam and Archestra.AI (same page). LibreChat and Open WebUI are not listed, and the checkmarks in the [client matrix](https://modelcontextprotocol.io/extensions/client-matrix) did not survive my fetch. Whether the Python SDK 2.3.0 serves MCP Apps' `_meta.ui` is **not verified**.
- **A separate read-only Data view next to the chat app** (a second browser tab or a local page). This works with any host and is the same component Route B needs (section 4).

---

## 4. Building it ourselves: a minimal architecture

### Shape

```
Browser:  [ Chat tab ]  [ Data tab ]  [ Pending Confirmations ]
              |              |                   |
Local Python app (FastAPI or Starlette, bound to 127.0.0.1)
  - agent loop: system prompt = SKILL.md body, tools = engine tools
  - provider adapter (LiteLLM SDK, or one adapter per provider SDK)
  - MCP client (official Python SDK) --stdio--> inventory-lens-mcp (unchanged)
  - Data tab reads the Workspace through engine modules (read-only)
```

- **Stack.** Python fits best. The engine, its `Workspace`, `results` and `comparison` modules, and the official MCP SDK are all Python. The engine's SDK already serves HTTP with Starlette and uvicorn (`sse_app` and `streamable_http_app`, `server.py:1153` and `:1288` in the installed SDK). A TypeScript front-end framework (such as the Vercel AI SDK) would put a second language and a second process between the UI and the engine for no gain. If the app ever serves HTTP, the spec says to validate `Origin` and "bind only to localhost" ([MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)).
- **Data tab: call engine modules, not MCP tools.** Two reasons. First, every MCP tool call is appended to `llm_log.jsonl`, which the notice describes as what "was sent to the LLM" (src/inventory_lens/notice.py:3-11; server.py:49-68). A Data tab calling tools would fill that log with things no LLM saw, and the log would stop being trustworthy. Second, `compare_segmentation_runs` writes `class_changes.csv` and `class_changes.xlsx` (server.py:1103 onwards), so even a "read" has side effects. The grader already reads Workspaces directly through `Workspace.existing(...)`, `results.ClassesFile(...)` and `comparison.compare(comparison.load(...), ...)` (tests/headless_eval/grader.py:355-358, :416-419). A Data tab can do the same, or the engine can grow a small read-only Python API for it. What the Data tab shows maps onto what the engine already keeps:
  - Workspace: what `find_workspaces` and `open_workspace` return (`organization`, `step_reached`, `data_update`, plan state).
  - Data Landscape: the Data Landscape Summary (`Workspace.landscape_summary()`, workspace.py:366) and the Data Sources (workspace.py:159).
  - Segmentation Runs: `Workspace.runs()` and `run(id)` (workspace.py:588, :613), which back `list_segmentation_runs` and `read_segmentation_run`.
  - Classes: the run's `classes.csv` read through `results.ClassesFile`, as `look_up_items` does, with filters and pages.
  - Run Comparison: `comparison.compare`, as `compare_segmentation_runs` does, without writing files unless asked.
- **Pending Confirmations screen.** This is the main reason to build our own app (section 5). The app can **withhold** `confirm_field_mapping`, `confirm_data_landscape`, `confirm_segmentation_plan`, `confirm_data_update`, `confirm_ved_classes`, `acknowledge_notice` and `run_segmentation` from the model. The model proposes; the Analyst presses a button; the app, not the model, calls the tool. This turns prose rules SKILL.md:19-21 into code. Bear in mind the engine still cannot tell who called. A stronger, engine-side version would use **MCP elicitation**. In form mode the server asks the user through the client, the client "MUST … provide clear decline and cancel options", and the reply is `accept`, `decline` or `cancel` ([MCP elicitation](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation)). Which hosts support elicitation is **not verified**, so an engine that depends on it could stop working in today's Claude Code.

### SKILL.md as the system prompt for any provider

- The Agent Skills format is a `SKILL.md` with YAML frontmatter (`name`, at most 64 characters; `description`, at most 1024) and a free Markdown body. The spec recommends that the body stay "< 5000 tokens" and "under 500 lines" ([Agent Skills specification](https://agentskills.io/specification)). Our SKILL.md has 87 lines but 40,107 bytes, so it is very likely well above 5,000 tokens. The exact count depends on the tokenizer.
- For an agent with its own loop, the guide says to show the catalog (`name` and `description`), then load the body on activation, through a file read, a dedicated `activate_skill` tool, or by injecting it "into the prompt programmatically". It also says to **protect skill content from context compaction** ([adding skills support](https://agentskills.io/client-implementation/adding-skills-support)). With one skill, the simplest choice is to put the body (frontmatter stripped) in the system prompt and the server's `instructions` before it.
- Most of SKILL.md is already host-neutral, as ADR-0002 intended. These parts are host-specific and would need a host-specific preamble or small edits:
  - "the working directory" as the project folder (SKILL.md:25): our app must pass the folder.
  - "Never read a Segmentation Run's files yourself" (SKILL.md:15): this assumes the host has file tools. In our app, the model would have only the engine's tools.
  - Claude Code's tool prefix (`mcp__plugin_inventory-lens_inventory-lens__*`, tests/headless_eval/plugin.py:28), which other hosts name differently.
- There is also a **Skills over MCP** extension (SEP-2640 Final). With it, the server can serve its own `SKILL.md` through `skills/list` and `resources/read`, but "SDK and host support is still being implemented" ([Skills extension](https://modelcontextprotocol.io/extensions/skills/overview)). It is worth watching, because it would let the engine ship its own instructions to any host.

### Effort and what changes

The engine needs no change. New work: the agent loop with streaming, a provider adapter, the MCP client lifecycle, conversation storage so a Workspace can resume, the Data tab, the Confirmation screen, packaging (a `uvx` entry point that opens the browser), and an eval adapter (section 6). The rule that changes is ADR-0002's "We do not run our own LLM agent loop" (ADR-0002:3), with its stated cost of "a second Interview implementation and provider-specific tool-calling bugs to maintain" (ADR-0002:7). That needs a new ADR.

---

## 5. The weekly automatic run

### Scheduling options

| Where | How | Fit |
|---|---|---|
| **The machine where WMS exports land** (Windows, Linux, macOS) | Windows Task Scheduler runs a program "At a specific time on a weekly schedule" ([Task Scheduler](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-start-page)). On Linux, a systemd timer with `OnCalendar=weekly` and `Persistent=true` catches up on a run missed while the machine was off ([systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)). macOS has launchd (not opened). | **Best fit.** The engine needs local paths, and the data never leaves the site. |
| **The chat app's own scheduler** | LibreChat Scheduled Chats (section 3) | Experimental. It runs an LLM agent every time. It pauses on tool approval. |
| **GitHub Actions `schedule`** | Cron in UTC. Runs can be delayed under high load, and some queued runs may be dropped; it runs on the default branch. In public repositories, schedules are disabled after 60 days without activity ([events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)) | **Poor fit for Client data.** The WMS exports, the Workspace and `llm_log.jsonl` would live on GitHub's runners and in Actions artifacts. It is fine for the eval (its schedule is already sketched, commented out, in .github/workflows/headless-eval.yml:28-30). |
| **A server cron** | Same as the first row, on a shared server | Only if the Workspace lives on that server. That raises access, backup and multi-Analyst questions (open questions). |

### "Retrieve the data" (generic)

Today a Data Source is a file path the Analyst gives (server.py:172). The glossary allows "a file or connection" (CONTEXT.md, Data Source), but no connection type exists. Retrieval can stay outside the engine and end with a file in a known folder:

- **Drop folder:** the WMS's own scheduled export writes CSV, Excel or Parquet to a folder. The weekly task picks up the newest file. This needs no credentials in our code.
- **SFTP pull:** the task fetches the export from the WMS host. The credentials live in the OS keychain or scheduler, never in the Workspace or the LLM context.
- **Database query or WMS API:** the task runs a fixed query or API call and writes Parquet. Credentials are handled the same way.

The engine then does what it already does with a new file: `measure_data_update` against the Data Source it would replace, or append beside (server.py:303; ADR-0004; ADR-0005). A weekly Movements export is the append case: the next week's file is added beside the others, and any overlap is measured, with the Analyst choosing "keep the newer file" or cancelling (ADR-0005:5). The Item Master is replaced (ADR-0005:3).

### What one weekly Data Update asks of the Analyst today

From `confirm_data_update`'s docstring (server.py:386-415), `_data_update`'s `to_do_again` (server.py:1573 onwards) and SKILL.md step 18 (SKILL.md:79-85), one week's new files need these Analyst decisions, in order:

1. Confirm each Data Update (replace or append, per file), and choose "keep the newer file" if days overlap.
2. Confirm the Field Mapping again (the earlier one is proposed again when the columns are unchanged).
3. Confirm VED classes for new Items, if VED is in use and new Items appear.
4. Confirm the Data Landscape again.
5. Confirm the Segmentation Plan again (after the engine drafts it, carrying over the Analyst's choices).
6. Ask explicitly for a Segmentation Run (SKILL.md:20).

Then, if they want, a Run Comparison. Profiling, completing Discovery and drafting the plan are engine steps with no decision. So "fully automatic" means removing **five or six explicit decisions per week**. That is the decision the owner must make. The app is the easy part.

### The tension, rule by rule

The rules that apply:

- **ADR-0001:3**: the LLM interprets and never computes.
- **ADR-0004:1, :3**: new files update a Workspace "only on the Analyst's Confirmation", and the LLM deciding from file names or headers was rejected (ADR-0004:8).
- **ADR-0005:1, :5**: on overlapping days "the newer file wins only on the Analyst's choice", and the engine never removes duplicates on its own (ADR-0005:11).
- **SKILL.md:19-21**: never redo a step, never run, and never decide a Data Update without the Analyst's own words.
- **CONTEXT.md, Segmentation Run**: "It happens only when the Analyst explicitly asks for it."
- **The engine itself**: `confirm_*` and `run_segmentation` check that the data is current (server.py:260-301, :661-682, :841-850, :853-931), but not who agreed.

Two things the project already does are relevant here:

- **A host prompt as an extra check.** The README suggests a Claude Code permission rule that allows every engine tool but keeps `ask` on `run_segmentation`, so "Claude Code still asks you before every Segmentation Run, as well as Claude asking you first" (README.md:49-64). That is the project's current answer to "is a host approval a Confirmation?": it is a second gate, added to the Analyst's words, not a replacement for them.
- **The eval already accepts a model's "yes" as a Confirmation.** In the headless eval, the Analyst is a Gemini model told to "Agree to, or confirm, what the consultant shows you only when it matches the Persona Sheet" (tests/headless_eval/analyst.py:35-36), and Claude Code runs with every engine tool pre-allowed (`--allowedTools`, tests/headless_eval/plugin.py:185-189). Nothing in the engine tells that apart from a person. That is fine for an eval, and it shows that the gate today is the conversation, not the engine.

What the engine already has for 5a: `measure_data_update` stores its measurement in the Workspace (`record_data_update_measurement`, workspace.py:162), and `confirm_data_update` later reads that stored measurement (workspace.py:170; server.py:420). Its docstring says "Nothing in the Workspace changes" (server.py:311): no Data Source changes, and only the measurement is stored. So the "pending Data Update" already exists, as one stored measurement per Data Source. Two gaps remain for a step with no LLM. First, someone must choose which Data Source the new file would replace or join, and, when the headers differ, its `columns` (server.py:313-315). Today the LLM chooses these. A weekly step needs a fixed rule set by the Analyst ("files in this folder are next week's Movements"), and it must stop when the headers differ. Second, a call through MCP would be logged in `llm_log.jsonl` as if sent to an LLM, so the weekly step should call the engine's Python code directly, or the log needs a way to mark entries that no LLM saw.

| Option | What happens weekly | Rules kept | Rules changed | Risks |
|---|---|---|---|---|
| **5a. Measure and draft only; wait for Confirmation in the app** | An engine-only step (no LLM) finds the new export and calls the measurement code: what `measure_data_update` does, including `if_appended` and overlaps. The measurement is stored as it is today, and the Analyst is notified. Optionally, an LLM writes a proposal from the measurements, shown as a proposal. When the Analyst opens the app, the Interview carries on at SKILL.md step 18 (measurements first, then Confirmations). | All of them. | None. The weekly step's fixed rule (which folder feeds which Data Source) is new configuration, not a Confirmation. | The Analyst still makes 5 or 6 decisions a week. Weekly use may tire them into clicking "yes". |
| **5b. A standing Confirmation recorded in advance** | Once, the Analyst confirms a rule such as: "each week, append the new Movements file from this folder when the columns are the same, at least X% of Items are in common, and there is no overlap (or keep the newer file); then re-confirm the unchanged Field Mapping, Data Landscape and plan, and run". The **engine**, not the LLM, checks the rule against the measurements. Anything outside the rule falls back to 5a. | ADR-0001 (the rule is deterministic). The principle that the LLM never decides alone is kept: the Analyst decided in advance, and code applies it. | ADR-0004 and ADR-0005 (Confirmation per Data Update), SKILL.md:20-21, CONTEXT.md (Confirmation, Segmentation Run, Data Update). Needs a new ADR and new tools (for example `record_standing_confirmation`), with the rule and who confirmed it stored in the Workspace. | Measurements cannot show everything: a new movement code or a renamed column can mean something new. New Items need VED classes, which are "never invented" (SKILL.md:50), so with VED in the plan, a standing rule either stops or leaves new Items unclassed. The thresholds become a new Default needing a source or "convention, no source" (as in 3pl-defaults.md). |
| **5c. A deterministic weekly run with no LLM, plus an LLM summary labelled Advice** | Under 5b's standing Confirmation, an engine-only script does the Data Update, the re-confirmations allowed by the rule, the Segmentation Run and the Run Comparison. Afterwards the LLM writes a summary from the engine's outputs only, labelled Advice, shown in the app until the Analyst reads it. | ADR-0001 (no LLM in the loop that changes anything). SKILL.md:12-14 (numbers only as returned; suggestions under an Advice label). | Everything 5b changes. Also, **Advice** is defined as guidance on a Class Policy or a class's Items (CONTEXT.md, Advice), not a weekly summary, so the term needs widening or a new one. Saved Advice cannot carry numbers (SKILL.md:68), so a summary with numbers cannot be saved as Advice. | Errors in the LLM summary have no grader. The eval covers the Interview, not summaries. |
| **5d. LLM agent on a schedule with tool approval** (for example LibreChat Scheduled Chats with `ask` on `confirm_*` and `run_segmentation`) | The agent measures and proposes, then pauses at "Needs approval". The Analyst approves the call later. | Mostly: a person approves each changing call. | Approving a tool call is not the same as the Analyst's "explicit Confirmation" (SKILL.md:83) or a request "in their own words" (SKILL.md:20). We would need to decide that an approval click counts as a Confirmation. If one `ask` pattern is missed, the LLM confirms for itself. | Depends on an experimental feature and on the gate's configuration. Each paused run costs model tokens even when nothing changed. |

A note on "the AI analyzes it". Under ADR-0001 the LLM never analyzes the data. The engine measures and classes, and the LLM explains. So the honest version of "have the AI analyze it" is 5c's after-the-fact summary of engine results, or 5a's proposal. It is never the LLM looking at the export.

---

## 6. Model quality and cost

### Quality: the eval is Claude-only today, but its core is host-neutral

- ADR-0002:12 says "each host and model combination we list as supported must pass the same Discovery evaluation".
- The pinned plugin model is `claude-sonnet-5-5`, and the simulated Analyst is `gemini-3.5-flash-lite` (tests/headless_eval/config.py:7, :9). Every recorded ledger run (16 scenario files under tests/headless_eval/ledger/) used `claude-sonnet-5-5` and scored `overall: 1.0`. There is no evidence yet for any other model.
- **How to point the eval at another provider.** The runner depends only on a `Plugin` protocol with `send(message, timeout) -> TurnResult` (tests/headless_eval/runner.py:41-42). The grader reads only the Workspace, its YAML files and `llm_log.jsonl`, plus the replies. "No LLM judges anything" (tests/headless_eval/grader.py:1-9). So the new piece is one class next to `ClaudeCode` (tests/headless_eval/plugin.py:148 onwards): our own agent loop over a provider API plus the MCP client, keeping one conversation per organization, and returning a `TurnResult`. Its `stream` field is Claude Code's stream-json today, used for transcripts, tool names and host tool inputs (runner.py, `_tools`, `_host_tool_inputs`). The new class must produce an equivalent or the runner must accept a simpler one. `--plugin-model` already exists (tests/run_headless_eval.py:77), and the workflow already takes `plugin_model` and `analyst_model` inputs (.github/workflows/headless-eval.yml:16-21).
- If the plugin under test is a Gemini model, the simulated Analyst is the same vendor's model. Consider switching the Analyst model for those runs.

### Cost: what drives it per run

These drivers are per model call, and an Interview makes many calls:

1. **Fixed prefix on every call:** the SKILL.md body (40,107 bytes), the tool descriptions (34,152 characters), the schemas (about 12 KB), and the host's own system prompt. Anthropic adds 286 tool-use system-prompt tokens on Sonnet 5.5 and Opus 5.5 ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prompt caching decides most of the bill.
2. **Number of calls:** each tool step is a call.
3. **Tool results:** profiles, Data Landscape Summaries and Class Summaries are large and stay in the conversation.
4. **Output tokens.**

Measured, on Claude Code with `claude-sonnet-5-5` (tests/headless_eval/ledger/, runs dated 2026-11-23 to 2026-11-26):

| Scenario | Plugin turns | Cache-read tokens | Cache-write tokens | Output tokens | From tokens at list price (my arithmetic) | `cost_usd` as the ledger records it |
|---|---|---|---|---|---|---|
| Discovery through the plan's Confirmation, no Segmentation Run (11 organization scenarios, 28 runs) | 8 to 22 | 1,011,167 to 2,900,164 | 58,206 to 122,850 | 7,542 to 20,638 | $0.44 to $0.99 | $2.3552 to $5.8852 |
| Resuming mid-Discovery (`resume-mid-discovery`, 5 runs) | 6 to 9 | 703,544 to 1,036,325 | 41,403 to 64,964 | 5,858 to 7,222 | $0.30 to $0.41 | $1.1975 to $1.9817 |
| Data Update, ending at the Field Mapping's re-Confirmation (`data-update`, `append-next-month`, 3 runs) | 3 to 4 | 319,411 to 536,320 | 29,340 to 50,423 | 3,416 to 5,296 | $0.19 to $0.31 | $0.4883 to $0.6845 |
| Run Comparison only (`compare-two-runs`, 4 runs) | 1 to 2 | 81,812 to 125,015 | 19,117 to 50,884 | 1,351 to 1,960 | $0.10 to $0.23 | $0.1005 to $0.3012 |

Caveats:

- The "from tokens" column is my arithmetic: the ledger's token counts at Sonnet 5.5 list prices, with $4 per million for cache writes (1-hour writes) and $0.10 for cache reads ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)). The per-turn streams I read show Claude Code writing to the 1-hour cache (`cacheCreationEphemeral1hInputTokens`).
- **The ledger's `cost_usd` very likely over-counts, by about (turns + 1) / 2** (unverified, but the pattern is strong). For single-turn runs the two columns agree to the cent: $0.101 against $0.1005, $0.170 against $0.1698, $0.114 against $0.1137. For multi-turn runs the ratio grows with the number of turns, about 7 for 13 turns. In the per-turn streams of a 2026-11-21 eval run, each turn's `total_cost_usd` and `modelUsage` are cumulative across `--resume` (turn 10 of 11 reports $0.4659 and 1,000,615 cache-read tokens in all), while each turn's `usage` covers that turn only. The harness sums `total_cost_usd` over turns (tests/headless_eval/plugin.py:127; tests/headless_eval/runner.py:76), which counts early turns again and again. So **the "from tokens" column is the better estimate**. A full Discovery on Sonnet 5.5 costs under a dollar at list price, not $2 to $6. This is an eval-harness bug, outside this note's scope.
- These figures are Claude Code's. A new host has its own system prompt and its own number of calls. Re-measure there.
- A weekly cycle is more than the `data-update` scenario, which stops at the Field Mapping. The Data Landscape, the plan, the run and the comparison come on top.
- I did not convert these tokens into other providers' prices: caching rules, tokenizers and the host's own prompt all differ.

Official prices, as listed on 2026-11-30 (per million tokens):

- **Anthropic** ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)):
  - Claude Sonnet 5.5: $2 input, $2.50 for a 5-minute cache write, $0.10 cache hit (0.05x), $10 output.
  - Claude Opus 5.5: $4, $5, $0.20 and $20.
  - Claude Haiku 5.5: $0.10, $0.125, $0.01 and $0.50 for prompts up to 100,000 tokens, and higher above that.
  - The Batch API is 50% off, which does not suit an interactive Interview.
- **OpenAI** ([pricing](https://developers.openai.com/api/docs/pricing)): the first three Standard rows list gpt-6.2-astra at $8 input, $40 output and $0.40 cached input; gpt-6.2-sol at $2, $10 and $0.10; and gpt-6-astra at $10, $50 and $1. Batch is half price. The page has "30m write" and "12h write" columns it does not define (not verified).
- **Google Gemini** ([pricing](https://aistudio.google.com/docs/pricing)):
  - Gemini 4 Carbon: $2 input, $10 output and $0.10 caching **through 2026-11-30, then $4, $20 and $0.20 from 2026-12-01**. That is tomorrow, relative to this note.
  - Gemini 3.8 Flash: $0.75, $3.75 and $0.075 through 2026-12-31, then double.
  - The free tier is available for Flash, and the page says free-tier data is used to improve Google's products. This matters for Client data (open questions).

---

## Comparison of the routes

| | **A. LibreChat + Data view** | **B. Own local web app** | **C. Keep the host + Data view + engine-only weekly step** |
|---|---|---|---|
| Effort | Medium. Config and a LibreChat deployment (what it takes to install and run: not verified), SKILL.md as agent instructions, a Data view, an eval adapter for LibreChat (driving it headlessly is **not verified**). | Highest. Agent loop, provider adapters, MCP client, UI, Confirmation screen, packaging, eval adapter. | Lowest. A weekly CLI that measures the new export (the engine already stores the measurement), plus a Data view. |
| Reused | Engine as is; SKILL.md; LibreChat's chat, providers, MCP client, tool approval, Scheduled Chats. | Engine as is; SKILL.md; official MCP SDK; a provider-neutral layer (for example LiteLLM). | Engine as is; Claude Code plugin as is; the eval as is. |
| Providers | Many, from LibreChat. | Many, from our adapter. | Only the host's (Claude in Claude Code). Combine with A or B for more. |
| Rules that change | ADR-0002 kept (LibreChat is "the first additional host"). Weekly: 5a keeps everything; 5d needs a decision that a tool-approval click is a Confirmation. | **ADR-0002 replaced** ("We do not run our own LLM agent loop", ADR-0002:3, :7). Weekly: any of 5a to 5c. | None for 5a. 5b and 5c change ADR-0004, ADR-0005, SKILL.md:20-21 and CONTEXT.md. |
| Main risks | Confirmation is only as safe as the `ask` patterns. Scheduled Chats is experimental. Artifacts must never be the Data tab. | A second Interview implementation to maintain (ADR-0002:7). Our own tool-calling bugs per provider. | The owner may see too little change: no tabs inside the host, no new providers. |

The Data view is the same component in all three routes. The weekly options (5a to 5d) are mostly independent of the route, except 5d (Route A only) and app-enforced Confirmation buttons (Route B only).

---

## Open questions for the owner

1. **Which providers and models, exactly?** ADR-0002 names GPT and DeepSeek (ADR-0002:3, :8). Each listed host and model must pass the eval (ADR-0002:12). Who pays for those eval runs, and what pass bar applies?
2. **What does "automatically" mean for you?** Is it 5a (the task measures, you confirm 5 or 6 things a week), 5b or 5c (you confirm a standing rule once and the engine applies it), or 5d (an agent pauses for approval)? Are you willing to write the new ADR that 5b and 5c need, which reverses ADR-0004 and ADR-0005 for the weekly case?
3. **If there is a standing rule, what are its thresholds?** Share of Items in common, same columns, overlap handling, new movement codes, and what to do with new Items when VED is in the plan. Who confirms them, and what source backs them?
4. **Is a tool-approval click a Confirmation?** SKILL.md asks for the Analyst's "explicit Confirmation" (SKILL.md:83) and a run request "in their own words" (SKILL.md:20). Today a host's approval prompt is only an extra check on top of that (README.md:49-64). Should a button click in an app count as the Confirmation itself?
5. **Should Confirmation become engine-enforced?** For example, the confirming tools could require something only the app or the person can supply, such as MCP elicitation or a token. That protects every host, but it may break hosts without elicitation support, Claude Code included (not verified).
6. **Where do the Workspace and the exports live?** On one Analyst's laptop, on a shared server, or across several Analysts? This decides the scheduler, backups and whether the app must handle several people at once.
7. **How do exports arrive?** A drop folder, SFTP, a database or a WMS API? Who holds those credentials?
8. **Client data going to other vendors.** The notice says tool results (item codes, Client names, class results) go to "the LLM used by your MCP host" (notice.py:3-11). With several providers, should the notice name the provider? Should free tiers that train on data be blocked, given that Gemini's free-tier data is used to improve Google's products? Do your Clients' contracts allow each vendor?
9. **What does "have the AI analyze it" cover?** Under ADR-0001 the LLM may only explain engine results. Is a weekly summary of the Run Comparison what you want? If so, should it be a new glossary term, given that Advice is narrower (CONTEXT.md, Advice)?
10. **Does the Data tab need to be inside the chat?** If yes, only MCP Apps hosts can do that today, and neither LibreChat nor Open WebUI is listed. If no, a separate local page works with every route.
11. **Keep Claude Code as a supported host?** Is the app in addition to the plugin, or instead of it? Keeping both means two packagings to test.
12. **Budget per week.** From the ledger's tokens at list price (Claude Code, Sonnet 5.5), a Data Update up to the Field Mapping costs about $0.19 to $0.31, and a full Discovery about $0.44 to $0.99. A whole weekly cycle (Data Update, re-Confirmations, a Segmentation Run, a Run Comparison) has not been measured. What budget per Organization per week is acceptable, and on which model? Should it be re-measured on the chosen host before you decide?

---

## Sources

All accessed 2026-11-30 unless marked.

**Repository (at 666cde2):** README.md:49-64; CONTEXT.md; docs/adr/0001-deterministic-computation-llm-interprets.md:3; docs/adr/0002-mcp-server-engine-host-neutral-interview.md:3, :7, :8, :12, :13; docs/adr/0004-data-update-keeps-one-organization-per-workspace.md:1, :3, :8; docs/adr/0005-movements-and-stock-snapshots-take-several-data-sources.md:1, :3, :5, :11; skills/discovery/SKILL.md:12-21, :25, :50, :64, :68, :79-85; src/inventory_lens/server.py:31-38, :49-68, :172, :260, :303, :386-415, :661, :841, :853, :1103, :1573, :1925-1926; src/inventory_lens/workspace.py:159, :366, :588, :613, :674-686; src/inventory_lens/notice.py:3-11; .claude-plugin/plugin.json:18-25; pyproject.toml:9; tests/headless_eval/config.py:7, :9; tests/headless_eval/runner.py:41-42; tests/headless_eval/grader.py:1-9, :355-358, :416-419; tests/headless_eval/plugin.py:28, :119, :148; tests/run_headless_eval.py:77; tests/headless_eval/ledger/*.jsonl; .github/workflows/headless-eval.yml:16-21, :28-30; installed SDK `.venv/lib/python3.13/site-packages/mcp/server/mcpserver/server.py:404-419`.

**MCP specification and SDKs**
1. MCP, Transports (2025-11-25). https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
2. MCP, Lifecycle (2025-11-25). https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
3. MCP, Tools (2025-11-25). https://modelcontextprotocol.io/specification/2025-11-25/server/tools
4. MCP, Elicitation (2025-11-25). https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation
5. MCP, Versioning. https://modelcontextprotocol.io/specification/versioning
6. MCP, Versioning and Compatibility (2026-07-28). https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning
7. MCP Python SDK README. https://github.com/modelcontextprotocol/python-sdk
8. MCP Python SDK, Clients. https://py.sdk.modelcontextprotocol.io/client/
9. MCP TypeScript SDK README. https://github.com/modelcontextprotocol/typescript-sdk
10. MCP TypeScript SDK, first client guide. https://raw.githubusercontent.com/modelcontextprotocol/typescript-sdk/main/docs/get-started/first-client.md
11. MCP Apps overview. https://modelcontextprotocol.io/extensions/apps/overview
12. MCP extension support matrix. https://modelcontextprotocol.io/extensions/client-matrix (checkmarks not readable in the fetched page)
13. MCP Skills extension. https://modelcontextprotocol.io/extensions/skills/overview

**Model APIs and provider-neutral layers**
14. Anthropic, MCP connector (including Limitations and client-side helpers). https://platform.claude.com/docs/en/agents-and-tools/mcp-connector
15. Anthropic, Define tools. https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools
16. Anthropic, Strict tool use. https://platform.claude.com/docs/en/agents-and-tools/tool-use/strict-tool-use
17. Anthropic, Structured outputs, JSON Schema limitations. https://platform.claude.com/docs/en/build-with-claude/structured-outputs
18. Anthropic, Pricing. https://platform.claude.com/docs/en/about-claude/pricing
19. OpenAI, Function calling. https://developers.openai.com/api/docs/guides/function-calling
20. OpenAI, MCP and connectors. https://developers.openai.com/api/docs/guides/tools-connectors-mcp
21. OpenAI, Pricing. https://developers.openai.com/api/docs/pricing
22. OpenAI Agents SDK (Python), MCP. https://openai.github.io/openai-agents-python/mcp/
23. OpenAI Agents SDK (Python), Models. https://openai.github.io/openai-agents-python/models/
24. Google, Gemini function calling (ai.google.dev redirects here). https://aistudio.google.com/docs/function-calling
25. Google, Gemini API reference, FunctionDeclaration and Schema. https://aistudio.google.com/api-reference/caching
26. Google, Gemini pricing. https://aistudio.google.com/docs/pricing
27. Google GenAI Python SDK README. https://github.com/googleapis/python-genai
28. LiteLLM, MCP. https://docs.litellm.ai/docs/mcp
29. Vercel AI SDK, MCP tools. https://ai-sdk.dev/docs/ai-sdk-core/mcp-tools
30. OpenRouter, Tool calling. https://openrouter.ai/docs/guides/features/tool-calling

**Chat apps**
31. LibreChat README. https://github.com/danny-avila/LibreChat
32. LibreChat LICENSE (MIT). https://raw.githubusercontent.com/danny-avila/LibreChat/main/LICENSE
33. LibreChat, MCP. https://www.librechat.ai/docs/features/mcp
34. LibreChat, mcpServers object structure. https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/mcp_servers
35. LibreChat, Agents object structure (toolApproval). https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/agents
36. LibreChat, Scheduled Chats. https://www.librechat.ai/docs/features/scheduled_chats
37. LibreChat, Artifacts. https://www.librechat.ai/docs/features/artifacts
38. Open WebUI README. https://github.com/open-webui/open-webui
39. Open WebUI LICENSE. https://raw.githubusercontent.com/open-webui/open-webui/main/LICENSE
40. Open WebUI, MCP. https://docs.openwebui.com/features/extensibility/mcp/

**Skills format**
41. Agent Skills, Specification. https://agentskills.io/specification
42. Agent Skills, How to add skills support to your agent. https://agentskills.io/client-implementation/adding-skills-support

**Scheduling**
43. GitHub Docs, Events that trigger workflows (`schedule`). https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
44. Microsoft Learn, Task Scheduler for developers. https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-start-page
45. freedesktop.org, systemd.timer. https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html
46. Apple launchd: not opened; not verified.
