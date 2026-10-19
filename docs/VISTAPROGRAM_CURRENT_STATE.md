# VistaProgram Current State

Current-code audit: 2026-09-29. Scope: `VistaProgram` only. No benchmark was rerun, no model/API was called, and no product behavior was changed.

## Status vocabulary

- **WORKING** — reachable from the current production/CLI path and has a concrete input/output contract. This says nothing about fabrication accuracy.
- **PARTIAL** — reachable, but incomplete, heuristic, limited to some families, or loses required information.
- **PRESENT BUT UNWIRED** — implemented or tested in isolation but not called by the current end-to-end path.
- **LEGACY / DUPLICATED** — an older or parallel implementation overlaps a newer path.
- **MISSING** — no current implementation was found.

## 1. Current End-to-End Flow

The current CLI/API entry point is `src.pipeline.run()`. A representative real input such as `data/gold/clean_examples/example.slabongrade.20ft10inby31ft8in.detail.pdf` follows this code path when extraction is enabled. The plan was not rerun for this audit because the live extraction path may call a paid provider.

```text
PDF upload / CLI
  |  src.cli -> src.pipeline.run()
  v
rendered pages + vector words
  |  ingest.render_pdf_to_pages()
  |  optional ingest.ocr_words_for_page()
  v
page routing
  |  keywords.route_page_for_rebar()
  v
initial structure inventory
  |  region_propose.propose_regions()
  |  ClaudeExtractor.extract_region()
  |  fallback.decide() -> ClaudeExtractor.extract_page()
  |  merge.merge_region_and_page()
  v
bar evidence extraction
  |  pipeline.split_page_into_regions() [conditional]
  |  bar_takeoff.extract_bar_takeoff()
  |    -> extract_page_map() [VLM pass 1]
  |    -> build_prompt_plan() + retrieval priors
  |    -> extract_rebar_data_with_vision() or per-structure crops [VLM pass 2]
  |    -> legend recovery + schedule recovery + text oracle
  v
deterministic engineering
  |  parametric_dispatcher.apply_parametric_solvers() [matched families]
  |    -> parametric_plans.match_standard_plan()/solve_by_code()
  |    -> dedicated solver or VistaTemplateSolver
  |  rebar_calculator.generate_full_barlist() [all surviving callouts]
  v
BarRecord rows
  |  bar_takeoff.convert_barlist_to_records()
  v
outputs and review flags
  |  export.export_all()
  |    -> barlist.csv, review_dashboard.csv, structures.csv,
  |       audit.json, barlist_interactive.html, supporting CSVs
  v
optional human correction in API-backed workflow
  |  cnstruct_api review/override endpoints
  |  cnstruct_store SQLite overrides/review state
  |  correction_capture JSONL events
  v
override-aware XLSX/PDF export
  |  cnstruct_api.export_xlsx()/export_pdf()
```

Important control-flow facts:

- `render_only=True` stops after page rendering, sheet identity, and render-integrity checks, before `make_extractor()`.
- Normal extraction constructs a provider and can make multiple VLM calls per processed page: initial region/page structure extraction, page map, bar extraction, remediation, legend/schedule recovery, and possibly focused parameter extraction.
- First-pass bar takeoff runs only when the earlier structure path returned `merged` structures. A page with no initial structures does not enter normal bar takeoff. Resolved cross-page detail pages are a separate exception and can call `extract_bar_takeoff(structures=[])` in the second pass.
- `export_all()` writes the original generated `barlist.csv`. API exports later overlay SQLite overrides; they do not rewrite the original CSV.
- The self-contained `barlist_interactive.html` is a read-only evidence viewer. The bundled API page exposes “accept” controls, but no per-field correction UI was found in that page; detailed corrections exist as API endpoints and a CSV-ingestion CLI.

## 2. Vision / Evidence

| Capability | Status | Current implementation | Current boundary |
|---|---|---|---|
| PDF rendering | WORKING | `ingest.render_pdf_to_pages()` using PyMuPDF | Produces page PNGs, vector words, dimensions, and page coordinate metadata. |
| Vector text extraction | WORKING | `render_pdf_to_pages()` / PyMuPDF word extraction; pdfplumber for tables | Word boxes begin in PDF points and are explicitly transformed for pixel crops. |
| OCR | PARTIAL | Tesseract via `ingest.ocr_words_for_page()`; automatic sparse-page fallback in `pipeline.run()` | OCR replaces the word layer only when forced or materially better. Surya OCR exists but the pipeline calls the Tesseract function directly, so the Surya selector is not on the main path. |
| Deterministic page process/skip routing | WORKING | `keywords.route_page_for_rebar()` | Keyword/ignore-token routing; sparse pages are intentionally processed. |
| Deterministic structure-family page classifier | PRESENT BUT UNWIRED | `page_classifier.classify_drawing_page()` | The module explicitly says it is not wired; current prompt routing instead uses `bar_takeoff_strategy.classify_page()` after/with the VLM page map. |
| Initial structure detection | PARTIAL | keyword regions -> `extract_region()`; optional whole-page fallback -> merge | VLM-based and duplicated by the later page-map/bar extraction path. |
| Multi-drawing regions/crops | PARTIAL | `region_propose.py`, `region_splitter.py`, per-structure bboxes from page map | Several overlapping crop strategies exist. Split mode is environment/adaptive and can trigger whole-page recovery. |
| Schedule extraction | PARTIAL | pdfplumber tables, `schedule_table_extractor`, `schedule_recovery`, VLM crop fallback | Reachable and preserves a separate schedule-review channel; scanned/irregular schedules still depend on VLM recovery. |
| Legend extraction | PARTIAL | upstream structure recovery, focused OCR/VLM legend crops, merge/conflict preservation in `bar_takeoff.py` | Multiple recovery sources are prioritized and conflicts can be retained. |
| Cross-page references | PARTIAL | `detail_refs.extract_detail_links()`, `cross_page_resolver.resolve_cross_page_links()`, second-pass detail extraction | Matches text/page-map anchors and emits resolved/unresolved CSVs; the resolved page is re-extracted, but the resulting bars are not explicitly joined back to the originating structure. |
| VLM calls | WORKING | `ClaudeExtractor` methods and `extractor._call()` | Default provider is Anthropic; calls are mixed into structure detection, mapping, extraction, recovery, and typed parameter extraction. |
| Exact cached VLM responses | WORKING | `llm_claude._exact_cache_path/_load_exact_cache/_save_exact_cache` | Exact model + prompt + image + max-token match only. A miss proceeds to the configured provider; this is not a safe cache-only pipeline mode. |
| General evidence schema | PARTIAL | prompt JSON -> structure dicts/rebar callouts -> `BarRecord` | Much of the extraction contract is dictionary-shaped and prompt-defined rather than one validated Pydantic boundary. |
| Typed archetype evidence schema | PARTIAL | `archetype_schemas.py`, `param_extract.py` | Only `rect_vault`, `drilled_shaft_cage`, and `equipment_pad`; used as a fallback for only mapped solver plans. |
| Evidence/source conflicts | PARTIAL | `SourceEvidence`, `FieldConflict`, callout merge logic | Multiple evidence snippets survive to `SourceEvidenceJson`; only a conflict count/summary reaches CSV, while full `field_conflicts_json` is constructed on `BarRecord` but not exported. |

Duplicated/parallel evidence paths:

1. `pipeline.run()` first calls `extract_region()` / `extract_page()` to create `StructureRecord`s, then `extract_bar_takeoff()` performs its own page-map and structure/bar extraction. These are separate VLM interpretations.
2. Page classification exists in both unwired `page_classifier.py` and live `bar_takeoff_strategy.classify_page()`; the live version is prompt-routing classification, not the documented pre-Vision classifier.
3. Region proposal exists as keyword rectangles (`region_propose`), visual page splitting (`region_splitter`), page-map structure bboxes, legend focus crops, and schedule crops.
4. General prompt-shaped structures and typed archetype parameter schemas are two different perception-to-engine contracts.

## 3. Deterministic Engineering

### Boundary schemas

There are two live handoffs, not one:

1. **General path:** a prompt-produced dictionary containing `structures[]`, each with `dimensions` and `rebar_callouts[]`, goes directly to `rebar_calculator.generate_full_barlist()`. The calculator normalizes, recovers, deduplicates, infers shapes, computes quantities/cut lengths, and adds sanity/review flags.
2. **Parametric path:** a matched structure is converted to solver dimensions by `parametric_dispatcher`; optionally `param_extract` validates one of three archetype schemas and `param_solver_bridge` maps it to solver inputs. A registered solver returns deterministic rows, which are converted back into general `rebar_callouts[]`; those rows still pass through `generate_full_barlist()`.

### Reachable deterministic solver families

The current registry loads thirteen solvers:

- Dedicated: `CALTRANS_D89A`, `CALTRANS_D89B`, `G2_INLET`, `CAGE_DRILLED_PIER`.
- Vendored-template adapters: collar, equipment/concrete pad, slab on grade, flat slab, seatwall, concrete header, pipe encasement, wingwall, and rectangular vault/catch basin.

The vendored `vistadetail/engine/templates` registry contains about thirty templates, but only those nine are registered through `vista_engine_adapter.py`. Templates such as box culvert, L headwall, junction structure, retaining wall, sound wall, expanded/top inlet variants, switchboard pad, fuel foundation, dual slab, and spread footing are present but not reachable through the current VistaProgram dispatcher.

Typed schema fallback is narrower still: the bridge maps equipment pad/slab-on-grade/flat-slab to `equipment_pad`, rectangular vault to `rect_vault`, and drilled cage to `drilled_shaft_cage`. The remaining registered solvers rely on general extracted dimensions or explicit `caltrans_params`.

### Where rules live

| Rule type | Current location | Notes |
|---|---|---|
| General quantities and lengths | `src/rebar_calculator.py` | Large heuristic calculator used for every general/parametric callout after dispatch. |
| Standard-plan calculations | `src/caltrans_headwall.py`, `caltrans_d89b_headwall.py`, `caltrans_g2_inlet.py`, `caltrans_cage.py` | Dedicated solver implementations. |
| Template quantity/geometry rules | `vistadetail/engine/rules/*.py` | Selected by each template's ordered rule names through `RULE_REGISTRY`. |
| Template input definitions/families | `vistadetail/engine/templates/*.py` | Family-specific required fields and defaults. |
| Bend/shape definitions and validation | `vistadetail/engine/bend_types.py`; shape/cut branches in `src/rebar_calculator.py` | Two layers participate: template `BarRow` bends, then general calculator normalization. |
| Company/shop conventions | Hardcoded across vendored rules/templates and `rebar_calculator.py`; benchmark rule evidence in `benchmark/rules/estimator_rules.json` | There is no single live, tenant/company policy object in VistaProgram. Benchmark rule findings are not runtime configuration. |
| Template gold overrides | `vistadetail/engine/gold_overrides.py` | Runtime-capable if override CSVs exist; none were found in the current VistaProgram checkout. |
| Learned template adjustments | `vistadetail/engine/correction_store.py` + optional `store` argument to `generate_barlist()` | PRESENT BUT UNWIRED in VistaProgram: `VistaTemplateSolver` calls `generate_barlist(..., store=None)`. |

### Estimator overrides and missing evidence

- API corrections enter after generation as `barlist_overrides` rows in SQLite. They are applied to GET `/rows` and XLSX/PDF exports; they do not flow back through the full solver.
- Only a corrected `BarSize` triggers limited deterministic recalculation of bend deduction and final cut length via `derived_recalc.py`. Quantity, spacing, location, description, and mark corrections do not rerun geometry or quantity rules.
- Missing/invalid general evidence may cause a row to be dropped by calculator guards, returned with zero/placeholder values, or retained with `NeedsReview` reasons. Behavior depends on the callout/family; there is no single missing-evidence result type.
- Parametric templates refuse required numeric inputs that were not extracted. Mid-confidence matches augment rather than replace. Typed parameter validation problems retain review flags; rectangular-vault conflicts can stop solver dispatch.

## 4. Trust / Provenance

| Item | Captured initially | Reaches final `barlist.csv` | Notes |
|---|---|---|---|
| Evidence text | Yes | PARTIAL | Primary text survives for general rows; parametric replacement rows often have no drawing evidence and fall back to synthesized qty/size/location text. |
| Source page | Yes | Yes | `PageNumber` survives. |
| Primary bbox/crop | Often | PARTIAL | `BBox` survives when a callout row bbox exists; structure crops/page-map bboxes do not uniformly become bar bboxes. |
| Multiple evidence regions | Sometimes | Yes, when present | `SourceEvidenceJson` preserves per-source text and bbox entries. |
| Extraction source type | Yes | PARTIAL | Structure rows retain `region`/`whole_page`; bar rows use a smaller `ResolvedFromSource` vocabulary. |
| Plan/detail/section references | Prompt fields exist | PARTIAL | Exported as `PlanViewRef`, `GoverningDetailRef`, `SectionRef`, `SourceDetails`, but population is prompt-dependent. Cross-page resolution does not guarantee these are attached to each resulting bar. |
| Solver/engineering rule | Template rows contain `source_rule`; dispatcher rows contain plan/source tags | No reliable final field | `_bar_row_to_callout()` does not carry `source_rule`, and `parametric_plan`/`source` are not exported on `BarRecord`. Rule-to-bar lineage is lost. |
| Confidence | Yes/derived | Yes | Final confidence is a deterministic deduction score in `convert_barlist_to_records()`, not a calibrated end-to-end probability. |
| Review flags/reasons | Yes | Yes | Propagated and supplemented by final row guardrails. |
| Full field conflicts | Yes | No | Full conflicts exist in memory and `BarRecord.field_conflicts_json`, but CSV exports only count and summary. |
| Correction history | Post-generation | Separate stores only | SQLite overrides/review state and JSONL capture events are not embedded in the original `barlist.csv`. |
| Estimator identity | Supported | Separate stores only | `corrector` is stored for row review/capture events; it does not appear in final bar rows/exports. |
| Estimator sign-off | MISSING | No | Row `confirmed/corrected` state exists, but no job-level signed-off/finalized record was found. “Accept all” only clears review flags. |

The current chain is therefore strongest for **page + primary evidence + review flag**, but it does not preserve a complete **evidence -> interpreted parameter -> named engineering rule -> final bar -> signed reviewer** chain.

## 5. Correction Loop

Current VistaProgram paths:

```text
generated BarRecord
  -> pipeline records prediction in data/corrections/bank.jsonl
  -> estimator can inspect barlist_interactive.html (read-only)
  -> API client may GET /jobs/{id}/rows
  -> API client may POST /rows/{idx}/review (confirm/correct)
       -> SQLite override(s) + row review state
       -> JSONL confirmation/correction event
       -> limited derived recalculation for BarSize only
  -> corrected view appears in GET /rows and XLSX/PDF export
  -> team may triage individual override fields gold/bug/dismissed
  -> explicit corpus rebuild writes retrieval JSONL
  -> later extraction prompts may retrieve approved similar cases
```

Status: **PARTIAL**.

What exists:

- Per-field SQLite overrides, row confirmation/correction state, corrector/note fields, weekly triage, bug routing, and override-aware exports.
- Append-only prediction/correction/confirmation events and a CLI that can diff an estimator-edited CSV against the original.
- Retrieval corpus construction from gold-triaged corrections and prompt-time retrieval priors.

What is missing or unwired:

- No per-field Review & Correct interface was found in the self-contained HTML or bundled API page. The API endpoints are usable by another client; the bundled page exposes bulk acceptance only.
- No job-level estimator sign-off/finalization artifact.
- No automatic promotion of corrections into engineering rules or solver inputs. Reuse requires triage plus an explicit corpus rebuild and then affects prompts, not deterministic rules.
- Added rows in edited CSVs are explicitly not captured by `ingest_review()`; deleted trailing rows are counted, not represented as correction events.
- Direct legacy PATCH overrides are stored but do not themselves create coherent correction/confirmation events.

Current stored-state snapshot (read-only): the capture bank contains 56 predictions across 14 jobs and zero corrections/confirmations. The existing SQLite DB contains 14 overrides, but predates the current `job_row_review` table; current app initialization would create/migrate that table.

## 6. Benchmark Assets

The benchmark was mapped but not rerun or modified.

| Asset | Status | What it can validate |
|---|---|---|
| `benchmark/vbench/` | WORKING for implemented modes | Zero-paid-API deterministic engine/representation ceilings, normalization, layered diffs, trust checks, and HTML reports. |
| `benchmark/pairing_manifest.json` | WORKING as a curated snapshot | Pair integrity, leakage flags, eligible end-to-end vs engine-only cases. It reports 107 inputs, 59 paired, 39 confirmed, 21 end-to-end eligible, and 28 engine-ceiling eligible. Do not reinterpret these as current accuracy. |
| `benchmark/gold/*.evidence.json` | WORKING for nine mapped examples | Evidence observations, associations, explicit absences/unknowns, engine inputs, and trust flags. Useful for testing the future evidence contract independently of VLMs. |
| `benchmark/expected/*.expected.json` | WORKING for nine mapped examples | Estimator outputs and field-level expected rows for fabrication diffs. |
| `benchmark/rules/estimator_rules.json` and findings Markdown | WORKING as planning evidence | Separates confirmed family rules, pending company conventions, representation gaps, and unsupported assumptions. It is not runtime policy. |
| `benchmark/DATA_CORRECTIONS.md` | WORKING audit log | Prevents benchmark-label fixes from being mistaken for product gains. |
| `benchmark/QUESTIONS_FOR_DANE.md` | WORKING open-decision list | Identifies conventions that cannot be inferred responsibly from plans. |
| `benchmark/conflicts/` | PARTIAL | Explicit known source conflicts; currently sparse. |
| `benchmark/runs/` and report artifacts | LEGACY / HISTORICAL results | Useful as evidence snapshots only. They were not rerun against this checkout. Several are untracked working artifacts and were left untouched. |

Boundary caveat: current `vbench.run` implements engine/representation ceiling modes only and calls the Classic/RebarGenerator engine adapter, not VistaProgram's live PDF/VLM pipeline or its vendored template adapter. The planned zero-API text/cache/local-VLM end-to-end modes described in `BENCHMARK_PLAN.md` are not implemented in `vbench.run`.

The benchmark assets are most useful for four independent gates: evidence correctness, evidence-to-structure association, deterministic engineering, and trust behavior. They should not be used to tune unsupported conventions into code.

## 7. Inference Providers

| Capability | Status | Current seam |
|---|---|---|
| Anthropic/Claude | WORKING | `ClaudeExtractor._invoke_model()`; default from `make_extractor()`. |
| Provider abstraction | PARTIAL | `make_extractor()` selects a class; shared `_call()` harness delegates only `_invoke_model()`. The interface is inheritance-based and still named/coupled to `ClaudeExtractor` in type hints and modules. |
| GLM | WORKING as hosted provider path | `GLMExtractor` uses Z.ai/OpenAI-compatible hosted API. It is not local or subscription-free by construction. |
| Exact response cache | WORKING | Shared across Claude/GLM harness; exact hits report zero tokens. Cache misses call the provider. |
| Render-only/no-provider mode | WORKING | `pipeline.run(render_only=True)` stops before extractor construction. |
| Offline evaluation of saved predictions | WORKING | `vlm_eval.py` reads saved call artifacts and labels; makes no model call. |
| Zero-API deterministic benchmark | WORKING | `benchmark/vbench/zero_api.py` strips keys and stubs provider clients; current modes supply gold evidence to an engine. |
| Cache-only full pipeline mode | MISSING | No “fail closed on cache miss” extractor/pipeline mode was found. |
| Local VLM adapter | MISSING | No Ollama/llama.cpp/vLLM/Transformers provider implementation was found. |
| Full zero-API extraction benchmark | MISSING | Current `vbench` does not run OCR/cache/local inference through the live extraction path. |

Clean provider replacement seam: subclass/replace the model invocation behind the shared `_call()` contract (`prompt`, image, token limit -> parsed JSON plus normalized usage/finish reason). Clean local-inference evaluation seam: emit the same saved call artifacts consumed by `vlm_eval.py`.

## 8. Current Architecture Diagram

```text
                     +--------------------+
PDF -> ingest/OCR -> | keyword page route |
                     +---------+----------+
                               |
              +----------------+----------------+
              |                                 |
              v                                 v
   initial structure VLM path        bar-takeoff VLM path
   regions/page -> StructureRecord    page map -> routed prompt
              |                      -> crops/full page/recovery
              |                                 |
              +---------- context --------------+
                                                v
                                   general structure/callout dict
                                                |
                         +----------------------+------------------+
                         |                                         |
                         v                                         v
             matched parametric dispatcher             general calculator
             typed fallback for 3 schemas               heuristics/math/QC
             13 registered solvers                      rebar_calculator.py
                         |                                         |
                         +---------- callout dict -----------------+
                                                |
                                                v
                                   BarRecord -> CSV/HTML/audit
                                                |
                                      optional API overrides
                                                |
                                   XLSX/PDF + correction banks
```

## 9. Code Map

| Responsibility | Current file/module | Status | Inputs | Outputs | Notes |
|---|---|---|---|---|---|
| Pipeline orchestration | `src/pipeline.py::run` | WORKING | PDF, run options | job artifact directory | Main reachable flow and render-only boundary. |
| PDF/text/OCR ingestion | `src/ingest.py` | WORKING / PARTIAL | PDF/page image | `PageArtifact`, words, tables | Tesseract live; Surya not selected by main path. |
| Page process/skip | `src/keywords.py` | WORKING | page words | route decision/debug CSV | Deterministic keyword triage. |
| Pre-Vision page classifier | `src/page_classifier.py` | PRESENT BUT UNWIRED | words/text | plan/family classification | Explicit integration TODO in module. |
| Initial structure regions | `src/region_propose.py`, `src/fallback.py`, `src/merge.py` | PARTIAL | words/image/VLM | `StructureRecord`s | Parallel to bar-takeoff interpretation. |
| Drawing/crop splitting | `src/region_splitter.py` | PARTIAL | page image/VLM | drawing crops + coordinate transforms | Adaptive/environment-controlled. |
| Bar evidence orchestration | `src/bar_takeoff.py` | WORKING / PARTIAL | structures, words, page image, extractor | `BarRecord`s + page map | Central recovery/dispatch bridge. |
| Prompt routing/retrieval | `src/bar_takeoff_strategy.py`, `src/retrieval_memory.py` | WORKING / PARTIAL | page map, OCR lines, corpus | prompt plan | Gold-triaged retrieval is prompt guidance only. |
| Schedule recovery | `src/schedule_table_extractor.py`, `src/schedule_recovery.py` | PARTIAL | PDF tables/words/image/VLM | recovered callouts/status | Vector first, VLM crop fallback. |
| Typed parameter extraction | `src/archetype_schemas.py`, `src/param_extract.py` | PARTIAL | focused image + provider | validated params/conflicts | Three archetypes only. |
| Param-to-solver bridge | `src/param_solver_bridge.py` | PARTIAL | typed params | solver dimension dict | Five plan-code mappings; known cage ring-size mismatch is documented in code. |
| Solver dispatch | `src/parametric_dispatcher.py`, `src/parametric_plans.py` | PARTIAL | structure label/dims/callouts | replaced/augmented callouts | Threshold and Vision-coverage gated. |
| Vendored deterministic engine | `vistadetail/engine/` | WORKING / PARTIAL | template inputs | `BarRow`s | About 30 templates; nine exposed to dispatcher. |
| General calculations | `src/rebar_calculator.py` | WORKING / LEGACY-DUPLICATED | extracted structure/callout dict | calculated barlist dict | Mixes normalization, recovery, quantity, length, bend, and QC. |
| Final schema | `src/schema.py::BarRecord` | WORKING / PARTIAL | calculated dict | validated row object | Has more provenance fields than export retains. |
| Exports/review artifacts | `src/export.py`, `src/export_html_barlist.py` | WORKING / PARTIAL | records | CSV/JSON/read-only HTML | Read-only viewer; no sign-off. |
| API correction persistence | `src/cnstruct_api.py`, `src/cnstruct_store.py` | PARTIAL | row actions | overrides/reviews/XLSX/PDF | API endpoints exist; full bundled editing UI absent. |
| Correction/training bank | `src/correction_capture.py` | PARTIAL | predictions/reviews | append-only JSONL/training pairs | No labeled pairs in current bank. |
| Provider/cache seam | `src/llm_claude.py` | WORKING / PARTIAL | prompt + image | parsed structured response | Claude + hosted GLM only. |
| Offline VLM evaluation | `src/vlm_eval.py` | WORKING | saved call artifacts + labels | evaluation reports | Does not invoke a model. |
| Isolated benchmark | `benchmark/vbench/` | WORKING / PARTIAL | gold evidence + expected | engine ceiling/diff reports | Not the live VistaProgram pipeline. |

## 10. Architectural Hazards

1. **Duplicate model interpretation.** Initial structure extraction and bar-takeoff extraction independently interpret the same page. Their records are not one authoritative evidence graph, yet the first path gates entry to the normal second path.
2. **No single extraction-to-solver contract.** General unvalidated dictionaries, three typed archetype schemas, `caltrans_params`, and template-specific input dictionaries coexist.
3. **Engineering lineage is dropped.** Vendored `BarRow.source_rule`, dispatcher source tags, solver plan code, and typed input evidence do not reliably survive into final `BarRecord`/CSV rows.
4. **Precise structure association is weak.** Converted bars receive `structure_key="page_N"`, so multiple structures on one page can share the same coarse key. Cross-page target bars are appended without a durable origin-to-target structure join.
5. **Calculation and evidence repair are interleaved.** `rebar_calculator.py` performs parsing recovery, OCR/LLM mistake repair, quantity rules, shape inference, cut-length math, deduplication, and QC in one large stage. Prompt outputs also include values the calculator may recompute or reinterpret.
6. **Template availability overstates live coverage.** Roughly thirty vendored templates exist, but only nine adapter-backed plus four dedicated solvers are registered, and only three typed schemas support focused fallback.
7. **Company rules are not isolated configuration.** Shop conventions are spread across rules, template defaults, calculator heuristics, and benchmark findings. The benchmark rule registry is evidence, not a runtime authority.
8. **Correction stores are parallel.** SQLite overrides/reviews, the JSONL capture bank, vendored `CorrectionStore`, gold overrides, and the retrieval corpus have different activation paths. The live adapter does not pass vendored correction learning into the engine.
9. **Correction reuse is indirect.** Gold-triaged edits can become retrieval prompt priors only after explicit rebuild; they do not update deterministic rules, and no current labeled events exist in the capture bank.
10. **Review is not sign-off.** Row review/acceptance and `NeedsReview=False` do not establish a signed, immutable final job state.
11. **Cache is not a spend firewall.** Exact cache works, but a miss falls through to a hosted provider. Only render-only and isolated/offline tools are guaranteed no-provider paths.
12. **Benchmark/live-engine mismatch.** Current vbench engine-ceiling modes call the Classic engine path described by the benchmark adapter, while live VistaProgram uses its vendored engine and general calculator. Results do not directly certify the current PDF-to-barlist path.
13. **Historical assets disagree on corpus counts.** `BENCHMARK_PLAN.md` says 114 inputs while the current pairing manifest says 107. Because the benchmark was not rerun, the manifest is treated as the current curated snapshot rather than silently reconciling the difference.

## 11. Clean Extension Points

These are existing replaceable boundaries, not a proposed future architecture:

- **Rendering/OCR:** `PageArtifact` plus word/bbox coordinate contracts in `ingest.py` and `coordinate_frames.py`.
- **Page triage:** replace/augment the decision behind `route_page_for_rebar()` without changing downstream page artifacts.
- **Provider call:** `_invoke_model()` beneath the shared extractor `_call()` harness.
- **Prompt planning:** `bar_takeoff_strategy.build_prompt_plan()`; retrieval is already an injected prompt block.
- **Saved prediction evaluation:** call artifact layout consumed by `vlm_eval.py`.
- **Typed evidence:** `param_extract.extract_parameters()` and `archetype_schemas.py` for families that use it.
- **Solver selection:** `parametric_plans` registry and `StandardPlanSolver` protocol.
- **Vendored template adaptation:** `VistaTemplateSolver` and `_bar_row_to_callout()`.
- **Final row/export:** `BarRecord` and `export_bar_takeoff()` form the stable CSV-facing boundary.
- **Human correction:** API row-review contract, SQLite store, and append-only correction capture are separable from extraction.
- **Deterministic benchmark:** vbench gold `engine_input` -> engine adapter -> normalized rows -> diff/report, independent of inference.
