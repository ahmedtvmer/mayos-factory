#!/usr/bin/env bash
# Claude writes the fix, from the folder that holds MAYOS. CI runs this same script with a stand-in
# for the model, so a sandbox that stops Claude from running tests shows up there.
set -euo pipefail
claude -p --model claude-opus-5-6 --max-turns 150 \
  --restricted --safe-mode --strict-mcp-config \
  --tools "Read,Grep,Glob,Edit,Write,Bash" \
  --allowedTools "Read,Grep,Glob,Edit,Write,Bash(python -m pytest:*),Bash(app-test:*)" \
  --settings "$RUNNER_TEMP/claude-settings.json" \
  --permission-mode dontAsk --no-session-persistence \
  --output-format json --json-schema "$(cat "$(dirname "$0")/fix_schema.json")" \
  < "$RUNNER_TEMP/prompt.txt" > "$RUNNER_TEMP/answer.json" 2> /dev/null \
  || { echo "Claude did not finish."; exit 1; }
