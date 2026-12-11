# inventory-lens

Deterministic inventory segmentation (ABC-XYZ) engine for 3PL analysts, served as an MCP server, plus a desktop app. Global rules (style, task block, memory, escalation) come from the user's global file; do not repeat them here.

## What this is
Python 3.11+ engine (`src/inventory_lens`) with DuckDB, an MCP server, a Weekly Check, and a desktop app under `src/inventory_lens/app` (optional `app` extra). Domain terms are in `CONTEXT.md`; decisions are in `docs/adr/`.

## Commands
- Install: `uv sync`
- Test: `uv run pytest -m "not packaging"` (a single file: `uv run pytest tests/test_x.py`)
- Type check: `uv run mypy` (strict, runs in CI)
- Packaging test: `uv run pytest -m packaging` (builds the wheel; run only when packaging changed)

## Project rules
- Never run `tests/run_headless_eval.py` or the Headless Interview eval workflow: a full run costs about $35 of Claude usage. Use `--dry-run` only.
- Tests live in `tests/` as `test_<module>.py`; add new tests there.
- mypy is strict: new code and new tests must type-check.
- Cloud agents work issues `#NN` on `claude/issue-NN-*` branches against `main`. Do not touch files an open issue owns; check the task block.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-label vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Routing and memory
- Who does what and when to escalate: `docs/routing.md`
- Known gotchas and past decisions: `docs/agent-memory.md` (read when relevant; propose additions, do not write them unconfirmed)
