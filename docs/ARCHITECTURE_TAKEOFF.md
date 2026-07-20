# Takeoff Platform Architecture

**North star:** a user uploads bid plans (structural PDFs) and receives a
reviewed, fabrication-grade barlist in the Vista Steel form —
`Qty | Size | Grade | Length | Mark | Type | A B C D E F G H` — the same
artifact a detailer produces by hand today.

This document is the working architecture, data contracts, and roadmap.
It is grounded in a real matched pair: the Yara Port Hueneme stormwater
vault bid set (2 sheets, GAI Consultants) and Dane Rios' hand-produced
barlist for the same job (see `data/gold/yara/`).

---

## 1. The governing insight (the Yara proof)

Comparing the bid drawings to the detailer's barlist for the same job:

- The detailer read **~a dozen values** off the drawing: box dimensions,
  wall/slab thicknesses, `#8 @ 10" o.c. EF` style callouts, cover,
  penetration sizes.
- Everything else — **400+ bars in 9 member groups, their counts, cut
  lengths, bend types (2/3/27), A–H leg dimensions — was computed**, using
  the lap-splice table, cover deductions, hook returns, and shop
  conventions.
- **4 of the 9 member groups (standees, wall spreaders, drain supports,
  opening trim) appear NOWHERE on the drawings.** They come from shop
  standards. No vision model at any quality level can extract a bar that
  is not drawn.

Therefore the system is **not** "read the bars." It is:

> **classify the structure → extract a handful of parameters →
> deterministically compute the barlist (including the undrawn bars) →
> gate + review with evidence → capture corrections.**

The perception layer is a replaceable component. The knowledge layer is
the product.

---

## 2. Layers

| # | Layer | What it does | Status |
|---|---|---|---|
| 0 | **Ingest** | PDF render (300 dpi), vector text, auto-OCR fallback, page routing | ✅ `src/ingest.py`, `src/keywords.py` |
| 1 | **Structure detection & triage** | Find drawing regions / structures; spec-sheet vs work-sheet triage | ◐ keyword regions exist (`src/region_propose.py`, `src/region_splitter.py`); visual detector for graphical regions (bend diagrams, schedule tables, section cuts) is the known gap |
| 2 | **Archetype classification** | Route each structure to an archetype (catch basin, cage, pad, headwall…) | ◐ `src/bar_takeoff_strategy.py` (`guess_archetype`) — keyword-based today; the fine-tune candidate of the future |
| 3 | **Parameter extraction** | Per archetype, read a typed schema of ~10–20 values (dims, callouts, cover, penetration list) with verbatim evidence | ◐ contracts in `src/archetype_schemas.py`; extraction prompts to be schema-constrained per archetype |
| 4 | **Template library** (THE MOAT) | Deterministic solvers per archetype: geometry math, bend-type stamping, laps/hooks, **shop conventions** | ◐ ~30 templates in `vistadetail/engine/templates/`; verified gaps (see `src/archetype_eval.py` results); catch-basin template pending Dane's conventions (`docs/DANE_QUESTIONS.md`) |
| 5 | **Verification gates** | Bend-dim gate, cross-view conflict detection, spacing×extent sanity, weight sanity → job graded green/yellow/red | ◐ bend-dim gate ✅ (`vistadetail/engine/bend_types.py::validate_bar_row_dims`), conflict fields exist on rows; grading rollup to build |
| 6 | **Review UI + evidence** | Every bar clickable to its drawing region; edits captured; job signed off by an estimator | ◐ HTML barlist viewer + `review_dashboard.csv` exist; edit-capture hooks to add |
| 7 | **Correction capture (flywheel)** | Every prediction and every estimator edit logged as schema-stable events; exports training pairs | ✅ `src/correction_capture.py` (this commit), wired into `src/pipeline.py` |
| 8 | **Model strategy** | Provider-swappable perception; frontier API → retrieval few-shot → LoRA fine-tune → local | ✅ seam in `src/llm_claude.py` (`_invoke_model`, `GLMExtractor`, `make_extractor`); bake-off harness = regression suite |

Legend: ✅ built · ◐ partial

---

## 3. Data contracts

### 3.1 Archetype parameter schema (extraction → solver)

Defined in `src/archetype_schemas.py`. One JSON schema per archetype;
values are **verbatim strings from the drawing** (e.g. `13'-2"`,
`#8 @ 10" O.C. EACH SIDE, VERTICAL`) so extraction is auditable;
normalization to inches happens deterministically downstream. Every
reinforcement callout carries its `verbatim` text and the view it was
read from (`evidence_view`) so a reviewer can check it in seconds.

Design rules:
- `additionalProperties: false` everywhere (structured-outputs friendly).
- Missing ≠ guessed: absent values stay absent and flag review.
- Conflicting values across views (e.g. `#6` vs `#8` wall horizontals in
  two sections) are BOTH recorded → conflict gate, never silently picked.

### 3.2 Correction-capture event (the flywheel record)

Defined in `src/correction_capture.py` (`SCHEMA_VERSION = 1`). One JSONL
event per prediction / correction / confirmation:

```json
{
  "schema_version": 1,
  "event": "prediction | correction | confirmation",
  "ts": "ISO-8601",
  "job_id": "...",
  "run_id": "...",
  "row_key": "sha1 of identity fields",
  "source": "extraction | engine | manual",
  "archetype": "rect_vault | ... | null",
  "page_number": 4,
  "evidence": {"bbox_xywh": [x,y,w,h], "evidence_text": "...", "out_dir": "..."},
  "predicted": { …barlist row fields… },
  "corrected": { …full corrected row… },
  "reason": "free text",
  "corrector": "initials"
}
```

`export_training_pairs()` joins predictions with their corrections /
confirmations into `(input evidence, predicted, corrected)` pairs — the
single asset that powers retrieval few-shot immediately (useful from
~20–50 pairs) and LoRA fine-tuning later (decisive at ~500–1,000 pairs).

### 3.3 Barlist row (output contract)

Unchanged: `docs/OUTPUT_CONTRACT.md` + the Vista form columns
(`vistadetail/engine/calculator.py::barlist_to_rows`). The product's
output is the form Dane already signs.

---

## 4. Model strategy ladder

| Rung | What | Trigger to move up |
|---|---|---|
| 1 | **Frontier API prompting** (Claude, today) with per-archetype structured outputs | now |
| 2 | **Retrieval few-shot**: inject k most-similar solved (evidence → row) pairs from the correction bank into the prompt | ~20–50 banked pairs (published gain: +5–7% F1 over static prompts) |
| 3 | **LoRA fine-tune small open VLM** (Qwen-VL / GLM-4.6V-Flash class) on the shrunken task (classify + parameters), scored by the bake-off harness | ~200–1,000 banked pairs; training cost ≈ $10/experiment |
| 4 | **Local deployment** of the fine-tune (privacy: drawings never leave the building) | rung 3 passes regression head-to-head |

Evidence base: Florence-2 fine-tuned on **400** engineering drawings beat
zero-shot frontier models by +52% F1 (arXiv 2411.03707); Donut hit 93.5%
F1 on drawing-crop parsing (arXiv 2506.17374). Provider seam + bake-off
harness in this repo make each rung an empirical decision, not a bet.

---

## 5. Roadmap

### Phase 1 — Vista-internal (now → ~3 months)
- ✅ Correction capture wired (this commit) — **every week uncaptured is
  training data lost.**
- Catch-basin template built against Dane's confirmed conventions
  (`docs/DANE_QUESTIONS.md` is the spec; `data/gold/yara/` is the gold).
- Fix pad/cage template gaps found by `src/archetype_eval.py`.
- Job grading (green/yellow/red) + per-archetype F1 dashboard.
- Mine job history → rank archetypes by frequency → template roadmap.
- **Exit criteria:** Yara-class job reproduces Dane's barlist ≥0.95 F1
  from extracted parameters; ≥3 archetypes green.

### Phase 2 — Assisted product (3 → 9 months)
- Upload → draft barlist → review → export, for **site & utility
  structures** only (vaults, cages, pads, culverts, headwalls, walls).
- Conventions become **per-tenant configuration** (another shop's
  standee rules differ from Vista's).
- Review UI edit-capture = the labeling tool; retrieval few-shot on.
- **Exit criteria:** >50% of supported-archetype rows untouched in
  review; correction bank >500 pairs.

### Phase 3 — Train, localize, cheapen (9+ months)
- LoRA fine-tune on banked pairs → bake-off vs frontier → if it holds,
  local deployment (~$2.5K box runs a 9B VLM).
- **Exit criteria:** fine-tune ≥ frontier on regression suite; per-page
  marginal cost ≈ power.

---

## 6. KPIs

- `macro_qty_size_f1` / `micro_qty_size_f1` (existing regression) —
  now also **per archetype** and per bend type
  (`bend_type_breakdown.csv`).
- % rows edited in review (per archetype) — the product metric.
- Touchless rate (jobs graded green whose review changed nothing).
- Correction-bank size (pairs) — the flywheel gauge.
- $/page and minutes-to-draft.

## 7. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Other firms' drawings noisier than gold | augmentation at fine-tune time; yellow/red gating; assisted mode |
| Bid→approved drawing churn (>10% content changes) | re-run + row-level diff against prior run (row_key makes this cheap) |
| Convention wrongly hardcoded | conventions are data (per-tenant config), never code; Dane sign-off per rule |
| Liability | output is labeled Estimate; review gate mandatory; evidence traceability per row |
| Silent regression | frozen gold suite + archetype_eval as CI gate |
