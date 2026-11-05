# The engine is an MCP server; the Interview is a Claude Code plugin; providers come from the host

Inventory Lens ships as a Python MCP server that exposes the deterministic engine (Profiling, feasibility checks, Segmentation Runs) as tools, plus a Claude Code plugin whose skills conduct the Interview. We do not run our own LLM agent loop. Support for GPT, DeepSeek and other models comes from MCP-capable hosts such as VS Code agents, Cline or Cursor driving the same server. The Interview skills are plain Markdown so those hosts can reuse them. We chose this because v1 lives in Claude Code and VS Code. Inside Claude Code the host already owns the model, so a provider-routing layer would have nothing to route, and writing our own agent loop alongside the plugin would mean keeping two Interview implementations in sync.

## Considered Options

- Our own agent loop on LiteLLM, wrapped by the plugin: direct control over providers, but a second Interview implementation and provider-specific tool-calling bugs to maintain.
- Claude only for v1: simplest, but it drops the stated requirement to support GPT and DeepSeek.

## Consequences

- Interview quality depends on the host's model, so each host and model combination we list as supported must pass the same Discovery evaluation.
- Anything that has to be reliable, such as computations, feasibility checks and file formats, lives in the MCP server, not in skill prose (see ADR-0001).
