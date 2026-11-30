# Takeoff for Inlets, Phase 1 (G family) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Takeoff runs Classic's G Inlet calculator (G1, G3, G4, G5, G6) from a small input card, holds rows when a required input is missing, and reports how its G2 differs from Classic's.

**Architecture:** Vendor Classic's `g_inlet.py` and `g_type_inlet_rules.py` byte-identical at a pinned commit (pin file with hashes, like `UPSTREAM_CAGE.json`). Register one `VistaTemplateSolver` with required inputs and allowed standard-plan defaults. No shared engine file changes.

**Tech Stack:** Python 3.11, pytest, vendored `vistadetail.engine`.

**Spec:** `docs/superpowers/specs/2026-11-30-takeoff-inlets-design.md` (approved 2026-11-30).

## Global Constraints

- Classic upstream pin: RebarGenerator `9fc9161` (origin/main, 2026-11-28). Vendored files byte-identical; hashes in `vistadetail/UPSTREAM_INLET.json`.
- Files already pinned by `UPSTREAM_CAGE.json` / `UPSTREAM_SLAB.json` are not modified (`schema.py`, `bend_types.py`, `templates/base.py`).
- `barlist.csv` columns and `Quantity` meaning unchanged.
- No model calls in this phase (the inlet read is Phase 1b, its own plan).
- Synthetic tests only. VistaProgram commits end with the Co-Authored-By line. No push without owner OK.
- Tests: `/Users/osmb/VistaSteel/VistaProgram/.venv/bin/python -m pytest tests vistadetail/tests -q -p no:cacheprovider`.

## Review Focus

1. A newer Classic row field Takeoff's schema lacks (`leg_h_in`): expected no G inlet row uses it; test in Task 1.
2. Inlet type missing or not one of G1/G3/G4/G5/G6: expected no solve, held with a question; test in Task 2.
3. H missing: expected held rows / review item, never a default height; test in Task 2.
4. A label that says "G2" or "GT1": expected not routed to the G Inlet solver; test in Task 2.
5. The retired per-type templates still importable: expected the registry does not break existing imports; test in Task 1.

---

### Task 1: Vendor the G Inlet engine with a pin and a parity test

**Files:** Create `vistadetail/engine/templates/g_inlet.py`, replace `vistadetail/engine/rules/g_type_inlet_rules.py` (both byte-identical to upstream), modify `vistadetail/engine/rules/__init__.py` (registry: import block for this module as upstream has it), create `vistadetail/UPSTREAM_INLET.json`, `tests/fixtures/g_inlet_parity.json`, `tests/test_inlet_engine_parity.py`.

**Interfaces — Produces:** `vistadetail.engine.templates.g_inlet.GInletTemplate` / `TEMPLATE` (name "G Inlet", rule `rule_g_inlet` in `RULE_REGISTRY`).

- [ ] Step 1: failing tests — pin hashes match the files; for the 100-case grid (5 types x H 3/4.5/6/8/10.5 x 2 grates x count 1/3) the rows' digest equals the fixture generated from upstream; 5 cases compared field by field; no row sets `leg_h_in`; the retired `g1_inlet` ... `g6_inlet` modules still import.
- [ ] Step 2: run -> FAIL.
- [ ] Step 3: copy the two files from the pin, update the registry block, write the pin file.
- [ ] Step 4: run -> PASS; full suite.
- [ ] Step 5: commit `feat(pro): vendor Classic G Inlet engine (pinned)`.

### Task 2: Input card and routing

**Files:** Modify `src/vista_engine_adapter.py` (`_register_all`), `src/parametric_dispatcher.py` (`_PLAN_CODE_ALIASES`); Test `tests/test_inlet_g_route.py`.

**Interfaces — Produces:** plan code `VISTA_G_INLET`; aliases `G1`, `G3`, `G5`, `G6` (G4 stays on its current alias until Task 3's report); required inputs `inlet_type`, `y_dim_ft`; allowed defaults `wall_thick_in`, `x_dim_ft`, `grate_type`, `num_structures`; dim aliases `H_ft`/`height_ft` -> `y_dim_ft`, `T_in` -> `wall_thick_in`.

- [ ] Step 1: failing tests — "Type G1 inlet" with H 4.5 solves to the fixture rows; missing H does not solve; type "G7" does not solve; labels "G2 inlet" / "GT1 inlet" do not match this solver; every row `bar_type == "fixed_qty"`.
- [ ] Steps 2–4: fail, implement, pass; full suite.
- [ ] Step 5: commit `feat(pro): route G inlets to the Classic G Inlet engine`.

### Task 3: G2 parity report ($0)

- [ ] Step 1: private script (outside git): for a grid of G2 inputs, rows from `src/caltrans_g2_inlet.py` vs upstream `inlet_9in_wall` / `g2_expanded_inlet` at the pin. Report families that differ (size, qty, length) and G4 through the G2 solver vs Classic's G4.
- [ ] Step 2: summarize for the owner; no route change in this phase.
