#!/usr/bin/env bash
# ============================================================
# Vista Rebar Estimator — Full Regression Runner
# Usage: ./run_regression.sh [output_tag]
# Example: ./run_regression.sh mar22
# ============================================================

set -e

TAG="${1:-$(date +%b%d | tr '[:upper:]' '[:lower:]')}"
MODEL="claude-sonnet-4-5-20250929"
RETRIES=2
BACKOFF=3.0
PROMPT_PROFILE="${VISTA_PROMPT_PROFILE:-stable}"
REGION_SPLIT="${VISTA_ENABLE_REGION_SPLIT:-0}"
# Keep confirmed-only manifest rows by default.
# Override for broader coverage:
#   PAIR_STATUS=confirmed,candidate ./run_regression.sh mar22
PAIR_STATUS="${PAIR_STATUS:-confirmed}"

GOLD_DIR="data/gold/clean_examples"
MANIFEST="${GOLD_DIR}/pair_manifest_all.csv"
OUT="out/regress_${TAG}_all"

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
echo " Pair status: $PAIR_STATUS"
echo " Gold dir:  $GOLD_DIR"
echo " Manifest:  $MANIFEST"
echo " Output:    $OUT"
echo "========================================"
echo ""

export VISTA_PROMPT_PROFILE="$PROMPT_PROFILE"
export VISTA_ENABLE_REGION_SPLIT="$REGION_SPLIT"

PAIR_COUNT="$(manifest_count "$MANIFEST")"

# --- Preflight ---
echo "Running preflight check..."
python3 -m src.cli preflight --model "$MODEL"

echo ""

# --- All examples ---
echo "------- ALL EXAMPLES (${PAIR_COUNT} pairs) -------"
python3 -m src.cli regress \
  --gold-dir "$GOLD_DIR" \
  --manifest "$MANIFEST" \
  --out "$OUT" \
  --pair-status "$PAIR_STATUS" \
  --model "$MODEL" \
  --case-retries "$RETRIES" \
  --retry-backoff-seconds "$BACKOFF"

echo ""
echo "Summary:"
python3 -c "
import csv
path = '${OUT}/summary.csv'
try:
    rows = list(csv.DictReader(open(path)))
    s = rows[0]
    print(f\"  Pairs scored:        {s.get('pairs_scored','?')} / {s.get('pairs_tested','?')}\")
    print(f\"  Macro qty+size F1:   {s.get('macro_qty_size_f1','?')}\")
    print(f\"  Micro qty+size F1:   {s.get('micro_qty_size_f1','?')}\")
    print(f\"  Macro mark F1:       {s.get('macro_mark_f1','?')}  (over {s.get('mark_scored_cases','?')} mark-active cases)\")
    print(f\"  Precision:           {s.get('macro_qty_size_precision','?')}\")
    print(f\"  Recall:              {s.get('macro_qty_size_recall','?')}\")
except Exception as e:
    print(f'  Could not read summary: {e}')
"

echo ""
echo "========================================"
echo " Done. Results in: $OUT/summary.csv"
echo "========================================"

# ── CI Accuracy Guard ─────────────────────────────────────────────────────
# Compare summary against the locked baseline.
# Exit 1 if any key metric regressed beyond tolerance.
# To update the baseline after a confirmed improvement:
#   SKIP_CI_GUARD=1 ./run_regression.sh <tag>   (skips guard)
#   python scripts/check_regression.py --all "${OUT}/summary.csv" --update-baseline
echo ""
if [ "${SKIP_CI_GUARD:-0}" = "1" ]; then
    echo "⚠️  SKIP_CI_GUARD=1 — accuracy guard skipped."
else
    echo "Running accuracy CI guard..."
    python3 scripts/check_regression.py \
        --all "${OUT}/summary.csv"
    GUARD_EXIT=$?
    if [ $GUARD_EXIT -ne 0 ]; then
        echo ""
        echo "❌  Regression guard FAILED. Review the output above before merging."
        exit $GUARD_EXIT
    fi
fi
