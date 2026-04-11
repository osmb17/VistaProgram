#!/usr/bin/env bash
# ============================================================
# Vista Rebar Estimator — Full Regression Runner
# Usage: ./run_regression.sh [output_tag]
# Example: ./run_regression.sh mar05
# ============================================================

set -e

TAG="${1:-$(date +%b%d | tr '[:upper:]' '[:lower:]')}"
MODEL="claude-sonnet-4-5-20250929"
RETRIES=2
BACKOFF=3.0
PROMPT_PROFILE="${VISTA_PROMPT_PROFILE:-stable}"
REGION_SPLIT="${VISTA_ENABLE_REGION_SPLIT:-0}"
# Keep historical comparability by default (confirmed-only manifest rows).
# Override when you explicitly want broader coverage:
#   EXT_PAIR_STATUS=confirmed,candidate ./run_regression.sh mar06
EXT_PAIR_STATUS="${EXT_PAIR_STATUS:-confirmed}"

GOLD_DIR="data/gold/clean_examples"
SIMPLE_MANIFEST="${GOLD_DIR}/pair_manifest_simple.csv"
EXTENDED_MANIFEST="${GOLD_DIR}/pair_manifest_extended.csv"

SIMPLE_OUT="out/regress_${TAG}_simple"
EXTENDED_OUT="out/regress_${TAG}_extended"

manifest_count() {
  python3 - "$1" <<'PY'
import csv, sys
path = sys.argv[1]
with open(path, newline="", encoding="utf-8") as f:
    print(sum(1 for _ in csv.DictReader(f)))
PY
}

echo "========================================"
echo " Vista Rebar Regression — tag: $TAG"
echo " Model: $MODEL"
echo " Prompt profile: $PROMPT_PROFILE"
echo " Region split: $REGION_SPLIT"
echo " Extended pair_status: $EXT_PAIR_STATUS"
echo " Gold dir:      $GOLD_DIR"
echo " Simple mfst:   $SIMPLE_MANIFEST"
echo " Extended mfst: $EXTENDED_MANIFEST"
echo " Simple out:   $SIMPLE_OUT"
echo " Extended out: $EXTENDED_OUT"
echo "========================================"
echo ""

# Accuracy guardrails for deterministic baseline behavior.
export VISTA_PROMPT_PROFILE="$PROMPT_PROFILE"
export VISTA_ENABLE_REGION_SPLIT="$REGION_SPLIT"

SIMPLE_COUNT="$(manifest_count "$SIMPLE_MANIFEST")"
EXTENDED_COUNT="$(manifest_count "$EXTENDED_MANIFEST")"

# --- Preflight ---
echo "Running preflight check..."
python -m src.cli preflight --model "$MODEL"
echo ""

# --- Simple examples ---
echo "------- SIMPLE EXAMPLES (${SIMPLE_COUNT} pairs) -------"
python -m src.cli regress \
  --gold-dir "$GOLD_DIR" \
  --manifest "$SIMPLE_MANIFEST" \
  --out "$SIMPLE_OUT" \
  --model "$MODEL" \
  --case-retries "$RETRIES" \
  --retry-backoff-seconds "$BACKOFF"

echo ""
echo "Simple summary:"
python3 -c "
import csv, sys
path = '${SIMPLE_OUT}/summary.csv'
try:
    rows = list(csv.DictReader(open(path)))
    s = rows[0]
    print(f\"  Pairs scored:        {s.get('pairs_scored','?')} / {s.get('pairs_tested','?')}\")
    print(f\"  Macro qty+size F1:   {s.get('macro_qty_size_f1','?')}\")
    print(f\"  Micro qty+size F1:   {s.get('micro_qty_size_f1','?')}\")
    print(f\"  Macro mark F1:       {s.get('macro_mark_f1','?')}  (over {s.get('mark_scored_cases','?')} mark-active cases)\")
except Exception as e:
    print(f'  Could not read summary: {e}')
"

echo ""

# --- Extended examples ---
echo "------- EXTENDED EXAMPLES (${EXTENDED_COUNT} pairs, status=$EXT_PAIR_STATUS) -------"
python -m src.cli regress \
  --gold-dir "$GOLD_DIR" \
  --manifest "$EXTENDED_MANIFEST" \
  --out "$EXTENDED_OUT" \
  --pair-status "$EXT_PAIR_STATUS" \
  --model "$MODEL" \
  --case-retries "$RETRIES" \
  --retry-backoff-seconds "$BACKOFF"

echo ""
echo "Extended summary:"
python3 -c "
import csv
path = '${EXTENDED_OUT}/summary.csv'
try:
    rows = list(csv.DictReader(open(path)))
    s = rows[0]
    print(f\"  Pairs scored:        {s.get('pairs_scored','?')} / {s.get('pairs_tested','?')}\")
    print(f\"  Macro qty+size F1:   {s.get('macro_qty_size_f1','?')}\")
    print(f\"  Micro qty+size F1:   {s.get('micro_qty_size_f1','?')}\")
    print(f\"  Macro mark F1:       {s.get('macro_mark_f1','?')}  (over {s.get('mark_scored_cases','?')} mark-active cases)\")
except Exception as e:
    print(f'  Could not read summary: {e}')
"

echo ""
echo "========================================"
echo " Done. Results in:"
echo "   $SIMPLE_OUT/summary.csv"
echo "   $EXTENDED_OUT/summary.csv"
echo "========================================"

# ── CI Accuracy Guard ─────────────────────────────────────────────────────
# Compare both summaries against the locked baseline.
# Exit 1 if any key metric regressed beyond tolerance.
# To update the baseline after a confirmed improvement, re-run with:
#   SKIP_CI_GUARD=1 ./run_regression.sh <tag>  (skips guard)
#   python scripts/check_regression.py --update-baseline --simple ... --extended ...
echo ""
if [ "${SKIP_CI_GUARD:-0}" = "1" ]; then
    echo "⚠️  SKIP_CI_GUARD=1 — accuracy guard skipped."
else
    echo "Running accuracy CI guard..."
    python3 scripts/check_regression.py \
        --simple   "${SIMPLE_OUT}/summary.csv" \
        --extended "${EXTENDED_OUT}/summary.csv"
    GUARD_EXIT=$?
    if [ $GUARD_EXIT -ne 0 ]; then
        echo ""
        echo "❌  Regression guard FAILED. Review the output above before merging."
        exit $GUARD_EXIT
    fi
fi
