# Agent memory

Durable, non-obvious facts and decisions for this repo. One dated line each: `YYYY-MM-DD: fact (why it matters)`.
Agents propose lines in their final summary; lines are added here only after the user confirms them. Prune when this passes about 100 lines.

2026-12-11: `sql.number()` casts to `DECIMAL(38, 6)`, so values with more than 6 decimal places are rounded when executed (pinned by `tests/test_sql.py`).
2026-12-11: the `gh` CLI is not installed on the local machine; check issue-branch file ownership with `git diff --name-only main...origin/claude/issue-NN-<slug>` instead.
