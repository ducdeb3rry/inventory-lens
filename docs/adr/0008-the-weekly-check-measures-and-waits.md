# The Weekly Check measures a new export and waits for the Analyst; it never updates on its own

The owner wants the weekly cycle (new data, analysis, refreshed results) to run automatically. The Weekly Check does the part that needs no decision. Once a week, Windows Task Scheduler runs it, catching up at the next start if the computer was off. It looks in the Workspace's Export Folder, where a mail rule saves the WMS export, and measures any newer file as a Data Update waiting for Confirmation. It then sends a desktop notification. It runs no LLM and changes nothing in the Workspace; the LLM explains and proposes only when the Analyst opens Inventory Lens, and the update and the next Segmentation Run happen only after the Analyst's Confirmation (ADR-0004, ADR-0005, ADR-0006). We chose this because it keeps every rule about Confirmation, costs nothing on weeks nobody looks, and leaves the Analyst a few clicks rather than a fresh round of Discovery.

## Considered Options

- A standing Confirmation the Analyst records in advance (e.g. "append each new monthly Movements file whose columns match"): fully automatic within the rule, but the engine would decide what the Analyst never saw.
- The engine applies the update and re-runs the plan, with an LLM summary labelled Advice: automatic, but the Data Update happens without Confirmation.
- A scheduled LLM agent that pauses at each tool call for approval: automatic up to the pauses, but a model cost every week, and approval prompts are not Confirmations.
- Reading the mailbox from the app: no mail rule to set up, but the app would hold mail credentials; a mail rule saving attachments to a folder keeps them out.
