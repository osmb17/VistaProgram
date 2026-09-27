# VistaProgram Benchmark Plan (v0.1, 2026-09-23)

Isolated under `VistaProgram/benchmark/`. No production file in VistaProgram or
RebarGenerator was changed. Separate paid model calls so far: **0**.

## 1–4. Data, pairing, usable count
- Inputs: `VistaProgram/data/gold/clean_examples/` (114 PDFs; most are scans with no text layer).
- Expected answers: `VistaProgram/data/gold/barlistexpected/` (62 PDFs + 4 `.gold.csv`). Expected
  "barlists" are the estimator's annotated sheets (drawing + hand/typed rows like `22 #4  20-4  @18oc`).
- Pairing is by name, and is inconsistent: 32 same-name pairs; others differ in name
  (`d89a.layout.headwall.pdf` ↔ `sb.county.schoolhouse.road.headwall.8ft.long.barlist.pdf`). The only
  curated pairing is `tools/goldlabel/baseline20.csv` (20 pairs, with draft transcriptions in
  `data/gold/labeled20/`, all `unverified_transcription`).
- **Answer leakage (critical):** 12 of the 32 same-name "inputs" are byte-identical to the expected
  file, i.e. the input already contains the barlist (all `flatslab.*x*.pdf` without `.clean`,
  `Route118…encasement`, `slabongrade.gmz…parkinglot07.pdf`). These are **excluded** from the benchmark.
  The regression baseline (macro F1 0.46) likely scored some of these.
- Usable pairs today: ~20 curated + the `.clean` variants that can be paired by hand.
  An explicit pairing manifest is step 1 of implementation.

## 5–9. Pilot candidates (difficulty from the drawing itself)
| Tier | Example | Why |
|---|---|---|
| Easy | `example.slabongrade.20ft10inby31ft8in.detail` (**done, slice**) | One plan, two dims, one note `#4@18" EA WAY`. |
| Easy | `example.slabongrade.25ft10inby22ft10in.detail` | Same archetype, second size; checks the count rule isn't a one-off. |
| Easy | `1.s3.concrete.pad` | Pad + thickened edge (bent 402/403); gold params JSON already exists. |
| Medium | `example.equipementfloor` | Double mat, hooked top bars, rotated plan, detail-to-plan association; expected adds standees not drawn. |
| Medium | `d89a.layout.headwall` | Caltrans D89A parametric; tests plan-reference → table lookup. |
| Medium | `cage.layout.6ft.tall.3ft.wide` | Cage rings + verticals from a layout sheet. |
| Hard | `SB3126 - SLAB & HEADWALL DETAILS` | 2-page 36x24, headwall + slab, aSa table, multiple structures. |
| Hard | `SB3153 - P1 - REBAR DETAILS` | Pure scan, schedule table, 6 marks. |
| Hard | `detail.school.canyon.swbd2a` | Double-mat switchboard pad with sections and notes. |
| Ambiguous | `flatslab.10.2x4.4.clean` | Drawing gives only 10'-2" x 4'-4"; **no bar size/spacing anywhere**. Estimator answer (`#5 @10 EW`) is unsupported by the drawing. Correct Vista result: REVIEW REQUIRED. |
(Status 2026-09-23: Easy tier run. Medium/Hard inspected, see FINDINGS_EASY.md: SB3153-P1 dropped (input is the shop drawing itself), d89a is Engine-Ceiling-only (answer leak), swbd2a moved to Medium. Explicit pairing now in pairing_manifest.json.)

## 10–11. Existing offline/caching capability
- `tools/replay_params.py`: hand/Claude-authored params JSON → schema validation → solver, zero API.
  This is Engine Ceiling for the 3 PRO archetypes (`equipment_pad`, `rect_vault`, `drilled_shaft_cage`).
- `src/llm_claude.py` exact response cache (`out/llm_exact_cache`, 1,187 entries), keyed on
  model+prompt+image hash. Replayable only if prompts/images are byte-identical to when cached.
- `src/regression.py` + `run_regression.sh`: (qty,size) signature F1 — useful but blind to length,
  shape, association and review.
- `pipeline.run(render_only=True)`: rasterise without calling a model.
- `.env` contains an Anthropic key → treated as off-limits (see 21).

## 12. Reusable CNStruct UI
`RebarGenerator/desktop/src/components/BarlistTable.tsx` (columns Mark/Size/Qty/Length/Type/Bend/A–G/Notes,
`table.barlist` styles), `ReviewTable.tsx` (evidence/confirmation). Slice uses static pages that mirror
those columns and styles; phase 2 mounts the real `BarlistTable` on a `/benchmark` dev-only route.

## 13. Architecture
```
PDF ─ render (pdftoppm) ─┬─ [A] gold evidence JSON (Cowork-verified) ─┐
                         ├─ [B] zero-API: OCR/text layer + cache replay ┤→ engine_input (same schema)
                         └─ [C] local VLM (later)  [D] Claude API (later)┘
engine_input → CNStruct Classic engine (api._generate_bars)  → normalize → diff vs expected → layered metrics → pages
```
One schema in, one engine, one evaluator, one viewer; only the reader changes per mode.

## 14. Gold evidence schema (`gold/<id>.evidence.json`)
`observations[]` (dimension | note | bar_callout | schedule_row), each with verbatim text, source view,
association {member, mat, face, direction, region}, confidence; `not_on_drawing[]` (what the drawing
does NOT say: cover, count rule…); `engine_input` (template + inputs strictly read off the drawing,
plus `left_to_engine_default`); `flags[]` for unsupported/ambiguous evidence.

## 15–16. Normalization and diff
Lengths → inches; formats unified (`20-4` = `20'-4"` = 244). Rows pair by bar size then nearest length
(marks are different numbering systems, reported separately). Field results: MATCH, WRONG_QTY/SIZE/
LENGTH/SHAPE (critical), LENGTH_ROUNDING (estimator rounded up <1", minor, **reported, not hidden**),
MARK_DIFFERS (minor), MISSING, EXTRA.

## 17–18. Metrics
Evidence extraction and association (modes B–D, scored against gold observations); engineering
(Engine Ceiling rows); fabrication fields; trust/review verdict (confident answer on flagged gold = FAIL).
**Estimator Touch Rate** = rows (expected + extra) needing any correction ÷ all rows.
**Accepted without correction** = expected rows whose every field matches ÷ expected rows.
"Accidentally correct" check: a MATCH is only credited if the engine's inputs match gold (count
basis, span, faces); otherwise it's tagged `correct_by_accident`. (Wired in phase 2 via reasoning log.)

## 19. Viewer
Per run: `runs/<ts>_<mode>/index.html` (dashboard) + `<example>/index.html` (plan render, engine input,
expected vs Vista barlists in CNStruct table style, diff pills, gold checks, cost). Serve with
`python -m http.server -d benchmark/runs/<run> 8765`.

## 20. Boundary
Gold/vision supplies: dimensions, notes, callouts (size, spacing, distribution), which member/mat/face
they belong to, and source. The engine supplies: cover defaults, counts, lengths, bends, hooks, marks.
Nothing in `engine_input` is computed.

## 21. Zero separate API spend
`vbench/zero_api.py` runs before any engine import: strips provider keys from the process env and
replaces `anthropic`/`openai`/`zhipuai` with stubs that raise and log. Every run writes a cost block;
any blocked attempt makes it non-zero and visible. Mode B will set the cache to read-only and treat a
miss as "no extraction", never as a call.

## 22. Files
Added only: `benchmark/{BENCHMARK_PLAN.md, README.md, vbench/*.py, gold/, expected/, runs/, tests/}`.
Nothing else changed.

## 23. Risks / blockers
- Answer leakage in `clean_examples` (above).
- Two engine copies (`VistaProgram/vistadetail` vs RebarGenerator) have diverged: VistaProgram's
  `Slab on Grade` has **no bar_size/spacing inputs**, so the PRO path cannot express `#4@18"` at all.
- Expected sheets are PDFs, so I transcribe them; each transcription is marked provisional.
- Count conventions (full dimension vs cover-reduced span) need Dane.
- Engine coverage: many corpus structures (seatwalls, switchboard pads, cages) map to Classic
  templates only loosely; unmapped ones score as "engine cannot represent", which is a real result.

## 24. Order
1. Pairing manifest + leakage exclusion. 2. Finish Easy tier (A). 3. Medium/Hard gold after viewing
each page. 4. Mode B (text layer + read-only cache replay). 5. Real `BarlistTable` route.
6. Local VLM adapter. 7. Paid bake-off only on your go-ahead.
