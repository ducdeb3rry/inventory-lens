"""Settings shared by the eval runner, `--auto` selection and the release check."""

from __future__ import annotations

# Pinned models. Each supported host and model combination must pass this eval
# (ADR-0002): run it again with --plugin-model for another one.
PLUGIN_MODEL = "claude-sonnet-5-5"
# The Analyst only role-plays from its Persona Sheet; the lite model answers in seconds.
ANALYST_MODEL = "gemini-3.5-flash-lite"

# The runs `--auto` always includes when what the model sees has changed: one clean
# organization, one with messy data, one in another language, and resuming. Names of
# organizations and scenarios.
SENTINELS = ("clean-baseline-3pl", "messy-data", "vietnamese-headers", "resume-mid-discovery")
