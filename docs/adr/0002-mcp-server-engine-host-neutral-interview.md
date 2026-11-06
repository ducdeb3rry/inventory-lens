# The engine is an MCP server; the Interview is host-neutral; providers come from the host

Inventory Lens ships as a Python MCP server that exposes the deterministic engine (Profiling, feasibility checks, Segmentation Runs) as tools, plus host-neutral Interview instructions written as plain Markdown. v1 has two independent first-class hosts: Claude Code, and VS Code's own agent with no Claude Code involved. Each host gets thin packaging around the same server and the same Interview instructions. We do not run our own LLM agent loop. The model, whether Claude, GPT, DeepSeek or another, comes from the host. We chose this because each host already owns its model, so a provider-routing layer would have nothing to route, and writing our own agent loop would mean keeping a second Interview implementation in sync.

## Considered Options

- Our own agent loop on LiteLLM, wrapped by the plugin: direct control over providers, but a second Interview implementation and provider-specific tool-calling bugs to maintain.
- Claude only for v1: simplest, but it drops the stated requirement to support GPT and DeepSeek.

## Consequences

- Interview quality depends on the host's model, so each host and model combination we list as supported must pass the same Discovery evaluation.
- Anything that has to be reliable, such as computations, feasibility checks and file formats, lives in the MCP server, not in skill prose (see ADR-0001).
