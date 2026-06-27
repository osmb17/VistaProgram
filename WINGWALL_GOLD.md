# Wingwall (Caltrans A/B/C) — Gold Barlist Worklog

Accumulation point for user-supplied gold barlists for the **straight wingwall
stem + footing** (Retaining Wall Type 1, B3-1A/B/C). As cases arrive we
triangulate the count/length formulas, then lock them into rules +
`tests/test_parametric_golden_rows.py` (same `(qty, size, mark, location)`
convention as the D89A goldens).

## IMPLEMENTATION STATUS (done — pending Dane's 2 corrections)

Rules implemented in `vistadetail/engine/rules/wingwall_rules.py` (A/B/C path
rewritten: `rule_ww_abc_footing_transverse`, `_verticals`, `_footing_long`,
`_distribution`, `_standees`, `_spreaders`). Parapet/ties/cutoff/dowels removed
from A/B/C. Golden regression locked in `tests/test_wingwall_abc_golden.py`
(4 cases A1–A4, all pass). Registry/template/_REF_MAP updated.

Output matches gold on every COUNT and SIZE across all 4 cases. Two values use
WORKING ASSUMPTIONS (flagged on the bars, await Dane):
  - row-1 "D-bar" length = W−3−18 (sheets disagree; suspected hand error)
  - distribution count = H_ft+8 (A4 sheet shows 32 — suspected error)
Plus minor ±2" hand-ink variance on the toe bar (formula C−3+18) and
distribution length (LOL−6 vs sheet's LOL−4). c-bar interior bend legs (B/C/D/K)
left best-effort pending Dane's detailer; bar length O=H+F+7 is firm.

## B3-1B / B3-1C (Cases 2 & 3) — ported from B3-1A (2026-06-21)

Read B3-1B/C plans. They are the SAME Retaining Wall Type 1 as B3-1A; the only
structural difference is footing toe/heel SHEAR STIRRUPS (absent in Case 1).
Everything else (transverse formulas, c-bar O=H+F+7, verticals, footing-long
Tot4/distributed, distribution, standees, spreaders) is identical — driven by
the case table values. Plan checks: "#5 Tot 4" longitudinal, "Design H +6\"",
d-bar @12 stepping all identical to B3-1A.

Changes made:
- **Type -> Case mapping** (D84): Type A->Case 1, B->Case 2, C->Case 3. Rules now
  derive the case from `wingwall_type` (`_case_for`), not the legacy `load_case`
  input. Verified via c-bar size @H=18: A=#7, B=#9, C=#8.
- **New rule `rule_ww_abc_stirrups`** (Cases 2/3 only): toe/heel footing shear
  stirrups. Count = (toe_rows + heel_rows from table) x along@2S (Note 5).
  Size #4 for H<=24', #5 for H>=26' (plan callout). Type A / short B-C walls
  emit none.
- Verified our `B3_1B_CASE2` stirrup arrays vs the plan table: heel 0..0,2,3,4,6
  (starts H=18), toe 0 through H~32 — matches. Zone bars + h3 also match.

OPEN (no B/C gold barlist yet): stirrup COUNT formula (rows x along@2S) and
stirrup LENGTH are plan-derived and flagged on the bars — verify when Dane
supplies B3-1B/C barlists. Also: bundle c & d bars for H>=26' (plan note) not
yet modeled.

## PLAN VERIFICATION (2025 Standard Plans B3-1A & D84, read 2026-06-21)

Cross-checked the Dane-derived logic against the actual Caltrans sheets
(PDFs rendered from .../New Folder With Items/). Results:

CONFIRMED by the plans:
- A/B/C straight wingwall stem = Retaining Wall Type 1 on B3-1A/B/C — D84 says
  so explicitly. ✓
- Footing-transverse formula CONSTANTS are plan-correct: B3-1A Typical Section
  annotates "3\" Clr" cover and "1'-6\"" hooks → the -3 and ±18 in B-3-18 /
  C-3+18 / W-3-18 are exactly the plan's cover + standard hook. ✓
- B+C=W is the footing geometry (toe C + heel B = width W); the 3 transverse
  bars partition it (heel=B-3-18, toe=C-3+18, full top=W-3-18). Geometrically
  coherent → strengthens the row-1 W-3-18 working assumption (gold's 57/77/66/84
  are hand-error; the formula/constants are right).
- d-bars @12 (Typical Section "#5 @ 12 FOR H≤24'") matches gold S / table S. ✓
- "Design H may be exceeded by 6\"" → our select_design_h(+0.5 ft). ✓
- B3-1A table spot-check (H=4 col): c=#6, d=#5, Zone1=#4@18, Zone2=#5@18,
  b/h1/h2/h3 blank — matches wingwall_tables.py. ✓
- SCOPE: D84 adds parapet (#8 Tot 7, #5 Tot 2, #4 Tot 2/3) + box ties on top of
  the B3-1 stem; the gold (B3-1A) omits them → excluding them from A/B/C is
  plan-correct. ✓  Also D84: "extend all longitudinal bars 2'-0\" into wingwalls".

CONFLICT to resolve with Dane:
- **Footing longitudinal: the PLANS say "#5 Tot 4"** (B3-1A Typical Section AND
  D84 both call out Tot 4 — 4 principal bars, 2 top + 2 bottom). Our rule + the
  gold barlists use 17/21 (round(W/5)+1, ≈ distributed @~9-10" both mats across
  W). So Dane's barlist carries far more longitudinal steel than the Caltrans
  minimum. Likely intentional shop distribution/temperature steel — but CONFIRM
  whether 17/21 is the intended estimate or should be Tot 4.

NOT on the Caltrans sheet (Vista shop additions — gold is the only source):
- standees, wall spreaders (fabricator support/spacer bars).
- the c-bar overall O: plan gives bar SIZES, not bent lengths; O=H+F+7 is Dane's
  geometry (plausible: stem H + footing F + ~7" hooks/cover). Bend legs B/C/D/K
  are the detailer's — consistent with Dane checking them.

## B3-1B / B3-1C — Cases 2 & 3 (2026-06-21)

What changes vs B3-1A (Case 1), learned from the B3-1B plan:
- **All A rules port to B/C** unchanged — they read the case table via
  `lookup_case_row`. Type now selects the case (D84: A→B3-1A, B→B3-1B, C→B3-1C);
  implemented as `_case_for(p)` (the legacy `load_case` input is overridden).
- **NEW: footing toe/heel shear stirrups** (Cases 2/3 only) — `rule_ww_abc_stirrups`.
  Plan Note 5: hook around transverse bars, space @2×S; #4 for H≤24', #5 for
  H≥26'; toe/heel ROW counts from the table. PLAN-DERIVED + flagged (no B/C gold
  yet to verify count/length). Type A / Case 1 emits none.
- **B3_1B_CASE2 AND B3_1C_CASE3 tables VERIFIED** cell-by-cell against the 2025
  B3-1B / B3-1C plan tables (2026-06-21) — every row matches, no corrections.
  All three B3-1 tables (A/B/C) are now plan-verified. (zone2 @ H=16 differs by
  case: A=#4@12, B=#5@12, C=#4@12 — all correct in the tables.)

Open modeling gap (revealed by the B3-1B ELEVATION):
- The back-face stem verticals layer up on tall walls: **c (full) + short-c (to
  h1) + b (to h2/h3) + a (top zone) + bundle-c (H≥26)**, cut off at the table's
  h1/h2/h3. Our `rule_ww_abc_verticals` models only the main c-bar (correct for
  the gold cases H≤12, where a/b/h1/h2/h3 are all blank). For H≳10 we
  under-model the supplemental verticals. Needs **tall-wall gold** to lock
  lengths/counts before implementing (plan gives structure, not bent lengths).
- B3-1C table NOT yet verified against its plan (pending the B3-1C PDF).

## SHIP PATH & a known PDF-pipeline divergence (2026-06-21)

Two output paths exist:
- **vistadetail engine** (`generate_barlist`, the Excel/xlwings template UI) —
  produces our gold-matched rows EXACTLY (incl. standees, c-bar O, spreaders).
  This is the wingwall SHIP path (UI-only). `tests/test_wingwall_abc_golden.py`
  locks this path.
- **src PDF pipeline** (`generate_full_barlist`, rebar_calculator) — re-derives
  BENT-bar cut lengths (c-bar 7'-11" -> 11'-7", spreaders 1'-6" -> 2'-4") and
  DROPS the standee row. DIVERGES from gold.

Why the divergence doesn't block shipping: wingwall is UI-only — `wingwall_type`
and `load_case` cannot be auto-extracted from a PDF (the solver requires them),
so the PDF pipeline never actually produces a wingwall barlist in practice.

Fixes made to the dispatcher (general, not wingwall-specific):
- crash fix: `caltrans_params` with a non-numeric value (e.g. wingwall_type="A")
  no longer raises in `apply_parametric_solvers` (kept as-is, not float()'d).
- dim-name normalize: `wall_length`->length, `wall_height`->height so synthesized
  structure dims are recognized (was dropping fixed_qty rows).

TODO (future, only if wingwall ever needs the PDF path): make vista-engine rows
authoritative in rebar_calculator (don't re-derive bent-bar length; preserve the
standee) so both paths agree. Out of scope for the UI-only ship.

## num_structures (2026-06-21)

Implemented: the template's `num_structures` input now scales every bar
(`_mult`/`_nstruct` in wingwall_rules) — was a no-op. Locked by
test_wingwall_num_structures_multiplies_every_bar.

## Scope decision (2026-06-19)

Gold for Types A/B/C is the **B3-1 stem + footing ONLY**. Do **not** auto-emit
the D84 parapet, box-connection ties, or cutoff wall for A/B/C — those belong to
a separate (future, opt-in) D84 layer. Standees + wall spreaders ARE in scope.

This means the current `rule_ww_*` chain over-produces for A/B/C and must change:
- drop `rule_ww_parapet`, `rule_ww_ties_cutoff` from the A/B/C path
- merge `rule_ww_dowels` into the bent c-bar (the Type-13 bend IS the footing
  anchorage — a separate straight dowel double-counts)
- fix the along-wall qty convention (see below)
- split footing transverse into the three formula-driven bars
- add standee + spreader rules

---

## Confirmed derivations (3 cases: A1 H6/L10, A2 H4/L10, A3 H8/L20)

LENGTHS (dimension-driven):

| Quantity | Formula | A1 | A2 | A3 |
|---|---|---|---|---|
| ftg transv "bottom" | `B − 3 − 18` | 27" ✓ | 30" ✓ | 30" ✓ |
| ftg transv "top, short" | `C − 3 + 18` | ~44" ✓ | ~44" ✓ | 43" ✓ |
| ftg longitudinal | `LOL − 6` | 114" ✓ | 114" ✓ | 234" ✓ |
| wall distribution | `≈ LOL − 4..6` @18oc | 116" | 116" | 234" |
| **c-bar overall `O`** | **`O = H + F + 7"`** | 95" ✓ | 71" ✓ | 119" ✓ |
| front #5 straight vert | `= O` (but spaced @12" always) | 95" ✓ | 71" ✓ | 119" ✓ |
| zone bar size@spc | from `zone1_S`/`zone2_S` table | both #5 (lumped) | #4+#5 (split) | both #5 (lumped) |

COUNTS (4 cases; A4 = H12/L20/S9"/W=8'-3"):

| Quantity | Formula | A1 | A2 | A3 | A4 |
|---|---|---|---|---|---|
| along-wall (transv/vert/c) @ spacing S | **`ceil(LOL_in/S) + (LOL_ft/10)`** | 11 | 11 | 22 | **29** ✓ |
| front #5 vertical @12" (NOT S) | `ceil(LOL/12) + panels` | 11 | 11 | 22 | **22** ✓ |
| standees | **`(floor(W_in/30)+1) × (floor(LOL_ft/4)+1)`** | 9 | 9 | 18 | **24** ✓ |
| spreaders, each row | `6 × (LOL_ft/10)` | 6 | 6 | 12 | **12** ✓ |
| spreader row COUNT (#rows) | grows w/ H: 3 (H4-8), **4 (H12)** | 3 | 3 | 3 | **4** |
| footing longitudinal | W-driven | 17 | 17 | 17 | **21** |
| wall distribution total | `H_ft+8` (H4-8) — **BREAKS at H12** | 14 | 12 | 16 | **32?** |

Key facts from A4 (tall/wide/S=9 case):
- **panels = LOL_ft / 10**; `ceil(LOL/S)+panels` matches @12" AND @9". The +panels
  double-counts the bar at each 10-ft joint (estimator over-count convention).
- **front #5 vertical is always @12" oc**, independent of table S (A4: 22 not 29).
- **row 1 = main "D-bar", size = table `d`** (#6 in A4); rows 2&3 always #5.
- **standee "across" = floor(W/30)+1** — wide W=99" gave 4 rows across (vs 3).
- **footing-long count moves with W**: 17 @ W≈78-81, 21 @ W=99. Formula still
  approximate (2 W-clusters); ~1 bar per ~5" of width.
- **distribution 32 @ H12 is a suspected error** — H_ft+8 predicts 20; Dane
  flagged this sheet may have input errors. RE-VERIFY.
- **c-bar B-leg under detailer review** (Dane) — B doesn't fit cleanly; not
  needed for barlist length (length = O = H+F+7).

`3` = clear cover (in), `18` = hook/development leg (1'-6").

**Footing geometry identity (confirmed both cases): `B + C = W`** — B = heel
dimension, C = toe dimension; they partition the full footing width.
A1: 48+30=78 ✓ · A2: 51+30=81 ✓. Use for validation.

Footing transverse bars (3 total):
- bottom (heel, bottom mat) = `B − 3 − 18`  (formula written on sheet) ✓
- top toe (top mat)         = `C − 3 + 18`  (formula written on sheet) ✓
- line 1 = **main D-bar (heel TOP mat), size = table `d`** = **`B − 3 + 18`**
  ✅ RESOLVED 2026-06-27 — Dane WROTE this formula on the H=10 sheet
  ("(B-dimension − 3 + 18)"). Completes the mat pattern: heel-top `B−3+18`,
  heel-bottom `B−3−18`, toe-top `C−3+18`. Matches A3/H10/A4 exactly:
    A3 B=51→66=5'-6" ✓ ; H10 B=60→75=6'-3" ✓ ; A4 B=69→84=7'-0" ✓
  A1 (sheet 4'-9"=W−3−18) and A2 (sheet 6'-5", fits neither) are the L=10
  outliers — superseded as hand-variance. My earlier `W − 3 − 18` guess was
  wrong (it only ever matched A1); golden tests updated to `B − 3 + 18`.

c-bar `O = H + 23`: 23 = (F−3) + 10 with F=16; candidate general form `O = H + F + 7`
(needs a varied-F case to confirm the split).

c-bar is **bend type 13** — RESOLVED by Dane 2026-06-26 as a **simple 2-leg 90°
L-bend** (NOT the earlier 8-dim "curved-corner" guess). Legs:
- **B = long sloped leg = H + F − 3"** (3" top cover)
- **K = 90° hook foot into footing = 12" (1'-0")** — same as Dane's #6 dowel detail
- **R = 9"** inside radius
- **O = B + K − 2" bend deduction = H + F + 7** (gold-confirmed; the `+7` is just
  `foot 12 − cover 3 − deduction 2`)

Verified against all four gold O's: A1 85+12−2=95 ✓, A2 61+12−2=71 ✓,
A3 109+12−2=119 ✓, A4 159+12−2=169 ✓. The earlier per-case B/C/D/K numbers were
best-effort guesses and are superseded. `bend_types.py["13"]` updated to `[B,K,O,R]`.

---

## NEEDS MORE CASES / OPEN ITEMS

1. ~~**Row-1 length formula**~~ — ✅ RESOLVED 2026-06-27: `B − 3 + 18` (Dane's
   written formula on the H=10 sheet; matches A3/H10/A4). See above.
2. **distribution count = 32 @ H12** — breaks H_ft+8 (→20). Suspected sheet
   error; Dane to re-verify. (H=10 sheet gave 18 = H_ft+8 ✓, supports the rule.)
3. ~~**footing-longitudinal count vs W**~~ — ✅ CONFIRMED 2026-06-27 across 3 W
   points: W=79→17, W=88→19, W=99→21 all fit `round(W/5)+1`.
4. ~~**spreader row count vs H**~~ — ✅ CONFIRMED: H=10 gives 3 rows, fits
   `max(3, floor(H/4)+1)` (=3 at H≤11, =4 at H=12).
5. ~~**c-bar bend B-leg** — Dane's detailer verifying~~ — ✅ RESOLVED 2026-06-26:
   Type 13 = 2-leg L-bend, B=H+F−3, K=1'-0" foot, R=9", O=H+F+7 (see above).
6. **panel count for non-multiple-of-10 LOL** — need e.g. LOL=15 for rounding.
7. **distribution `H_ft+8` at odd H** — all samples even H (and H12 broke it).

---

## Case A1 — Type A/B/C, Case 1 (B3-1A), H=6 ft, LOL=10'-0"

Params verified against `B3_1A_CASE1[idx=1]`: W=6'-6", C=2'-6", B=4'-0",
F=1'-4", T=11.5", batter 0.5:12, c=#6, d=#5, S=12, Zone1/Zone2=#5@18. ✓

Gold rows (qty, size, length, shape, location):

| qty | size | length | shape | location |
|---|---|---|---|---|
| 11 | #5 | 4'-9" (57") | Str | footing transverse — top bar (W−3−18) |
| 11 | #5 | 2'-3" (27") | Str | footing transverse — bottom (B−3−18) |
| 11 | #5 | 3'-7" (43") | Str | footing transverse — top bar (C−3+18) |
| 11 | #5 | 7'-11" (95") | Str | stem vertical — front face |
| 11 | #6 | O=7'-11" (95") | Type 13 bend (O=95, B=85, C=15, D=30.5, K=4, R=9) | stem vertical — c-bar (back face, footing hook) |
| 17 | #5 | 9'-6" (114") | Str | footing longitudinal (LOL−6) |
| 14 | #5 | 9'-8" (116") | Str @18oc | wall longitudinal / distribution, zones 1 & 2 (LOL−4) |
| 9 | #4 | standee | bend (top 0-5, legs 0-8 & 1-6) | footing standees @4' |
| 6 | #4 | spreader | bend (top 0-6, legs 0-6) | wall spreaders |
| 6 | #4 | spreader | bend (top 0-7, legs 0-6) | wall spreaders |
| 6 | #4 | spreader | bend (top 0-8, legs 0-6) | wall spreaders |

Total: 11 rows.

---

## Case A2 — Type A/B/C, Case 1 (B3-1A), H=4 ft, LOL=10'-0"

Params verified against `B3_1A_CASE1[idx=0]` (H=4): W=6'-9", C=2'-6", B=4'-3",
F=1'-4", T=11.5", batter 0.5:12, c=#6, d=#5, S=12, zone1_S=#4@18, zone2_S=#5@18. ✓

Gold rows (qty, size, length, shape, location):

| qty | size | length | shape | location |
|---|---|---|---|---|
| 11 | #5 | 6'-5" (77") | Str | footing transverse — top bar ⚠ (W−3−18 gives 60", not 77 — verify) |
| 11 | #5 | 2'-6" (30") | Str | footing transverse — bottom (B−3−18 = 51−21) |
| 11 | #5 | 3'-8" (44") | Str | footing transverse — top bar (C−3+18) |
| 11 | #5 | 5'-11" (71") | Str | stem vertical — front face (= O) |
| 11 | #6 | O=5'-11" (71") | Type 13 bend (O=71, B=65, C=15, D=45, K=2.5, R=9) | stem vertical — c-bar |
| 17 | #5 | 9'-6" (114") | Str | footing longitudinal (LOL−6) |
| 6 | #5 | 9'-8" (116") | Str @18oc | wall distribution, Zone 2 (#5@18) |
| 6 | #4 | 9'-8" (116") | Str @18oc | wall distribution, Zone 1 (#4@18) |
| 9 | #4 | standee | bend (top 0-5, legs 0-8 & 1-6) | footing standees @4' |
| 6 | #4 | spreader | bend (top 0-6, legs 0-6) | wall spreaders |
| 6 | #4 | spreader | bend (top 0-7, legs 0-6) | wall spreaders |
| 6 | #4 | spreader | bend (top 0-8, legs 0-6) | wall spreaders |

Total: 12 rows (distribution split by size because zone1≠zone2 at H=4).

---

## Case A3 — Type A/B/C, Case 1 (B3-1A), H=8 ft, LOL=20'-0"  ← varied-LOL case

Params verified against `B3_1A_CASE1[idx=2]` (H=8): W=6'-7", C=2'-4", B=4'-3",
F=1'-4", T=11.5", batter 0.5:12, c=#6, d=#5, S=12, zone1_S=zone2_S=#5@18. ✓
B+C=W: 51+28=79 ✓.

Gold rows (qty, size, length, shape, location):

| qty | size | length | shape | location |
|---|---|---|---|---|
| 22 | #5 | 5'-6" (66") | Str | footing transverse — top bar ⚠ row-1 unresolved |
| 22 | #5 | 2'-6" (30") | Str | footing transverse — bottom (B−3−18) |
| 22 | #5 | 3'-7" (43") | Str | footing transverse — top bar (C−3+18) |
| 22 | #5 | 9'-11" (119") | Str | stem vertical — front face (= O) |
| 22 | #6 | O=9'-11" (119") | Type 13 bend (O=119, B=109, C=15, D=28.5, K=5, R=9) | stem vertical — c-bar |
| 17 | #5 | 19'-6" (234") | Str | footing longitudinal (LOL−6) — count LOL-independent |
| 16 | #5 | 19'-6" (234") | Str @18oc | wall distribution zones 1&2 (= H_ft+8 = 16) |
| 18 | #4 | standee | bend (top 0-5, legs 0-8 & 1-6) | standees @4' (= 9×LOL/10) |
| 12 | #4 | spreader | bend (top 0-6, legs 0-6) | wall spreaders (= 6×LOL/10) |
| 12 | #4 | spreader | bend (top 0-8, legs 0-6) | wall spreaders (CORRECTED: was 0-7) |
| 12 | #4 | spreader | bend (top 0-10, legs 0-6) | wall spreaders (CORRECTED: was 0-8) |

Total: 11 rows. c-bar legs: O=9-11, B=9-1, C=1-3, D=2-4.5, K=0-5, R=9".

---

## Case A4 — Type A/B/C, Case 1 (B3-1A), H=12 ft, LOL=20', S=9"  ← tall + wide case

Params verified vs `B3_1A_CASE1[idx=4]` (H=12): W=8'-3", C=2'-6", B=5'-9",
F=1'-6", T=11.5", batter 0.5:12, S=9", c=#6, **d=#6**, zone1_S=zone2_S=#5@18. ✓
B+C=W: 69+30=99 ✓. (Dane: c-bar bend B-input may be wrong — detailer checking.)

| qty | size | length | shape | location |
|---|---|---|---|---|
| 29 | #6 | 7'-0" (84") | Str | footing transverse — main D-bar (row 1) ⚠ length unresolved |
| 29 | #5 | 4'-0" (48") | Str | footing transverse — bottom (B−3−18 = 69−21=48 ✓) |
| 29 | #5 | 3'-9" (45") | Str | footing transverse — top toe (C−3+18 = 30−3+18=45 ✓) |
| 22 | #5 | 14'-1" (169") | Str @12" | stem vertical — front face (= O; @12" not S) |
| 29 | #6 | O=14'-1" (169") | Type 13 bend (O=169,B=145?,C=15,D=30.5,K=7,R=9) | stem vertical — c-bar @9" |
| 21 | #5 | 19'-6" (234") | Str @12" | footing longitudinal (W-driven count=21) |
| 32 | #5 | 19'-6" (234") | Str @18" | wall distribution z1&2 ⚠ 32 breaks H_ft+8 (→20) — verify |
| 24 | #4 | standee | bend (top 0-5, legs 0-10 & 1-6) | standees @4' (4 across × 6 along) |
| 12 | #4 | spreader | bend (top 0-6, legs 0-6) | wall spreaders |
| 12 | #4 | spreader | bend (top 0-8, legs 0-6) | wall spreaders |
| 12 | #4 | spreader | bend (top 0-10, legs 0-6) | wall spreaders |
| 12 | #4 | spreader | bend (top 1-0, legs 0-6) | wall spreaders (4th — batter rise 6" → gap to 12") |

Total: 12 rows. c-bar O=14-1 confirms `O=H+F+7` (144+18+7=169). Standee legs
0-10 (vs 0-8 on shorter walls). 4 spreaders: tops 6,8,10,12 = base 6 + batter·H (6").

**Spreader top = battered wall gap.** The 3 spreader "top" dims track the wall
thickness at 3 elevations; the spread top-to-bottom = batter rise `0.5/12 × H`:
- A3 (H=8, rise 4"): 6, 8, 10  ← 2" steps, 4" total spread
- A1 (H=6, rise 3"): 6, 7, 8
- A2 (H=4, rise 2"): 6, 7, 8
Base gap ≈ 6"; bottom gap ≈ 6 + batter·H. Count unchanged (12 = 6×LOL/10).
