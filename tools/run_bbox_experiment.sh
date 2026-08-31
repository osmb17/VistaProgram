#!/usr/bin/env bash
# Pinned bbox-localization experiment (Track B6-prep).
#
# Runs a fixed diagnostic set with the exact cache DISABLED, so the changed
# archetype bbox instruction is actually exercised rather than replayed. Then
# scores localization and dumps the semantic fields for a before/after diff.
#
# Usage:
#   tools/run_bbox_experiment.sh after      # with the new prompt (HEAD)
#   git stash && tools/run_bbox_experiment.sh before && git stash pop
#
# COSTS REAL API CALLS. Six cases, single pages, ~5 vision calls each.
set -euo pipefail

LABEL="${1:-after}"
OUT="out/exp_bbox_${LABEL}"
GOLD="data/gold/clean_examples"

# Diagnostic set — chosen from cases with a measured bbox history, one per
# required category. Coverage figures are from prior runs.
#
#   1.s3.concrete.pad.plans        simple pad callouts; 4/4 legacy -> 0/4 now
#   Cambria...blower.layout        multi-callout;       6/6 legacy -> 0/8 now
#   SB3153 - P1 - REBAR DETAILS    multi-detail sheet; 11/11 legacy
#   detail.school.canyon.swbd.pg1  simple detail;       3/3 legacy -> 0/3 now
#   seamair.friant.dam;shopdrawing2  schedule/table rows; 4/4 legacy
#   pacifictide...fesler.jh.cage.layout  cage: synthesized standee/family rows
#                                  are expected to return null legitimately
CASES=(
  "1.s3.concrete.pad.plans"
  "Cambria.WWTP.cushman.aeration.blower.layout"
  "SB3153 - P1 - REBAR DETAILS"
  "detail.school.canyon.swbd.pg1"
  "seamair.friant.dam;shopdrawing2"
  "pacifictide.const.fesler.jh.cage.layout"
)

# The whole point of the experiment: no replay.
export VISTA_LLM_EXACT_CACHE=0
export VISTA_DEBUG_SAVE_IMAGES=1   # debug/images/<sha256>.png = input image hash

mkdir -p "$OUT"
echo "commit:  $(git rev-parse HEAD)"
echo "dirty:   $(git status --porcelain | wc -l | tr -d ' ') modified files"
echo "prompt:  $(python3 -c 'import hashlib
from src.prompts_bar_takeoff_archetypes import BASE_BAR_TAKEOFF_PROMPT as p
print(hashlib.sha256(p.encode()).hexdigest()[:16], len(p), "chars")')"

for case in "${CASES[@]}"; do
  pdf="$GOLD/$case.pdf"
  if [[ ! -f "$pdf" ]]; then echo "MISSING: $pdf" >&2; continue; fi
  echo "--- $case"
  python3 -m src.cli run "$pdf" --out "$OUT/$case" || echo "FAILED: $case" >&2
done

# Each job writes debug/run_config.json recording git commit, model, provider,
# prompt profile, exact-cache state, retrieval corpus sha, dpi and token
# budget. Nothing extra to record here.

python3 tools/bbox_localization_eval.py "$OUT"/* \
  --label "$LABEL" --json-out "$OUT/localization.json"

python3 tools/bbox_semantic_diff.py "$OUT" --dump "$OUT/semantics.json"
echo
echo "Compare with:  python3 tools/bbox_semantic_diff.py out/exp_bbox_before out/exp_bbox_after"
