# Repair #4 — schedule recovery and completeness

Repair #4 is complete. Repair #5 has not begun.

Schedule recovery/completeness logic repaired; downstream fabrication accuracy impact remains unmeasured.

## A. Files changed

Production changes are limited to:

- `src/schedule_recovery.py` — new bounded schedule status, eligibility and reconciliation module.
- `src/schedule_table_extractor.py` — enrichment delegates to completeness-aware reconciliation; legacy integer return remains supported.
- `src/bar_takeoff.py` — schedule orchestration and focused-response reconciliation/status only.

New tests: `tests/test_schedule_completeness.py`, `tests/test_schedule_identity.py`, `tests/test_schedule_status.py`.

Documentation/artifacts: this report and `docs/repair4/` containing the exact production diff, scope audit, frozen inputs/pre-change outputs, deterministic comparison, and comparison script. Original PDFs remain at their recorded paths; SHA-256 checks detect any input change. They were not edited.

Pre-existing user work and Repairs #1–#3 were preserved.

## B. Exact production diff and scope audit

The Repair-#4-only diff is `docs/repair4/production.diff`, relative to the saved working files immediately before this repair, rather than Git HEAD, which also contains earlier repairs and user work.

| File | Added lines | Removed lines |
|---|---:|---:|
| src/bar_takeoff.py | 47 | 95 |
| src/schedule_table_extractor.py | 15 | 108 |
| src/schedule_recovery.py | 312 | 0 |
| Total | 374 | 203 |

AST comparison excluding docstrings shows changed existing function bodies only in:

- `bar_takeoff._extract_schedule_via_vision_crop`
- `bar_takeoff.extract_bar_takeoff` (schedule orchestration block)
- `schedule_table_extractor.enrich_extracted_data_with_pdfplumber`

`_make_mark_key` has a documentation-only correction: it is similarity evidence, not identity. Module assignment constants, including prompts and thresholds, are unchanged. All other pre-existing production files match the continuation baseline byte-for-byte. Repair #3's coordinate helpers, nested-crop and legend transforms remain unchanged; the repaired schedule crop still uses the same word normalization/crop/resize operations. Existing Repair #1–#3 tests were not edited.

`git diff --check` passes. See `scope_audit.json` for the machine-readable audit.

## C. Failing-before evidence

The original five regressions ran against unchanged production:

1. Non-schedule model label with strong schedule headers: vector extractor called **0**, expected **1**.
2. One parsed row plus one unresolved row: focused model called **0**, expected **1**.
3. Equal size/quantity candidates: first structure received mark **101**, expected no arbitrary assignment.
4. Agreeing vector/crop observations: **2 rows**, expected **1** reconciled observation.
5. Conflicting vector/crop observations: **2 rows**, expected **1** with vector value preserved and explicit conflict.

Result: **5 failed**. An earlier harness run reported 4 failed/1 passed but had incorrect table nesting and captured a pre-audit copy; those harness errors were corrected before establishing the five results above. No production behavior was changed to accommodate those tests.

The continuation explicitly rejected the initial staged identity design: **8 failed, 1 passed**. It could overwrite a physical structure using a page-wide mark and ignored independently supplied structure references. These tests ran by loading the staged module in memory, before application.

Further staged checks exposed **4 failures** for partial-vector precedence/response status, then **2 failures** for repeated marks within one table or one unscoped recovery response. They were fixed before application. A final additional regression demonstrated quantity **99** overriding readable vector quantity **8** when the size cell was unreadable; this failed before the final correction and now passes.

All failures are accounted for; no existing golden or expected extraction row was weakened or rewritten.

## D–E. Passing-after evidence and regression results

Final combined run: **460 passed, 5 warnings in 4.18 seconds**.

This includes **31 new Repair #4 tests** and **429 existing tests**. Intermediate required/broader runs passed 266 and 193 respectively; the final combined run includes the additional partial-vector regression.

Coverage includes:

- Original five production-branch regressions.
- Cross-physical-structure mark safety and repeated table marks.
- Complete, partial, failed/missing-vector, no-evidence and no-local-crop branches.
- Valid zero-row versus malformed recovery response.
- Partial vector field precedence and conflict retention.
- Repair #3's actual PDF word normalization and schedule crop ancestry.
- Repairs #1/#2/#3, existing schedule and legend recovery, bbox provenance, merge/dedup and accuracy guards, provider/debug behavior, routing, text oracle, parametric and engineering guards.

The five warnings are existing PyMuPDF/SWIG import deprecations. In-memory staged runs additionally reported an anyio pytest assertion-rewrite warning from loading pytest after the staged modules; this is absent from the final ordinary run.

Final command:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider \
 tests/test_schedule_completeness.py tests/test_schedule_identity.py tests/test_schedule_status.py \
 tests/test_coordinate_frames.py tests/test_coordinate_contract_regressions.py \
 tests/test_pipeline_recovery.py tests/test_table_family_dedup.py \
 tests/test_word_coordinate_space.py tests/test_bbox_provenance.py \
 tests/test_rebar_schedule_recovery.py tests/test_legend_row_recovery.py \
 tests/test_merge_dedup_guards.py tests/test_accuracy_guards.py \
 tests/test_bar_takeoff_strategy.py tests/test_provider_seam.py \
 tests/test_debug_call_artifacts.py tests/test_render_integrity.py tests/test_text_oracle.py \
 tests/test_page_classifier.py tests/test_bend_dim_gate.py tests/test_bug_list.py \
 tests/test_caltrans_headwall.py tests/test_catch_basin_wiring.py tests/test_g2_inlet_parametric.py \
 tests/test_param_extract.py tests/test_param_solver_bridge.py tests/test_parametric_golden_rows.py \
 tests/test_wingwall_abc_golden.py tests/test_row_review.py tests/test_replay_regression.py \
 tests/test_archetype_eval.py tests/test_archetype_schemas.py -q --tb=short
```

## F. Schedule eligibility

Eligibility is any of:

- Existing model page type contains `schedule` or `barlist`.
- A vector table has distinct **mark, quantity, size** columns in one of its first six rows.
- Normalized local words contain distinct **mark, quantity, size** header roles on the same line. Line grouping uses actual word geometry, with tolerance max(8 pixels, word height).

The existing header-role regexes are reused. A single cell containing all three words, two generic headers, or scattered page-wide keywords are insufficient.

One local vector-table probe occurs per full-page extraction invocation, before any focused recovery. A label cannot hide a strong vector header. There is no additional model call for a page without schedule evidence. General page classification, initial extraction and OCR selection remain unchanged.

The current vector API returns full-page cell arrays without table boxes. For an outer crop, those rows cannot be safely restricted to its scope. Such invocations report `vector_table_scope_unavailable_for_crop`; local crop word evidence/model eligibility can still permit focused recovery. No PDF-point/pixel guesses or cross-crop vector injection are introduced.

## G. Completeness and diagnostic states

`ScheduleStatus` records detected evidence, raw row units, parser outputs, trusted partial fields, missing fields, failed rows, vector status, matched/preserved observations, ambiguous/unresolved associations, conflicts, attempts and recovery outcome.

A recognized table is vector-complete when all nonblank/non-header row units have mark, size and positive quantity, plus a parsed length when a length/dim-B column exists, without failed/multiline fields. A recognized header-only table is explicitly `empty_schedule`, not a failed parse. Collapsed multiline cells are unresolved units; their line count is not presented as a verified number of bars.

Vector states distinguish `missing_table`, `no_schedule_table`, `empty_schedule`, `parsed`, `partial`, `malformed_table`, `failed` and `not_available`. `failed_rows` distinguishes rows the parser could not parse from partially parsed rows. Raw evidence survives in diagnostics even when it cannot safely become a callout.

Recovery states distinguish `not_eligible`, `not_needed`, `no_extractor`, `pending`, `no_local_crop`, `crop_failed`, `attempted`, `call_failed`, `returned_zero_rows`, `malformed_response`, `returned_unusable_rows`, `returned_rows` and outer orchestration failure. Valid empty response lists do not masquerade as missing/malformed responses.

`complete`, `parsed`, and `unresolved` describe **vector completeness**, not verified correctness after recovery. Recovery output counts and reconciliation counts are recorded separately; returned model rows do not automatically become gold-correct or prove all unread scope resolved.

## H. Recovery trigger and granularity

Focused recovery is allowed when schedule evidence exists and vector completeness is not established. Positive enrichment counts no longer suppress unresolved scope. Association ambiguity alone on an otherwise fully parsed table does not justify rereading the table; the existing schedule prompt cannot establish physical identity.

Granularity is the **existing focused table-region crop**, not the whole page. The vector API lacks row rectangles, so row-level exclusion is not defensible in this repair. Complete tables avoid the call entirely; a partial table crop can still include already-read rows to preserve context. Returned resolved observations are reconciled instead of appended. Multiple-table spatial targeting remains limited by the existing crop finder; unread scope may remain unresolved after the one attempt.

## I–L. Reconciliation identity, ambiguity, conflict and physical safety

Physical association requires a unique matching **explicit instance-style structure reference AND bar mark**. If an independent structure label is supplied, it must also match. Generic types, single letters, page/crop/region/schedule IDs, view references and standard-plan codes are not physical identity. Size/quantity only indicate possible ambiguity. No proximity, crop ID, page-wide structure_key or observation order is an identity fallback.

Repair #2's instance check is nested inside its dedup helper and cannot be reused directly without altering that repair. Repair #4 uses the same conservative reference forms locally with explicit observation-ID exclusions; the dedup helper itself is untouched.

When physical identity is unavailable, rows remain in an explicitly unassigned schedule-evidence container with review reasons. This is not a physical instance. Within that evidence scope, a unique mark may reconcile vector and crop observations, but:

- Repeated marks across physical structures do not assign either structure.
- Repeated marks in one table or an unscoped response retain separate observations.
- Different table scopes do not collapse.
- Recovery with unknown table scope cannot pick among multiple known vector tables.
- A supplied but untrusted structure reference cannot fall back to a page-wide mark.

Agreeing evidence accumulates source evidence without an extra resolved observation. Conflicts retain both values and record the selected value/source, plus review flags. Ambiguous evidence is preserved rather than destructively assigned. It may still represent duplicate physical bars; the repair intentionally does not guess which observations can be suppressed.

## M. Vector versus Vision precedence

Valid vector fields take precedence over weaker crop observations. Recovery fills missing fields, rather than overwriting valid deterministic values. A valid explicit quantity remains authoritative even when an independent size cell is unreadable: a unique mark in one known table can link that partial observation, retain its quantity, and record a conflicting recovery value.

Multiline cells do not qualify as confidently aligned vector fields. Equal-authority conflicts retain the existing value for review, with both observations recorded; this is not a claim that arrival order establishes truth. Source-evidence and conflict structures use the existing downstream audit fields. Prompts and model settings are unchanged.

## N. Call boundary and cost

| Branch | Focused recovery `_call` invocations |
|---|---:|
| No schedule evidence | 0 |
| Complete vector schedule | 0 |
| Header-only empty vector schedule | 0 |
| Partial vector schedule + locatable crop | 1 |
| Failed/missing vector schedule + eligibility + locatable crop | 1 |
| Eligible but no local crop | 0 |

Upper bound: **one focused schedule invocation per extract_bar_takeoff invocation**. No orchestration retry loop was added. Existing provider retry behavior is unchanged. Pipeline splitting/recovery can invoke extraction more than once per page, so this is not a claim of one request per entire PDF page or job.

Validation used **0 live model calls, 0 model tokens, $0 API cost**. Exact production token/cost/latency deltas remain unmeasured. The frozen parse-only local timing was approximately 0.355 ms before versus 1.119 ms after across 19 cases, excluding vector extraction and model work; this small single-run measurement is not an end-to-end performance benchmark. Additional vector probes and focused calls can increase real runtime/cost.

## O. Frozen real-case comparison

The 19 previously frozen PDFs were reused; all SHA-256 hashes match. Re-extraction using the existing pdfplumber defaults reproduces all frozen table arrays exactly.

- 14 cases: no vector tables.
- 4 cases: extracted table grids but no recognizable schedule header.
- 1 case: SB3126, partial multiline schedule extraction.
- Five PDFs have no vector words; others with missing tables may still contain raster schedules.

The supplied frozen files capture PDF inputs and deterministic parser outputs, not complete, gold-verified physical associations or replayable focused-model responses. No complete vector parse, verified upstream misclassification, or repeated-size/quantity physical association case was established from these 19 inputs. Those behavioral cases are covered by fixtures, not relabeled real examples.

For deterministic comparison with empty association context, **before and after emitted zero enriched schedule callouts across all 19 cases**. No previously emitted valid deterministic row disappeared, and duplicates neither increased nor decreased in this comparison. No physical association was made. Expected gold row counts, correct/incorrect association counts, production recovery attempts and fabrication accuracy are unmeasured rather than fabricated as zero.

Artifacts include exact frozen tables, pre-change parser output, current status, PDF/table hashes, software versions and local parse timing. Full extraction accuracy was not replayed; no live Vision/OCR or forced classification was used to make a case qualify.

## P. SB3126 specifically

PDF: `data/gold/clean_examples/SB3126 - SLAB & HEADWALL DETAILS.pdf`, page 1.

- 603 vector words; 8 pdfplumber tables.
- The schedule header is recognizable in table 7.
- Many schedule lines are collapsed into multiline cells of one table row.
- Before: `_parse_table` produced one partial callout, including size #5 and quantity 7, with no valid mark; enrichment skipped it and returned 0.
- After: the raw parser output remains available, but the row unit is explicitly **partial/unresolved**, with multiline-field reasons. It is not accepted as one confident schedule row or fabricated into individually aligned rows.
- Before/after enriched callouts: **0 / 0**. No valid previously emitted row lost; no duplicate introduced; no physical assignment made.

This verifies better completeness diagnostics and vector-based discovery eligibility, not successful recovery of the real schedule's bars. The first-row quantity versus total-quantity columns, fractional notation and collapsed line alignment remain parsing issues. They were not silently rewritten in this repair.

## Q. Remaining provenance and identity limitations

Geometric frames establish location, not physical ownership. Vector cell arrays lack table/row rectangles and independent physical-instance links. The existing focused schedule prompt does not return physical references. The conservative matching helper can use an independently available reference, but it cannot invent one from this prompt's normal output.

Diagnostics are written beside existing debug artifacts, keyed by page and frame fingerprint, including raw vector rows and the Repair #3 frame chain. Repeated invocations of the same exact frame can replace that frame's status artifact; per-model-call artifacts remain separate.

The observed frozen corpus most strongly supports **table discovery/parsing limitations**, especially raster content and collapsed cells. Fixture evidence separately proves discovery gating, arbitrary association and append-only reconciliation defects. The available real cases do not quantify their relative prevalence across production jobs.

## R. Remaining risks and downstream evidence loss

A downstream handoff probe exposed an existing calculator limitation: `_should_skip_callout` rejects `fixed_qty` rows when both structure dimensions are absent, before the explicit schedule cut length is used. A valid table observation in the unassigned container can therefore remain in schedule diagnostics but produce **no final BarRecord**. The probe yielded one preserved schedule observation, then an empty barlist/record list.

This gate was not bypassed, and no synthetic structure dimensions were supplied. The deterministic calculator and solver contract are explicitly outside Repair #4. This means improved recovery does not guarantee a visible final barlist improvement.

Other remaining risks:

- Header criteria deliberately miss unfamiliar/fragmented/scanned headers without usable OCR/model eligibility.
- One table crop may not cover all unresolved tables.
- Size/quantity matches without physical references now remain unresolved, which can reduce automatic assignments.
- Ambiguous observations are retained and may represent duplicates requiring review; global identity is unchanged.
- Existing deterministic cell parsers still have notation and multiline alignment limitations.
- Model-returned rows remain unverified evidence even when internally consistent.

Discovery, parsing, association, reconciliation and final calculator handoff are separate failure classes; they should not be compressed into one accuracy score.

## S. Proposed Repair #5 — not started

A bounded review-evidence/calculator handoff repair: reproduce the explicit schedule cut-length/empty-structure-dimensions gate with real branch tests; determine how unassigned or ambiguous schedule evidence should remain reviewable without inventing geometry or physical identity; obtain approval for any calculator-contract change. Preserve conservative scope and conflicts. Do not combine this with model changes, prompt optimization, retrieval changes or a global identity rewrite.

Repair #4 is complete. Repair #5 has not begun.
