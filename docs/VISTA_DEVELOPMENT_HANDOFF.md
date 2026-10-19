# Vista Development Handoff

As of 2026-10-13. Concise context for a fresh Claude conversation. Verified facts only.

## A. Architecture

Vista PRO understands drawings → dimension authority resolves evidence → Classic calculates fabrication → the detailer verifies and approves.

- **Vista PRO (VistaProgram).** Vision reads structures, callouts and cage facts.
  - Cage facts arrive as `cage_params`: `{"archetype": "drilled_shaft_cage" | "rectangular_cage", ...}`, an instance of the existing schema in `src/archetype_schemas.py`.
  - The schema-extraction fallback produces the same schema.
- **Dimension authority (`src/dimension_authority.py`).**
  - Authority levels: DESIGN / MARKUP / APPROVED_REVISION / UNKNOWN.
  - Resolution: RESOLVED / CONFLICT / UNRESOLVED.
  - A markup is provisional until a named reviewer accepts it.
  - APPROVED_REVISION governs only when a reviewer has verified its approval_ref.
  - A required field in CONFLICT makes the solver refuse.
  - Plain strings resolve as UNKNOWN, and `approval_ready` stays false.
  - Both sources go through the same bridge (`params_to_solver_dims` / `_record_authority`) and the same resolver.
- **Classic (RebarGenerator).** Does all cage fabrication math, vendored into `vistadetail/`:
  - `CAGE_DRILLED_PIER` → Circular Cage
  - `CAGE_RECTANGULAR` → Rectangular Cage
  - Rows carry `classic_engine_row` (full BarRow, provenance, `dimension_authority`) onto `BarRecord` and into `classic_barlist.json`.
- **Detailer.** The only source of acceptance and verification, via `apply_parametric_solvers(..., reviewer_decisions=...)`. Model-made reviewer keys are stripped and flagged.

## B. Completed cage milestones (branch `cage/pro-classic-engine`)

| Commit | Milestone |
|---|---|
| 88e6b24 | Circular cages routed to Classic (old divergent solver removed) |
| f2c893a / 816f647 / 1a7dfe6 / c440a9c | Drawing clearances, effective spacing, finishing-turn provenance, real tie notes |
| 63aa643 | Rectangular cages routed to Classic |
| 4e7952a / fc1c975 | Dimension authority resolver; authority evidence in schema extraction |
| bd42e50 | Main Vision `cage_params` routed through the resolver to Classic |
| 979138b | Regression tests: all three Vision paths (single call, per-structure crops, remediation) |

- **G06 (round cage)**, locked inputs and routed: 18 #4 verticals 9'-7"; #4 spiral 2'-0" OD @ 3", height 9'-7" (`tests/test_cage_engine.py`).
- **G07 (square cage)**, locked S1/S2 inputs through PRO: reproduces the blind rows (`tests/test_rect_cage_engine.py`). The red 5'-3" markup stays MARKUP, UNRESOLVED and provisional, with `approval_ready` false.
- **Carlos / CRS / Heritage:** Classic-vs-PRO replays are record-identical (8 scenarios, including G06 locked).

## C. Git state

- VistaProgram `cage/pro-classic-engine`, HEAD **979138b**. Not pushed or merged.
- **RebarGenerator**
  - Cage fixes are on `cage/effective-spacing-validation` (c5451ef, 46c3158, 750793f, d6d2c41), not merged into `main`.
  - The local checkout is on `main` at 2193179, with the user's unrelated dirty files.
- **Pinned Classic** (`vistadetail/UPSTREAM_CAGE.json`, sha256 enforced by `tests/test_cage_engine.py`):
  - base 2193179
  - `cage_rules.py` and `cage_lingo.py` at 750793f
  - the rectangular template/rules plus `pedestal_link`, `mat_hooks` and `estimator_policy` at d6d2c41
- Rule: fix upstream first, then re-vendor.

## D. Evidence levels (do not conflate)

| Level | Status |
|---|---|
| Structured-input validation (facts given to the engine) | Done: G06/G07 locked inputs, Classic parity, Carlos/CRS/Heritage replays. |
| Stubbed Vision pipeline tests (canned model output, real pipeline) | Done: `tests/test_main_vision_authority.py` (15), `tests/test_cage_params_vision_paths.py` (3). Proves plumbing, not model reading. |
| Live PDF extraction (real model on real drawings) | **Not done.** API key returns 401. |
| Independent detailer gold (Dane's barlists) | Blind reproduction 2026-10-08: G06 2/2 exact, G07 2/2 exact on verified fields, n = 2 (see project doc `blind_reproduction_g06_g07.md`). Caveat: the Rectangular template was built on the G07 drawing, so G07 engine agreement is circular. |

## E. Open issues

- API key returns 401, so live PDF extraction is unverified, including whether the model emits `cage_params` and labels authority correctly.
- G07 detail 1/S3.1 (cover, hooks, laps, vertical ends) is missing. Those fields stay UNRESOLVED.
- Rectangular T1/T2 per-leg tie mapping is unconfirmed (always flagged). Only one top-band pattern is supported.
- Review-reason gap: the dispatcher writes `review_reason`, but the calculator reads `needs_review_reason`. The `needs_review` flag reaches the record, but problem text (including rejected reviewer keys in `cage_params_extraction`) does not. This affects both the schema path and the `cage_params` path.
- No reviewer UI exists, so nothing sends `reviewer_decisions`.
- Authority is not exported completely: `barlist.csv` and the PDF lack authority and `approval_ready`, and `audit.json` has no bar records.
- Spirals: splicing a spiral longer than 60 ft of stock is not detailed (a wire-tie is not an approved splice). End hooks and 135° hooks can't be represented. Finishing turns follow the 1 1/2 vs 2 convention (company default 2).
- Minor:
  - Heritage's "3\" MIN." cover isn't read.
  - Authority objects inside `caltrans_params` aren't unpacked.
  - 4 `benchmark/tests/test_vbench_*` collection errors (pre-existing: needs `PYTHONPATH=benchmark`).

## F. Next milestone

Real PDF → Vista Vision → authority resolution → Classic engine → reviewable barlist.

## G. Immediate priorities

1. Fix the review-reason propagation gap (dispatcher `review_reason` vs calculator `needs_review_reason`) without changing fabrication rows.
2. Restore authorized live PDF extraction (a working key, or the subscription-assisted queue in `vista_gauntlet.md`).
3. Run G06, G07 and Carlos from real PDFs. Compare against Classic rows and the authority expectations above.

## Working rules

- Do not modify Classic, RebarGenerator, frozen gold or benchmark fixtures unless explicitly asked.
- Make no paid or live API calls without approval. Do not push or merge.
- Stage only the files that belong to the task. Never stage `benchmark/`, `.claude/` or the unrelated docs.
- Delete permission is off in this folder, so git leaves lock files behind. Move them aside as `.git/stale-*-<tag>` after checking that no git process is running.
