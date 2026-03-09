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

SIMPLE_OUT="out/regress_${TAG}_simple"
EXTENDED_OUT="out/regress_${TAG}_extended"

echo "========================================"
echo " Vista Rebar Regression — tag: $TAG"
echo " Model: $MODEL"
echo " Prompt profile: $PROMPT_PROFILE"
echo " Region split: $REGION_SPLIT"
echo " Extended pair_status: $EXT_PAIR_STATUS"
echo " Simple out:   $SIMPLE_OUT"
echo " Extended out: $EXTENDED_OUT"
echo "========================================"
echo ""

# Accuracy guardrails for deterministic baseline behavior.
export VISTA_PROMPT_PROFILE="$PROMPT_PROFILE"
export VISTA_ENABLE_REGION_SPLIT="$REGION_SPLIT"

# --- Preflight ---
echo "Running preflight check..."
python -m src.cli preflight --model "$MODEL"
echo ""

# --- Simple examples (34 pairs, ~32 scoreable) ---
echo "------- SIMPLE EXAMPLES (34 pairs) -------"
python -m src.cli regress \
  --gold-dir "data/gold/simple_examples" \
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
echo "------- EXTENDED EXAMPLES ($EXT_PAIR_STATUS) -------"
python -m src.cli regress \
  --gold-dir "data/gold/extended_examples" \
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
