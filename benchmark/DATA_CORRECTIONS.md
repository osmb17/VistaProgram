# Benchmark data corrections

A data correction fixes the benchmark's own evidence (gold input or expected transcription).
Score changes it causes are **DATA CORRECTION**, never CNStruct automation progress.

## 2026-09-26 — AGHS pedestal cage length (BENCHMARK_TRANSCRIPTION_CORRECTION)
- Field: `gold/aghs_cage.evidence.json` engine_input.components[1].inputs.cage_length_ft
- Old: `2'-4"` (28") — unsupported inferred transcription "8 + 8 + 12"; the second 8 misreads the drawing's `6" Min.`
- New: `2'-8"` (32") — DRAWING: `8"` pedestal above grade + `24" Min.` grade to footing bottom
  (detail 1; 6" Min. + 12" Min. = 18" < 24" Min., so the 24" governs)
- Old component kept in the gold file under `corrections[].old_component`.
- Effect on the normal automation run (engine and scorer unchanged):
  before `runs/20260926T231153Z_engine_ceiling` 2/9 structures, 22/38 practical, 18/38 exact, 4 ordinary corrections
  after  `runs/20260927T030613Z_engine_ceiling` 2/9 structures, 23/38 practical, 19/38 exact, 3 ordinary corrections
  Rows changed, all AGHS, solely by the corrected evidence:
  * verts mk400: main leg 1'-10" -> 2'-2" (cut 2'-5" -> 2'-9"): FAIL -> PASS (exact)
  * ties mk300: qty 2 -> 3 (floor(26/12)+1); still FAIL on 4x4 sides + 4" ears
  No other example changed.

## 2026-09-26 — comparator field mapping v0.2.4 (not a data correction; recorded for traceability)
Closed ties compared on their sides (+ ears), cut length only when supplied. Bent L/U verticals were
already compared on the leg, not the cut (verified, now pinned by tests/test_vbench_field_mapping.py).
Score unchanged by it: `runs/20260927T030653Z_engine_ceiling` = 23/38 practical, identical rows.
