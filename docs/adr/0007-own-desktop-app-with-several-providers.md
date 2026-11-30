---
status: accepted; partly supersedes ADR-0002
---

# Inventory Lens gets its own desktop app, with its own agent loop over several providers

Inventory Lens adds its own Windows desktop app for one Analyst on their own computer: a Chat tab for the Interview and a Data tab for Pending Confirmations, the Workspace's status, Segmentation Run results and Run Comparisons, with every number taken from the engine. The app runs its own agent loop over the same engine and the same Interview instructions, and reaches Claude, OpenAI and Gemini models directly through a library (such as LiteLLM), never through a hosted router, so no company other than the chosen vendor sees the Analyst's data. The provider and model are chosen per Workspace, because one organization's policy may require or forbid a vendor, and the one-time notice names that vendor. This reverses ADR-0002's "we do not run our own agent loop": the owner wants lower cost, a vendor choice each organization's policy can dictate, and independence from one vendor, and engine-enforced Confirmation (ADR-0006) needs Confirm buttons the model cannot press, which an existing multi-provider chat app could not give. The Claude Code plugin stays as a second host over the same engine and Workspaces.

## Considered Options

- An existing open-source chat app (LibreChat) plus our own Data page: less chat code, but it cannot show the engine's confirmation dialogs (no form-mode elicitation), and it means two apps and a server with its own database on the Analyst's laptop.
- Keep Claude Code as the only host: no new code, but no other providers.
- A hosted router (such as OpenRouter): one integration for many vendors, but a middle company sees every prompt and the client data in it.

## Consequences

- Each host and model combination listed as supported must pass the full Discovery evaluation (as ADR-0002 already required). Claude and Gemini, at the mid tier, are evaluated through the app's own loop, and Claude also through the plugin. OpenAI models are offered labelled experimental until they pass.
- Gemini's documented tool format may not express the engine's free-form parameters (such as the Field Mapping). This is to be tested before deciding whether to reshape those tools for every host or adapt them for Gemini alone.
- The app keeps each Workspace's chat in the Workspace, stores API keys in a password-protected encrypted file, and shows each session's estimated cost without capping it.
- There are now two Interview runners, the plugin's host and the app's loop, kept in step by sharing one set of instructions and one evaluation.
