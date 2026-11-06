"""The one-time notice an Analyst must acknowledge before any Data Source is profiled."""

NOTICE = (
    "Inventory Lens runs its calculations locally, but every tool result it returns is "
    "sent to the LLM used by your MCP host (for example, Claude Code). That includes Data "
    "Source file names, column names, inferred types, row counts, date ranges and "
    "missing-value rates, and in later steps item codes, Client names, descriptions and "
    "class results. Raw files are never uploaded as a whole. Every tool result is also "
    "appended to llm_log.jsonl in this Workspace, so you can review exactly what was sent "
    "to the LLM. Acknowledge this notice before any Data Source is profiled."
)
