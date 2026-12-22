#!/usr/bin/env bash
# EVERY TEST, THE WAY CI RUNS THEM (2026-12-22). One command for a laptop and for .github/workflows/tests.yml, so the two can never differ.
#   bash scripts/run_tests.sh            every tests/test_*.py
#   bash scripts/run_tests.sh nfl        one area of scripts/harness_map.json (mlb, nfl, fantasy, nhl_nba, picks, paid, data, discord)
#   bash scripts/run_tests.sh seal       or any test whose name contains the word
# Each file is its own script (PASS = exit 0) with a 3-minute cap. A pytest-style file (def test_..., no __main__ runner) run as a plain script only
# DEFINES its tests and exits 0, so those run under pytest. KNOWN_BROKEN (space-separated file names) still run and print, and do not fail the run.
set -u
cd "$(dirname "$0")/.."
export PYTHONPATH=".:bots${PYTHONPATH:+:$PYTHONPATH}"   # .:bots = how the bots really run (python bots/x.py puts bots/ on the path)
KNOWN_BROKEN="${KNOWN_BROKEN:-}"
want="${1:-}"
PY="${PYTHON:-python3}"
TMO=""; command -v timeout >/dev/null 2>&1 && TMO="timeout 180"; [ -z "$TMO" ] && command -v gtimeout >/dev/null 2>&1 && TMO="gtimeout 180"
LOGS="$(mktemp -d)"

files=()
if [ -n "$want" ] && area="$($PY - "$want" <<'PYEOF'
import json, sys
m = json.load(open("scripts/harness_map.json"))
a = m["areas"].get(sys.argv[1])
print(" ".join(f"tests/test_{t}.py" for t in a["tests"]) if a else "")
PYEOF
)" && [ -n "$area" ]; then
  # shellcheck disable=SC2206
  files=($area)
else
  for t in tests/test_*.py; do case "$t" in *"$want"*) files+=("$t");; esac; done
fi
[ "${#files[@]}" -gt 0 ] || { echo "no test matches \"$want\""; exit 2; }

failed=""; passed=0
for t in "${files[@]}"; do
  n=$(basename "$t")
  run="$PY"
  if grep -q "^def test_" "$t" && ! grep -q "__main__" "$t"; then run="$PY -m pytest -q -p no:cacheprovider"; fi
  # run as a local run would: GitHub's run id makes every run_id in one job identical, and two tests check that separate runs differ
  if $TMO env -u GITHUB_RUN_ID -u GITHUB_RUN_ATTEMPT -u GITHUB_ACTIONS $run "$t" > "$LOGS/$n.log" 2>&1; then
    passed=$((passed+1))
  elif [[ " $KNOWN_BROKEN " == *" $n "* ]]; then
    echo "::warning::$n is on KNOWN_BROKEN (still failing)"
  else
    echo "::error::$n failed"; tail -20 "$LOGS/$n.log"; failed="$failed $n"
  fi
done
echo "passed: $passed of ${#files[@]}"
[ -z "$failed" ] || { echo "FAILED:$failed"; exit 1; }
