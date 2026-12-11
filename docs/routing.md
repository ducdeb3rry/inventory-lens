# Routing

Who does what in this repo, and when to escalate. Global rules (task block, style, two-failure stop) are in the user's global file.

## Agents
- **Implementer: opencode** (model below). Writes code and tests from a task block.
- **Reviewer: Neon via agy** (Antigravity, `gemini-4-neon`). Reads the diff against the task block; does not edit.
- **Hard: Opus** (Claude Code). Multi-module plans, ADRs, and `hard` tasks only. Scarce (Pro plan): never for routine review.
- **Cloud agents** work the open issues (currently #90-#101) on `claude/issue-NN-*`. Local lanes never touch their files.

## Task types
| Type | Example | Implementer | Review |
| --- | --- | --- | --- |
| Test-only | `tests/test_sql.py` for `sql.py` | opencode | Neon |
| Small fix in one module | a wrong message in `errors.py` | opencode | Neon |
| Docs, ADR wording, `CONTEXT.md` | a glossary entry | opencode | Neon |
| Feature across modules | new Segmentation Method | Opus plans, opencode builds per task | Neon each task; Opus only if Neon flags an invariant or design issue |
| `hard` (below) | | Opus | Neon |

`done when` always includes `uv run pytest -m "not packaging"` and `uv run mypy` (strict, covers tests), plus `uv run pytest -m packaging` when packaging files change.

## What counts as `hard`
Code changes (not new tests) in:
- Engine numbers (ADR-0001, a wrong class is silent): `segmentation.py`, `levels.py`, `measurements.py`, `methods.py`, `comparison.py`, `criticality.py`, `treatments.py`, `canonical.py`, `feasibility.py`, `plans.py`, `data_issues.py`, `data_updates.py`.
- DuckDB SQL built from user headers, paths or values: `sql.py`, `data_sources.py`, `field_mapping.py`, `excel.py`, `profiler.py`, plus the engine modules above.
- Confirmation and Workspace writes: `confirmation.py`, `workspace.py`, `workspace_files.py`, `weekly_check.py`, `app/engine_host.py`.
- OS and security boundaries: `scheduling.py`, `notifications.py`, `app/shortcut.py` (PowerShell), `app/web.py` (localhost, token, Origin checks), `app/keys.py`, `app/providers.py`.
- Packaging and release: `pyproject.toml`, `uv.lock`, `.claude-plugin/`, `.github/workflows/`, `app/main.py`.
- Headless eval runner or grader: `tests/run_headless_eval.py`, `tests/headless_eval/`. Never run the eval or the Headless Interview workflow (about $35 a run); `--dry-run` only.
- Anything that needs a new ADR.

## Escalation ladder
1. Free implementer is rate-limited, or fails `mypy --strict` or the tests on its first pass: switch to the paid implementer.
2. Paid implementer hits the global two-failure stop: hand the task to Opus.
3. Neon reviews once per task; a second review only if the first found a blocker. A blocker on the second review: stop and escalate, no third round.

## Parallel lanes or sequence
Run **parallel lanes** only when all hold:
- lanes share no files, and no lane edits a module another lane tests;
- no lane touches a shared hub: `server.py`, `workspace.py`, `app/web.py`, `app/strings.py`, `output_text/`, `tests/conftest.py`;
- no lane is `hard` (hard tasks run solo);
- no lane touches files on an open issue branch: `git fetch`, then for each open issue run `git diff --name-only main...origin/claude/issue-NN-<slug>`;
- each lane has its own worktree, branch and commit; only the user merges.

Otherwise run **plan, implement, review in sequence**: the task block (Opus for multi-module work) plans, opencode implements one task, Neon reviews, then the next task. At most 2 local lanes at once (review is the bottleneck). No `git push` without the user's approval.

## Implementer model (recommendation, user chooses)
From the opencode catalog in T3 Code. Quality notes are public reputation, not measured here; re-check before relying on them.

| Model | Cost | Availability | Quality notes |
| --- | --- | --- | --- |
| `opencode/deepseek-v4.1-flash-free` | Free | opencode free tier; rate limits, can be withdrawn | Good at Python and pytest. Best free choice for test-only and single-module tasks. |
| `opencode/big-pickle` | Free (stealth model) | Free while in preview; identity and terms can change | Strong tool use, less predictable. Backup when the first is rate-limited. |
| Paid: a coder model on the company AI gateway (`qwen3-coder-next` or `devstral-2-123b`), or Sonnet with your own API key | Per token; gateway budget or your key (billed apart from Claude Pro) | Stable, no free-tier limits | Most reliable for strict mypy and multi-file work. Default for feature tasks. |

Privacy: free and stealth models get only repo code and synthetic test data (`tests/synthetic/`), never real client exports, Workspaces or keys. Use the gateway or your own key for anything else.

Suggested start: DeepSeek V4.1 Flash Free for test-only and small tasks; the paid option for features.
