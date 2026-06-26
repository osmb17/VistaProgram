# VistaProgram — Code Health Audit

**Date:** 2026-06-10
**Scope:** `src/` (38 modules) — extraction layer, deterministic layer, pipeline/IO layer
**Method:** three parallel deep-read audits + manual verification of every applied fix.
Priority score = (Impact + Risk) × (6 − Effort), each rated 1–5.
Items marked **[unverified]** were reported by audit passes but the exact line was not independently confirmed — confirm before acting.

---

## Fixed in this session (commit these together)

| # | File(s) | What was wrong | Fix |
|---|---------|----------------|-----|
| F1 | `prompts_bar_takeoff.py` | ~3,300-line `BAR_TAKEOFF_PROMPT` monolith was dead code that *looked* authoritative — a rule added to it on 2026-06-10 silently never ran, costing a regression cycle | Monolith deleted; file now holds only the two live prompts (`PAGE_MAP_PROMPT`, `LEGEND_ROW_PROMPT`) plus a tombstone note pointing to `prompts_bar_takeoff_archetypes.py`. History preserved in git |
| F2 | `prompts_bar_takeoff_archetypes.py` | `HEADWALL_PROMPT` lacked the `caltrans_params` instruction | Added (this is the live prompt path) |
| F3 | `bar_takeoff_strategy.py` | `classify_page()` only saw the Claude page-map summary; D89A sheets described as "wall-to-footing section" routed generic | Narrow raw-text fallback (headwall/wingwall/endwall/d89a-c tokens, only upgrades `detail_page`/`unknown`); `build_prompt_plan()` force-includes headwall module on `headwall_page` |
| F4 | `bar_takeoff.py` | Candidate-line scorer dropped structure-identity title lines | Added `headwall`/`wingwall`/`endwall`/`d89` to scorer keywords |
| F5 | `ingest.py` | `_enhance_low_dpi_page()` replaced the full page render with one embedded raster without checking placement — destroyed vector content on mixed pages (cost `1.s3` its 1.0 score, plus `cage.pretraining`, likely `slabongrade.gmz`) | Placement-rect coverage guard: replacement only when the raster covers ≥85% of the page (`_ENHANCE_MIN_PAGE_COVERAGE`) |
| F6 | `caltrans_headwall.py`, `caltrans_g2_inlet.py`, `caltrans_cage.py`, `parametric_dispatcher.py` | Solver rows carried no `bar_type`; `rebar_calculator.py:2133` defaults missing `bar_type` to `"grid"` and **recomputed Dane-validated quantities as spacing grids** (21 wrong rows instead of 11 right ones on the headwall replay) | All three solvers now emit `bar_type="fixed_qty"`; `_stamp_parametric()` setdefaults it for any solver row with explicit quantity (covers future solvers) |
| F7 | `parametric_dispatcher.py` | Vision-coverage skip ran before the `caltrans_params` direct solve — good Vision extraction suppressed the solver it was meant to trigger | Explicit `caltrans_params` exempt from coverage skip |

**Validation status:** none of the above has passed a regression run yet. The required sequence is in "Phase 1" below. `python3 -m compileall src` must be run locally before committing (sandbox was unavailable this session).

---

## Open items, by priority

### P1 — `bar_type` trap default (score 36) — `rebar_calculator.py:2133` and reportedly ~:3863 [unverified]
`rebar_callout.get('bar_type', 'grid')` silently converts any counted row missing a single field into a spacing-grid recompute. F6 patches the producers, but the trap remains for every other producer (legend rows, schedule rows, future code).
**Fix:** when `bar_type` is absent but `quantity` is an explicit positive number, treat as `fixed_qty` and log a warning naming the producer; only default to `grid` when quantity is null. This matches the drawing-reading principle already in CLAUDE.md (explicit counts outrank spacing inference). **REPORT-ONLY — needs a regression run.**

### P2 — JSON recovery prefers first valid object (score 32) — `llm_claude.py` [unverified line]
Recovery for malformed responses takes the *first* parseable JSON value. A response shaped `{"structures": []}` + fence + prose recovers to the empty object even when a larger valid payload follows.
**Fix:** prefer the largest valid JSON object, or the one containing a non-empty `structures`/`legend_rows` key; log when candidates disagree. **REPORT-ONLY.**

### P3 — Zero unit tests on the money path (score 32) — `tests/`
8 test files exist (API, store, strategy, dedup, legend/schedule recovery) but **nothing covers `rebar_calculator.py` (~4,254 lines) or the three `caltrans_*` solvers** — exactly where today's quantity bug lived. The headwall smoke test checked dispatcher output, not the post-calculator barlist, and missed it.
**Fix:** golden-row tests that run solver → dispatcher → `generate_full_barlist` and assert the final row count and quantities for D89A 8ft/36in (11 rows) and 10ft/48in. Cheap, SAFE, and would have caught F6 and F7. Do this before any calculator refactor.

### P4 — `prompts.py` / `prompts_stable.py` near-duplicate pair (score 24)
Not dead code (an earlier audit pass wrongly claimed it was): `llm_claude.py:29` selects `.prompts` whenever `VISTA_PROMPT_PROFILE` isn't stable/accuracy/baseline, and `detail_refs.py:368` imports `prompts` directly — so a non-stable profile runs *mixed* prompt sets. Same drift class as F1.
**Fix:** either delete the non-stable profile entirely or make `detail_refs` respect the profile switch. **REPORT-ONLY.**

### P5 — Region splitter wastes API calls on blank crops (score 24) — `region_splitter.py:~220`
`region_ink > 100` keeps any sliver with a stray border line; each blank crop costs 2 Vision calls (16 wasted on one case today, amplified by the F5 bug).
**Fix:** require min ink *density* (e.g. ≥0.4% of crop area) and/or ≥3 PDF words inside the region before extraction; fall back to whole-page when most regions fail the check. **REPORT-ONLY** (threshold needs tuning against the suite).

### P6 — Magic tables without provenance (score 25, cheap) — `rebar_calculator.py:64–75`, solver tables
Bend-deduction tables, lap rules (`48 × bar_dia`), cage lap length, G2 cover values carry no source citations. For a product whose moat is "Dane-validated rule tables," every constant should cite its standard-plan sheet or sign-off.
**Fix:** comment-only annotations. **SAFE** — do alongside any other change.

### P7 — Unit-parsing heuristics (score 20) — `parametric_dispatcher.py:114–119`
Bare numbers ≤240 are assumed inches. `"8"` meaning 8 ft parses as 8 in. Bounded today (only feeds solver dims) but will bite as more solvers land.
**Fix:** require explicit units for solver dims except whitelisted keys (`L_ft`, `D_in`, `H_in` already typed by name). **REPORT-ONLY.**

### P8 — Three `_norm_text` variants (score 16) — `bar_takeoff.py:197`, `bar_takeoff_strategy.py:43`, `retrieval_memory.py` [unverified]
Not identical — the `bar_takeoff` one uppercases, the strategy one doesn't. An earlier audit pass called them identical; consolidating them naively would change behavior.
**Fix:** rename to `_norm_text_upper` / `_norm_text_join` or consolidate with an explicit `upper=` flag. Low risk but touches live paths. **REPORT-ONLY.**

### P9 — Triplicated dedup logic (score 12) — `pipeline.py` + helpers
Bars, table-family, and structure dedup are three separate implementations with subtly different rules.
**Fix:** single keyed-dedup helper. Worth doing only with P3's tests in place.

### P10 — Oversized modules (score 5 — low urgency, high effort)
`rebar_calculator.py` ~4,254 lines; `bar_takeoff.py` ~2,803 lines / 57 functions spanning text normalization, legend recovery, candidate scoring, recall gate, crop logic, schedule extraction. Split only after P3 tests exist; suggested seams for `bar_takeoff.py`: candidate-lines, legend-recovery, remediation, per-crop extraction. **REPORT-ONLY.**

### Lower priority
- **Aliasing risk** in `_merge_recovered_legend_rows` (shallow copies of nested callout lists) — audit pass claim [unverified]; add `copy.deepcopy` at the merge boundary if confirmed.
- **Regression scorer:** `no_gold_signatures` exemption is reasonable but silent; the summary already counts them — consider listing exempted case names in the log.
- **Infra-abort threshold** of 2 consecutive failures is aggressive for long suites; consider 3 with backoff.
- **Scattered `max_tokens` literals** across call sites — collect into named constants.

### Verified healthy (no action)
Cache-key composition includes prompt+image+model (today's prompt edits correctly invalidated stale entries). Output columns match `docs/OUTPUT_CONTRACT.md`. Webhook/progress-callback exception guards are intentional and commented. No fully dead modules besides F1 (claims that `prompts.py`, `fallback.py`, `validate.py` were dead did not survive verification).

---

## Phased remediation plan

**Phase 1 — validate today's fixes (next session, ~1 hr, blocks everything else)**
`compileall` + pyright → headwall replay (`out/headwall_fix_check2`, expect 11 rows with table quantities) → `1.s3` replay (expect full render, ~4 items) → full regression to `out/regress_caltrans_params_v2` → commit all fixes + this file; update HANDOFF.md.

**Phase 2 — lock the money path (1–2 sessions)**
P3 golden-row tests for all three solvers through the calculator → P1 calculator default flip → P2 JSON recovery → rerun regression after each.

**Phase 3 — stop the waste and drift (1–2 sessions)**
P5 splitter guards → P4 prompt-profile consolidation → P6 provenance comments → P7 unit parsing.

**Phase 4 — structure (only with green tests)**
P8/P9 consolidation → P10 module splits, one seam per session, regression between each.
