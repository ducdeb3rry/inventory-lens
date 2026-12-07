#!/usr/bin/env bash
# PreCompact hook: back up HANDOFF.md and log that compaction ran.
# Never blocks compaction: always exits 0.

cd "${CLAUDE_PROJECT_DIR:-$PWD}" || exit 0

input=$(cat)
trigger=$(printf '%s' "$input" | sed -n 's/.*"trigger" *: *"\([^"]*\)".*/\1/p')
ts=$(date +%Y%m%d-%H%M%S)

mkdir -p .claude/handoff-backups 2>/dev/null

if [ -f HANDOFF.md ]; then
  cp HANDOFF.md ".claude/handoff-backups/HANDOFF-${ts}.md" 2>/dev/null
  status="backed up HANDOFF.md to .claude/handoff-backups/HANDOFF-${ts}.md"
else
  status="HANDOFF.md not found, nothing backed up"
fi

echo "$(date -Iseconds) compaction ran (trigger=${trigger:-unknown}): ${status}" >> .claude/compaction.log 2>/dev/null

exit 0
