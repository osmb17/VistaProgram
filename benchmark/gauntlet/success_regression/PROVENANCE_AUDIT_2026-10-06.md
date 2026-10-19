# Provenance audit — the three "successful" Cowork cage runs

Audited 2026-10-06 by the same Cowork session that produced the runs on 2026-10-04. Every claim below
points at a file, a command or a log line. Where something cannot be proven it says so.

## Bottom line

1. **Yes, Vista's deterministic engine produced every bar quantity, cut length, OD, mark, warning and
   per-scenario weight.** Specifically RebarGenerator (CNSTRUCT Classic) `Circular Cage` v3.0, through
   `vistadetail.engine.calculator.generate_barlist(..., call_ai=False)` — the same function and arguments
   `api/main.py::_generate_bars` uses for Classic.
2. **No Vista code read the drawings, recognized the structure, chose the solver or extracted parameters.**
   One Claude session did all of that by looking at full-page renders, then typed the engine inputs by hand.
3. **VistaProgram (PRO) was bypassed entirely**: no pipeline, page classifier, region crops,
   `vista_engine_adapter`, `param_solver_bridge`, `caltrans_cage.solve_cage` or `rebar_calculator`.
   PRO does not even route cages to this template (see PRO_CAGE_SOLVER_DIVERGENCE).
4. **"Accurate" is unverified.** None of the three jobs has gold. The checks that exist are: drawing facts
   are carried into the barlist correctly, and Vista's arithmetic re-computes. Nobody has compared these
   barlists to a detailer's.

## Execution path (identical for all three)

| # | Step | Where it ran | Who | Evidence |
|---|---|---|---|---|
| 1 | PDF uploaded to the Cowork chat | claude.ai | user | chat attachments; sha256 equal to `VistaSteel/tests/*` copies (below) |
| 2 | Whole page rasterised (`pdftoppm -r 110..200`), no crops | cloud container | Claude (tooling) | Carlos 1600x2200 px, CRS 1241x1638 (+ 110 dpi view), Heritage 2 pages at 110 dpi |
| 3 | Page image read; structure, views, callouts, ambiguities identified | model | **Claude** | transcript; nothing in Vista ran |
| 4 | Template chosen: read `templates/` listing + `templates/cage.py` | model | **Claude** | no router, no classifier, no `matches()` call |
| 5 | Callouts rewritten as engine inputs (dict), incl. ring-schedule dialect | model | **Claude** | `inputs` blocks in `source_runs/*.json` |
| 6 | Driver `/tmp/run_*.py` on the user's VM: `python3` 3.10.12 (system), cwd `RebarGenerator`, `PYTHONPATH=.` | user's VM | Vista engine | drivers deleted with the VM session; their code is in the transcript and re-implemented byte-for-byte in `run_success_regression.py::CHILD` |
| 7 | `generate_barlist(cage.TEMPLATE, params, ReasoningLogger(None), call_ai=False)` | user's VM | **Vista (deterministic)** | logs carry `[CageRules]` `[Validator]` `[Engine]` lines; rows carry `source_rule` = `rule_cage_verticals` / `rule_cage_hoops_standard` / `rule_cage_rack_braces` |
| 8 | `barlist_total_weight_lb(bars)` | user's VM | **Vista** | `weight` field in `source_runs/*.json` |
| 9 | JSON dump to `VistaSteel/Claude outputs/*_run.json` | user's VM | tooling | files present, sha256 recorded below |
| 10 | HTML report (`build.py`): ft-in strings, per-row lb, job x13, layout | cloud container | **Claude (outside Vista)** | published claude.ai artifacts |

### Proof that it was RebarGenerator's engine, not VistaProgram's vendored copy

- `rule_cage_rack_braces` appears in every run's rows. It exists only in
  `RebarGenerator/vistadetail/engine/rules/cage_rules.py` (826 lines). VistaProgram's vendored
  `cage_rules.py` (265 lines) has no braces, no `ring_schedule`, no `top_clear_in` (grep count 0).
- `Circular Cage` / `3.0` is the RebarGenerator template name/version.

### Things that could have silently altered output — checked, none did

| Mechanism | Status | Evidence |
|---|---|---|
| Gold override CSV | not active | `vistadetail/overrides/Circular_Cage.csv` does not exist; no `[GOLD OVERRIDE]` in any log |
| Learned adjustments (CorrectionStore) | not active | `store=None` (default); no learned-adjustment lines |
| AI reviewer notes | not active | `call_ai=False`; no `AI-assisted` section |
| Structure count | **ignored** | `num_structures=13` was passed for Carlos; `BaseTemplate.parse_and_validate` keeps only declared inputs and the cage template declares none, so no `Structure count` line. The x13 job totals were multiplied outside Vista. |
| Dirty engine tree | clean now | `git status -- vistadetail/engine` empty at 2193179; replay today is byte-identical (below), so the outputs are attributable to committed code |

### Reproduction (2026-10-06)

`python3 benchmark/gauntlet/success_regression/run_success_regression.py` → 3/3 cases PASS, 7/7 scenarios:
drawing facts 5/5, arithmetic 2/2, characterization MATCH (identical qty, length to 0.001 in, weight) against
the 2026-10-04 outputs. PDF hashes:

| Case | PDF (VistaSteel/tests) | sha256 |
|---|---|---|
| SR01 Carlos | carlos.m.m.13cages.pdf | 339f1081…aec7e8 |
| SR02 CRS Marana | 2026-09-29 14-45trialcnstruct.pdf | 56eb7286…2cce824 |
| SR03 Heritage Ridge | 260831_Raised Light Pole Footingcnstrcuttest.pdf | d9c34c59…aaf50c7 |

## Field classification

Legend: **ME** MODEL_EXTRACTED · **VD** VISTA_DETERMINISTIC · **MO** MODEL_DERIVED_OUTSIDE_VISTA · **MAN** MANUAL · **UNK** UNKNOWN.
No field was supplied manually by the user (MAN) other than the PDFs themselves and the "13" in the Carlos filename.

| Field | SR01 Carlos | SR02 CRS | SR03 Heritage |
|---|---|---|---|
| Structure recognized (round pier/caisson cage) | ME | ME | ME |
| Template = Circular Cage v3.0 | MO | MO | MO |
| Hole diameter | ME 2'-0" | ME 3'-0" | ME 24" |
| Depth used | **MO** 10 ft (7 + 3 reveal) and 7 ft both run | ME 20'-0" (handwritten) | **MO** 6'-6" = 24+54 (raised), ME 54" (flush) |
| Vertical count / size | ME 8 #5 | ME 20 #5 | ME 4 #5 |
| Tie size / spacing | ME #3 @ 6" | ME #3 @ 6" + (3) in top 5" | ME #3 @ 12" max + (3) in first 5" |
| `ring_schedule` string | MO ("#3 ties @6oc") | MO ("3 #3 ties in the top 5in, #3 ties @6in oc") | MO (same dialect, @12in) |
| Cover | ME 2 1/2" | ME 3" | ME 3" |
| Top/bottom clearance | engine default 3/3 (VD) | engine default 3/3 (VD) | **MO** top 2" (read from a 2" dim), bottom 3" ME |
| T3 vs T13 | MO (both run) | MO (both run) | MO (T3 only) |
| Vertical cut length | VD | VD | VD |
| Ring OD / ID | VD | VD | VD |
| Ring count incl. top band | VD | VD | VD |
| Ring cut length, hooks | VD | VD | VD |
| Rack braces B1 | **VD engine default — not on the drawing** | same | same |
| Marks S500 / 300 / 400 | VD | VD | VD |
| Weight per scenario | VD | VD | VD |
| Per-row lb in report | MO (same ASTM table) | MO | MO |
| Job total (x13 = 1,920 / 1,346 lb) | **MO** | n/a (no count) | n/a (no count) |
| "575 lb apart", "7.7 lb", "~9 3/4 in bottom gap" | MO | MO | MO |
| Cover < 3 in warning; 16 in spacing line | VD | VD | VD |
| Unresolved items list | ME | ME | ME |

## Corrections to how the runs have been described

- **Rack braces were not identified from the drawings.** None of the three shows them; the engine adds 2 #4
  braces by default. Dane's own Gauntlet notes treat rack braces as company convention and exclude them from scoring.
- **Raised vs flush was not "distinguished" by Vista.** The Heritage PDF has one sheet of each; the model ran both.
- **The workflow was not automated.** It was one interactive session. Its reproducible half is the engine
  replay; the reading half is captured as frozen inputs, not as a procedure a machine executes.
- **Vista's callout reader could not have produced these inputs** (CAGE_LINGO_REAL_CALLOUT_MISS): it failed to read
  every tie note and read Carlos's 2 1/2" CLR as 2".

## Why did these work when the Gauntlet exposed so many orchestration problems?

| Hypothesis | Verdict | Evidence |
|---|---|---|
| A different, more capable solver ran | **PROVEN, largest factor** | Same inputs through PRO's cage route (`caltrans_cage.solve_cage`) give verts 6" *longer* than the hole, #4 hoops instead of #3, a fixed 3" cover, no top band, no braces (PRO_CAGE_SOLVER_DIVERGENCE). The Gauntlet's PRO path could not have produced these barlists even with perfect reading. |
| Normal Vista adapter/calculator bypassed | **PROVEN** | No PRO module executed. The known downstream corruptions (FINISHED_LENGTH_REINTERPRETATION, SHAPE_FLATTENING, RECT_CORRUPTION …) had no stage at which to occur; engine rows went straight to the report. |
| Solver selection was explicit | **PROVEN** | A human-level choice by the model after reading the template; no keyword/classifier routing. |
| Structure understood before the solver ran | **PROVEN (by construction)** | Each run started from a written structure reading and an unresolved list before any engine call. |
| Parameters extracted coherently, in the solver's own vocabulary | **PROVEN** | The model wrote one complete input dict per scenario in the template's field names and ring dialect. Vista's own reader fails on the verbatim text. |
| Uncertainty preserved outside the calculator | **PROVEN** | Ambiguous facts became separate scenarios (7 vs 10 ft, T3 vs T13) and an unresolved list; nothing was defaulted silently, except the engine's own defaults (3/3 clearances, braces), which are visible in the inputs. |
| Cowork saw the whole page, not crops | **SUPPORTED, not proven causal** | Whole pages at ~3.5 Mpx. In the Gauntlet answer queue 43 of 64 requests are region crops (median ~0.19 Mpx); page-level requests exist too, but each one answers a narrow fixed-schema question and no request owns the structure. No controlled A/B has been run. |
| One structure solved as a unit | **TRUE, but it is also an easier problem** | All three are single-structure detail sheets with explicit callouts (2 of 3 clean vector). They do not show the workflow scales to multi-page plans. |
| Deterministic cage engine is mature | **PARTLY** | v3.0 handles schedules, top bands, T13, braces; its own docstring says "Gold-verified (T3 defaults)". Spiral cages, splices and the spacing validator (bug) are not exercised here. |
| Different model / better model | **REJECTED as the main explanation** | The Gauntlet subscription lane is also answered by Claude in Cowork. The model was the same kind; what it was allowed to own was different. |

Net: the success comes from **owning the whole structure, choosing the right solver, and handing it clean
inputs** — and from the right solver being RebarGenerator's, which PRO does not call for cages. Accuracy
against a real detailer is still unmeasured; Gauntlet cases G06 (round cage) and G07 (square cage) have
Dane barlists and are the honest way to measure it.
