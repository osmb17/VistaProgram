# Vision Baseline Scope and Capture Contract

Version 1. Evaluation data and human annotation workflow only. Extraction and
the existing v2 evaluator are unchanged. No model calls occur in this tool.

## Files and Ownership

| File | Owner / purpose |
| --- | --- |
| data/vision/baseline20/manifest.json | Mechanical benchmark identity and unchanged transcription snapshot |
| data/vision/baseline20/annotations.json | Human drawing/document scope and field judgments |
| data/vision/baseline20/review.csv | Editable human row/field worksheet; not a transcription editor |
| data/vision/baseline20/run_contract.json | Run-specific independently pinned call inventory |
| data/vision/baseline20/historical_readiness.json | Historical observation, not expected-call truth |
| src/vision_baseline.py | Offline seed, CSV import, readiness check and eligibility export |

The manifest describes the benchmark, not model output. Observed calls exist
only in readiness reports. An observed-call list never proves inventory
completeness. The initial run contract is deliberately unresolved.

## Manifest Schema

Root: version=1, benchmark_id, selection:{path,sha256}, corpus:{path,sha256,
entry_count,index_complete}, cases:[].

Each case contains:

- case_id: the unique input PDF filename stem.
- pdf:{path,sha256}: original drawing/document identity.
- expected_barlist:{path,sha256}: existing transcription CSV, never rewritten.
- expected_barlist_pdf:{path,sha256}: the original detailer barlist document.
- pages:[{page,width_pt,height_pt}]: mechanically read PDF metadata, one-based.
- verification_status and scope_annotation_status: initial snapshot states.
- notes and coverage_axes: existing selection notes copied without interpreting
  them as drawing truth.
- rows:[{row_index,transcription,transcription_verified}]: zero-based CSV indices,
  verbatim parsed cells (including original ambiguity/review metadata), and the
  existing verification state.
- retrieval:{retrieval_overlap,matching_entries,match_policy,invalidates_benchmark}:
  exact source-ID overlap only.

The transcription's Page column belongs to the EXPECTED BARLIST document. It is
not an input drawing page or Vision scope assignment. No field in this manifest
asserts that a final barlist value was visible to Vision.

Absolute source paths make the local fixture explicit. Relocating the benchmark
requires mechanical reseeding/rebinding, not editing source hashes to bypass
checks. The seed command never overwrites an existing populated output.

## Visibility Vocabulary

| State | Precise meaning |
| --- | --- |
| visible_direct | The exact value is printed or depicted in the image available to the call |
| visible_derived | A human can derive it from visible information, but the exact final value is not explicitly printed |
| computed_downstream | The intended pipeline contract deliberately reserves the value for deterministic calculation |
| not_present | The information is unavailable in that identified scope |
| ambiguous | A human cannot confidently identify a single value from the scope |
| unresolved | Human annotation has not been completed |

Every expected BarSize, Quantity, BarMark and Spacing field gets its own state,
scope_ids, should_vision_produce (yes/no/unresolved), and independent evidence.
computed_downstream, not_present and ambiguous require should_vision_produce=no
for this direct-transcription benchmark. Missing expected values cannot support
visible_direct accuracy merely because an annotator selected that state.

Visibility annotation and expected-value availability are separate. For example,
a human may mark spacing visible_direct while the existing CSV has no Spacing
value. The checker preserves that judgment, reports zero expected/scored support
for spacing, and never supplies a value. Other independently supported fields
may still be measurable. A row with no eligible expected fields cannot pass the
v2 bridge merely because its scope review is complete.

The richer vocabulary is preserved in annotations and evaluator exports.
visible_direct + yes maps to v2 drawing_visible. visible_derived is NOT collapsed
into ambiguous or computed: its source state remains visible_derived, and it maps
conservatively to eligibility_unresolved in v2, excluding it from direct-read
accuracy. Other mappings are computed_downstream -> computed_downstream,
not_present -> not_represented, ambiguous -> ambiguous, unresolved -> unresolved
eligibility. A resolved derived annotation does not imply a measurable raw field.

## Human Scopes and Row Relationships

Annotation root: version=1, benchmark_sha256, cases keyed by case_id.

Each case has scope_annotation_status, scope_review, scopes, rows,
negative_scope, and evaluation_sets.

Scopes are human-authored objects:

~~~json
{
  "scope_id": "detail-A",
  "page": 1,
  "bbox_pdf_points": [20, 30, 160, 120],
  "review": {
    "reviewed_by": "human name",
    "reviewed_at": "ISO date/time",
    "basis": "drawing_document",
    "evidence": "independent sheet/detail reference and review note"
  }
}
~~~

Coordinates are [x,y,width,height] in displayed PDF-page points, top-left origin,
matching PyMuPDF page.rect, not pixels or model bboxes. The checker reads page
dimensions only. It does not interpret a drawing or assign rectangles.

Each row has scope_verified, review, relationships, and four field annotations.
Each relationship names scope_id, relation, and independent evidence:

| Relation | Meaning |
| --- | --- |
| directly_visible_in_scope | The expected row itself is directly depicted |
| supported_by_scope | The scope contributes evidence, possibly only some fields |
| requires_other_scope | This additional named drawing location is needed |
| computed_downstream | The row is a downstream result, not a direct row-transcription target |
| scope_unresolved | The human row/scope review is not complete |

A row may name multiple locations and field-level subsets. A two-location row
can be benchmarked when the selected call image contains both locations.
Keep genuinely cross-page/multi-image dependencies in the annotations; do not
pretend one crop contains them. The existing v2 one-page, one-to-one row evaluator
cannot merge complementary fragments into one row. Such unsupported mappings
remain NOT_READY. Fully downstream-only rows also remain unscored rather than
becoming fabricated raw targets. Separate already-supported disjoint scopes
where appropriate; do not change labels to force eligibility.

evaluation_sets contain id, scope_ids, expected_rows. They assert exhaustive
target scope independently of predictions. Expected rows cannot appear twice.
Different crop scopes with non-equivalent visibility must use disjoint sets;
the gate refuses pooled visibility that only exists in the union of images.

Zero-label cases require an explicit negative_scope:{scope_verified,scope_ids,
review}. Empty labels alone never establish that no rows should be visible.

## Human Workflow

1. Start from annotations.json and review.csv. Do not seed from VLM outputs.
2. A human/detailer opens the original INPUT drawing/document and identifies
   pages/details and scope rectangles. Record these in annotations.json.scopes
   with drawing_document review evidence.
3. For each existing expected row, enter its relationship(s) to those scopes.
   In review.csv, relationships_json is a JSON list; field_scope_ids is a JSON
   list. Multiple references are allowed.
4. For each field choose one of the six visibility states, should_vision_produce,
   its scope IDs, and evidence. Ask whether the exact value is printed, is only
   derivable, or belongs to the deterministic calculator. Leave uncertainty
   explicit; do not turn an ambiguous value into a direct read.
5. The CSV repeats row-level review cells on all four field lines. Keep those
   cells consistent. Set scope_verified=true only after human scope review.
   Case-level scope_review, scope_annotation_status and evaluation_sets are
   maintained in annotations.json. Zero-row review is also in that JSON.
6. Import the worksheet into a NEW annotation directory:

~~~bash
python -m src.vision_baseline import-review \
  --manifest data/vision/baseline20/manifest.json \
  --annotations data/vision/baseline20/annotations.json \
  --review-csv data/vision/baseline20/review.csv \
  --out /tmp/baseline20-human-review-01
~~~

The import checks every expected value, original ambiguity string and
transcription_verified cell against the manifest. Edits to those read-only
cells, duplicate/missing entries or conflicting repeated row cells fail.
The import changes only annotation data. It does not mark annotations correct;
the readiness checker validates their completeness and references afterward.

Scope verification and transcription verification are independent. The latter
comes only from the unchanged source CSV, using the existing gold-label review
workflow. Scope sign-off can coexist with transcription_verified=false.
All 78 existing ambiguity flags remain intact; scope annotations do not erase
or reinterpret those notes. The tool cannot authenticate a reviewer's identity
or prove that their assertions are correct; hashes establish artifact identity,
not human correctness.

## Deterministic Expected-Call Plan

Run-contract root: version=1, benchmark_sha256, cases keyed by case_id.
Before the run, the operator must pin the intended configuration and independently
review expected calls/conditional branches. Bind completed artifacts afterward
without changing the original target inventory.

Each case has:

- inventory_status=complete only when independently resolved.
- inventory_review with basis=pinned_configuration, human identity/date/evidence.
- run_config_sha256, binding the saved complete effective configuration.
- retrieval:{mode:on|off,corpus_sha256}; mode is not inferred from corpus overlap.
- lane_plan for whole_page, structure_crop, remediation, legend, legend_crop,
  schedule, parameters, routing.
- evaluation_sets, binding human set IDs to ordered call-slot relationships.

Each lane has disposition (expected/skipped_by_routing/not_applicable/unresolved),
reason, and slots. An expected lane requires explicit instance slots. Repeated
calls/retries require different slot IDs and call IDs. A required slot has:

~~~json
{
  "slot_id": "page-1-primary",
  "page": 1,
  "scope_ids": ["detail-A"],
  "call_id": "saved-call-directory-id",
  "disposition": "expected",
  "request": {
    "model": "the pinned model",
    "provider": "the pinned provider",
    "temperature": 0,
    "max_tokens": 7000
  }
}
~~~

Numbers/model above describe schema, not new recommended settings. No command
in this task changes configuration. The actual plan must record the intended
existing experiment values.

Slots may instead be not_applicable or skipped_by_routing with no call_id and
an explicit reason. A routing skip also requires decision:{path,sha256} naming
a case-local saved JSON event with case_id, lane, slot_id, page, state=
skipped_by_routing, reason and run_config_sha256. A whole-lane skip uses null/
absent slot_id. Absence of artifacts never generates a skip. A partial branch
inventory, unknown applicability, unplanned observed call or missing required
call makes the entire case capture_incomplete.

Call-set bindings have id and calls:[{slot_id,role,replaces?}]. Roles follow the
existing evaluator: one primary, explicit supplements/replacements thereafter.
The gate uses the surviving calls' source-image coverage, not superseded images.
It never chooses a winner by model accuracy.

Dynamic routing/crop cardinality cannot be reconstructed independently from the
historical saved responses. Accordingly, historical expected slots remain
unresolved. A human/configuration owner must supply the intended inventory and
branch-resolution evidence. The 136 observed historical calls are observations,
not automatically the complete expected inventory.

## Complete Capture Requirement

Every required call, including parameter/routing/alternative calls not selected
for accuracy, must be complete. Partial cases are excluded as a unit.

Required saved files per call:

- request.json: context, model, temperature, max_tokens, exact_cache_enabled,
  prompt_path/prompt_sha256, image_path/image_sha256, image_size, image_media_type.
- prompt.txt: complete exact prompt bytes; hash must match request.
- exact encoded image bytes: debug-relative image_path; valid image header,
  dimensions/media type and SHA256 must match the request.
- source_image.json: case_id, call_id, page, lane, pdf_sha256, image_sha256,
  bbox_pdf_points identifying the actual source area of the image/crop.
- response_raw.txt: valid raw JSON with the lane's container shape.
- response_parsed.json: saved parsed JSON agreeing structurally with raw JSON.
- result.json: successful outcome, non-truncated stop reason, cache_hit=false,
  input/output usage agreeing with usage.json.
- usage.json: non-negative integer input/output token counts.

Required saved case-level debug/run_config.json:

- model/provider, prompt profile, region split/two-pass settings, DPI/OCR;
- git.commit and git.dirty=false (a commit alone cannot identify dirty code);
- exact_cache.enabled=false;
- retrieval_corpus identity and explicit retrieval_enabled;
- complete effective configuration, bound by the run contract SHA256.

Provider may use the existing run_config effective-value representation.
Retrieval ON requires effective enabled=true and a readable corpus whose
SHA256 matches both configuration and plan. Relative corpus paths require an
explicit run_repository in the plan. Retrieval OFF requires effective
retrieval_enabled=false and null plan corpus hash, not merely a missing file.
This records the experiment; it does not enable/disable retrieval.

source_image.json, branch-decision events and explicit retrieval_enabled are
requirements of this capture contract. Existing historical capture does not
provide them. This task defines and checks these requirements; it does not add
capture hooks to extraction or fabricate missing historical records.

## Lane Truth and Retrieval Leakage

All lane presence and benchmarkability states are explicit in readiness output.
Parameter calls must be captured if required but remain parameter_truth_unavailable;
they are never forced into BarRecord targets. A complete parameter call may be
unscored beside an otherwise measurable bar lane. Selecting it for bar accuracy
fails. Routing calls are likewise captured but are not bar-row truth.

Retrieval overlap matches the input filename against corpus source_id basenames,
not model results or retrieved geometry. Each match records source_id, one-based
JSONL line number and entry SHA256; the corpus itself is also hashed.
false means no exact source-ID match in the complete indexed corpus, not proof
against all possible semantic leakage. Missing/malformed corpora yield unresolved.
Overlap is informational, not automatically disqualifying.

## Readiness Command and Evaluator Bridge

~~~bash
python -m src.vision_baseline check \
  --manifest data/vision/baseline20/manifest.json \
  --annotations data/vision/baseline20/annotations.json \
  --run-contract data/vision/baseline20/run_contract.json \
  --run-dir out/regress_mar26_all \
  --out /tmp/baseline20-readiness-01
~~~

Exit 0 = READY. Exit 2 = NOT_READY (or invalid command/input).
readiness.json contains case verification, row/field annotation work remaining,
required/observed call inventory, missing/malformed artifacts, capture status,
retrieval overlap, exclusions and reason counts.

Only an entirely READY benchmark/run gets eligibility.json. No subset of a
partially captured benchmark is silently exported. That file is validated
against the existing v2 evaluator and can be supplied to its --eligibility
argument. Run this gate immediately before scoring; do not bypass it with an
old sidecar after changing capture files. This checker itself produces no
accuracy metrics and makes no Vision calls.

All outputs must be new/empty and outside inputs. Rechecking never edits raw,
parsed, request, image, label, corpus or annotation evidence.

## Initial Baseline20 Population

- 20 cases, 23 PDF pages, 123 existing expected rows.
- 0 verified transcription rows; 78 ambiguity flags preserved verbatim.
- 123 rows need human scope review; 492 field states remain unresolved.
- The zero-row collar.example also needs independent negative-scope review.
- 18/20 exact corpus-source overlaps, against 59 entries.
- 136 observed historical calls, not a proven complete expected inventory.
- 112 missing raw responses: six bar-producing calls plus 106 routing calls.
- One malformed whole-page raw response.
- 20/20 cases capture_incomplete; zero cases READY; no eligibility exported.

The two inputs without exact corpus source-ID matches are SB3126 - SLAB &
HEADWALL DETAILS and d89a.layout.headwall.10ft.48in.pipe. These flags do not alter
retrieval or claim that either case is automatically a leakage-free holdout.

No human annotation or new capture has been fabricated. The next prerequisite
is genuine human scope/visibility review plus a complete pinned capture record,
not another unsupported numerical baseline.
