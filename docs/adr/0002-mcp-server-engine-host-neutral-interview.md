---
status: accepted; "we do not run our own LLM agent loop" superseded by ADR-0007
---

# The engine is an MCP server; the Interview is host-neutral; providers come from the host

Inventory Lens ships as a Python MCP server that exposes the deterministic engine (Profiling, feasibility checks, Segmentation Runs) as tools, plus host-neutral Interview instructions written as plain Markdown. v1 supports one host, Claude Code, packaged as a Claude Code plugin. VS Code and other MCP hosts are deferred, but the Interview instructions stay host-neutral so a later host needs only thin packaging around the same server and instructions. We do not run our own LLM agent loop. The model comes from the host. In v1 that means Claude models only, and GPT and DeepSeek support arrives with the first additional host. We chose this because each host already owns its model, so a provider-routing layer would have nothing to route, and writing our own agent loop would mean keeping a second Interview implementation in sync.

## Considered Options

- Our own agent loop on LiteLLM, wrapped by the plugin: direct control over providers, but a second Interview implementation and provider-specific tool-calling bugs to maintain.
- Claude only for v1: simplest, but it drops the stated requirement to support GPT and DeepSeek.

## Consequences

- Interview quality depends on the host's model, so each host and model combination we list as supported must pass the same Discovery evaluation.
- Anything that has to be reliable, such as computations, feasibility checks and file formats, lives in the MCP server, not in skill prose (see ADR-0001).
