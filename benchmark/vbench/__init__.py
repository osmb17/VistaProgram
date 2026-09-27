"""VistaProgram evaluation benchmark (isolated; production code is untouched).

Changelog
  0.2.4 (2026-09-26)
    * field mapping for closed ties (Rect): the estimator sketch prints the four SIDES and the
      transcription's "length" is a side, so a tie is compared on its sides + hook ears (engine
      A, B, A, B + ears derived from stock = 2(A+B) + 2 ears) and on cut length only when the
      expected row supplies `cut_length`. Strict: an eared tie never matches a plain one.
      Bent L/U rows were already compared on the main (B) leg, not the cut (verified, pinned).
    * mode aghs_representation_ceiling (gold aghs_representation_ceiling_inputs):
      AGHS REPRESENTATION CEILING, NOT automation.
  0.2.3 (2026-09-26)
    * standee comparator only (a shape no earlier run produced): shape "S" / "Standee"
      canonicalised to one key; a standee is compared on its top (D), which estimator
      sheets print as the headline number, and on its legs+feet as a multiset.
      normalize.from_barrow also carries bend-chart E/F legs. Practical-correctness
      definition (0.2.2) and every other comparison unchanged.
    * mode standee_representation_ceiling: adds the gold's standee_representation_inputs
      (estimator-supplied standee values). STANDEE REPRESENTATION CEILING, NOT automation.
  0.2.2 (2026-09-24)
    * PRACTICAL_CORRECT (row + structure) and run-level progress. Quantity is the only
      tolerant field: exact below 10 bars, else |delta| <= max(1, floor(5%)). Everything
      else strict. Diagnostic class NONE / ROW_CORRECTION / MISSING_REINFORCEMENT /
      UNSUPPORTED_REINFORCEMENT. Exact scoring and Practical Touch unchanged.
  0.2.1 (2026-09-24)
    * practical quantity class EXACT / NEAR / MATERIAL_MISS (NEAR = off by one on a
      run of >= 5 bars); row touch severity NONE / MINOR_TOUCH / FABRICATION_TOUCH;
      practical and fabrication touch rates. Exact metrics unchanged.
  0.2.0 (2026-09-24)
    * scoring is derived per run: OBSERVED_ONLY fields become SCORABLE when the
      cited rules resolve to a confirmed rule of the example's declared family;
      each run stores a rules_snapshot, so older runs keep their own state.
    * bent predicted rows (U/L) are compared on their main (B) segment against
      estimator sheets that print the main segment; the cut length is reported.
    * 'Hooked' transcription label canonicalised to U / L by leg count.
    * mode engine_ceiling_conventions: representation probe that adds the gold's
      estimator_convention_inputs (e.g. hook legs). Not an automation metric.
  0.1.0 (2026-09-23) initial Engine Ceiling.
"""
BENCHMARK_VERSION = "0.2.4"
SCHEMA_VERSION = 1
# 0.2.2 addendum (2026-09-24): mode representation_ceiling (gold representation_ceiling_inputs);
# reports carry a REPRESENTATION CEILING banner and automation_metric=false.
