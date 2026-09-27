# Medium tier, Engine Ceiling — baseline runs/20260924T052433Z, after-rules runs/20260924T052832Z (0 paid calls)

Scoring: only SCORABLE fields count. OBSERVED_ONLY = shown and diffed, not scored (pending rules, estimator conventions).

| Example | Family | Scorable fields | Critical fields | Touch | Accepted | Trust | Main failure class |
|---|---|---|---|---|---|---|---|
| equipment_floor | equipment slab, double mat, hooked top | 3/8 | 3/6 | 100% | 0% | PASS | REPRESENTATION_GAP (hooked top vs straight bottom merged) |
| swbd2a | switchboard pad, hooked double mat | 6/8 | 4/6 | 100% | 0% | PASS | REPRESENTATION_GAP / SHAPE (hooks) |
| swbd_pg1 | switchboard pad, hooked double mat | 6/8 | 4/6 | 100% | 0% | PASS | REPRESENTATION_GAP / SHAPE (hooks) |
| att_2slab | hooked pad + corner bars (2 pads) | 12/16 | 8/12 | 100% | 0% | FAIL (edge bars) | REPRESENTATION_GAP + TRUST_FAILURE |
| aghs_cage | isolated pad + pedestal cage | 13/18 | 10/14 | 80% | 25% | over-flagged | COUNT (3 EW min) + REPRESENTATION_GAP + EXTRA (rack braces) |

Counts on every hooked/pad/swbd row are OBSERVED_ONLY. Observed (engine legacy floor vs estimator):
swbd2a 14/14 vs 14/16; swbd_pg1 12/20 vs 12/20 (exact multiples: legacy floor matches); att_2slab 6,8,4,8 vs 7,9,5,9 (estimator = floor+1 in all 4);
equipment_floor 51/29 per mat vs 53/30; 1/S3 4/8 vs 6/10.

Counterfactual if the SOG rule were applied to these families: att_2slab would match exactly (4/4); swbd_pg1 would get worse (7/11 vs 6/10);
swbd2a one row better, one worse; 1/S3 closer but still short. -> family scoping is necessary; hooked AT&T pads are the strongest candidate to extend floor+1 to next.

Repeated engine failures (multiple families): no hook/bend representation on mat templates (pad, swbd, equipment floor, AGHS verts);
top and bottom mats merged into one row; unsupported companion bars emitted with no review flag (edge bars) or emitted at all (rack braces).
Family-specific: SOG count/rounding (now fixed); AGHS "3 bars EW min" minimum-count note has no input.
Representation gaps: hooked mat ends / U bars; L corner-footing bars; distinct T&B rows; standees; isolated pad with pedestal (needs two templates);
minimum-bar-count notes; hooked cage verticals.
Estimator conventions (outside the drawing): hook legs (0-10, 1-0, 1-4); standees (count/shape); corner/footing bars; tie geometry; vert lengths.
Gold problems (not Vista failures): 1/S3 +1 (PAD_EXTRA_BAR_RULE); equipment floor 53 (floor+2) vs 30 (floor+1); swbd family count unapproved;
D89A source conflict; att_2slab pad B has no rebar callout on its page (spec inferred from pad A); swbd/AGHS dims are estimator annotations on the input.
Source checks: cage.gmz...barlist.pdf input = bollard footing detail, estimator '9in' annotation only (DIMENSION_ANNOTATED); seamair...shopdrawing2.pdf input = redrawn design sheet (#5 @12 EW EF), no quantities -> usable.

## 2026-09-24: Medium loop, round 2 (no production changes)

Run: `runs/20260924T054035Z_engine_ceiling` (9 examples; CNStruct working tree with the two confirmed rules; 0 paid calls).

### New example: sog_lapc (GMZ LAPC Parking Lot 07, backflow slab), held-out test
- Input: `clean_examples/slabongrade.gmz.lapc.parkinglot07.layout.pdf` (clean design drawing). The sibling non-layout file is byte-identical to the answer and is never used.
- Drawing: 13'-0" x 5'-0", 4" slab, #4 @16" EW at mid-depth, detail 6 thickened edge with 2 #4 CONT and 3" clr, mat drawn turning down, 2 pipe openings per detail 3.
- Result: mat counts 4 and 10 MATCH (SOG_SPACING_COUNT, no tuning; this slab was not used to set the rule). Edge bars 4+4 ACCEPTED (engine G3 = drawing).
  Remaining misses are all REPRESENTATION_GAP: hooked mat ends (0-4 legs) and opening trim bars (8+8).
  Scorable 18/20, critical 14/16, accepted 33%, trust PASS.
- Caveat: ceil((D-6)/S) also gives 4 and 10 here. Still no slab-on-grade exact-multiple example, so the review flag stays.

### New count evidence: Saturn ES (transformer pad 4'-4" x 4'-0", AHU-3 12' x 30'), double mats @12 T&B
- The 'clean' input shows the AHU-3 quantities, so it's flagged ANSWER_ANNOTATED_INPUT and is not end-to-end eligible. It's used only as estimator count behaviour.
- All 4 rows fit ceil((D-6)/S), and so does floor. floor+1 fits 0/4. The discriminating row is 52" @12 giving 4, where floor+1 gives 5.

### Rule status changes (records only)
| Rule | Status | Change |
|---|---|---|
| SLAB_SPACING_COUNT_RULE | FAMILY_CONFIRMED | + held-out PASS on sog_lapc (2/2) |
| HOOKED_MAT_INTO_THICKENED_EDGE | CANDIDATE | 2nd example (0-4 legs); leg-length derivation still unknown |
| DOUBLE_MAT_PAD_COUNT (new; supersedes SWBD_DIRECTIONAL_COUNT) | CANDIDATE | ceil((D-2c)/S): 16/16 rows over 2 projects, non-exact 5/5; floor+1 2/16 |

Count-rule fit by family (rules/count_evidence.json, 44 rows):
| Family | floor+1 | floor | ceil((D-6)/S) |
|---|---|---|---|
| slab_on_grade (3 slabs) | 6/6 | 0/6 | 3/6 |
| swbd + Saturn double mats | 2/16 | 14/16 | 16/16 |
| flat slabs | 3/16 | 13/16 | 14/16 |
| AT&T hooked pads | 4/4 | 0/4 | 0/4 |
| 1/S3 thickened-edge pad | 0/2 | 0/2 | 0/2 |

## 2026-09-24: round 3, family policies + hooked-mat representation (benchmark v0.2.0)

Runs: `runs/20260924T060429Z_engine_ceiling` (automation measurement) vs baseline `runs/20260924T054035Z_engine_ceiling`;
representation probe `runs/20260924T060437Z_engine_ceiling_conventions` (estimator hook legs supplied, NOT an automation metric).
`runs/20260924T060302Z_engine_ceiling` is a superseded intermediate (pairing tie-break bug). 0 paid calls.

Production (RebarGenerator, uncommitted):
- estimator_policy.py: family registry (default `unclassified`), SOG_SPACING_COUNT, ATT_HOOKED_PAD_SPACING_COUNT,
  EQUIPMENT_DOUBLE_MAT_SPACING_COUNT, VISTA_WHOLE_INCH_UP (SOG only). One dispatcher `mat_count`.
- mat_hooks.py: straight / L / U mat bars from explicit end condition + supplied leg + leg provenance. No default leg.
- Slab on Grade v2.3: top/bottom mats split when they fabricate differently; edge bars flagged unless `edge_bar_evidence=drawing`.

Benchmark:
- Scoring derived per run from rule status + declared family (AT&T and swbd qty now SCORABLE; 1/S3 and equipment floor stay OBSERVED_ONLY).
- Bent rows compared on the main segment (what the sheets print); 'Hooked' label = U/L by leg count.
- New `practical_touch_rate` counts every row the estimator must still touch (incl. observed-only diffs, missing rows, blank legs).
  The scorable-only numbers stay the headline for comparability; practical touch shows the real remaining work.

Headline: counts are now right wherever a family rule is confirmed. Hook SHAPE is now right on every hooked example.
But practical touch is still 100% on the AT&T, swbd, equipment-floor and 1/S3 examples: hook legs are not on the drawings,
and companion bars (L corner bars, standees, U edge bars) and opening trim are not modelled.
