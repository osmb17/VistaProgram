# Vista / CNStruct — System Connection Map

As of 2026-10-13. VistaProgram `cage/pro-classic-engine` @ **06efd61**. RebarGenerator checkout on `main` @ **2193179**, with the user's uncommitted files.

How this was produced: by reading the repositories in `VistaSteel/` (VistaProgram, RebarGenerator and RebarGenerator/desktop) and running the offline test suite in earlier sessions. No paid API calls were made, and nothing was deployed or committed. The live hosts (`app.cnstruct.io`, `cnstruct-api.fly.dev`, `cnstruct-pro-api.fly.dev`) could not be reached from the sandbox (proxy 403). **Nothing in this document is verified against the live site.**

### Status labels

| Label | Meaning |
|---|---|
| **VERIFIED** | Code read, and behaviour exercised by passing tests or replays in this repo. Offline only, with canned model output where a model is involved. |
| **PARTIALLY VERIFIED** | Code read and the path is plausible, but only part of it was exercised, or the evidence is indirect. |
| **NOT VERIFIED** | Code exists, but its behaviour was not exercised, or it depends on the live site or a live model. |
| **NOT IMPLEMENTED** | No code path exists. |

---

## Part 1 — The big picture

### What the code says happens

1. The customer opens **app.cnstruct.io**. This is the Vite + React app in `RebarGenerator/desktop`, with Clerk sign-in, hosted on Vercel.
2. The app has two modes.
   - **Classic** (`/api/generate` on `cnstruct-api`, RebarGenerator `api/main.py`): the user types template inputs, and the RebarGenerator engine returns a barlist. No PDF is read.
   - **PRO** (`components/CnstructPro.tsx` → `proApi.ts`): the user uploads a PDF to `cnstruct-pro-api.fly.dev` (VistaProgram `src/cnstruct_api.py`). The address comes from `VITE_PRO_API_BASE` in `desktop/.env.production`.
3. PRO upload (`POST /api/v1/jobs/upload`) checks the file and **renders the pages only**; this costs nothing.
4. The user clicks **Generate Barlist** (`POST /api/v1/jobs/{id}/extract`). An in-process job runs `src/pipeline.py:run`.
5. `pipeline.run` sends each page through:
   - routing,
   - Vision extraction (Anthropic API),
   - bar takeoff (page map, main Vision call, remediation, legend rows),
   - the parametric dispatcher (solvers, including the Classic cage engine),
   - the calculator,
   - `BarRecord`s,
   - exports (`barlist.csv`, `classic_barlist.json`, HTML, `audit.json`).
6. The PRO UI shows the rows from `barlist.csv` plus any overrides (`GET /rows`). The reviewer can confirm or correct a row (`POST /rows/{i}/review`), bulk-accept (`POST /accept`), and export xlsx or pdf.

### Component status

| Component | Status | Evidence |
|---|---|---|
| Classic engine on the website (`cnstruct-api`) | NOT VERIFIED here | Code present; live state unreachable from here |
| PRO frontend → PRO backend wiring | PARTIALLY VERIFIED | `proApi.ts`, `.env.production`, `fly.toml`; live state unknown |
| PDF render, page routing, auto-OCR | VERIFIED (offline) | Render-only dry run of G06 today; tests |
| Vision extraction (page map, takeoff, crops, remediation, legend) | NOT VERIFIED live on the current branch | Last real model responses in the cache are from 2026-06-10, before the cage work |
| `cage_params` → dimension authority → Classic cage engine | VERIFIED offline only | `tests/test_main_vision_authority.py` (15), `test_cage_params_vision_paths.py` (3), stubbed model |
| Circular and rectangular cage math (vendored Classic) | VERIFIED | sha256 pin + parity tests; G06/G07 blind reproduction 2/2 (n=2) |
| Review-reason propagation | VERIFIED | Commit 06efd61, 20-scenario replay |
| Detailer acceptance of markups or approvals (`reviewer_decisions`) | Engine: IMPLEMENTED and VERIFIED. Connection to the app: **NOT IMPLEMENTED** | No caller passes `reviewer_decisions` |
| Authority and `approval_ready` in CSV, PDF, UI | **NOT IMPLEMENTED** | Present only in `classic_barlist.json` |
| Cage branch deployed to the PRO backend | **NOT IMPLEMENTED or unknown** | Cage commits are in neither `main` nor `deploy/plan-workspace` |
| PRO → Classic barlist handoff (approval and fabrication workflow) | NOT VERIFIED | Separate stores and approval systems (see Part 5) |

---

## Part 2 — PDF extraction (VistaProgram)

All model calls go through `src/llm_claude.py:ClaudeExtractor._call`. That function:

- encodes the image,
- checks the exact-response cache (key = model + max_tokens + prompt hash + image hash),
- calls `_invoke_model` (`messages.create`, temperature 0),
- writes `debug/calls/<n>/` with `prompt.txt`, `request.json`, the image and the result,
- recovers JSON,
- records token usage against the per-job budget.

| # | Stage | Where | Input → Output | API? | Deterministic? |
|---|---|---|---|---|---|
| 1 | Receive PDF | `cnstruct_api.py:upload_job`. Rate limit 20/h per IP, 50 MB, 200 pages, model allowlist `_ALLOWED_MODELS`, which does **not** include `claude-opus-5-5`. Queued with `render_only=True`. | Multipart PDF → job row (SQLite `cnstruct_store.py`) + `/data/.../job_dir` | No | Yes |
| 2 | Render | `ingest.py:render_pdf_to_pages` (PyMuPDF, 300 dpi). `render_integrity.py`, `sheet_identity.py`. | PDF → `pages/page_NNN.png` + frame JSON + text-layer words | No | Yes |
| 2b | Auto-OCR | `pipeline.py` (≤40 vector words → `ingest.ocr_words_for_page`, Tesseract) | Image → words | No | Yes, given the same Tesseract |
| 3 | Page routing | `keywords.py:route_page_for_rebar` | Words → process / skip_noise / skip_low_signal. Sparse pages are processed. | No | Yes |
| 4 | Region records (Milestone 1) | `region_propose.py:propose_regions` → `ClaudeExtractor.extract_region` (1400 tok) per region; `extract_page` (1800) fallback; `merge.py:merge_region_and_page` | Crops → callout records (`structures.csv`, `review_queue.csv`) | **Yes** | No |
| 4b | Detail references | `detail_refs.py:extract_detail_links` (`use_llm_fallback=False` in `pipeline.py`) | Words → detail links | No (LLM fallback disabled) | Yes |
| 5 | Multi-drawing split | `region_splitter.py`: stage 1 OpenCV projection; stage 2 Claude "visual map" (`VISTA_ENABLE_REGION_SPLIT=auto`) | Page → drawing regions | Stage 2 **Yes** | Stage 1 yes |
| 6 | Page map (pass 1) | `bar_takeoff.py:extract_page_map` (900 tok), when `VISTA_TWO_PASS=1` (default) | Page → `{page_type, structures[{name, bbox, governing_detail}]}` | **Yes** | No |
| 7 | Main extraction | `bar_takeoff.py:extract_rebar_data_with_vision` (7000 tok). The prompt comes from `_build_takeoff_prompt` / `bar_takeoff_strategy.py` (archetype sections + retrieval-memory prior block from `VISTA_MEMORY_CORPUS_PATH`). | Page + page map → `{structures[{dimensions, rebar_callouts[], cage_params?, caltrans_params?}]}` | **Yes** | No |
| 8 | Per-structure crops | `bar_takeoff.py:_extract_per_structure_crops` (3500 tok each). Runs instead of stage 7 when ≥3 page-map structures have valid bboxes. | Crops → structures | **Yes** | No |
| 9 | Remediation | `bar_takeoff.py:_identify_missing_structures` → `_remediate_missing_structures` (5000 tok). Runs when the page map has more structures than the extraction (gap >1) or output was truncated. | Missing names → recovered structures | **Yes** | No |
| 10 | Legend and schedules | `_augment_with_legend_rows` (`_extract_legend_rows_with_vision` 1800, `_from_focus_crops` 1100); `schedule_recovery.py:recover_schedule` (vector tables via `schedule_table_extractor.py`, pdfplumber/camelot, then a Vision crop fallback); `schedule_review.py` (evidence-only audit channel) | Legend or table regions → rows | Vision fallback **Yes**; vector path no | Vector path yes |
| 11 | Text oracle | `text_oracle.py:apply_text_oracle`. Checks that claimed bar sizes and spacings exist in the PDF text layer. Skips scanned pages; engine rows exempt. | Callouts + words → `needs_review` flag + `review_reason` | No | Yes |
| 12 | Schema param fallback | `param_extract.py:extract_parameters` (2000 tok), called from the dispatcher when a label matches a known plan but no dims were read | Page + archetype schema → validated params | **Yes** | No |
| 13 | Parametric dispatcher | `parametric_dispatcher.py:apply_parametric_solvers` (Part 3) | Structures → solver rows (replace if HIGH conf, augment if MID) | No | Yes |
| 14 | Calculator | `rebar_calculator.py:generate_full_barlist` (+ `barlist_validator.py`) | Callouts → barlist rows (grid expansion, cut lengths, hoop and loop lengths for non-engine rows) | No | Yes |
| 15 | Records | `bar_takeoff.py:convert_barlist_to_records` → `schema.BarRecord` (confidence score, review tokens) | Rows → `BarRecord` | No | Yes |
| 16 | Cross-page pass | `cross_page_resolver.py` + second-pass takeoff on referenced detail pages | Links → more bars | Second pass **Yes** | Resolver yes |
| 17 | Export | `export.py:export_all` | Records → files (Part 5) | No | Yes |

**How model responses become data.** `_call` does the following, in order:

1. `_clean_json_text` and `_try_extract_first_json_object` (fixes stray inch marks, takes the first JSON object).
2. If that fails, `_try_repair_with_instructor`: one extra text-only call that sends `temperature=0.0`.
3. `coordinate_frames.normalize_boxes` / `transform_payload` map crop coordinates back to the page.

The structures then pass `_filter_structures_for_bar_takeoff`, the text oracle and the dispatcher.

**Live-model status of all API stages: NOT VERIFIED on this branch.** The `cage_params` prompt section and the authority labels have never been produced by a real model.

---

## Part 3 — Dimension authority

These are three separate axes, documented at the top of `src/dimension_authority.py` and in `src/cage_engine.py`.

| Axis | Values | Where it is decided |
|---|---|---|
| Provenance — *how we know it* | OBSERVED, INFERRED, COMPANY_STANDARD, UNRESOLVED | `cage_engine.py` / `rect_cage_engine.py:build_contract`. Every engine input gets a class. COMPANY_STANDARD defaults (e.g. 3" clears, T3 rings, rack braces) and UNRESOLVED fields flag the rows they affect (`_DEFAULTS` table, `classic_payload` → `assumptions`, `review_reasons`). |
| Authority — *who set it* | DESIGN, MARKUP, APPROVED_REVISION, UNKNOWN | From the extraction schema's per-dimension `{verbatim, authority, source_ref, approval_ref, candidates[]}` (`archetype_schemas.py`). Converted by `param_solver_bridge.py:params_to_solver_dims` / `_record_authority` into `_authority` / `_candidates`. |
| Resolution — *can one value govern?* | RESOLVED, CONFLICT, UNRESOLVED | `dimension_authority.py:resolve_field` / `apply_authority` / `summarize` |

### How `resolve_field` decides, step by step

1. A verified APPROVED_REVISION governs. Its `approval_ref` must match a reviewer-supplied `_verified_approvals` entry. Next comes DESIGN. Two different values in the same tier give CONFLICT.
2. If nothing governs, a detailer `_accepted` value (with `accepted_by`) makes that candidate RESOLVED.
3. Several different values give CONFLICT. No value is chosen, and every candidate is kept.
4. Values that all have UNKNOWN authority (plain strings, legacy) are RESOLVED and run, but `approval_ready` = false.
5. A single MARKUP value, or an unverified revision, is used **provisionally**: resolution UNRESOLVED, `provisional=True`.

`apply_authority` handles the outcomes:

- A CONFLICT on a **required** field raises an error, so the solver refuses. The dispatcher's `_cage_refusal_reason` stamps every Vision callout `needs_review` with "cage engine refused: …".
- A CONFLICT on an **optional** field drops the field, and the engine's COMPANY_STANDARD default is used and flagged.

`summarize` reports `approval_ready`, `blocking` and `unknown_authority`.

### Evidence path (VERIFIED offline)

1. Main Vision emits `cage_params`, or the schema fallback emits params.
2. `parametric_dispatcher._cage_params_to_dims`:
   - strips model-written reviewer keys (`_strip_model_reviewer_keys`),
   - validates the params (`validate_params_instance`),
   - checks for conflicts (`detect_conflicts`),
   - converts them with `params_to_solver_dims`.
3. `strip_reviewer_keys` runs on the solver dims.
4. Reviewer decisions are injected **only** from the `reviewer_decisions` argument.
5. `solve_by_code` → `cage_engine.build_contract` / `apply_authority` → Classic `generate_barlist_classic`.
6. `classic_payload` carries provenance, `dimension_authority` and assumptions → callout `classic_engine_row` → `BarRecord.classic_engine_row` → `classic_barlist.json`.
7. Review flags and reasons travel via `needs_review_reason`. The loss at this step was fixed in 06efd61.

### Rejecting AI-generated approvals (VERIFIED offline)

- **Removed:** any key in `_MODEL_FORBIDDEN_KEYS` (`_accepted`, `accepted_by`, `approval_verified`, `verified_by`, `_verified_approvals`, `reviewer_decision(s)`, …), anywhere in `cage_params`, recursively. Each is listed in `cage_params_extraction.rejected_reviewer_keys` and as a problem that reaches the record's `needs_review_reason`.
- **Not trusted:** a model-written `approval_ref` on an APPROVED_REVISION is only a claim. It stays provisional unless a reviewer verifies it.
- **Prompt:** the main prompt also forbids reviewer decisions (`test_main_vision_cage_prompt_teaches_authority_and_forbids_reviewer_decisions`).

### Remaining ways unsupported dimensions can reach fabrication

1. **Authority covers cages only.** `apply_authority` is called only by `cage_engine.py` and `rect_cage_engine.py`. Headwalls (D89A/D89B), the G2 inlet, the vistadetail-template solvers (slab, pad, wingwall, vault …) and plain Vision callouts carry no authority at all.
2. **Provisional values are computed, not blocked.** A MARKUP or UNKNOWN value drives the cage math, with `needs_review` set and `approval_ready=false`. `approval_ready` is not exported to `barlist.csv`, the PDF or the PRO UI.
3. **Review flags can be cleared without any authority check.**
   - `POST /api/v1/jobs/{id}/accept` (bulk) sets `NeedsReview=false` on every row.
   - `POST /rows/{i}/review` with action `confirm` clears it per row.
   - Neither checks authority, provenance, `approval_ready` or reviewer identity. The PRO backend has no per-user identity; it uses a shared key or signed job URLs.
4. **Plain Vision callouts.**
   - Quantities, sizes and lengths read by the model become rows through `rebar_calculator.py`, which expands grids from structure dimensions.
   - The only deterministic hallucination check, the text oracle, is silent on scanned pages. G06, G07 and Carlos are all scans (113, 22 and 4 text-layer characters).
5. **Explanations still lost.** `text_oracle.py` and `caltrans_d89b_headwall.py` write `review_reason`, which the calculator does not carry. The flag survives; the explanation does not.
6. **Retrieval memory.** The production corpus (`VISTA_MEMORY_CORPUS_PATH=/data/retrieval/...`) injects prior-job structure priors into the prompt. The local default corpus holds 14 entries from the G06 job itself.
7. **COMPANY_STANDARD defaults are labelled and flagged, not blocked.** Examples: 3" clears, T3 rings, rack braces, spiral finishing turns.

---

## Part 4 — Classic engine

### There is more than one implementation

| Code | Where | Used by | Notes |
|---|---|---|---|
| **RebarGenerator `vistadetail/engine`** (120 .py files on `main`) | `RebarGenerator/vistadetail` | Live Classic website: `api/main.py:_generate_bars` → `calculator.generate_barlist(..., call_ai=False)` from the desktop app | The source of truth for Classic |
| **Vista's vendored `vistadetail/`** (82 files) | `VistaProgram/vistadetail` | PRO solvers | Only 25 files are byte-identical to RB `main`. 41 differ (most templates and rules, `calculator.py`, `units.py`). 16 are Vista-only (spread_footing, retaining_wall, sound_wall, `classic_parity.py`, …). 54 RB-only (GT/GO/OL inlets, `standees.py`, `edge_bars.py`, …). It is an **old fork**, not a copy. |
| **Pinned cage subset** | `vistadetail/UPSTREAM_CAGE.json`, enforced by `tests/test_cage_engine.py` | `cage_engine.py` / `rect_cage_engine.py` via `classic_parity.generate_barlist_classic` (Circular and Rectangular Cage only) | The pins match RB branch **`cage/effective-spacing-validation`**, not RB `main`. On `main`, 4 pinned files differ: `cage_rules.py`, `cage_lingo.py`, `rectangular_cage.py`, `rectangular_cage_rules.py`. The RB working tree on `main` has uncommitted copies of these that match the pins. |
| **Vista-native solvers** | `caltrans_headwall.py` (D89A), `caltrans_d89b_headwall.py`, `caltrans_g2_inlet.py`, `vault_handoff.py` | PRO | Separate Python implementations. Classic has its own headwall and G2 templates, so this is **duplicated math**. |
| **Vista calculator** | `rebar_calculator.py` (`calculate_bar_quantity`, `calculate_bar_length`, `_compute_circular_hoop_length_inches`, `_compute_cage_loop_length_inches`, …) | PRO, for every non-engine Vision callout | A third set of length and quantity math, including cage hoop math, outside Classic |

### Answers

- **Source of truth for fabrication math:** RebarGenerator. For cages specifically, it is the RB branch `cage/effective-spacing-validation` (c5451ef … d6d2c41), which is **not merged** into RB `main`.
- **How Vista calls Classic:**
  - Cages: `cage_engine.run_classic_engine` → `vistadetail.engine.classic_parity.generate_barlist_classic(CageTemplate(), inputs, log)`. Rows are copied losslessly into `classic_engine_row`.
  - Other templates: `vista_engine_adapter.VistaTemplateSolver` → the vendored fork's `calculator.generate_barlist`.
- **Does the live website use the same engine?** For cages, **almost certainly not identical**, and NOT VERIFIED.
  - The website runs whatever RB commit is deployed (unknown). RB `main`'s cage rules differ from the files Vista pins.
  - For other structures, Vista runs a divergent fork.
- **Version sync:** manual re-vendoring plus sha256 pins, for **cage files only**. No sync mechanism exists for the other 41 differing files.
- **Duplicated calculations:**
  - Headwall (D89A/D89B) and G2 inlet exist in both Vista-native and Classic.
  - `rebar_calculator` cage hoop and loop math exists alongside Classic cage math.
  - The vendored fork's templates exist alongside the current RB templates.

---

## Part 5 — Barlist and exports

`BarRecord` (`src/schema.py`) is built in `bar_takeoff.py:convert_barlist_to_records`.

- **Marks:** the model or the engine provides them; Classic numbers them for cages.
- **Size, quantity, shape, bend type, DimA/B/C/G, hooks, estimated, fabricator and final cut lengths:** from the engine row, or from `rebar_calculator`.
- **Confidence:** a heuristic deduction score.
- **`needs_review`, `needs_review_reason`:** local tokens plus the row's own reasons.
- **Evidence:** text, bbox, source-evidence JSON, conflicts.
- **`classic_engine_row`:** the full Classic payload, for cages only.

| Field | `classic_barlist.json` (cages only) | `barlist.csv` (feeds the PRO UI) | PRO PDF (`/export/pdf`) | PRO xlsx | HTML (`barlist_interactive.html`, `interactive_report.html`) | `audit.json` |
|---|---|---|---|---|---|---|
| Mark, size, qty | ✔ | ✔ | ✔ | ✔ | ✔ | ✘ (no bar records) |
| Cut length | ✔ (formatted) | ✔ (`EstimatedCutLength`, `FabricatorCutLength`, …) | **✘**: `_PDF_COLS` asks for `EstCutLength`, which is not a CSV column, so it is silently dropped (static read; not executed) | Sheet 1 ✔ (all columns); sheet 2 "Vista Steel" asks for `EstCutLength`/`FabCutLength`, so likely blank | ✔ | ✘ |
| Bend geometry | ✔ all legs A–O + bend type | Partial: DimA/B/C/G + hooks only (no D/J/K/O legs) | DimA/B + BendType only | DimA/B/C/G | Partial | ✘ |
| Weight | ✔ `weight_lb`, `total_weight_lb` | **✘** no weight column | ✘ | ✘ | ✘ | ✘ |
| Evidence | Provenance + inputs | ✔ `EvidenceText`, `BBox`, `SourceEvidenceJson` | ✘ | ✔ | ✔ | Partial |
| Review flag | Engine `needs_review` only | ✔ `NeedsReview` | ✔ | ✔ | ✔ | Counts |
| Review explanation | Engine `review_reasons` only. The dispatcher reason fixed in 06efd61 reaches the CSV, **not** this file. | ✔ `NeedsReviewReason` | ✘ | ✔ | ✔ | ✘ |
| Provenance / authority / `approval_ready` | ✔ | **✘** | ✘ | ✘ | ✘ | ✘ |
| Approval status | ✘ | Overrides (`NeedsReview=false`) in SQLite, not in the CSV | Reflects overrides | Reflects overrides | ✘ | ✘ |

**Website:** the PRO UI reads `barlist.csv` plus overrides only. It never reads `classic_barlist.json` (no references in `desktop/src`). Classic approval (`/api/history/approve`, RB) is a separate system in a separate store.

**Where information is lost:**

1. Authority, provenance and `approval_ready`: lost at `barlist.csv`, the primary product surface.
2. Weight: lost at `barlist.csv`.
3. Legs D/J/K/O: lost at `barlist.csv`.
4. Cut length: lost in the PRO PDF.
5. Explanations from the text oracle and D89B (`review_reason` key).
6. `audit.json` has no bar records.

---

## Part 6 — Live CNStruct website

The **source is in this workspace**. Its **live deployment state is NOT VERIFIED**: the hosts were unreachable from the sandbox.

| Item | Finding |
|---|---|
| 1. Frontend | `RebarGenerator/desktop`: Vite + React + TypeScript, Clerk (`@clerk/clerk-react`), three.js. Vercel (`desktop/vercel.json`, SPA rewrite); also a Tauri desktop shell (CORS lists `tauri://localhost`). `RebarGenerator/website` is a separate Next.js site. |
| 2. Backends | **Classic:** FastAPI `RebarGenerator/api/main.py` (gunicorn/uvicorn), Fly app `cnstruct-api`, Clerk RS256 auth (`CLERK_DOMAIN=clerk.cnstruct.io`), Stripe billing. **PRO:** FastAPI `VistaProgram/src/cnstruct_api.py`, Fly app `cnstruct-pro-api` (`VistaProgram/fly.toml`, `Dockerfile`). |
| 3. PRO upload endpoint | `POST /api/v1/jobs/upload` (render only), then `POST /api/v1/jobs/{id}/extract` (paid). Default model `claude-sonnet-4-5-20250929` (`proApi.ts:uploadProJob`). |
| 4. PDF pipeline | `cnstruct_tasks.py:process_job` → `_run_job` → `src/pipeline.py:run` (Part 2) |
| 5. Classic integration | PRO cages call the **vendored** Classic engine in-process. The PRO backend never calls the live Classic API (`cnstruct-api`). Classic API ↔ PRO link: only `GET /api/pro/job-token/{job_id}` (`api/pro_signing.py`), which mints HMAC-signed job URLs. |
| 6. Deployment config | `fly.toml` for both apps (sjc). PRO: one machine, 2 GB, volume `/data`, health `/api/v1/health`. `.env.production` sets `VITE_API_BASE=https://cnstruct-api.fly.dev` and `VITE_PRO_API_BASE=https://cnstruct-pro-api.fly.dev`. |
| 7. Background jobs | PRO runs in-process threads (`--redis-url local://inproc`), single machine by design (SQLite + in-process queue). `cnstruct_worker.py` (RQ) exists for Redis but isn't used in the Fly config. |
| 8. Drawing storage | Fly volume `/data` (job dirs, SQLite `cnstruct.db`, retrieval corpus). Classic orders and files are in RB's own DB. |
| 9. API credentials | `ANTHROPIC_API_KEY` and `CNSTRUCT_API_KEY` are Fly secrets. The PRO API is protected by `_ApiKeyMiddleware` (shared `X-API-Key`, described in code as "an abuse deterrent, not a secret") plus signed job URLs. **No per-user identity on the PRO backend.** `.env.production` sets no `VITE_PRO_API_KEY`. Whether `CNSTRUCT_API_KEY` is set live is unknown; if it is, header-based PRO fetches from the web app would need another path. |
| 10. Is VistaProgram connected? | **Yes, by design**: PRO mode talks to the VistaProgram backend. **But the cage work is not deployable as-is:** `cage/pro-classic-engine` is 33 commits ahead of VistaProgram `main` (1fb29e2, 2026-08-27). Neither `main` nor `origin/deploy/plan-workspace` (1944bf2) contains any cage commit (88e6b24 onward). Which commit is live is NOT VERIFIED. Also, `_ALLOWED_MODELS` does not include `claude-opus-5-5`. |

---

## Part 7 — The Sonnet vs Opus experiment (`out/live_comparison/run_live.py`)

| Check | Result |
|---|---|
| Sonnet uses the production client | ✔ `LedgerExtractor` = unmodified `ClaudeExtractor` (temperature 0), usage recorded after each call |
| Opus uses the benchmark client | ✔ `BenchmarkModelExtractor` with `opus55_high`: no temperature (Opus 5.5 rejects non-default), `output_config.effort=high`, `max_tokens + 16000` thinking headroom |
| Shared downstream | ✔ Only `src.pipeline.make_extractor` is swapped in-process. Prompts, image encoding, cache, JSON recovery, dispatcher, Classic, calculator and exports are shared. |
| Fresh caches | ✔ `VISTA_LLM_CACHE_DIR=<out>/llm_cache`; the runner refuses a non-empty output directory |
| No retrieval contamination | ✔ empty corpus (the default corpus has 14 G06 entries) |
| Same Classic engine | ✔ same process and vendored engine (sha256-pinned) |
| Cost and token limits | ✔ `CNSTRUCT_TOKEN_BUDGET_PER_JOB` (checked after each call) + ledger USD cap (checked before each call). Each can overshoot by one call. |
| Same rendering | ✔ $0 dry run: byte-identical page images; run settings differ only by model and paths |

### Differences that affect fairness

1. Sampling: temperature 0 vs default.
2. Thinking and effort: none vs adaptive at high.
3. Output budget: Opus gets +16k tokens per call, so Opus is less likely to hit truncation, which itself triggers remediation.
4. Retry policy: production retries 4× with 2/5/10 s waits on 429/connection errors. Bench retries 4× with 5/15/40 s and also on 5xx. Failures aren't billed.
5. JSON repair: on Opus it would fail (it sends `temperature=0`). The failure is caught and logged.
6. Downstream prompts depend on each model's own page map, so later prompts can differ. That is expected.
7. One sample per model.
8. OCR words come from the Mac's Tesseract if installed. They feed the prompt but are identical for both runs.

---

## Part 8 — Current limitations (prioritized)

**A. Drawing interpretation**

1. No live run on this branch.
   - It is unknown whether a real model emits `cage_params` or labels authority correctly.
   - The last real responses are from June, before the cage work.
2. Coverage is cage-centric. Authority and Classic parity exist only for circular and rectangular cages. Everything else is Vision callouts through `rebar_calculator`, or older solvers.
3. Scanned drawings get no deterministic cross-check (the text oracle is skipped).

**B. Engineering calculations**

1. Multiple engines (see the Part 4 table):
   - the vendored fork has 41 files differing from RB `main`,
   - Vista-native headwall and G2 duplicate Classic,
   - `rebar_calculator` has its own cage and hoop math.
2. The cage source of truth sits on an unmerged RB branch. The live Classic site likely runs different cage rules.
3. Known gaps, all flagged:
   - spirals over 60 ft need splicing,
   - end and 135° hooks can't be represented,
   - finishing-turn convention,
   - rectangular T1/T2 per-leg mapping,
   - G07 detail 1/S3.1 is missing.

**C. Evidence and authority**

1. `approval_ready`, authority and provenance never reach the CSV, the PDF or the UI.
2. Provisional and UNKNOWN values compute fabrication rows (flagged only).
3. `review_reason` is still lost from the text oracle and D89B.

**D. Human review**

1. There is no reviewer path for authority. `reviewer_decisions` has no API or UI caller, so markups can never be properly accepted, and approvals never verified.
2. Bulk `/accept` and per-row confirm clear `NeedsReview` without authority checks or reviewer identity.

**E. Export and fabrication**

1. Weight is missing from `barlist.csv`, the PDF and the xlsx.
2. Legs D/J/K/O are missing from the CSV.
3. The PDF drops cut length (`EstCutLength` column-name mismatch; static finding).
4. No PRO → Classic handoff into Classic's approval, order and export path (DXF/IFC/XML/ASA).

**F. Website integration**

1. The cage branch is not on any deploy branch.
2. The PRO backend has no per-user auth, runs on a single machine with SQLite, and is unreachable for verification from here.
3. The model allowlist is out of date (no Opus 5.5; Sonnet 4.5 is deprecated per Anthropic's pricing page).

**G. Testing and validation**

1. Gold is tiny: independent detailer gold for cages is n=2 (G06, G07), and G07 is circular, because the Rectangular template was built on the G07 drawing.
2. Vision tests are stubbed: they prove plumbing, not reading.
3. No end-to-end test from the website.

---

## Part 9 — Architecture map (as implemented)

```
                    app.cnstruct.io  (RebarGenerator/desktop, Vite+React, Clerk, Vercel)
                     |                                   |
            Classic mode                              PRO mode  (proApi.ts)
                     |                                   |
                     v                                   v
   cnstruct-api (RB api/main.py, Fly)        cnstruct-pro-api (VistaProgram src/cnstruct_api.py, Fly)
   Clerk auth, Stripe, history/approve          shared X-API-Key / signed job URLs   [no per-user auth]
   RB vistadetail engine (main @ ?)             SQLite + in-process jobs, /data volume
     ^   |                                           |
     |   +-- /api/pro/job-token ----signed URLs----->|   (only link between the two backends)
     |                                               v
     |                                   POST /upload -> render only (PyMuPDF)          [$0]
     |                                   POST /extract -> pipeline.run
     |                                               |
     |                                               v
     |                     routing / auto-OCR -> Vision (Anthropic API, Sonnet 4.5 default)
     |                     page map -> main takeoff | per-structure crops -> remediation
     |                     legend/schedule (vector first) -> text oracle (vector pages only)
     |                                               |            [LIVE MODEL: NOT VERIFIED on cage branch]
     |                                               v
     |                     parametric_dispatcher
     |                       |-- cage_params / schema fallback -> dimension_authority  [cages only]
     |                       |      -> vendored Classic cage engine (pinned to RB cage branch, UNMERGED)
     |                       |-- D89A/D89B/G2/vault: Vista-native solvers           [duplicate math]
     |                       |-- other templates: vendored vistadetail FORK         [diverged from RB main]
     |                       `-- no solver: Vision callouts -> rebar_calculator     [no authority]
     |                                               |
     |                                               v
     |                     BarRecord -> barlist.csv (no weight/authority) + classic_barlist.json (cages)
     |                                               |
     |                                               v
     |                     PRO review UI: rows from barlist.csv + overrides
     |                       confirm / correct / BULK ACCEPT  (no authority gate, no reviewer identity)
     |                       reviewer_decisions -> dispatcher   X  NOT CONNECTED
     |                                               |
     |                                               v
     |                     PRO exports: CSV / xlsx / PDF (PDF drops cut length; no weight)
     |                                               |
     X  PRO -> Classic approval / order / DXF-IFC-XML export:  NOT CONNECTED
```

---

## Part 10 — Recommendations

1. **How much of Vista works today?**
   - The deterministic half works and is well tested offline: rendering, routing, dispatcher, cage authority, Classic cage parity, records and review-reason propagation (1040 tests pass).
   - The model half (reading real drawings on this branch) is unverified.
   - The cage work is not on any deploy branch, so customers are not using it.
2. **Biggest technical gap:** no closed review loop. Authority and `approval_ready` stop at `classic_barlist.json`. The UI can bulk-accept anything, and there is no way for a detailer to accept a markup or verify an approval (`reviewer_decisions` has no caller).
3. **Biggest accuracy risk:**
   - Fabrication math outside the pinned cage subset: the diverged vendored fork, the duplicate headwall/G2 solvers, and `rebar_calculator`'s own lengths.
   - Plain Vision callouts on scanned sheets with no deterministic cross-check.
   - Separately, the cage source of truth lives on an unmerged RB branch, so Classic web and PRO can disagree on the same cage.
4. **Integrate into the existing PRO interface without rebuilding it?** Yes. The PRO UI, endpoints, job model and review actions exist. The work is additive:
   - surface `classic_barlist.json` (authority, provenance, `approval_ready`, weight, legs),
   - add an accept/verify action that writes `reviewer_decisions` and re-runs the solver,
   - gate bulk accept on `approval_ready`.
5. **Smallest safe path to a private beta:**
   1. Finish the live G06/G07/Carlos runs.
   2. Merge the RB cage branch into RB `main` and re-pin.
   3. Merge the Vista cage branch into the deploy branch, behind a cage-only feature flag for invited accounts.
   4. Add per-user identity on the PRO backend (Clerk, like `cnstruct-api`).
   5. Show authority and `approval_ready` in the row view.
   6. Block bulk accept and export while `approval_ready=false`.
   7. Fix the PDF cut-length column and add weight.
   8. Keep everything else labelled "draft — detailer review required".
6. **Right after the Sonnet vs Opus experiment:**
   1. Score both runs against Dane's G06 barlist and the drawing, not against earlier engine output.
   2. Decide the model, update `_ALLOWED_MODELS` / the default, and (for Opus) make the production client omit temperature. That one-line client change goes through review.
   3. Repeat on G07 and Carlos before any beta decision.

---

## Summary

**Architecture in one paragraph.** app.cnstruct.io (RebarGenerator/desktop) talks to two backends:

- **Classic** (`cnstruct-api`, RebarGenerator engine, typed inputs, Clerk).
- **PRO** (`cnstruct-pro-api`, VistaProgram): PDF → Vision (Anthropic) → dispatcher → solvers → `BarRecord` → CSV-driven review UI.

Only cages run the pinned Classic engine with dimension authority. Everything else uses a diverged fork, Vista-native solvers, or Vision callouts plus Vista's own calculator. Authority stops at `classic_barlist.json` and never reaches the reviewer.

**Five most important findings**

1. The cage branch (engine routing, authority, review reasons) is on **neither** VistaProgram deploy branch, and its Classic source is an **unmerged** RebarGenerator branch. The live site cannot be running it as-is.
2. **Multiple engines:** Vista's vendored `vistadetail` is a fork (41/82 files differ from RB `main`), plus duplicate headwall/G2 solvers and calculator math. Only 10 cage files are pinned.
3. **Authority is invisible to reviewers:** `approval_ready`, authority and provenance exist only in `classic_barlist.json`. The PRO UI reads `barlist.csv`, and bulk `/accept` clears flags with no authority gate or reviewer identity.
4. **Exports lose fabrication data:** no weight in CSV, PDF or xlsx; legs D/J/K/O missing from the CSV; the PDF asks for a non-existent `EstCutLength` column (static finding).
5. **Live reading is unverified:** there have been no real model runs on this branch, the text oracle is inactive on scans, and the production model allowlist excludes Opus 5.5.

**Three highest-priority next steps**

1. Run and score the G06 Sonnet-vs-Opus comparison (then G07 and Carlos) against Dane's barlists.
2. Consolidate the engine source of truth: merge RB `cage/effective-spacing-validation` → RB `main`, re-pin, and decide how the forked templates are re-vendored or retired.
3. Close the review loop in the existing PRO UI:
   - surface authority, `approval_ready` and weight,
   - add the detailer accept/verify action that feeds `reviewer_decisions`,
   - block bulk accept and export until `approval_ready`.
