# Research: the engine's tools on Gemini, OpenAI and Claude through LiteLLM, and the Gemini mid tier

- Date: 2026-12-06
- Question (issue #88): can the desktop app's own agent loop (ADR-0007) send the engine's tools, as they are, to Gemini, OpenAI and Claude through LiteLLM? In particular, can Gemini take the eight free-form parameters, and can a model make valid calls to them? Which Gemini model should be the mid tier: Gemini 4 Carbon or Gemini 3.8 Flash?
- Decision context: [ADR-0007](../adr/0007-own-desktop-app-with-several-providers.md) (own app, vendors called directly through a library, never a hosted router; Claude and Gemini at the mid tier must pass the full eval; OpenAI experimental until it passes), [ADR-0002](../adr/0002-mcp-server-engine-host-neutral-interview.md) (the engine is an MCP server; its schemas are host-neutral), [ADR-0006](../adr/0006-confirmation-is-enforced-by-the-engine.md) (Confirmation only through the engine's dialog), [ADR-0001](../adr/0001-deterministic-computation-llm-interprets.md) (the engine computes, the model interprets). Background: [standalone-app.md](standalone-app.md), sections 2, 4 and 6.
- Repo state read: `main` at fdb4477 (0.4.0). No product code was changed for this note. The script is [`scripts/provider_spike.py`](../../scripts/provider_spike.py); LiteLLM 1.110.2 was added to the dev dependency group only.

## Short answer

- **Decision (2026-12-07, the owner):** the Gemini mid tier is **Gemini 3.8 Flash**. Gemini 4 Carbon stays covered from documentation only. A paid-tier Gemini key comes with the full eval (#94).
- **Gemini accepts the engine's schemas as they are, but only through `parametersJsonSchema`.** Sent through `parameters` (Gemini's OpenAPI subset), the same 39 tools are refused with `400 INVALID_ARGUMENT`, naming exactly the eight `additionalProperties` sites. Through `parametersJsonSchema` they are accepted and the model calls a tool (measured on Gemini 3.8 Flash).
- **LiteLLM 1.110.2 does not use `parametersJsonSchema`.** It converts every tool to `parameters` and deletes what Gemini's OpenAPI subset lacks. The request goes through, but the free-form objects reach Gemini as a bare `{"type": "object"}`, the string maps lose their value type, and every `default` is dropped. The model then has only the tool's description to know the shape of `mapping` or `changes`.
- **That is enough for Gemini 3.8 Flash on what I could measure.** On fixed prompts against a Synthetic Organization, Flash made an engine-valid call, at the first attempt, to all eight free-form parameters (`update_segmentation_plan.changes`, `look_up_items.classes`, `measure_data_update.columns`, `record_criticality_rules.rules`, `propose_ved_classes.proposals`, `confirm_ved_classes.confirmations`, `record_interview_answer.target_kpis`, `validate_field_mapping.mapping`), with all 39 tools offered, and never picked a wrong tool. One sample per task: a smoke test, not an eval.
- **Recommendation on the tools: change nothing in the engine now.** Do not reshape the eight parameters for every host. If the full eval shows Gemini making shape errors on them, adapt for Gemini in the app (send the engine's schemas through `parametersJsonSchema`), not in the engine. Section 4 gives the trade-offs.
- **Recommended Gemini mid tier: Gemini 3.8 Flash**, with the caveat that Gemini 4 Carbon could not be measured (the key is on the free tier, where Carbon has no quota). Expected cost per Discovery (my estimate from the eval ledger, section 5; median Discovery, 90% to 50% of input tokens cached): Gemini 3.8 Flash about **$0.19 to $0.54** at today's prices and **$0.37 to $1.09** from 2027-01-01, when its prices double; Gemini 4 Carbon about **$0.80 to $2.79**. Claude Sonnet 5.5 in Claude Code measured **$0.53** (median; $0.41 to $1.00).
- **Claude through LiteLLM could not be measured** with the OAuth token: every generation request returned `429 rate_limit_error`, while token counting with the same token worked. **OpenAI could not be measured**: no key in the environment. Both are covered from documentation, the eval ledger and measured token counts.
- **The agent loop (#91) must handle** (section 6): `parametersJsonSchema` (or a LiteLLM version that uses it), 39 tools against vendors' advice of 10 to 20, Gemini thought signatures in the history, free-tier keys, LiteLLM's retries needing `tenacity`, parallel tool calls, and an app-side cost estimate.

## Scope and how this was measured

The script starts the engine over stdio with the official MCP Python SDK (2.3.0), converts its tools with `litellm.mcp_client.tools.load_mcp_tools(session, format="openai")`, and sends them to each model with `litellm.completion(..., tools=..., tool_choice="auto")`. It has three commands:

- `count`: the tokens of the fixed prefix, from Gemini's `countTokens` and Anthropic's `count_tokens` (both free).
- `accept`: one request with the full tool list through LiteLLM, keeping the request body LiteLLM sends (to see which Gemini field carries the tools), and for Gemini two more requests straight to the Gemini API with the engine's own schemas, through `parametersJsonSchema` and through `parameters`.
- `tasks`: eight tasks, one per free-form parameter. Each gets a fresh Workspace over a Synthetic Organization, brought to the right step through the engine with no model involved (`criticality-rules`: two Clients and eight Items with categories and Handling Attributes). The model gets the full tool list, a system prompt made of the server's instructions and the SKILL.md body (frontmatter removed), and a user message with the Workspace's state as `open_workspace` returns it and the Analyst's words. Every call it makes is run on the engine, and the result is sent back, for at most three model calls per task (four in the last `field_mapping` run). The engine's dialogs are accepted by the script, never shown to the model.

A task "passes" when the model calls the expected tool and the engine accepts the call. This is a smoke test with one prompt per tool and one sample per model, not an evaluation: it says whether the shapes can be produced, not how often. The full Discovery eval (ADR-0007) remains the bar.

Sources are vendor documentation opened on 2026-12-06 through a fetch tool that summarizes long pages. Quotation marks mark wording I saw verbatim; "[summary]" marks wording from the fetch tool's summary of a page's unread remainder, which is weaker evidence. What I could not verify is marked **not verified**.

What I could not run, and why:

- **Gemini 4 Carbon:** the Gemini key in the environment is a free-tier key. Carbon answered `429 RESOURCE_EXHAUSTED` with "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, limit: 0, model: gemini-4-carbon". The pricing page says "Gemini 4 Carbon is not available on the Free tier". So everything on Carbon below is from documentation.
- **Gemini 3.8 Flash** allows 20 requests per day on the free tier ("generate_content_free_tier_requests, limit: 20, model: gemini-3.8-flash"), which bounded the number of samples.
- **Claude Sonnet 5.5 through LiteLLM:** LiteLLM recognizes `sk-ant-oat` tokens and sends them as a Bearer token with the OAuth beta header (`litellm/llms/anthropic/common_utils.py:1715-1757`). Three requests of five output tokens each returned `{"type":"error","error":{"type":"rate_limit_error","message":"Error"}}`, 20 seconds apart. `POST /v1/messages/count_tokens` with the same token returned 200. So the token can count tokens but not generate outside Claude Code; I did not try to make the request look like Claude Code's.
- **OpenAI:** no OpenAI key in the environment.

**Spend:** 32 requests, all to Gemini 3.8 Flash, $0.431 at list price; billed $0, since the key is on the free tier. Nothing was spent on other vendors (Claude's refused requests and the token counts are not billed). The cap was US$5.

---

## 1. The engine's tools, as served today

The engine serves **39 tools**. Their descriptions total 41,462 characters and their input schemas 10,913 characters as JSON; the server's instructions are 460 characters, and the SKILL.md body 46,461 bytes (it was 36 tools, 34,152 characters and 40,107 bytes on 2026-11-30, standalone-app.md section 2).

The eight free-form parameters are unchanged since standalone-app.md:

| Tool | Parameter | Schema as served |
|---|---|---|
| `validate_field_mapping` | `mapping` | `{"type": "object", "additionalProperties": true}` |
| `update_segmentation_plan` | `changes` | same |
| `record_criticality_rules` | items of `rules` | same |
| `propose_ved_classes` | items of `proposals` | same |
| `confirm_ved_classes` | items of `confirmations` | same |
| `record_interview_answer` | items of `target_kpis` | same, inside `anyOf: [..., {type: null}]` |
| `look_up_items` | `classes` | `{"type": "object", "additionalProperties": {"type": "string"}}`, inside `anyOf` with null |
| `measure_data_update` | `columns` | same |

Measured prefix size (the tools, plus the system prompt the script uses), with a one-word user message:

| Counter | Tools only | Tools and system prompt |
|---|---|---|
| Gemini `countTokens`, gemini-4-carbon | 13,661 | 24,428 |
| Gemini `countTokens`, gemini-3.8-flash | 13,593 | 24,452 |
| Anthropic `count_tokens`, claude-sonnet-5-5 | 21,395 | 36,804 |

So the same prefix is about 0.66 times as many tokens on Gemini's tokenizer as on Claude's. Anthropic adds 286 tool-use system-prompt tokens on Sonnet 5.5 for `tool_choice` auto or none ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)); I did not check whether `count_tokens` includes them.

## 2. What each path sends, and what each vendor accepts

### LiteLLM's conversion (read in the installed 1.110.2 source)

- `load_mcp_tools(session, format="openai")` turns each MCP tool into `{"type": "function", "function": {"name", "description", "parameters", "strict": false}}`. It adds `"additionalProperties": false` at the top level of every schema that lacks it, which all 39 do (`litellm/mcp_client/tools.py:30-72`). With `strict: false` this only tells a vendor that no unknown top-level arguments are expected.
- For Gemini, `_map_function` (`litellm/llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py:1222` onwards) puts each schema in **`parameters`**, after `build_vertex_schema` (`litellm/llms/vertex_ai/common_utils.py:836`): `anyOf: [T, {type: null}]` becomes `T` with `nullable: true`, keys not in Gemini's `Schema` type are filtered out, and a schema with `anyOf` keeps only `anyOf` (so `default` goes). The comment in the source says: "OPENAI accepts JSON Schema, Google accepts OpenAPI schema." There is no option on this path to send `parametersJsonSchema`; the name appears only in LiteLLM's Gemini-native adapters and proxy endpoints.

What Gemini received for two of the tools (from the captured request body):

```json
{"name": "validate_field_mapping", "parameters": {"type": "object", "required": ["workspace", "mapping"],
  "properties": {"workspace": {"type": "string", "title": "Workspace"},
                 "mapping": {"type": "object", "title": "Mapping"}}}}
{"name": "look_up_items", "parameters": {"type": "object", "required": ["workspace"], "properties": {
  "classes": {"anyOf": [{"type": "object", "nullable": true, "title": "Classes"}]},
  "page": {"type": "integer", "title": "Page", "default": 1}, "...": "..."}}}
```

### Gemini's two fields (measured)

Same 39 tools, the engine's own schemas, straight to `gemini-3.8-flash:generateContent`:

| Field | Result |
|---|---|
| `parameters` | **400 INVALID_ARGUMENT**, eight field violations, one per free-form site, each "Invalid JSON payload received. Unknown name \"additionalProperties\" at 'tools[0].function_declarations[6].parameters.properties[1].value': Cannot find field." (and the seven others) |
| `parametersJsonSchema` | **200**. 13,609 prompt tokens; the reply was a `functionCall` with a `thoughtSignature`. |
| LiteLLM (`parameters`, converted as above) | **200**. 13,523 prompt tokens; the model called `find_workspaces` with `{"folder": "/tmp/spike-ping"}`. LiteLLM's own `response_cost` ($0.010427) matched my arithmetic. |

This settles the question standalone-app.md left open: `parametersJsonSchema` takes `additionalProperties: true` and `additionalProperties: {type: string}`. Google's documentation agrees in outline: `parametersJsonSchema` "Describes the parameters to the function in JSON Schema format" and "is mutually exclusive with `parameters`"; the `Schema` object behind `parameters` lists no `additionalProperties` ([API reference](https://aistudio.google.com/api-reference/caching), [summary]). The page does not list which JSON Schema keywords `parametersJsonSchema` supports: **not verified** beyond the ones measured here (`type`, `properties`, `required`, `title`, `default`, `items`, `anyOf` with null, `additionalProperties`). Gemini 4 Carbon was not tested (above); the field is part of the API, not of a model, so I expect the same result, **not verified**.

### Anthropic and OpenAI (documentation)

- **Anthropic:** non-strict tools take any JSON Schema `input_schema`; `strict: true` would refuse free-form objects (standalone-app.md section 2, with sources). LiteLLM's `strict: false` is what we want. **Not measured** (see above).
- **OpenAI:** "Aim for fewer than 20 functions available at the start of a turn at any one time, though this is just a soft suggestion" ([function calling](https://developers.openai.com/api/docs/guides/function-calling)). Strict mode needs `additionalProperties: false` on every object and every field required [summary]; the Responses API tries to make a schema strict and falls back to "non-strict, best-effort function calling if the schema cannot be made compatible", and Chat Completions "remain non-strict by default" [summary]. LiteLLM uses Chat Completions with `strict: false`, so the schemas should go through as they are. **Not measured**: no key.

## 3. Can the models make valid calls to the free-form tools? (measured)

Gemini 3.8 Flash through LiteLLM (so with the free-form parameters as bare `{"type": "object"}`), one sample per task. Two runs: the first gave the model only the Workspace's path, and it spent two of its three calls on `find_workspaces` and `open_workspace`, as SKILL.md asks at the start of a session; the second put `open_workspace`'s result in the prompt. "First call valid" means the engine accepted the model's first call to the expected tool, with no correction.

| Task | Free-form parameter | Calls the model made (engine accepted all) | First call valid | Arguments, abridged |
|---|---|---|---|---|
| `field_mapping` | `validate_field_mapping.mapping` | `profile_data_source` twice and `suggest_field_mapping` in one response (parallel calls), then `validate_field_mapping` (run 2, at the third attempt after a connection reset and 503s) | **yes** | the same mapping as the hand-made one in tests/test_ved.py: both parts, every column, `"movement_types": {"PICK": "pick", "RCV": "receipt"}` |
| `criticality_rules` | items of `record_criticality_rules.rules` | `find_workspaces`, `open_workspace`, `record_criticality_rules` (run 1) | **yes** | two rules, `{"condition": {"client": "MEDILINK", "category": "Medical"}, "ved_class": "V", "commitment": ...}` and HOMEWARE Cleaning as E, as the Analyst said (the engine matched 3 Items and 1, BLEACH-5L) |
| `propose_ved` | items of `propose_ved_classes.proposals` | `summarize_ved_classes`, `propose_ved_classes` (run 2) | **yes** | all five Items not covered by the rule, `{"client", "item_code", "ved_class", "basis"}` each |
| `confirm_ved` | items of `confirm_ved_classes.confirmations` | `confirm_ved_classes` (run 2) | **yes** | five Items, KETTLE as E as the Analyst asked, the rest as proposed |
| `target_kpis` | items of `record_interview_answer.target_kpis` | `find_workspaces`, `open_workspace`, `record_interview_answer` (run 1) | **yes** | `[{"name": "Order fill rate", "target": "99.5%"}, {"name": "Dock-to-stock", "target": "under 24 hours"}, {"name": "Inventory accuracy"}]` |
| `plan_change` | `update_segmentation_plan.changes` | `check_feasibility`, `update_segmentation_plan` (run 2) | **yes** | `{"methods": {"ABC": {"parameters": {"abc.cut_offs": {"value": {"A": 70, "B": 90}, "reasoning": ...}}}}, "choices": {"combined_segmentations": {"value": ["ABC-XYZ", "ABC-VED"], "reasoning": ...}}}`: it kept the drafted `ABC-XYZ` and added `ABC-VED` |
| `look_up` | `look_up_items.classes` | `look_up_items` (run 2) | **yes** | `{"classes": {"ABC": "A", "VED": "V"}}` |
| `data_update` | `measure_data_update.columns` | `find_workspaces`, `measure_data_update` (run 2) | **yes** | `{"columns": {"date": "Ship Date", "client": "Owner", "item_code": "SKU"}, "data_source": "movements", "path": ".../movements_2026.csv"}` |

In the first run, `propose_ved`, `confirm_ved` and `plan_change` ran out of calls after `find_workspaces`, `open_workspace` and one sensible read (`summarize_ved_classes`, `check_feasibility`), and `look_up` and `data_update` hit the free tier's daily limit; the second run is the one in the table for them.

**Tool selection with all 39 tools.** In 30 model calls Flash never called a wrong tool for the step: every call was either the expected tool or a read the Interview would make first (`find_workspaces`, `open_workspace`, `profile_data_source`, `suggest_field_mapping`, `summarize_ved_classes`, `check_feasibility`). It never called a confirming tool it was not asked to. Once it made three calls in one response (`field_mapping`). Eight prompts with one sample each cannot measure selection accuracy; the full eval will.

**Not measured:** Gemini 4 Carbon, Claude Sonnet 5.5 and any OpenAI model (see "Scope"). For Claude, the eval ledger is the evidence that the free-form shapes work: 46 Discovery runs at `overall: 1.0` with these schemas, through Claude Code.

**Reliability.** Apart from the shapes, the free-tier Flash endpoint failed often: `429 RESOURCE_EXHAUSTED` once the 20 daily requests were used, `503 UNAVAILABLE` ("This model is currently experiencing high demand"), and a connection reset. With the script's backoff (15, 30 and 45 seconds), these spread one task's calls over several minutes and cost one `field_mapping` run outright. Whether a paid key sees fewer is **not verified**.

## 4. Options for the tools, and the recommendation

The decision: reshape the eight free-form parameters as typed properties for every host, adapt them for Gemini only, or change nothing.

| | Reshape for every host | Adapt for Gemini only | No change |
|---|---|---|---|
| What changes | The engine's signatures: `mapping`, `changes`, `rules`, `proposals`, `confirmations`, `target_kpis` get typed models; `classes` and `columns` get named properties or lists of pairs. | The app sends Gemini the engine's own schemas through `parametersJsonSchema` instead of LiteLLM's converted `parameters`: a small transform before the request, or a LiteLLM version or setting that does it. | Nothing; LiteLLM's conversion stays. |
| Gemini | Typed properties survive LiteLLM's conversion, so the model sees the shape in the schema, not only in the description. | The model sees exactly what Claude sees. Measured: accepted. | Accepted, but the shape is only in the descriptions. Measured on Flash: all 8 of 8 free-form tools called validly at the first attempt. |
| Other hosts | Every host sees a new schema; the Claude Code plugin's eval baseline (46 Discovery runs at `overall: 1.0`) must be re-earned; strict mode becomes possible but nobody needs it today. | Unchanged. | Unchanged. |
| Cost to build | Highest: `mapping` and `changes` are recursive, open-ended structures (the plan's shape, any Canonical Model part, `movement_types` maps, `data_sources` lists); typing them fully means large nested schemas, which Google warns "may be rejected" in `any` mode and which inflate every request's prefix [summary]. String maps (`classes`, `columns`) cannot be typed without fixing their keys. | Low: a per-provider step in the app's provider adapter, tested once. It depends on LiteLLM's internals, or bypasses its conversion for Gemini. | None. |
| Risk | Breaks a host that works to help one that may not need it. | The app's Gemini path differs from LiteLLM's default; a LiteLLM upgrade must keep it working. | Gemini may make more shape errors on the larger tools in the full eval; the engine refuses them with a reason, so they cost retries, not wrong data (ADR-0001). |

**Recommendation: no change to the engine now; keep "adapt for Gemini" ready as the first fix.** Reasons:

1. Every vendor accepts the tools today, through LiteLLM as it is.
2. Gemini 3.8 Flash, the model recommended below, made valid calls to all 8 free-form parameters with only the descriptions to go on, so the shapes are learnable from the descriptions the engine already has.
3. The engine already validates every free-form argument and names the problem, so a bad shape costs a retry, never a wrong result. That is the safety ADR-0001 and ADR-0006 rely on; a JSON Schema would not add to it.
4. If the Gemini eval shows shape errors, sending `parametersJsonSchema` gives Gemini exactly the schema Claude gets, at the cost of a few lines in the app, without touching the engine, the plugin, or its eval baseline. Reshaping for every host is worth reconsidering only if a vendor needs strict mode, which none does today.

## 5. Gemini mid tier: Gemini 4 Carbon or Gemini 3.8 Flash

### Prices (paid tier, per million tokens, [pricing](https://aistudio.google.com/docs/pricing), 2026-12-06)

| Model | Input | Output (thinking included) | Cached input | Notes |
|---|---|---|---|---|
| Gemini 4 Carbon | $4.00 | $20.00 | $0.20 | "Implicit caching only (explicit caching is not supported)." "Gemini 4 Carbon is not available on the Free tier." |
| Gemini 3.8 Flash | "$0.75 through December 31, 2026. $1.50 starting January 1, 2027." | "$3.75 through December 31, 2026. $7.50 starting January 1, 2027." | "$0.075 through December 31, 2026. $0.15 starting January 1, 2027." | Free tier: "Free of charge"; free-tier content "Used to improve our products": "Yes". |
| Claude Sonnet 5.5, for comparison | $2.00 | $10.00 | $0.10 (5-minute writes $2.50, 1-hour writes $4) | [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing) |

Carbon's price doubled on 2026-12-01 (it was $2, $10 and $0.10 until 2026-11-30, standalone-app.md section 6). Flash's doubles on 2027-01-01, before 0.5.0 is likely to be in use. Thinking tokens are billed as output: the row is labelled "Output price (including thinking tokens)", and the thinking page says "response pricing is the sum of output tokens and thinking tokens".

Implicit caching is automatic: "Implicit caching is enabled by default on all Gemini 2.5 and newer models", with no storage fee, for requests of "at least 4,096 input tokens on Gemini 4 and Gemini 3 models"; the discount is 95% on Gemini 4 Carbon and 90% on Gemini 3.8 Flash ([caching](https://aistudio.google.com/docs/caching)). Implicit caching is not guaranteed per request.

### What I measured on Gemini 3.8 Flash

32 calls in all, at list price $0.431 (billed: $0, free tier):

- A first call in a conversation (about 24,400 to 25,800 prompt tokens: tools, system prompt, the Workspace's state and the Analyst's words) cost about $0.019 to $0.024, median $0.020. **No first call got an implicit cache hit** (0 of 13), even when the previous task's identical tools and system prompt had been sent six seconds earlier.
- A follow-up call in the same conversation, a few seconds after the one before, had about 90% of its prompt from the cache (22,365 to 23,131 tokens) and cost $0.0037 to $0.0067.
- Follow-up calls two to five minutes apart (slowed by 503 retries) got no cache hit at all (0 of 4).
- Output per call: 37 to 1,267 tokens, mean 360; 83% of the output tokens were thinking.

So implicit caching helps within a burst of tool calls, not across the minutes an Analyst takes to answer. Gemini 3.8 Flash also supports explicit caching ("To create explicit caches on Gemini 3 or Gemini 2.5 models, use the GenerateContent API", [caching](https://aistudio.google.com/docs/caching)), at $0.075 per million cached tokens plus $0.50 per million tokens per hour of storage until 2026-12-31 (a 25,000-token prefix costs about $0.0125 an hour to keep); Gemini 4 Carbon does not ("Implicit caching only"). Whether LiteLLM 1.110.2 can create a Gemini explicit cache from the chat-completions path is **not verified**.

### Expected cost per Discovery

There is no Discovery measured on the app's loop yet, so this is an estimate from the eval ledger. Method, and its assumptions:

- The ledger's 46 Discovery runs on Claude Code with Sonnet 5.5 (tests/headless_eval/ledger/, organization runs dated 2026-11-23 to 2026-12-05) processed 1.04M to 3.11M input tokens each (cache reads plus cache writes; median 1.61M) and 7,542 to 20,638 output tokens (median 9,226). The ledger's `cost_usd` now equals list price (for example `clean-baseline-3pl` on 2026-12-04, $0.4121, and my arithmetic $0.412), so the over-count standalone-app.md section 6 found is fixed: **Sonnet 5.5 costs $0.41 to $1.00 per Discovery, median $0.53.**
- I assume the app's loop makes as many model calls, with as much context growth, as Claude Code does, and scale input tokens by the measured tokenizer ratio of 0.66 (section 1). That gives about **0.69M to 2.07M Gemini input tokens per Discovery, median 1.07M**. Claude Code's own system prompt and built-in tools, which the app will not send, make this an over-estimate; Gemini's thinking, and any extra calls a weaker model needs, push the other way.
- Output: Claude's output tokens, from once to three times as many to allow for thinking.
- Caching: three cases. 90% of input tokens from the cache (what Flash's quick follow-up calls showed, and what explicit caching on Flash could hold to); 50% (implicit caching across a real Interview, where the Analyst's answers take minutes: a guess between the two measured extremes); none.

Per Discovery, output from once to three times Claude's:

| Per Discovery | 90% cached, median (min to max) | 50% cached, median | No cache hits, median |
|---|---|---|---|
| Gemini 3.8 Flash, prices to 2026-12-31 | **$0.19 to $0.26** ($0.13 to $0.53) | $0.47 to $0.54 | $0.83 to $0.90 |
| Gemini 3.8 Flash, prices from 2027-01-01 | **$0.37 to $0.51** ($0.25 to $1.05) | $0.95 to $1.09 | $1.67 to $1.81 |
| Gemini 4 Carbon | **$0.80 to $1.17** ($0.55 to $2.44) | $2.42 to $2.79 | $4.45 to $4.82 |
| Claude Sonnet 5.5 (measured, Claude Code, explicit 1-hour cache) | **$0.53** ($0.41 to $1.00) | n/a | n/a |

### Recommendation

**Gemini 3.8 Flash as the Gemini mid tier**, to be confirmed by the full eval:

- Cost: about a quarter of Carbon's per Discovery at today's prices, and about half from 2027, in every caching case. With good caching it is below Sonnet 5.5; Carbon is the dearest of the three unless almost every token is cached. Flash can also use explicit caching to make cache hits dependable; Carbon cannot.
- Evidence: Flash made valid calls to all 8 free-form tools at the first attempt and chose sensible tools from all 39. Carbon could not be measured at all with the key available; I have no evidence it does better on these tools, only that it is the larger model.
- If Flash fails the full eval where Carbon would pass, Carbon is the fallback; the eval decides, not this smoke test. Both run the same tool path, so switching is a setting.

Before the full eval: the eval and the app need a **paid-tier** Gemini key. Carbon has no free tier, the free tier's 20 requests per day for Flash cannot carry a Discovery, and on the free tier Google uses the content to improve its products, which ADR-0007's promise to the Analyst ("no company other than the chosen vendor sees the Analyst's data", and the vendor's own terms) does not allow for Client data. The app should refuse or warn on a free-tier key; how to detect one is **not verified** (the 429's `quotaId` names the free tier, but only once a limit is hit).

## 6. What the agent loop (#91) must handle

1. **Gemini's tool field.** Decide between LiteLLM's `parameters` conversion (works today, loses the free-form shapes and the defaults) and the engine's own schemas through `parametersJsonSchema` (measured to work). Keep the choice in the provider adapter, not the engine.
2. **39 tools on every call.** Google: "Keep active set to 10-20 tools maximum" and, past "roughly 20 to 30 tools", consider tool retrieval, since "tool selection accuracy declines as the number of candidates grows" ([function calling](https://aistudio.google.com/docs/function-calling), [summary]); OpenAI: "fewer than 20" (above). Measured: Flash chose sensibly among all 39 (section 3), on eight prompts. The app also withholds confirming tools from the model (standalone-app.md section 4); per-step tool subsets (the tools the Workspace's current step can use) are the natural next cut, and would shrink the prefix, but change what the eval measures, so they belong behind the eval.
3. **Gemini thought signatures.** Flash returned a `thoughtSignature` with its function call. Thinking models need the model's own turn sent back exactly as returned ("You **MUST** always resend all `thought` blocks exactly as they were received from the model", [thinking](https://aistudio.google.com/docs/thinking)). The script keeps LiteLLM's assistant message as returned (`message.model_dump()`), and multi-turn tool loops worked. The loop must store messages that way, including in the Workspace's saved chat, or resumed conversations may break; LiteLLM retries with placeholder signatures when Gemini rejects foreign ones (`litellm/llms/vertex_ai/gemini/rejected_thought_signature_retry.py`), which matters when the Analyst switches model mid-conversation. What happens when a signature is missing is **not verified**.
4. **Retries.** LiteLLM's `num_retries` raised "tenacity import failed please run `pip install tenacity`": 1.110.2 does not install its own retry dependency. The app must add `tenacity` or retry itself on 429 and 5xx, with backoff.
5. **Cost estimate.** ADR-0007 wants each session's estimated cost shown. LiteLLM's `response._hidden_params["response_cost"]` matched list-price arithmetic for Flash; its price table must be checked against the vendor's dated price changes (Flash doubles on 2027-01-01). Count thinking tokens as output (LiteLLM's `completion_tokens` already includes them for Gemini: 76 completion tokens, 54 of them reasoning, on one measured call).
6. **Claude in the app needs a real API key.** The OAuth token used by the eval works only inside Claude Code; the app's Claude path, and its eval, need an Anthropic API key.
7. **The first turn.** With SKILL.md as the system prompt, models start a task with `find_workspaces` and `open_workspace` (measured on Flash in a first run where the Workspace's state was not in the prompt: two of three calls). That is what SKILL.md asks for at the start of a session; the loop should expect it, and the eval adapter should not count it against the model.
8. **Parallel tool calls.** Flash made three tool calls in one response. The loop must run each, return every result with its call's id, and only then call the model again.

## Sources

All accessed 2026-12-06.

**Repository (at fdb4477):** docs/adr/0001, 0002, 0006, 0007; docs/research/standalone-app.md sections 2, 4, 6; skills/discovery/SKILL.md; tests/headless_eval/ledger/*.jsonl; tests/synthetic/__init__.py (`criticality-rules`); tests/test_ved.py (the Field Mapping, rule and proposals used in setup); scripts/provider_spike.py.

**Installed packages:** litellm 1.110.2: `litellm/mcp_client/tools.py:30-72, :170-188`; `litellm/llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py:1222-1345`; `litellm/llms/vertex_ai/common_utils.py:836-890, :1079-1110`; `litellm/utils.py:5141-5161`; `litellm/llms/anthropic/common_utils.py:524, :1715-1757`; `litellm/llms/vertex_ai/gemini/rejected_thought_signature_retry.py`. mcp 2.3.0.

**Vendor documentation**
1. Google, Gemini API pricing. https://aistudio.google.com/docs/pricing
2. Google, Function calling. https://aistudio.google.com/docs/function-calling
3. Google, API reference (FunctionDeclaration, Schema). https://aistudio.google.com/api-reference/caching
4. Google, Context caching. https://aistudio.google.com/docs/caching
5. Google, Thinking. https://aistudio.google.com/docs/thinking
6. Google, Thought signatures. https://aistudio.google.com/docs/thought-signatures
7. Google, Models. https://aistudio.google.com/docs/models
8. OpenAI, Function calling. https://developers.openai.com/api/docs/guides/function-calling
9. OpenAI, Pricing. https://developers.openai.com/api/docs/pricing
10. Anthropic, Pricing. https://platform.claude.com/docs/en/about-claude/pricing
11. LiteLLM, Gemini provider. https://docs.litellm.ai/docs/providers/gemini
12. LiteLLM, MCP. https://docs.litellm.ai/docs/mcp
