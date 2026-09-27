# Missing reinforcement objects: provenance (2026-09-24)

Investigation only; nothing below is integrated. Classes: A = shown/called out on the drawing,
B = estimator/company convention, C = only in the expected barlist.

| Object | Where | A (drawing) | B (convention) | Status |
|---|---|---|---|---|
| Opening trim | GMZ LAPC (2 openings) | #4, mid-depth, 2 each way + 4 diagonal per opening, 24" typ extension (detail 3); 2 openings on plan | lengths 3-8 / 2-7 (not reproducible from opening + 2x24") | OPENING_TRIM_REINFORCEMENT, lengths pending |
| Standees | swbd x6, equipment floor, SB3126, SB3153, D89A x2 | never on the design drawings inspected | count ~ 4 ft grid, height ~ depth - clears - 4 db | STANDEE_SUPPORT_STEEL pending |
| Edge / corner bars | 1/S3 (U), AT&T (paired L), GMZ (straight) | the continuous bottom edge bar is drawn (dot); GMZ calls out 2 #4 CONT | 2-0 corner returns (1/S3, AT&T); U vs paired L is job-specific | EDGE_BAR_CORNER_RETURN candidate |
| Hook legs | 5 jobs | member depth at the hook is always on the drawing | leg = depth - 2 x 3" (5/5) | HOOK_LEG_DEPTH_MINUS_TWO_COVERS candidate |
| AGHS pedestal | AGHS | "(4) #4 vert w/ 8" hooks", "#3 ties @12", "#4@12 EW (3 bars EW min)", 3" cover | tie 0-6 square, vert 2-2 | see below |
| Rack braces | AGHS (engine only) | not shown | not in the expected list either | C: engine-only (flagged) |

Hook legs: depth at hook minus 6"
| Job | Depth at hook (drawing) | Estimator leg | depth - 6 | literal drawn clears |
|---|---|---|---|---|
| swbd (6 sheets) | 22" (1'-10") | 1-4 | 16 yes | 17 (2" top clr drawn) |
| Equipment floor | 4" min + 12" min = 16" | 0-10 | 10 yes | top clr not stated |
| 1/S3 | 4" min + 1'-0" = 16" | 0-10 | 10 yes | 10 |
| AT&T | 1'-6" = 18" | 1-0 | 12 yes | 12 |
| GMZ LAPC | 4" max + 6" min = 10" | 0-4 | 4 yes | 5 (mat at mid-depth) |

AGHS objects: pad mat (present; 2 vs "3 bars EW min" explicit on the drawing, a minimum-count note the engine cannot express),
pedestal verticals (present; drawn "w/ 8" hooks" but engine emits straight 1-10 vs 2-2 + 0-8 hook: no footing/pedestal
relationship), ties (present; 4x4 from the 3" cover note vs estimator 6x6 = 2" cover; count 2 vs 3), rack braces
(engine-only, flagged). Conceptual gap: no isolated-footing + pedestal object that hooks the verticals onto the footing mat.

## 2026-09-24 (later): hook legs automated, run 20260924T175607Z vs 20260924T062122Z
- MAT_HOOK_LEG_FROM_EDGE_DEPTH confirmed (depth DRAWING -> leg COMPANY_RULE). 13 unresolved hook rows -> 0.
- Explicit minimum count (drawing constraint) on Flat Slab / Slab on Grade: AGHS pad 2 -> 3 each way.
- Rectangular Cage long_hook_in (drawing value): AGHS verticals now L with 0-8 hook; main length still cage - 6" (22 vs 26):
  no footing/pedestal relationship.
- Remaining fabrication-touch rows: AT&T corner L bars 4, 1/S3 counts 2 + U edge bars 2, standees 3, opening trim 2,
  equipment-floor counts 2 (51 vs 53, 291 vs 290 1/4), AGHS 3 (vertical length, ties, braces).
- Rack braces: emitted because Rectangular Cage brace_count defaults to 2 (generalised from one 2'-6" pier gold; the
  end-to-end rect-cage test pins it). Not changed; needs a rule for WHEN braces apply (ask Dane).
- Questions for Dane: QUESTIONS_FOR_DANE.md (opening trim, standees).

## 2026-09-24: practical correctness (v0.2.2) + edge/corner audit
Run 20260924T184653Z (no production change this cycle). Progress: structures practically correct 2/9, rows practically
correct 20/38, rows exactly correct 18/38, missing reinforcement objects 11, ordinary row corrections 6, unsupported 1.
Re-scored history: 054035Z 6/38 practical rows, 062122Z 7/38, 175607Z (hook legs) 20/38.

Edge/corner: see rules/estimator_rules.json#EDGE_BAR_CORNER_RETURN. New corpus example: Cambria WWTP aeration blower
((2)-#5 CONT -> straight + 8 L corner bars 2'-6" x 2'-6"). Return / corner-bar leg = 48 db in 3/3 footing pads.
Equipment floor: 51 vs 53 now inside quantity tolerance; the rows still fail practically on 3/4" length
(24'-2 1/4" vs 24-3): the estimator rounded UP to the inch on a non-slab-on-grade job (new VISTA_WHOLE_INCH_UP evidence).

## 2026-09-24: edge/corner REPRESENTATION (not inference)
- RebarGenerator edge_bars.py + Slab on Grade v2.5 inputs: edge_corner_continuity, edge_fab_form, edge_return_in,
  edge_return_provenance. Default form 'straight' = old rows exactly. Continuity 'required' without a form -> runs kept,
  corner pieces not invented, rows flagged.
- Automation run 20260924T190728Z = unchanged (2/9 structures, 20/38 rows practical).
- REPRESENTATION CEILING run 20260924T190729Z (forms supplied): 3/9 structures, 26/38 rows practical; AT&T 8/8 exact,
  1/S3 U edge rows exact (mat count still pending), GMZ straight exact. Cambria corner L 2'-6" x 2'-6" reproduced in a unit test.
- Whole-inch: see rules/estimator_rules.json#CUT_LENGTH_ROUND_UP_INCH.investigation_2026_09_24.
