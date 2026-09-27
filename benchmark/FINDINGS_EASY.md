# Easy tier, Engine Ceiling (run 20260924T045508Z) — separate paid calls: 0

| Example | Status | Fab fields | Touch | Accepted | Trust | Causes |
|---|---|---|---|---|---|---|
| sog_20x31 | FAIL | 7/10 | 100% | 0% | PASS | SLAB_SPACING_COUNT_RULE, CUT_LENGTH_ROUND_UP_INCH |
| sog_25x22 | FAIL | 6/10 | 100% | 0% | PASS | SLAB_SPACING_COUNT_RULE, CUT_LENGTH_ROUND_UP_INCH |
| pad_1s3 | FAIL | 8/20 | 100% | 0% | FAIL (confident edge bars on underspecified evidence) | SLAB_SPACING_COUNT_RULE, HOOKED_MAT_INTO_THICKENED_EDGE (candidate), PAD_EXTRA_COUNT (gold review), unexplained edge-bar qty/shape |

Evidence extraction and association: PASS by construction (verified gold). Every failure is deterministic engineering / fabrication rules.

Correction to the working description: the Classic engine does NOT subtract cover before counting.
It counts floor(FULL dimension / spacing) and omits the +1 (rules/slab_on_grade_rules.py; the docstring already
records "real-job sheets often ship floor()+1 — open Dane question"). Cover is only subtracted for cut length.

## Medium/Hard inspection (before any gold is written)
- d89a.layout.headwall: the "clean" input is Vista's own marked-up sheet with estimator quantities written on it
  ("22#4 (7ft 6in) wall horz", "12 #4 Verts", "12 #6 @8oc", "14 #4", "mk 500"). Heavy answer leak -> Engine Ceiling only,
  from the D89 table (H 5'-11", T 10", W 5'-4", C 1'-4", B 4'-0", F 1'-0", c #5@12, d #6@8). GOLD_REVIEW: expected
  "12 #5 C-bars @9oc" vs table "c BARS #5 @ 12".
- cage.layout.6ft.tall.3ft.wide: clean. Drawing gives 5 #5 verts and hoop spacing but no hoop size or rack braces;
  expected #5 hoops and 2 #4 rack braces are estimator convention -> will be scored as unsupported-by-drawing, not engine error.
- detail.school.canyon.swbd2a: clean. #5 @12 EW double mat, hooked. Expected 14 x 7-2 = floor(88/12) x 2 (NO +1) but
  16 x 6-10 = (floor(92/12)+1) x 2. The +1 rule is not applied uniformly in the gold -> GOLD_REVIEW_REQUIRED.
- SB3153 P1: the input is a low-res crop of the detailer's own shop drawing (marks, quantities, "34 MK 814").
  Not an estimating task; reclassify as shop-drawing transcription, exclude from the estimating pilot.
- SB3126: not yet inspected.
