# SUCCESS_REGRESSION — the frozen Cowork cage workflow

Category added 2026-10-06. Kept apart from EASY / HARD / LA4525 and never blended into their accuracy.
These cases have **no gold**. They protect behaviour we have seen work, so a later Vista change cannot
quietly make it worse.

| Case | Drawing | Scenarios |
|---|---|---|
| SR01_carlos_light_pole_pier | Carlos M.M., 2'-0" pier, (8) #5, #3 @ 6", 2 1/2" clr | 10 ft T13 · 7 ft T13 · 7 ft T3 (depth unresolved) |
| SR02_crs_marana_caisson | CRS Marana 22'x30', 3'-0" x 20'-0", (20) #5, (3) #3 top 5" + #3 @ 6" | T3 · T13 |
| SR03_heritage_ridge_light_pole | Heritage Ridge 24" footing, (4) #5, (3) #3 first 5" + #3 @ 12" | raised 6'-6" · flush 4'-6" |

Source PDFs: `VistaSteel/tests/` (sha256 pinned in each case). Original engine outputs: `source_runs/`.
Audit: `PROVENANCE_AUDIT_2026-10-06.md`. Fingerprints: `fingerprints/`. Whole-plan proposal: `WHOLE_PLAN_PROPOSAL.md`.

## Run

```bash
cd VistaSteel/VistaProgram
python3 benchmark/gauntlet/success_regression/run_success_regression.py     # $0, no model, ~2 s
```

Writes `results/latest.json` (+ a timestamped copy). Exit 1 on any FAIL. The dashboard reads `latest.json`.

| Tier | Meaning | Outcome |
|---|---|---|
| DRAWING_FACT | vert count/size, tie size, tie spacing zones in the notes, ring OD = hole − 2 × drawn cover | must PASS |
| ARITHMETIC | ring length = π·OD + lap (+ hooks); weight = Σ qty · ft · ASTM lb/ft | must PASS |
| CHARACTERIZATION | identical to the 2026-10-04 engine output (qty, length, marks, weight) | MATCH, or CHANGED = a human reviews whether the change is better or worse |
| KNOWN_WARNING | fingerprint present in the run | PRESENT expected until the bug is fixed; ABSENT after a fix is the signal to update the fixture |

Case status: FAIL > REVIEW > PASS. A CHARACTERIZATION change is REVIEW, not FAIL, because without gold
we cannot say the old number was right.

## The workflow being frozen (as it actually ran on 2026-10-04)

```
FULL PDF PAGE(S)            whole sheet rendered (pdftoppm, 110–200 dpi), no crops
   ↓
UNDERSTAND THE STRUCTURE    model: what is it, which views, which callouts, what is missing
   ↓
SELECT VISTA SOLVER         model reads RebarGenerator templates; picks Circular Cage v3.0
   ↓
EXTRACT SOLVER PARAMETERS   model writes one input dict per scenario, in the template's own field names;
                            tie notes rewritten into the ring_schedule dialect
                            ambiguous facts → separate scenarios, never a silent guess
   ↓
RUN DETERMINISTIC ENGINE    RebarGenerator: generate_barlist(template, params, ReasoningLogger(None), call_ai=False)
                            import path = RebarGenerator only (VistaProgram vendors an older vistadetail)
   ↓
VALIDATE RESULT             engine validator lines + the four tiers above
   ↓
REPORT UNRESOLVED ITEMS     drawing gaps (count, depth, lap vs hook, grade beam…) listed, not filled
```

Responsibilities, as observed:

- **Model**: read the sheet, connect views, name the structure, choose the template, transcribe dimensions and
  callouts, normalise them into engine inputs, list uncertainty.
- **Vista engine**: vertical length, OD/ID, ring placement and count, lap/hook lengths, marks, braces,
  weights, ACI warnings.
- **Outside both (report tooling)**: ft-in formatting, per-row lb, job multipliers. These must move into Vista or
  be labelled as report-side if this becomes a product path.

To reproduce the *reading* half on the same PDFs: start a fresh session with no access to `source_runs/`,
`cases/` or this folder, give it one PDF and this workflow, and compare the input dict it writes against
`scenarios[*].engine_inputs`. That comparison has not been run yet.
