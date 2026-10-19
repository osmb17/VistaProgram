# Existing Rebar Topology Knowledge — Inventory

Status: inventory only. No architecture proposed. No code, schema, prompt, benchmark, production, or RebarGenerator changes were made.
Date: 2026-09-30
Scope: `VistaProgram/vistadetail/engine/` (vendored deterministic engine), plus only the VistaProgram modules needed to see how that knowledge is exposed: `src/vista_engine_adapter.py`, `src/parametric_dispatcher.py`, `src/parametric_plans.py`, `src/rebar_calculator.py` (normalization path only), `src/schema.py` (`BarRecord`), `src/param_solver_bridge.py`.

Question answered: what does the deterministic code already know about the **physical shape and arrangement** of reinforcement (topology), as opposed to quantities?

---

## 0. How to read this document

### 0.1 Legend used in every concept section

| Field | Meaning |
|---|---|
| **Families** | Templates (`TEMPLATE_REGISTRY` display names) whose rules emit this concept |
| **Rules** | `rule_*` functions that compute it |
| **Inputs** | What the rule needs (template `InputField`s + standard-plan table lookups) |
| **Geometry** | What bar geometry results |
| **Legs** | `Explicit` = legs stored in `BarRow.leg_*`; `Collapsed` = legs/hooks folded into `length_in` only |
| **BarRow** | Whether the topology survives inside the engine's own `BarRow` output |
| **VistaProgram** | Whether it reaches VistaProgram via `VistaTemplateSolver` (`src/vista_engine_adapter.py`) |
| **Lost** | What is discarded on the way to the dispatcher callout dict / `rebar_calculator` bar dict / `BarRecord` |

### 0.2 Which engine families reach VistaProgram at all

`VistaTemplateSolver` registers **9** plan codes (`_register_all()`):

| Plan code | Engine template | Shapes it can emit |
|---|---|---|
| `VISTA_COLLAR` | Concrete Pipe Collar | Str |
| `VISTA_EQUIPMENT_PAD` | Equipment Pad (keyword "switchboard pad" also routes here, so the Switchboard template's top mat + dowels are unreachable) | Str |
| `VISTA_SLAB_ON_GRADE` | Slab on Grade | Str |
| `VISTA_FLAT_SLAB` | Flat Slab | Str |
| `VISTA_SEATWALL` | Seatwall | Str |
| `VISTA_CONCRETE_HEADER` | Concrete Header | Str |
| `VISTA_PIPE_ENCASEMENT` | Pipe Encasement | Rect/T1 hoop, Str |
| `VISTA_WINGWALL` | Wingwall (A–E) | Str, L13/Type 13, S/Type 27, U/Type 2, T9, Rect, L/Type 1 |
| `VISTA_RECT_VAULT` | Catch Basin (Draft) | U/Type 2, L/Type 2 |

**Not reachable through `VistaTemplateSolver`:** G2 Inlet / G2 Expanded / G2 Top / G2 Expanded Top, G1/G3/G4/G5/G6, Straight Headwall, L Headwall, Junction Structure, Box Culvert, Double Box Culvert, Retaining Wall, Caltrans Retaining Wall, Sound Wall, Drilled Shaft Cage, Dual Slab, Fuel Foundation, Spread Footing, Switchboard Pad.
(Headwall D89A/D89B, G2 inlet, and cage have *parallel native solvers* in `src/caltrans_headwall.py`, `src/caltrans_d89b_headwall.py`, `src/caltrans_g2_inlet.py`, `src/caltrans_cage.py`. Those duplicate some engine knowledge independently; they are out of scope here except where noted.)

**Registered but used by no template** (knowledge exists, never runs): `rule_bc_hoops`, `rule_bc_haunch_bars`, `rule_bc_notch_bars`, `rule_horizontal_bars_EF`, `rule_vertical_bars_EF`, `rule_corner_L_bars`, `rule_inlet_top_long_bars`, `rule_inlet_top_short_bars`, `rule_g2_inlet_geometry`, plus three validators.

### 0.3 The conversion chain (where topology can be lost)

```
rule_* → BarRow (engine)                       [vistadetail/engine/schema.py]
  → generate_barlist post-processing           [engine/calculator.py]
      _merge_identical, _apply_numeric_marks, _apply_refs, _validate_bend_dims
  → _bar_row_to_callout → dispatcher callout   [src/vista_engine_adapter.py]
  → rebar_calculator fixed_qty path → bar dict [src/rebar_calculator.py]
      _normalize_bar_row, _infer_shape_and_bend_type, _infer_bend_chart_type
  → BarRecord                                  [src/schema.py]
```

### 0.4 Evidence: local deterministic trace (2026-09-30, no API calls)

Engine → adapter → dispatcher → `generate_full_barlist` was run locally for three registered templates. Quantities survived; topology did not.

| Case | Engine row | Final VistaProgram row |
|---|---|---|
| Wingwall A, H=6', LOL=10' | 11 rows | **10 rows** — the Type 27 standee row (`401`, `S`/27) is absent |
| Wingwall spreader | `U`/2, A=6 B=6 G=6, length 1'-6" | `u_bar`, length 1'-6", **cut_length_final 2'-4"** (legs re-added, deduction re-applied) |
| Wingwall c-bar | `L13`/13, B=85 C=15 K=4 O=95 R=9, length 7'-11" | `right_angle`, bend chart **0**, only B=7'-11" survives; C/K/O/R gone |
| Wingwall front-face vertical | `Str` | `right_angle` (text heuristic "stem vertical"), bend chart 0 |
| Pipe encasement hoop | `Rect`/T1, A=32 B=26, length 9'-4" | `right_angle`, bend chart 1, **cut_length_final 11'-11"** (A treated as a hook leg) |
| Catch basin floor mat | `U`/2, A=24 B=84 G=24, length 11'-0" | `u_bar`, **cut_length_final 14'-6"** |
| Catch basin wall vertical | `L`/2, A=18 B=57, length 6'-3" | `right_angle`, **cut_length_final 7'-6"** |

Root cause (read from code): the adapter writes the engine's **total stock length** into `dim_b` and the legs into `dim_a`/`dim_g`; `rebar_calculator` treats `dim_b` as the *body* and `dim_a`/`dim_g` as *hooks*, then sums and deducts again. The standee drop appears to come from `_apply_support_height_rule` (re-derives standee length from structure thickness, which the parametric path does not always supply); root cause not fully traced.

---

## 1. The shared representational substrate (what every concept is expressed in)

### 1.1 `BarRow` (engine/schema.py)
- Identity: `mark`, `size`, `qty`, `length_in` (always the fabrication stock/cut length, already net of bend deductions in most rules).
- Topology: `shape` (free string token), `bend_type` (Caltrans/CRSI number or shop designation), legs `leg_a/b/c/d/e/f/g/j/k/o/r_in`.
- Provenance: `notes` (free text — carries face, mat, spacing, direction, zone), `ref`, `source_rule`, `review_flag`.
- **No** `leg_h_in` (H is documented as "notes only"). **No** structured fields for face, layer/mat, orientation, host member, spacing, zone, position, or relationship to other bars.
- `to_row()` / `barlist_to_rows()` export only A, B, C, D, G, J, K, O (E, F, R dropped from the Excel/CSV row).

### 1.2 Bend chart catalog (engine/bend_types.py) — gold reference from Dane Rios
- `BEND_TYPE_DIMS`: legal dimension letters for numbered types 1–14, 16–33 (minus 15, 28) and shop designations S1–S12, T1–T15, SP1. Includes descriptive geometry (U, C, hoops, hairpins, standees, stepped/offset bars, rings with lap, diamond hoop, spiral with pitch/turn counts, 3D isometric standee types 25/26).
- Chart rules captured in comments: out-to-out except A/G on 180°/135° hooks; R to inside of bar; Type 33 no deduction at slope; variable-angle deduction types; S/T types only #3–#8.
- `validate_bar_row_dims()` + `calculator._validate_bend_dims()`: a deterministic **bend-dimension gate** that flags any populated leg column not legal for the declared bend type. Unknown/blank types are skipped (so `S6`, `Rect`, `Rng` rows with blank `bend_type` are never gated).
- Known collision documented in code: Caltrans **Type 14** (trapezoid) vs Vista shop **T14** (notched stepped hoop).

### 1.3 Hook / deduction / bar tables (engine/hooks.py)
- `BEND_REDUCTION`: Vista shop "Reductions at Bends" by `shape_1` (1×90°), `shape_2` (2×90°), `shape_3`, `shape_4` (closed hoop), `per_90`, `truss`.
- ACI hook extensions: `HOOK_90_ADD_IN`, `HOOK_180_ADD_IN`, `HOOK_SEISMIC_ADD_IN` (135°).
- CRSI fabrication end hooks `CRSI_HOOK_AG_90/180` (A/G extension, used for box-culvert J-hook legs).
- `min_bend_diameter()` (ACI Table 25.3.1, stirrup vs other), `development_length_tension()` (ACI 25.5.2.1a), bar diameter/area/weight.

### 1.4 Shape tokens actually emitted by rules

| `shape` | `bend_type` values seen | Meaning in practice |
|---|---|---|
| `Str` | "" | straight |
| `L` | "", "1", "2", "16" | one-bend bar; bend type inconsistent across families |
| `U` | "", "2" | two 90° bends (U-bar, spreader, corner-return horizontal, mat U) |
| `C` | "1" (J-hook a-bar), "11" (hairpin C-bar) | two different physical shapes share `C` |
| `Hook` | "1" (hooked e-bar), "" (5-segment chair) | two different physical shapes share `Hook` |
| `L13` | "13" | Type 13 battered-stem L with hook foot |
| `S` | "27" | Type 27 S-standee |
| `T9` | "T9" | support pin |
| `S6` | "" | open-top stirrup hoop at grate |
| `T14` | "" | notched stepped hoop |
| `Rect` | "", "T1" | closed rectangular hoop |
| `Rng` | "", "T3" | circular hoop with lap |
| `Spiral` | "" | pile spiral (W8 wire) |

After `generate_barlist`, `_apply_numeric_marks` **overwrites every rule mark**: straight bars get `""`, bent bars get size-series numbers (401, 402, 501…). Semantic family marks (`A1`, `CB`, `WV2`, `D`, `HP2`…) survive only in `source_rule` and `notes`.

---

## 2. Concepts — bar shapes

### 2.1 Straight bar
- **Families:** every template.
- **Rules:** e.g. `rule_bc_e_bars`, `rule_bc_h_bars`, `rule_hw_long_wall`, `rule_slab_long_bars`, `rule_pad_bottom_long`, `rule_collar_*`, `rule_ww_abc_distribution`, `rule_sw_wall_verticals`, `rule_cage_verticals`.
- **Inputs:** span dimension + cover (or table T/H/S/B values); spacing and perpendicular extent for count.
- **Geometry:** length = extent − 2×cover (typ. 1.5", 2", 3"), or extent + extension (e.g. box H1 `L − 6 + 27×n_notch` for 2'-0" D84 extension into wingwalls; wingwall front vertical `H + F + 7`).
- **Legs:** none. **But several "straight" rows are really hooked bars with the hook collapsed into length** (see 2.5).
- **BarRow:** preserved (`shape="Str"`).
- **VistaProgram:** yes for registered families (`shape_type="straight"`, `dim_b = length`). Mark is blank after numbering.
- **Lost:** calculator may reclassify as `right_angle` from text (observed: "stem vertical", "footing longitudinal"); direction/face/mat live only in lowercased `location` text.

### 2.2 L-bar / right-angle (single 90° bend)
- **Families:** G2 family (V1/V2 verticals, RA1 outside right-angle), G1/G3–G6 (V1/V2), Retaining Wall (SW2 stem verts, TW1 toe, HW1 heel), L Headwall (LI footing longitudinal turning the plan corner, CN1/CN2 corner bars, DG diagonals), Box Culvert (HC1 haunch, unused), Junction (right-angle bars at D≥5' openings), Wingwall E (WCL cutoff), Catch Basin (wall verticals with foot).
- **Rules:** `rule_g2_verticals`, `rule_g2exp_verticals`, `rule_g2top_verticals`, `rule_g2_right_angle`, `_gt_vert_bars`, `rule_stem_vert`, `rule_toe_bars`, `rule_heel_bars`, `rule_lhw_long_invert`, `rule_lhw_corners`, `rule_lhw_diags`, `rule_bc_haunch_bars`, `rule_junc_right_angle_bars`, `rule_ww_type_e`, `rule_cb_wall_verticals`.
- **Inputs:** member height/length, cover, tail/foot length (constants: 12" slab tail, 1'-0" tail, `hook_add("std_90")`, 18" foot, `gut_dim×1.5` for RA1, `L1−3`/`L2−3` for L-plan).
- **Geometry:** body + one leg, length = A + B − `bend_reduce("shape_1")` in most; some rules sum without deduction (G2 RA1, L-headwall LI/CN, junction right-angles).
- **Legs:** Explicit (A, B). **Slot convention is inconsistent:** G2/catch-basin put the *tail* in A and the *body* in B; G-type, retaining wall, L-headwall DG put the *body* in A and the tail in B.
- **BarRow:** preserved, but `bend_type` is "", "1", "2" or "16" depending on family (catch basin uses "2" per the VistaProgram "2 for all 90° bends" convention; L-headwall uses "1").
- **VistaProgram:** yes for Catch Basin verticals and Wingwall E cutoff (`shape_type="l_bar"`).
- **Lost:** leg_b replaced by total length in `dim_b`; calculator re-adds A as a hook → overstated cut length (observed 6'-3" → 7'-6"). Which end is the tail (top vs bottom, into slab vs into wall) is not represented anywhere; L-headwall DG diagonal's 45° orientation is text only.

### 2.3 U-bar (Type 2, two 90° bends)
- **Families:** Box Culvert (B1 wall b-bars, WS1 spreaders, G1 notch bars), Double Box (DB1 outer, DB2 center wall), Junction (JA1U/JA2U slab a-bars with 12" tails, JB1 wall b-bars lapping both slabs, JSP spreaders), Straight/L Headwall (WS spreaders), Caltrans RW (CW9 shear key), Retaining Wall (KW1 shear key), G2 family (H1–H4 horizontals with 1'-0" hooks EE, A1/B1 bars over the grate gut with 8" tails), G-type (W1/W2 horizontals, G3 EW), Wingwall A/B/C (WSP1..n spreaders), Catch Basin (floor mat T&B U-bars, wall horizontals with corner returns).
- **Rules:** `rule_bc_b_bars`, `rule_bc_well_spreaders`, `rule_bc_notch_bars`, `rule_dbc_b_bars`, `rule_junc_a_bars`, `rule_junc_b_bars`, `rule_junc_spreaders`, `rule_hw_spreaders`, `rule_lhw_ws_bars`, `rule_ct_rw_shear_key`, `rule_shear_key`, `rule_g2_horizontals`, `rule_g2_ab_bars`, `rule_g2exp_ab_bars`, `_gt_wall_bars`, `rule_g3_wall_bars`, `rule_ww_abc_spreaders`, `rule_cb_floor_mat_*`, `rule_cb_wall_horizontals`.
- **Inputs:** gut = member dimension (e.g. `T1+H+T3−6`, `S+2T2−6`, `T−5`), legs from table (`B`, `Bm` in D80/D81/D91B) or constants (6", 8", 12", 1'-0"), return length inputs (catch basin `mat_hook_return_in`, `wall_horiz_return_in`).
- **Geometry:** A + B + G (− `shape_2` deduction in most rules; G2 horizontals, wingwall spreaders and catch basin sum without deduction).
- **Legs:** Explicit. **Slot convention inconsistent:** legs in A/G (box culvert, double box, junction, headwall, wingwall, catch basin, CT RW) vs A/C (G2, G-type, retaining wall KW1) vs A only (box culvert G1: `leg_a=legs, leg_b=body`, no G).
- **BarRow:** preserved; `bend_type` "2" or "" by family.
- **VistaProgram:** yes for Wingwall spreaders and Catch Basin (`shape_type="bent_type_2"`).
- **Lost:** body length (leg_b) overwritten by total; legs double-counted (observed 1'-6" → 2'-4", 11'-0" → 14'-6"); A/C-slot families would lose the second leg entirely (`dim_c` is ignored for U-bars by the calculator). What the legs *do* physically (lap into slab, wrap a corner, return along the adjacent wall, straddle a wall) is text only.

### 2.4 C-bar / J-hook / hairpin
Two physically different bars share `shape="C"`:
1. **Box-culvert a-bar (Type 1 with J tail):** straight flat B across the slab + CRSI 180° hook A + J tail (6"); single box = one hook, double box = hooks both ends (A and G). Rules `rule_bc_a_bars`, `rule_dbc_a_bars`. Inputs: span, height, cover → D80/D81 table (`a_s`, `a_sp`, `T2`). Legs explicit (A, B, J, [G]).
2. **Headwall C-bar hairpin (Type 11):** D = body up the wall (`ceil((H+9)/2)×2`), B = T+3 inner leg, C = 1'-3" footing leg; R = 9" constant in code but **not stored** (`leg_r_in` unset). Rules `rule_hw_c_bars`, `rule_lhw_cb_bars`. Inputs: wall height, loading case, pipe presence → D89A/D89B table.
- **BarRow:** preserved (legs explicit).
- **VistaProgram:** **no** — neither Box Culvert nor Headwall is registered in the adapter (headwall reaches VistaProgram only through the separate native `caltrans_headwall.py`, which emits `shape_type="c_bar"`, a value not in `BarRecord`'s documented list).
- **Lost (if it were routed):** `_SHAPE_MAP` has no `C` → `straight`; D, J, R have no callout field.

### 2.5 Hooks and tails
Hooks are handled four different ways:
- **Explicit hook leg:** box-culvert J + CRSI A/G; G2 horizontals "1'-0" hook EE"; G-type 1'-0" hooks; G2 A/B 8" U-tails; CT RW CW10 e-bar (`shape="Hook"`, Type 1, `leg_a=body`, `leg_g=hook_add("std_90","#6")`); retaining-wall stem/toe/heel `hook_add("std_90","#5")` as the L leg.
- **Collapsed into straight length:** wingwall footing transverse `B−3+18` (top bar hooks up), `B−3−18` (bottom heel), `C−3+18` (toe) all emitted as `Str`; CT RW CW4/CW4T/D likewise (`+18"` hook); front-face verticals `H+F+7` (7" footing anchorage) as `Str`; headwall no-pipe VW `H+F+7` ("7" = hook") as `Str`; cage verticals `+6" embed`.
- **Hook tables available but unused for topology:** `HOOK_180_ADD_IN`, `HOOK_SEISMIC_ADD_IN` (135°).
- **Field-bent hook:** G2 V1 "top 10" field-bent for hoops" — ordered as an L with the field bend not represented (notes only).
- **VistaProgram:** partially (explicit hook legs on registered families arrive as `dim_a`/`dim_g`, then are double-counted). Collapsed hooks arrive as plain straight lengths — the fact that the bar is hooked, and which direction, is gone before the engine returns.
- **Lost:** hook angle (90/135/180) is never a field; J/K/O/R never cross the adapter; `hook_left/right` on the bar dict are populated from the leg values, not from real hook semantics.

### 2.6 Bend types and shop shape designations
- **Knowledge owned:** the full Vista/Dane bend chart (1.2) with dimension legality, descriptions, and gate; `BEND_REDUCTION` by bend count; Type 13, 16, 27, T1, T3, T9, T14, S6 actually emitted by rules.
- **Inconsistencies inside the engine:**
  - `S6` and `T14` rows carry `bend_type=""` (shape token only), so the gate never validates them.
  - `T14` legs are **display-shifted**: `leg_a=4` holds chart B, `leg_b` holds chart C, `leg_c=8` holds chart D, `leg_d` holds chart E; chart F=6" lives in notes, although `leg_e_in`/`leg_f_in` columns now exist.
  - Type 27 standee: headwall/L-headwall populate B, C, D; wingwall populates D (top), C (leg), B (foot) — same type, different slot meaning for B.
  - Box-culvert haunch `L`/16 stores only A, B (a 1-bend bar tagged with a 7-dimension stepped type).
- **VistaProgram:** only `bend_chart_type = bend_type` is copied, then **overwritten** by `_infer_bend_chart_type()` from `shape_type`/text (observed: 13 → 0, T1 → 1). `BarRecord.bend_chart_type` documents only "0","2","stirrup_per_90","truss".

### 2.7 Rectangular hoops / closed ties / stirrups
- **Families & rules:**
  - Pipe Encasement E1 — `rule_encasement_hoops`: `Rect`, `bend_type="T1"`, A = W−4, B = H−4, length = 2A+2B − `shape_4`.
  - G-type HP — `_gt_hoops`: `Rect`, A = w_bar, B = t, length = 2(w+t) − `shape_4`.
  - G2 HP1 — `rule_g2_hoops`/`rule_g2exp_hoops`: `S6` open-top stirrup hoop around the grate gut: A=G=5.5" hook tails, B=D=gut, C=6.5", length = 2×gut + 17.5 − `shape_4`.
  - G2 Expanded HP2 — T14 notched stepped hoop wrapping the expansion notch: fixed 4/8/6/5" legs + variable notch depth; 6 bends × `per_90`.
  - Box Culvert HP1 (unused) — full barrel perimeter `2(S+2T2+H+T1+T3)` − `shape_4`.
  - Wingwall D WDO / E WEO — `Rect`, length = 2(A+B) **without deduction**; D's 12" depth is an assumption (flagged).
- **Inputs:** member cross-section dims and cover; grate type (`gut_dim = X_in + T − (grate_ded + 5)`); notch dim.
- **Legs:** Explicit (2 of 4 sides for `Rect`; all 5 for S6).
- **BarRow:** preserved as token + legs; closure/hook style (T1 vs S6 open-top vs 135° seismic) only via token.
- **VistaProgram:** yes for Encasement E1 and Wingwall D/E hoops.
- **Lost:** `_SHAPE_MAP` maps `Rect` → `straight`; calculator then sees A as a hook → `right_angle`, bend chart 1, length 9'-4" → 11'-11" (observed). Rows whose notes contain "hoop" (wingwall "#4 hoops @9") instead enter the calculator's hoop branch, which **re-computes the perimeter from structure width/length**, discarding the engine's hoop. `BarRecord` has `shape_type="rectangular_hoop"` but no fields for hoop width/height (only `hoop_od_in`, `lap_length_in`).

### 2.8 Circular hoops / rings
- **Families & rules:** Headwall/L-Headwall PH pipe hoops (`rule_hw_pipe_hoops`: `Rng`, `T3`, O = D+6, K = 36" lap, 2 per pipe = one per face); Junction JMH manhole hoops (OD 42"), JPH side-pipe hoops, JDPH D1/D2 opening hoops (`Rng`, O, K, no bend type); Drilled Shaft Cage H1/H2 (`Rng`, OD = hole − 6", length = π·OD + 36", **no legs stored**).
- **Inputs:** pipe/manhole/hole diameter, cover, lap constant.
- **Legs:** Explicit O/K for pipe/junction hoops; **collapsed** for cage rings (OD only derivable from length).
- **BarRow:** preserved token; OD preserved only where `leg_o_in` is set.
- **VistaProgram:** **no** engine family that emits `Rng` is registered. (Headwall/cage hoops reach VistaProgram through native solvers that emit `shape_type="circular_hoop"`, `hoop_od_in`, `lap_length_in`.)
- **Lost (if routed):** `Rng` → `straight`; O/K not mapped to `hoop_od_in`/`lap_length_in`, although `BarRecord` has those fields.

### 2.9 Spirals
- **Family/rule:** Sound Wall pile cap `rule_sw_pile_cage` PS1 (`shape="Spiral"`, size W8, one per pile).
- **Geometry:** turns from **averaged** 4" pitch over pile length × circumference; the plan's real pitch zones (2"/3"/6") are in notes only.
- **Legs:** collapsed. Bend chart `SP1` (height/OD/pitch/turn counts) exists but is not used.
- **VistaProgram:** no. (Calculator has an `SPI` path from text "spiral".)

### 2.10 Standees, chairs, support bars
- **Type 27 S-standee:** Headwall ST (`rule_hw_standees`: pipe case B=F=18", C=E=F−7.5", D=5", **replaced by a dobie block when C<5"** → no bar), L-Headwall ST, Wingwall A/B/C WST (`rule_ww_abc_standees`: grid ⌊W/30⌋+1 × ⌊LOL/4⌋+1, leg = F−8, top 5", feet 18").
- **5-segment chair (`Hook`):** Junction JST (top 6", sides 12", splayed feet 18", `shape_4`), custom mode only, qty from input.
- **T9 support pins:** Wingwall B/C WSS1/WSS2 and CT RW CW6S (`B = F − 6`, A=G=5", "hooked around the transverse bars", @2×S, rows per toe/heel from table; #5 size assumed/flagged).
- **Catch basin:** standees/spreaders/drain supports deliberately **not generated** (`rule_cb_shop_extras_stub`, DANE_QUESTIONS A7–A10).
- **Inputs:** footing/slab thickness, footing width, wall length, table rows.
- **Legs:** explicit.
- **BarRow:** preserved.
- **VistaProgram:** Wingwall WST and T9 pins via adapter.
- **Lost:** `S` and `T9` → `straight`; calculator's standee support-height rule re-derives length from structure thickness and the wingwall standee row was **dropped** in the trace; which mat a standee supports and that pins hook around other bars is not representable.

### 2.11 Spreaders
- Headwall/L-headwall WS (A=G=6", B = T−5), Box Culvert WS1 (8" gut, 6" tails @≈7"), Wingwall WSP1..n (one row per elevation, gap growing 1"/2" per row, qty 6 per 10-ft panel), Junction JSP (custom mode).
- Physical role (hold two wall faces apart at a set gap) is encoded only by name/notes; the gap = wall thickness − covers − bar diameters is computed in rules.
- VistaProgram: wingwall spreaders arrive as `bent_type_2` with double-counted legs.

---

## 3. Concepts — arrangement

### 3.1 Mats: top/bottom, single/double, each way
- **Families:** Flat Slab (single mat EW), Slab on Grade (single mat; edge bars disabled), Equipment Pad (bottom mat; **top mat hard-disabled** `if not bool(0.0)`), Switchboard Pad (bottom + top + dowel grid), Fuel Foundation (top + bottom), Dual Slab (two independent slabs), Collar (#4@9 both ways), Spread Footing (bottom transverse + longitudinal), G2/G-type bottom mats (@5 / @12 EW), Catch Basin floor (T&B U-bars EW), Headwall (TF bottom transverse + D1 top invert transverse + LI longitudinal), Wingwall/CT RW footing (heel top D-bar, heel bottom, toe top, longitudinals "across both mats", "#5 Tot 4 at stem").
- **Rules:** `rule_slab_*`, `rule_sog_*`, `rule_pad_*`, `rule_swbd_*`, `rule_fuel_*`, `rule_dual_slab_*`, `rule_collar_*`, `rule_bottom_*`, `rule_g2_bottom_mat`, `_gt_bottom_mat`, `rule_cb_floor_mat_*`, `rule_hw_trans_footing`, `rule_hw_d_bars`, `rule_hw_long_invert`, `rule_ww_abc_footing_*`, `rule_ct_rw_toe_heel`.
- **Inputs:** plan L × W, thickness, cover, spacing (mostly constants per family), table B/C/W/F.
- **Geometry:** two orthogonal straight (or U) bar sets per layer; count = floor(perp/sp) [+1 in some], length = span − 2c.
- **Legs:** straight (or explicit for U-mats).
- **BarRow:** each direction × layer is a separate row, but **layer (top/bottom) and direction are only in `notes`/mark prefix**; "T&B" rows merge both layers into one qty.
- **VistaProgram:** slab/pad/SOG/collar/catch-basin mats yes, as independent straight/U rows.
- **Lost:** no mat object, no layer field, no pairing of the two directions; heel/toe/stem partition of a footing mat is text.

### 3.2 Faces: inside / outside / each face / front / back
- Encoded in: counts (`× 2 faces`, `× 4 faces`), notes ("EF", "back face", "front face", "inside-face 'e' bars", "outside-face 'k' bars", "T&B"), and separate rows for different faces (wingwall WV1 front vs WV2 back family; L-headwall AVB/AVF; CT RW CW1 back vs CW1F front; Type E outside `k`/verticals vs inside `e`/`n`/`m`).
- Headwall family distinguishes FF straight verts from BF C-bars (Type 11) — face ↔ shape linkage is real knowledge.
- **BarRow / VistaProgram:** face is **not a field**; survives only as lowercased `location` text. EF rows carry a doubled qty with no per-face split.

### 3.3 Wall reinforcement (vertical + horizontal curtains)
- **Families:** all wall-bearing templates (headwalls, box/double box/junction walls, G2/G-type inlet walls, retaining walls, wingwalls, sound wall, catch basin, seatwall/header as beams).
- **Knowledge owned:**
  - vertical/horizontal curtains per face, with face-specific shape (FF straight vs BF C-bar/Type 13);
  - **height zones**: G2 horizontals top 2 ft @4" #6 vs below @5" #5; wingwall/CT RW Zone 1 / Zone 2 distribution by size; cage confinement zone;
  - **splice tiers** up the stem: c to h2, short-c to h1, b lapping c at h2 to h3, a lapping at h3 to top, 35db/45db by case height, "no splice within H/4 of footing";
  - grate-side wall verticals shortened by T (G2 V2);
  - wall-to-slab anchorage by U legs (box/junction b-bars lap `B` into both slabs).
- **Legs:** mixed (see shapes).
- **BarRow:** zone/tier identity is only the row + notes; tier elevations (h1/h2/h3) are in notes.
- **VistaProgram:** wingwall/catch-basin walls yes; others no.

### 3.4 Slab / roof / invert reinforcement of closed boxes
- Box Culvert: A1 invert / A2 roof C-bars (inside face, J tails), F1 roof transverse straight, I1 invert longitudinal, RL1 roof longitudinal, H1 wall longitudinals on 4 faces; Double Box: a-bars spanning **both barrels** (`2S + 3T2 − 6`), center-wall b-bars; Junction: straight + U a-bars in each slab, slab longitudinals (bottom EF, top inner/outer at different spacings).
- **VistaProgram:** none of these (box/double box/junction not registered).

### 3.5 Longitudinal vs transverse
- Encoded by which extent the length uses and which extent drives the count; named in marks/notes (e.g. `TF` transverse footing, `LI` longitudinal invert, "long"/"short", "Y"/"X").
- **Not a field** anywhere; the adapter passes `notes` as `location`, and the calculator re-parses direction words from text.

### 3.6 Vertical cage bars (circular)
- Drilled Shaft Cage V1 (`vert_count` input, depth + 6" embed); Sound Wall pile PL1 (table count per pile × n piles).
- Arrangement around the circle (equal spacing on a bar circle of diameter OD − bar dia) is **not modeled**; only count and length.
- VistaProgram: not via adapter (native `caltrans_cage.py` exists).

### 3.7 Edge, corner, and top-of-wall bars
- Top-of-wall: Headwall TW "#5 Tot 3"; L-headwall TW1/TW2 per face; Wingwall E WET "Tot 2"; Wingwall D WDB "#5 Tot 6 at base", WDA/WD2 top zone.
- Plan-corner bars: L-headwall CN1 (turns EF horizontals, legs 2'-3", one per course) and CN2 (turns the 3#5 at TOW, legs 3'-0"); "bundled corner — subtract 1" count rule for shared corner verticals.
- Re-entrant (haunch) corners: Box Culvert HC1 (4 corners, 12"×12", unused rule).
- Corner returns inside the bar itself: catch-basin wall horizontals (U with returns), G2/G-type horizontals (1'-0" hooks EE), legacy `rule_corner_L_bars`.
- Stem-footing: "#5 Tot 4 at stem" footing longitudinals (CT RW CW6).
- Slab edge: SOG thickened-edge bars **disabled** (`has_edge_beam` hardcoded False).
- **BarRow / VistaProgram:** as ordinary Str/L/U rows; "Tot N" fixed-count semantics survive as qty only.

### 3.8 Opening reinforcement
- **Owned knowledge:**
  - Pipe hoops (one per face per pipe) around wall penetrations (Headwall PH, Junction JPH/JDPH).
  - Manhole hoops + extra "a" bars at manhole (Junction JMH, JME).
  - D89 Note 4 / D91A Note 12 "additional bars = half the interrupted bars, each side, min bundle of 2" (L-headwall AVB/AVF/AHB, Junction JX1, JME, main-pipe above/below bars when D > 12").
  - Diagonal corner bars ("X") at openings (L-headwall DG, length ≈ D√2 + 22").
  - Right-angle corner bars at openings when D ≥ 5'-0" (Junction; all dims assumed).
  - Pipe-opening straight bars one per foot (Headwall PO).
  - Count interruption: pipe case uses exclusive counts (`L // d_p`) vs no-pipe inclusive (`+1`).
  - Grate "gut" opening: G2 A/B U-bars over the gut, S6 hoops around it, outside right-angle bars at deck/wall junction; expanded notch T14 hoops.
  - Barrel-end keyway notch bars (Box Culvert G1, unused).
- **Inputs:** pipe diameter, pipe count, manhole flag, side-pipe diameter, grate type.
- **Legs:** explicit where bent.
- **BarRow:** rows exist but **opening position is never represented** — only its diameter affects counts/lengths.
- **VistaProgram:** none through the adapter (headwall openings via native solver only).

### 3.9 Dowels and construction-joint continuity
- CT RW CW7 stem-footing dowels (`F − 3 + 35/45 db lap`), Retaining Wall DW1, Spread Footing DW1 (`depth − 3 + ld + lap`), Sound Wall FD1 (`footing depth + 2'-8"`), Switchboard D1 vertical dowel grid (12" embed + 18" projection, assumption), Wingwall D/E verticals "incl lap into RCB slab".
- Wingwall A/B/C has **no dowels**: the back-face c-bar is one continuous Type 13 whose hook foot *is* the footing anchorage. The CT RW template models the same B3-1 stem as straight c-bars + separate dowels. The engine therefore encodes two anchorage topologies for one standard plan.
- All dowels are emitted `Str`; embed vs projection split lives in notes.

### 3.10 Splices and bars spanning multiple regions
- **Stock-length splicing:** Seatwall/Header/Encasement longitudinals break runs > 60' into stock pieces with Class B lap (1.3 ld) → emitted as more 60' bars; splice positions not represented.
- **Splice tiers** (3.3), with lap by db multiple.
- **Region-spanning bars:** Double-box a-bars across both barrels; box H1 extending 2'-0" into wingwalls (D84 note); Type E `k`/`e` bars with 2'-0" box lap; Type D verticals lapping into RCB slab; Type 13 c-bar stem→footing; box/junction b-bar U legs into top and bottom slabs; L-headwall LI turning the plan corner (L1 − 3 + L2 − 3).
- Continuity carried on *another* structure's barlist (D85: "box longitudinal bars extend 2'-0" into the wingwall … carried on the box list") is a log message only.
- **BarRow / VistaProgram:** only resulting lengths; which regions a bar crosses is text.

### 3.11 Repeated bars, spacing, zones, count conventions
- Count formulas encoded per family (gold-matched): `floor(x/s)+1`, `floor(x/s)+2`, `floor(x/s)`, `ceil(x/s)+1`, `ceil(LOL/S) + panels(10 ft)`, `(H+12)//6+1`, table counts not derivable from formula (headwall `_COUNT_TABLE`, D80 i-bar counts), `H_ft + 8` distribution, per-foot counts, `2×S` pin spacing.
- Zones: height zones (G2, wingwall/CT RW), confinement zone (cage), 8'-0" e-bar zones at expansion joints (joint spacing assumed 30'), Type E step-cut families (bars aggregated into rows by equal cut length using a discrete 1.5:1 riser/tread envelope, risers ≤ 18").
- Multipliers: `num_structures`, faces, walls.
- **BarRow:** qty only; spacing only in notes; the adapter passes `bar_type="fixed_qty"` with no spacing field (calculator may try to recover spacing from text).

### 3.12 Bar relationships to concrete geometry
- **Owned:** standard-plan tables that turn a handful of drawing dims into member thicknesses and bar specs — D80 (single box), D81 (double box), D89A/D89B (headwall), D91B (junction), B3-1A/B/C (retaining wall / wingwall stem, with h1/h2/h3, batter, zones, toe/heel pin rows), D85 Type E, B15 (sound wall), D72/D73A grate deductions; cover constants by exposure (1.5", 2", 3"); derived clear dims (interior = exterior − 2T, fixed 3'-0" G2 interior Y, 2'-11¾" G-type width); batter offset K = slope × leg (Type 13); clamps (c-bar rise clamped to H when h2 > H); footing-width/thickness overrides (`ftg_w`, `ftg_thk`).
- **Not represented:** where the bar sits relative to any face in coordinates; the concrete geometry itself is not returned (only used internally), so VistaProgram receives bars with no host-member link.

---

## 4. Cross-cutting information losses (summary)

### 4.1 Inside the engine (before VistaProgram)
1. `_apply_numeric_marks` erases family marks (`A1`, `CB`, `WV2`, `D`, `HP2` …); straight bars become unmarked.
2. Hooks collapsed into `Str` lengths in wingwall/CT RW footings, front-face verticals, headwall no-pipe verts, cage verticals.
3. No H column; T14 F and Type 11 R not stored; cage ring OD not stored.
4. Leg-slot conventions inconsistent across families (U legs in A/G vs A/C; L body in A vs B; Type 27 B meaning; T14 display shift).
5. Same token for different shapes (`C`, `Hook`); same physical shape under different tokens/bend types (L with "", "1", "2", "16").
6. `_merge_identical` key and `to_row()` ignore E, F, R.
7. Face, layer, direction, zone, spacing, host member, and bar-to-bar relations exist only in `notes`.

### 4.2 Adapter (`_bar_row_to_callout`)
1. `_SHAPE_MAP` knows only `Str`, `L`, `U`, `Hook`; **every other token → `"straight"`** (`C`, `Rect`, `Rng`, `S`, `T9`, `L13`, `S6`, `T14`, `Spiral`).
2. `dim_b` = **total cut length**, not leg B; `leg_d/e/f/j/k/o/r` dropped; falsy legs (0) dropped.
3. `bend_type` copied to `bend_chart_type` but later overwritten.
4. `source_rule` not passed (only `ref` text when `notes` empty); `review_flag` appended to `notes` only.
5. `location` = lowercased engine notes → becomes input to calculator keyword heuristics.

### 4.3 `rebar_calculator` fixed_qty normalization
1. Shape re-inferred from `dim_a`/`dim_g` presence and text; engine shape discarded.
2. Legs re-added to an already-summed length and deductions re-applied (observed cut-length inflation).
3. Rows mentioning "hoop" get perimeter re-computed from structure dims; standee rows get length re-derived from slab thickness (observed row drop).
4. `bend_chart_type` re-inferred (13 → 0, T1 → 1 observed).

### 4.4 `BarRecord`
- Topology fields: `shape_type`, `bar_shape`, `bend_type` (internal label), `bend_chart_type`, `dim_a/b/c/g`, `hook_left/right`, `hoop_od_in`, `lap_length_in`, `spacing`, `location`.
- No D/E/F/H/J/K/O/R, no rectangular hoop dims, no face/layer/direction/zone/host/relationship fields.
- The docstring (`dim_a` = main span, `dim_b` = first leg) contradicts the calculator (A = short leg, B = body) and the engine (B = body for U; varies for L).

---

## 5. Topology Knowledge We Already Own

Deterministic knowledge that should **not** need to be rediscovered by Vision:

1. **Bend chart catalog with legal dimension letters** for ~60 bend types / shop designations, descriptive geometry, and a working bend-dimension gate (`bend_types.py`).
2. **Bend deductions and hook dimensions**: Vista shop reductions by bend count (`BEND_REDUCTION`), ACI 90/180/135 hook extensions, CRSI fabrication end hooks, min bend diameters, development length.
3. **Member decomposition per standard plan** — which bar families exist in which member, face, and mat, with their shapes:
   - D80/D81 boxes: inside-face C a-bars (J tail; 1 hook single box / 2 hooks double box), U b-bars lapping both slabs, straight e-bars, 4-face h-bars, roof f-bars, invert/roof longitudinals, spreaders, haunch/notch/hoop variants.
   - D89A/D89B headwalls: TF/D1/LI footing mat, FF straight verts vs BF Type 11 C-bars, LW/TW horizontals, WS spreaders, Type 27 standees (or dobie), pipe hoops, opening bars; L-plan corner bars, turned LI, bundled corner rule, Note 4 opening extras and diagonals.
   - D91 junction: straight + U slab a-bars, U wall b-bars, e-bars, slab longitudinals, hoops at pipe/manhole, Note 12 extras, above/below main-pipe bars, right-angle bars for D ≥ 5'.
   - B3-1 stems/wingwalls: c/short-c/b/a splice-tier vertical family, Type 13 continuous stem→footing c-bar, front-face straight verts, zone distribution, heel/toe mat bars, T9 pins, standee grid, graded spreader rows; D85 Type D/E panels incl. step-cut envelope.
   - D72/D73A inlets: zoned horizontals with hooks EE, L verticals (grate side shorter), A/B U-bars over the gut, S6 hoops, T14 notched hoops, outside right-angle bars, bottom mats.
   - Slabs/pads/collars/footings/seatwalls/headers/encasements/cages: mat and cage patterns, rectangular hoop around a cross-section, circular rings with lap, spirals.
4. **Standard-plan tables** that derive thicknesses, bar sizes, spacings, and leg dims from a few drawing dims (D80, D81, D89A/B, D91B, B3-1A/B/C, D85 Type E, B15, grate deductions).
5. **Geometry-to-bar formulas**: cover per exposure, clear vs exterior dims, gut dims, batter offset, clamps, extensions into adjacent structures (2'-0"), lap lengths (db multiples, Class B 1.3 ld), stock-length splitting, step-cut envelope.
6. **Opening rules**: half-interrupted-bars-each-side, min bundle 2, hoop OD = D + 6", pipe/no-pipe count differences, diagonal length, D thresholds (> 12", ≥ 60").
7. **Count conventions** matched to Dane's gold barlists (including table counts not derivable from formulas).

---

## 6. Topology Vision Must Discover

Information the engine cannot generate until the drawing establishes the physical arrangement:

1. **Which family / standard plan / variant governs** (and whether it is standard at all): D80 vs D81, D89A vs D89B, wingwall Type A–E and load case, single vs multiple box, G-type number, grate type, custom (non-table) junction.
2. **Governing geometry**: L, W, H, T, span, footing W/F, earth cover, L-plan second leg (L2) and its orientation, expanded Y, notch presence/ends, battered face, stepped profile, skew or non-rectangular plan.
3. **Presence of optional components**: pipe openings (count, diameter), manhole, side pipe, shear key, confinement zone, vertical dowels, double vs single mat, thickened edges, parapet/cutoff wall, expansion joints (and spacing).
4. **Opening locations** and sizes in the wall/slab (the engine only uses diameter).
5. **For non-standard or project-engineered details**: bar size/spacing per member, which faces are reinforced (EF vs one face), which mats exist, hook/leg dimensions drawn in sections, bend types/legs in the bar schedule, marks, zones and tier elevations, bundling, splice locations.
6. **Continuity topology**: whether a bar runs continuous through a joint, hooks, laps, or is replaced by a dowel; which bars extend into an adjacent structure and which barlist carries them.
7. **Host relationships**: which bar lives in which member/face/mat, and which drawing view/section governs it.
8. **Number of identical structures.**
9. **Explicit schedule rows** (marks, legs, shapes) that should override template inference when present.

---

## 7. Ambiguous / Company Convention

Neither Vision nor generic geometry should decide these automatically; estimator/company rules (mostly Dane Rios) are required:

1. **Counting rules**: floor+1 vs floor+2 vs ceil+panels; inclusive vs exclusive at openings; per-10-ft panel additions; table counts (headwall `_COUNT_TABLE`, D80 i-bars); distribution `H_ft + 8`.
2. **Hook/tail sizes**: CRSI vs ACI hooks; J = 6" (box a-bars); 1'-0" hooks EE; 8" U tails; +18" footing hooks; 7" anchorage; 12" slab tails.
3. **Whether a bend deduction is applied** (G2 horizontals and wingwall spreaders sum legs without deduction to match Excel/gold; most others deduct).
4. **Bend-type labeling**: VistaProgram "Type 2 for all 90° bends" vs engine Type 1 for single bends; shop T-series vs Caltrans numbers (T14 vs Type 14); which designation the shop drawings use.
5. **Support accessories**: standee vs dobie block (C < 5"), standee grid/spacing, spreader rows/gaps/qty, T9 pin size (#5 assumed), catch-basin shop extras (A7–A10, not generated).
6. **Bundling**: c/d bars bundled per notes — noted, qty not doubled; bundled corner "subtract 1".
7. **Splices**: tier positions and lap multiples (35db/45db), Class B lap, 60' stock, whether to splice at all.
8. **Field-bent vs shop-bent** (G2 V1 top 10").
9. **Corner treatment**: separate corner L-bars vs U returns wrapping corners vs bundled shared verticals.
10. **Stem anchorage model**: continuous Type 13 c-bar (wingwall) vs straight c-bar + dowel (CT RW) for the same B3-1 stem.
11. **Opening extras beyond the plan notes**: right-angle bars at D ≥ 5' (dims assumed), above/below main-pipe bars (> 12"), diagonal length formula, manhole extra bars.
12. **Assumed geometry flagged in code**: Type D top hoop depth 12", box hoops @12", expansion joint spacing 30', cage embed/lap/confinement constants, pad dowel embed/projection, Type E riser discretization, junction right-angle legs.
13. **Scope boundaries**: wingwall A/B/C excludes parapet, footing dowels, cutoff wall, box ties; box-to-wingwall extension carried on the box barlist.
14. **Mark numbering** (400/500 series by size, straight bars unmarked).

---

## 8. Important concepts with no current representation

Nothing in `BarRow`, the adapter callout, the calculator bar dict, or `BarRecord` structurally represents:

1. Bar **placement** (position/extent in plan or elevation, or relative to a face).
2. **Face** (inside/outside/front/back/EF), **layer/mat** (top/bottom), **direction** (longitudinal/transverse/vertical/horizontal), **zone/tier** — all notes text only.
3. **Host member / region** (wall, slab, footing, heel, toe, stem, barrel, parapet).
4. **Bar-to-bar relationships**: laps (who laps whom and where), hooks around other bars, bundles, standees supporting a mat, hoops enclosing bars, spreaders spanning two curtains.
5. **Opening geometry** (location, shape) and which bars an opening interrupts.
6. **Hook angle** as data (90/135/180), hook direction, and field-bent state.
7. **H dimension**, and in practice E/F/J/K/O/R once past the engine.
8. **Rectangular hoop dimensions** downstream (only circular OD + lap exist in `BarRecord`).
9. **Variable-length / tapered families** (only length-histogram rows).
10. **Circular cage bar arrangement** and spiral pitch zones.
11. **Splice locations** and continuity across structures / barlists.
12. **Skewed or non-orthogonal plan geometry.**
13. **Non-bar accessories** that replace bars (dobie blocks).
14. The **concrete geometry itself** as returned output (it is used internally only).

---

## Appendix A — Source index

| Topic | File |
|---|---|
| BarRow, InputField, fmt | `vistadetail/engine/schema.py` |
| Bend chart + gate | `vistadetail/engine/bend_types.py` |
| Hooks, deductions, ld | `vistadetail/engine/hooks.py` |
| Pipeline, marks, merge, refs, gate | `vistadetail/engine/calculator.py` |
| Templates / registry | `vistadetail/engine/templates/*.py`, `templates/__init__.py` |
| Rules / registry | `vistadetail/engine/rules/*.py`, `rules/__init__.py` |
| B3-1 / D85 tables | `vistadetail/engine/wingwall_tables.py` |
| Gold override CSV loader (columns A,B,C,D,G,J,K,O only) | `vistadetail/engine/gold_overrides.py` |
| Adapter | `src/vista_engine_adapter.py` |
| Dispatcher | `src/parametric_dispatcher.py` |
| Calculator normalization | `src/rebar_calculator.py` (`_normalize_bar_row`, `_infer_shape_and_bend_type`, `_infer_bend_chart_type`, fixed_qty branch) |
| BarRecord | `src/schema.py` |
| Param → solver dims | `src/param_solver_bridge.py` |
