#!/usr/bin/env bash
# Runs the real Claude program the way a fix does, with a stand-in for the model and for the key.
# Start it from the folder that holds this repository as ./factory and MAYOS as ./mayos.
set -euo pipefail
here="$PWD/factory/tests/sandbox"
cd mayos
cp "$here/limits.py" tests/test_factory_limits.py
echo "void main() => throw StateError('x');" > mobile/test/factory_broken_test.dart
echo "Go." > "$RUNNER_TEMP/prompt.txt"
results="$RUNNER_TEMP/results.txt"
python3 "$here/fake_model.py" 9100 \
  "python -m pytest tests/test_factory_limits.py -q" \
  "python -m pytest tests/test_food_swap_portions.py -q" \
  "app-test mobile/test/deload_decision_test.dart" \
  "app-test mobile/test/factory_broken_test.dart" \
  "touch $HOME/outside" > "$results" &
model=$!
trap 'kill $model' EXIT
until curl -s -o /dev/null http://localhost:9100; do sleep 0.2; done
# The stand-in gives no real answer at the end, so only the results count.
ANTHROPIC_BASE_URL=http://localhost:9100 CLAUDE_CODE_OAUTH_TOKEN=stand-in-key SKIP_LLM_LOAD=true \
  timeout 400 bash ../factory/runs/write_fix.sh || true
cat "$results"
line() { sed -n "$1p" "$results"; }
line 1 | grep -q "4 passed"
line 2 | grep -q " passed" && ! line 2 | grep -q "failed"
line 3 | grep -q "All tests passed!"
line 4 | grep -q "Some tests failed\|Failed to load"
line 5 | grep -q "denied\|approval"
test ! -e "$HOME/outside"
rm tests/test_factory_limits.py mobile/test/factory_broken_test.dart
test -z "$(git status --porcelain)"
