# Confirmation is enforced by the engine, through a channel the LLM cannot use

Until now, the rule that nothing is confirmed without the Analyst lived only in the skill's instructions: every confirming tool took just the Workspace, so a model that ignored the instructions could confirm on the Analyst's behalf. Now that Inventory Lens is to run with several model providers, some less evaluated than others, a Confirmation is accepted only through a channel the LLM cannot use: a Confirm button in Inventory Lens's own app, or a dialog the engine asks the host to show the Analyst (MCP elicitation, form mode), whose answer goes back to the engine without passing through the model. Where the host cannot show such a dialog, or runs non-interactively, the engine refuses the Confirmation and says why; it never falls back to accepting the LLM's call. We chose this because Confirmation is the guarantee every other rule rests on (ADR-0001, ADR-0004, ADR-0005), and a guarantee kept only in prose is only as strong as the weakest model reading it.

## Considered Options

- Keep the rule in the instructions and rely on the eval to catch models that break it: no engine change, but the eval samples behaviour, it cannot prove it, and every new provider widens the gap.
- Enforce it only in our own app, by withholding the confirming tools from the model: protects the app, but leaves the Claude Code plugin and any later host on the weaker rule.
- Fall back to the LLM's call where the host has no elicitation: keeps more hosts working, but weakens the guarantee exactly where it is least tested.

## Consequences

- An answer from a hook the Analyst configured on their own machine to fill these dialogs (Claude Code's Elicitation hook) counts as the Analyst's own: the engine cannot tell it apart, and the README says so.
- The headless eval can no longer drive the plugin with `claude -p` alone: the simulated Analyst must answer the engine's dialogs, through the Agent SDK's elicitation callback. That changes the harness, so every ledger pass is redone.
- Setting a Workspace's Export Folder and scheduling its Weekly Check are Workspace changes, so they need a Confirmation like any other.
