#!/usr/bin/env bash
# SessionStart hook (matcher: compact|resume): inject HANDOFF.md into context.
# Emits hookSpecificOutput.additionalContext JSON; exits 0 when there is nothing to load.

cd "${CLAUDE_PROJECT_DIR:-$PWD}" || exit 0

[ -f HANDOFF.md ] || exit 0

jq -Rs '{hookSpecificOutput: {hookEventName: "SessionStart",
         additionalContext: ("Contents of HANDOFF.md (loaded automatically after compaction or resume):\n\n" + .)}}' < HANDOFF.md

exit 0
