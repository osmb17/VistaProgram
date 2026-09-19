# Repair #3 — coordinate/context contract and completion report

Repair #3 only. Repair #4 has not been started. No live model calls were made.

Coordinate contract repaired; downstream extraction accuracy impact remains unmeasured.

## Contract

All image frames use a top-left origin, x increasing right and y increasing down. Internal `Box` coordinates are **xyxy**. PDF/OCR word inputs are explicitly **xyxy**. Existing public/model `bbox`, `row_bbox`, `bbox_xywh`, `StructureRecord.bbox_xywh`, and `BarRecord.bbox_xywh` remain **xywh**. Convention is chosen by the field contract, never guessed from array length.

A child-to-parent transform is `x_parent = x_child * scale_x + offset_x`, independently for y. Width/height are actual image dimensions. Nominal DPI is not transformation authority.

| Frame | Owner and dimensions | Origin and parent | Transform to parent / scale | Previous provenance / loss | Repair #3 provenance |
|---|---|---|---|---|---|
| PAGE_PDF_POINTS | ingest/PyMuPDF; measured page rectangle | PDF page top-left; root | None | PageArtifact point dimensions and word source; placement not preserved after enhancement | PDF ancestor only when render alignment is established |
| PAGE_RASTER_PIXELS | ingest/pipeline; actual final PNG size | Raster top-left; PDF parent if aligned | x * PDF width / raster width; independent y ratio | PageArtifact/image dimensions; no common frame object | Page Frame and image `.frame.json` sidecar |
| OCR_PAGE_PIXELS | existing OCR selection; raster dimensions | Same origin as raster | Identity to page raster | `source=ocr`/`surya`; mixed with PDF-point words downstream | Word `bbox_frame`, `bbox_space`, original `bbox_source`; no OCR policy changes |
| REGION_CROP_PIXELS | discovery crop in pipeline; actual bounded crop size | Actual crop top-left; raster parent | Add actual crop offset | Requested region used by attach; no image ancestry | Bound image Frame; discovery region policy unchanged |
| OUTER_CROP_PIXELS | region_splitter; actual padded/clamped PNG size | Recorded crop top-left; raster parent | Add recorded x/y, scale 1 | Requested rectangle and fixed padding; pipeline passed unpadded dimensions and page words | DrawingRegion.frame and crop sidecar, local words and structure context |
| INNER_STRUCTURE_CROP_PIXELS | bar_takeoff; actual padded/clamped crop size | Inner top-left; caller image parent (page or outer crop) | Add inner x/y, scale 1 | Loop-local crop variables; parent map passed inward and local returned rows concatenated outward | Image ancestry; inward context/outward response conversion |
| API_ENCODED_PIXELS | ClaudeExtractor._call; dimensions decoded from exact encoded bytes | Encoded top-left; caller image parent | Actual caller W / encoded W and H / encoded H | Recent request JSON recorded both sizes but response was not normalized | Request frame plus coordinate_boxes.json and response_normalized.json |
| MODEL_RESPONSE_PIXELS | model JSON; assumed exact encoded-image coordinates | Logical alias of API_ENCODED_PIXELS | Identity into API frame, then inverse resize | Bare numeric boxes; model basis not independently guaranteed | Raw input, explicit xywh convention, call slug, encoded ancestry, normalized output, rejection reason |
| REGION_MAP_PIXELS | region_splitter thumbnail; actual integer resize dimensions | Thumbnail top-left; page parent | Measured independent inverse x/y scales | One nominal ratio ignored axis rounding | Bound resize frame; existing region bounds/minimum rules retained |
| SCHEDULE_CROP_PIXELS | schedule_table_extractor; actual cropped then enlarged dimensions | Table crop top-left; caller image, with enlarged child | Add crop origin; enlarged child divides by actual enlargement ratios | Crop/upscale local variables; finder could receive PDF points | Framed crop/resize; finder receives normalized word xyxy |
| LEGEND_FOCUS_CROP_PIXELS | bar_takeoff; actual focus crop dimensions | Focus top-left; page/outer parent | Add focus origin after inverse API resize | Origin added, API resize omitted | Framed crop; one outward conversion after _call normalization |
| VIEWER_PERCENT | export_html_barlist; 0–100 on final page PNG | Page image top-left | x / page width * 100, independently for y | BarRecord implicitly page pixels; could receive crop coordinates | Repaired paths produce page pixels before existing export; padding/minimum highlight sizes unchanged |

`words_to_pixel_space()` already implements the correct measured-dimension mathematics, including nonuniform scaling and idempotence. Its 22 existing tests pass; it was not rewritten. Repaired geometric consumers use the frame-aware adapter to also localize words, preserve original evidence, and exclude spatially disjoint or unlocatable words. Original word lists remain available for text-only consumers.

`Frame` is axis-aligned only; it deliberately does not implement arbitrary rotation or PDF image placement. The model-coordinate assumption remains an assumption: bounds validation detects some violations, but a plausible in-bounds box in the wrong model basis cannot be detected from numbers alone.

## A. Files changed

Production:

- `src/coordinate_frames.py` — new internal abstraction and adapters.
- `src/ingest.py` — alignment provenance only; enhancement algorithm unchanged.
- `src/pipeline.py` — page frames, crop context, actual outer dimensions, detail word coordinates, outward page-map conversion.
- `src/region_splitter.py` — actual crop metadata, row/evidence translation, measured thumbnail scale.
- `src/llm_claude.py` — inverse API normalization and structured diagnostics, including cache reads.
- `src/bar_takeoff.py` — image ancestry, nested crops, legend translation, schedule word coordinates.
- `src/schedule_table_extractor.py` — crop/upscale ancestry.
- `src/validate.py` — do not synthesize a region box after rejecting model coordinates.

Tests: `tests/test_coordinate_contract_regressions.py`, `tests/test_coordinate_frames.py`.

Documentation/diagnostics: this file and `docs/repair3_artifact_validation.json`.

Pre-existing changes, including Repairs #1/#2 and unrelated user work, were preserved.

## B. Production diff summary

Relative to the saved pre-Repair-#3 working files (not Git HEAD, which also contains earlier repairs): pipeline +24/-15; bar_takeoff +15/-9; ingest +2/-0; llm_claude +26/-6; region_splitter +42/-18; schedule_table_extractor +4/-2; validate +5/-0. New coordinate_frames contains the internal frame implementation.

Recovery predicate, score helper and strict better-score adoption are unchanged. AST comparison confirms `_bar_records_quality_score` and `_dedup_table_family_rows` are unchanged. Prompts, provider/model configuration, schedule/legend matching, thresholds, calculators, family fields, physical IDs, and correction capture were not edited.

## C. Abstraction

Frozen `Frame` carries dimensions, parent, independent scale, offset, source/call identifier, and coordinate-space name. Frozen `Box` carries xyxy and source identity. Operations include `from_xywh`, `xywh`, `to_parent`, `to_page`, `convert`, explicit `clipped`, and `require_in_bounds`. Inversion through a shared ancestor provides parent-to-child conversion. Public schemas are unchanged.

Image crop/resize helpers retain ancestry. Sidecars survive PNG save/reopen. Payload adapters explicitly transform known xywh fields and retain unresolved input diagnostics; word adapters separately handle word xyxy.

## D–E. Confirmed defects and failing-before evidence

All regression tests below exercise existing production consumers, not copied formulas. The first ten failed together while production was unchanged: **10 failed, 22 passed** (the passing cases were existing word-coordinate tests). The next two failed before production was changed: **2 failed**. The thumbnail path was subsequently tested before editing that path: **1 failed**.

| Regression | Expected | Observed before repair |
|---|---|---|
| API inverse resize | row xywh [200,400,400,400] | [100,200,200,200] |
| Page map API normalization | bbox [200,400,400,400] | [100,200,200,200] |
| Outer crop dimensions through pipeline | actual first crop 540 × 1000 | 500 × 1000 |
| Outer word context | local pixel xyxy [41.667,41.667,83.333,83.333], exclude disjoint words | PDF [10,10,20,20], page context reused |
| Nested returned row | parent xywh [620,340,100,50] | [20,40,100,50] |
| Nested + API resize | parent xywh [620,340,100,50] | [10,20,50,25] |
| Nested page-map context | local bbox [40,40,400,300] | parent [640,340,400,300] |
| Legend resize + origin | parent xywh [120,220,40,40] | [110,210,20,20] |
| Detail reference pixel window | find S101 near pixel structure | no matching link |
| Schedule finder word coordinates | xyxy [1000,800,1100,840] | PDF [250,200,275,210] |
| Outer nested source evidence | page xywh [70,80,30,40] | crop [10,20,30,40] |
| Invalid model bbox | no fabricated bbox; review flag | page bbox (90,110,50,50) |
| Rounded region-map thumbnail | region height 999 | 998 |

The basic padded origin arithmetic and PDF scaling were not falsely presented as new defects: the outer repair preserves the actual crop contract and corrects its consumers; existing PDF scaling remains correct.

## F–G. Passing-after and regression results

- First patched check: **34 passed** (12 new regressions + 22 word-coordinate tests).
- Broader intermediate check: **177 passed**.
- New coordinate regressions/invariants: **30 passed**.
- Final combined run: **236 passed, 5 warnings in 2.87 seconds**. No post-patch test failures; no goldens or expected extraction rows updated.
- Five warnings are PyMuPDF/SWIG import deprecations (`SwigPyPacked`, `SwigPyObject`, `swigvarlink`).

Final command:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider \
 tests/test_coordinate_frames.py tests/test_coordinate_contract_regressions.py \
 tests/test_pipeline_recovery.py tests/test_table_family_dedup.py \
 tests/test_word_coordinate_space.py tests/test_bbox_provenance.py \
 tests/test_rebar_schedule_recovery.py tests/test_legend_row_recovery.py \
 tests/test_merge_dedup_guards.py tests/test_accuracy_guards.py \
 tests/test_bar_takeoff_strategy.py tests/test_provider_seam.py \
 tests/test_debug_call_artifacts.py tests/test_render_integrity.py \
 tests/test_text_oracle.py -q --tb=short
```

There was no standalone detail-reference test module; the new regression invokes the real detail-reference helper through pipeline.run. Static final review also caught and removed an unintended edit to the OCR-only crop helper before this final run.

## H. Numerical end-to-end example

A page raster is 2400 × 1800; aligned PDF dimensions are 1200 × 900 points. A PDF word xyxy (350,210,400,235) maps to page pixels (700,420,800,470).

An outer crop starts at page (80,80), is 2000 × 1500, and sees the same box as (620,340,720,390). Its inner structure crop starts at outer (600,300), is 480 × 380, and sees (20,40,120,90). The encoded image is 240 × 190 and the returned model box is xywh (10,20,50,25), equivalent to xyxy (10,20,60,45).

Inverse API scale ×2 gives inner xyxy (20,40,120,90); add inner origin gives outer (620,340,720,390); add outer origin gives page (700,420,800,470). Public BarRecord xywh is (700,420,100,50).

Unpadded viewer percentages are approximately (29.167,23.333,33.333,26.111) xyxy. The unchanged viewer adds its existing 36 × 27 pixel padding, producing (27.67,21.83,34.83,27.61). The integration test asserts those actual exported percentages.

## I–M. API, nested, schedule, legend and detail handling

**API:** normalize every successful `_call` return path, including exact-cache hits and JSON recovery. Decode actual encoded dimensions. Cache entries and raw/parsed responses remain model-space; normalized response is separate, preventing double scaling. The fixture confirms one model invocation across two exact-cache accesses. Existing encoder limits and bytes are unchanged.

**Nested:** translate structure context inward; translate all returned known box fields outward before concatenation. Outer transforms then finish the page conversion. Full two-level crop + API + viewer integration and nonuniform transform invariants pass.

**Schedule:** normalize original PDF/OCR words to the current image frame before `find_schedule_table_bbox`; retain crop and enlargement ancestry. Schedule output schema does not request pixel row boxes. Classification, vector-first behavior and reconciliation remain unchanged.

**Legend:** `_call` first maps encoded coordinates to focus-crop coordinates; the consumer then maps focus crop to caller image exactly once. Matching, candidate policy and merges are unchanged.

**Detail references:** pipeline supplies normalized page-pixel word boxes to the existing pixel search-window helper. Disabled LLM fallback stays disabled.

## N. Bounds and provenance

- Invalid/nonfinite/nonpositive frame dimensions or scales raise ValueError.
- Nonfinite, negative-extent or zero-area boxes are invalid.
- At the model boundary **any** negative coordinate or edge beyond encoded bounds is rejected, including small overflow. No arbitrary tolerance or guessed correction is applied.
- Context projection/crop creation explicitly clips at its known target image boundary; disjoint boxes are omitted/null. Generic transforms never clamp implicitly.
- Rejected model boxes become null, with raw input, source frame and reason in diagnostics. Structure attachment marks review and does not replace rejected geometry with a region box.
- Crop translation uses recorded ancestry. Missing/invalid crop provenance suppresses a main bbox and marks review.
- Each model box's call artifact records the exact raw box, encoded frame, ancestor sizes/scales/origins, caller output and derived page xyxy when available. Unknown page mapping is marked unresolved.
- Source-evidence xywh inside `BarRecord.source_evidence_json` is translated with the outer result. Physical identity fields are preserved.
- Viewer fallback navigation bands are unchanged and are not stored as fabricated evidence bboxes. Legacy external callers without image ancestry cannot be assumed to provide page coordinates; their diagnostic page mapping remains unresolved.

## O. Embedded-image limitations

`_enhance_low_dpi_page` may replace a render with an extracted native image after an area-coverage test (85% minimum), resize and sharpen it. That does not prove full-page extent, zero offset, orientation, crop equivalence or aspect-ratio equivalence. Placement rect area alone does not establish an identity transform; extraction loses the image placement matrix.

The enhancement algorithm is unchanged. `PageArtifact.pdf_frame_aligned` is false for enhanced or rotated pages, so repaired consumers do not guess a PDF-to-raster mapping. OCR pixels can still be located on the actual image. Original PDF text remains available to non-geometric consumers. A rotated/placed-image transform needs separate evidence and a separately approved repair.

## P. Physical identity remains unresolved

Geometric frame IDs identify page/crop/call ancestry, not physical structures. Page-map names select inner crops; extracted `structure_ref`/labels are still model output. `convert_to_bar_records` still sets `structure_key` to `page_{page_number}`. Outer crops can cover overlapping physical instances; neither names nor crop IDs establish equivalence. Existing family propagation/identity gaps are unchanged.

Repair #3 makes a later identity repair auditable: candidate instances can be compared in one page coordinate frame with a traceable source crop/call, without equating geometric ancestry with physical identity.

## Q. Runtime and cost

No additional model stage or live API call was introduced; this validation made **0 live calls, $0 API cost**. The patch adds local transform/deep-copy work, frame sidecars and structured debug writes. Work scales with returned box count and the short frame chain. Actual production latency and storage overhead have not been benchmarked.

Corrected crop context can change subsequent extraction/recovery decisions and therefore end-to-end token usage or model-call count. No claim of unchanged total production cost is made. Per-call prompts, model configuration, budgets and encoder policy are unchanged.

## R. Real saved artifacts

An offline scan found 8,060 request artifacts and no request with both source and encoded dimension records that differed. Sixteen saved per-structure response files contained 24 non-null row boxes, but these older calls do not retain exact encoded images/dimensions. Newer inspected calls were cache hits whose referenced historical cache files were unavailable.

A **partial reconstruction**, recorded in `docs/repair3_artifact_validation.json`, uses `out/regress_mar21_extended/pacifictide.const.battles.es.cagedetail.layout`:

- Saved page: 2481 × 3508.
- Saved page-map structure xywh: (220,205,580,595).
- Reconstructed padded crop origin: (180,165); dimensions 660 × 675, matching recorded caller-image dimensions.
- Saved returned row xywh: (420,280,180,120).
- Conditional page xywh after crop translation: (600,445,180,120), versus old interpretation (420,280,180,120): delta (+180,+165,0,0).
- Exact encoded dimensions: **unknown** in this historical artifact. The calculation assumes returned coordinates use the recorded caller crop basis; it is not a verified full replay or accuracy benchmark.

Another saved 410 × 280 crop contains a returned box (850,520,200,40), illustrating that model coordinate-basis violations also exist. Scaling alone cannot repair such evidence safely.

No verified gold barlist improvement, row/field accuracy change, or production latency/token delta is established.

## S. Proposed Repair #4 scope — not implemented

Audit and test the schedule recovery decision/completeness contract: schedule classification, vector-first extraction, when partial enrichment suppresses further recovery, and row matching/reconciliation. Begin with failing production-branch tests and frozen schedule examples; preserve Repair #3 frame boundaries. No model/prompt changes or broad extraction rewrite. Approval is required before starting.
