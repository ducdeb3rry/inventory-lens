# Deterministic code computes every number; the LLM only interprets

Every number Inventory Lens reports comes from deterministic code, never from an LLM reading raw data or writing analysis code on the fly. That covers Profiling statistics (row counts, history length, null rates), feasibility checks and Segmentation Run results (ABC shares, demand variability, movement rates). The LLM conducts the Interview, interprets these results, proposes the Segmentation Plan and explains its recommendations. We chose this because Inventory Lens supports several model providers, and results must be identical across providers and reruns for an Analyst to trust and audit them.

## Considered Options

- The LLM generates and runs analysis code per session: flexible, but the numbers vary between runs and models, and the code is hard to review.
- The LLM reads data and reasons about it directly: simplest to build, but the arithmetic is unreliable and cannot be audited.
