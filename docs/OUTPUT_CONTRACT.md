# Vista Rebar Estimator — Output Contract

**Version:** 1.3 (2026-11-06: additive `transverse_unresolved` withheld ring row and the
`TRANSVERSE_WITHHELD` engine-review status; a blank `Quantity` is documented as an open
count; additive `unverified_dimension` withholding token and optional `fields` list for
rectangular cage rows. 1.2, 2026-11-03: additive `fabrication_withheld` + weight split in
`classic_barlist.json`; no existing column, type or path changed)
**Status:** FROZEN — do not change column names, types, or file paths without bumping version and updating consumers (web app, regression scorer, review dashboard).

This document defines every artifact the pipeline writes per job. The web app and any downstream tooling must consume these files exactly as specified here. prretty much a big legend of what you get

---

## Job Output Directory Layout

Each job writes its outputs to a single directory (referred to as `<job_dir>` below). For web jobs this is `out/web_jobs/<job_id>/`. For regression runs it is `out/<regression_out>/<case_stem>/`.

```
<job_dir>/
  barlist.csv               ← Primary estimating output (see §1)
  classic_barlist.json      ← Classic engine rows, cage structures only (see §1a)
  review_dashboard.csv      ← Risk-prioritized review queue (see §2)
  review_queue.csv          ← Structure-level items needing review (see §3)
  structures.csv            ← All extracted structures (see §4)
  structure_links.csv       ← Milestone 2 detail/callout links (see §5)
  structure_measurements.csv← Per-structure dimension table (see §6)
  structure_inventory.csv   ← Grouped structure inventory (see §7)
  structure_inventory_summary.csv
  interactive_report.html   ← Self-contained HTML review page (see §8)
  audit.json                ← Full extraction audit trail (see §9)
  web_status.json           ← Job status for web UI (web jobs only)
  pages/
    page_001.png            ← Rendered PDF page images (1-indexed)
    page_002.png
    ...
  debug/
    dropped_structures.csv  ← Noise-filter drops with reasons
    bad_json.txt            ← Accumulated JSON parse error log (if any)
    calls/                  ← Per-API-call request/response debug files
      <slug>/
        request.json
        response_raw.txt
        response_parsed.json
        error.json          ← Only on error
    errors.csv              ← Cross-call error summary
```

---

## §1 barlist.csv — Primary Estimating Output

One row per bar group. This is the primary file consumed by estimators and the web app.

| Column | Type | Notes |
|---|---|---|
| `JobID` | string | Job identifier (e.g. `WEB_20250101_120000_mypdf`) |
| `PageNumber` | int | 1-indexed PDF page |
| `StructureKey` | string | Unique key for this structure within the job |
| `StructureRef` | string | Drawing reference (e.g. `1/S3`, `Detail B/2`) — may be empty |
| `StructureLabel` | string | Human-readable structure name (e.g. `Concrete pad`) |
| `StructureDimensions` | string | Dimensions text (e.g. `8ft 6in x 4ft 1in`) |
| `BarMark` | string | Bar mark (e.g. `400`, `401`, `AUTO-1`) — `AUTO-*` means no mark on drawing |
| `BarSize` | string | Bar size token (e.g. `#4`, `#5`) |
| `Quantity` | int | Number of bars. Blank = count open (not given by the drawing, or withheld): never 0, never totalled |
| `Length` | string | Length before hooks/deductions (e.g. `8ft 6in`) |
| `CutLength` | string | Final fabrication cut length (preferred for output) |
| `CutLengthRaw` | string | Calculated cut length before rounding |
| `CutLengthFinal` | string | Rounded/formatted final cut length |
| `BarShape` | string | `straight`, `L-bar`, `U-bar`, `spiral`, `hoop` |
| `BendType` | string | Bend description (e.g. `90_hook_left`, `straight`) |
| `BendChartType` | string | JIP bend chart number (e.g. `1`, `2`, `3`, `4`) |
| `DimA` | string | Bend chart Dim A |
| `DimB` | string | Bend chart Dim B |
| `DimC` | string | Bend chart Dim C |
| `DimG` | string | Bend chart Dim G |
| `JipDeduction` | string | JIP bend deduction applied |
| `HookLeft` | string | Left hook detail |
| `HookRight` | string | Right hook detail |
| `Spacing` | string | On-center spacing (e.g. `12in`, `18in`) |
| `Location` | string | Bar location (e.g. `top mat`, `bottom mat`, `footing`, `standees`) |
| `Description` | string | Free-text description |
| `EvidenceText` | string | Raw drawing text that drove this row |
| `BBox` | string | Bounding box `x,y,w,h` in page pixel coords, or empty |
| `Confidence` | float | 0.0–1.0. Values < 0.8 indicate lower certainty. |
| `NeedsReview` | bool | `True` if this row needs human review |
| `NeedsReviewReason` | string | Space-separated reason tokens (see reason vocabulary below) |

**NeedsReviewReason vocabulary** (stable tokens — do not rename):
- `placeholder_bar_mark` — bar mark is AUTO-generated, not from drawing
- `missing_structure_ref` — no drawing reference found
- `missing_or_bad_structure_dims` — dimensions absent or unparseable
- `missing_or_bad_spacing` — spacing absent or invalid
- `missing_or_bad_cut_length` — cut length could not be computed
- `missing_or_bad_bar_shape` — bar shape unknown
- `missing_bend_type` — bend type not determined
- `invalid_bar_size_token` — bar size does not match standard (#2–#18)
- `missing_location_and_description` — location field empty
- `zero_quantity` — quantity computed as 0
- `zero_length` — length computed as 0
- `pdf_comment_pending` — a reviewer comment on the PDF (sticky note) names this row's drawn length; not applied, text in `ConflictSummary`
  - Length disputes (added 2026-11-12, additive, `src/pdf_comments.bind_length_disputes`): a comment that REJECTS a bar length (`48" … NOT 66"`) is also tied to a row whose own quoted callout prints the rejected length even when no length was parsed, and to a straight row on the same page with the same bar size and stated quantity whose own callout prints no length (the same bars read from another view, e.g. a cage vertical whose read filed only `NO.6 BARS 4 PLACES`). Those rows carry `pdf_comment_pending`; the gate withholds their cut. Neither the printed nor the commented length is applied
- `pdf_comment_candidate` (added 2026-11-12, additive) — restriction token. A PDF comment rejects a bar length, no row on the page could be tied to it, and this row is a detected cage's longitudinal straight bar (circular verticals, rectangular longs) that nothing rules out. Ruled out: ties / rings / spirals / braces, a bar whose own callout prints a length, a bar of another size when the comment names a size, every bar when the comment is about ties / hoops / stirrups / rings / spirals, other pages, and all generic rows. Several cages that pass are all candidates. The reason states the target is not established; cut withheld, engine length kept as `EstimatedCutLength`
- `pdf_comment_unassociated` (added 2026-11-12, additive) — a PDF comment rejects a bar length, no row on the page was read with that length, and no detected cage has a candidate bar. Review flag only, on every row of that page, with the comment in `ConflictSummary`; it is NOT a restriction token and withholds nothing
- `transverse_shape_not_drawn` (added 2026-11-11, additive) — the callout's own words name a tie / hoop / stirrup / ring / spiral (not "tie bars") but no shape was drawn or read; the calculator's straight-bar assumption is not used, so the row keeps size, quantity and evidence with blank length and cut-length columns (the unused value is in `FieldProvenanceJson.length`)
- Fabrication gate (`src/fabrication_gate.py`, 2026-11-12, additive): a row carrying any restriction token has blank cut-length columns in every output. On a cage row the gate also blanks `Length` (there it is the engine's cut, kept as `EstimatedCutLength`) and sets the payload's `fabrication_withheld` (`source: "fabrication_gate"`), so `classic_barlist.json` counts it under `withheld_weight_lb`. `GET /download/barlist_interactive.html` answers 409 for a job whose `barlist.csv` predates the gate (a restricted row still carrying a cut).
  - Cages: the page's PDF comments also ride on each cage read as `cage_params._markup_notes` (MARKUP authority; listed as `pdf_comment[i]` in `engine_review.csv` ExtractedValues). A comment that explicitly replaces the printed vertical length ("48\" … NOT 66\"") is quoted in the vertical row's `NeedsReviewReason` beside the printed and computed lengths; never applied, the cut stays withheld. Additive.
- `tie_zone_count_not_applied` (added 2026-11-12, additive) — a tie / stirrup callout prints a spacing run AND a count of ties in a zone (`@ 12\" O.C. & (2) WITHIN TOP 5\"`); the calculator's single spacing count is not the callout's, so `Quantity` is left open and the unused count is in `FieldProvenanceJson.quantity`. A printed or observed count is untouched
- `length_referent_unsupported` (added 2026-11-11, additive) — the length the calculator had came from a dimension that does not measure this bar: a vertical bar's run taken from the structure's plan length / width while its height is a different value, or a drawn length the callout's own text states only as an embedment / clearance / cover requirement (`24" MIN EMBED`). The row keeps size, quantity, shape and evidence with blank length and cut-length columns and no estimate; the unused value and the reason are in `FieldProvenanceJson.length`. A value the callout marks `LONG` / `LG` is a stated length and is untouched
- `spacing_was_bar_length` — the model put a stated bar length (`66" LONG`) in the spacing field; spacing cleared, not guessed
- `ring_lap_unconfirmed` — a lapped cage ring/tie whose lap is neither on the drawing nor covered by a verified shop rule (`src/ring_lap.py`); cut length withheld, the calculated value kept only as a provisional estimate
- `shop_rule_unconfirmed` (added 2026-11-20, additive) — a cage row built under a registered shop rule that has been stated but not confirmed in writing by the estimator (`src/shop_shape_rules.py`; e.g. an elevation-only pole base built as a round cage). The reason names the rule id; cut length withheld, the calculated value kept only as an estimate
- `unverified_dimension` — a rectangular cage vertical or tie whose cut length is built from a dimension that is an unaccepted markup / conflict, deferred to a referenced detail not in hand, or otherwise UNRESOLVED (`src/rect_cage_engine.py`); cut length withheld, the engine length kept only as a labelled estimate
- `engineering_conflict` — a cage row the Engineering Investigator (`src/cage_investigator.py`) found geometrically impossible or in conflict with other evidence, on a row nothing else withheld; cut length withheld, the question follows as `investigation (<severity>): …`. Questions on rows already withheld are appended without this token

---

## §1a classic_barlist.json — Classic Engine Rows (additive, v1.1)

Written only when a structure was calculated by the validated Classic cage engine
(`src/cage_engine.py`, plan `CAGE_DRILLED_PIER`). It carries the Classic
Cnstruct/RebarGenerator barlist losslessly; `barlist.csv` keeps its v1.0 columns.

```
{"format": "classic_barlist.v1",
 "structures": [{
    "page_number", "structure_ref", "structure_label",
    "engine": {"template", "template_version", "pipeline", "upstream", "upstream_commit"},
    "contract_version", "inputs", "provenance": {field: {"class", "value", "evidence", "assumed"?}},
    "engine_warnings": [...],
    "columns": ["Mark","Size","Qty","Length","Shape","Bend #","A","B","C","D","G","J","K","O","Notes","Ref","Review Flag"],
    "rows":   [[...Classic BarRow.to_row() values...]],
    "bars":   [{"row": <BarRow fields, inches: mark,size,qty,length_in,shape,bend_type,leg_a_in..leg_r_in,
                         notes,ref,source_rule,review_flag,rule_mark>,
                "legs": {a..r: {"in","fmt"}}, "length", "weight_lb", "bend_dims_required",
                "assumptions", "needs_review", "review_reasons",
                "fabrication_withheld": null | {"token","field","why"[,"fields"][,"provisional_length_in","placeholder_lap_in"]}}],
    "total_weight_lb", "fabrication_ready_weight_lb", "withheld_weight_lb"}]}
```

`fabrication_withheld` (added 2026-11-03, additive) names why a row carries no cut
length in `barlist.csv`: `shop_default_not_on_drawing` (the row exists only because of
a shop default), `printed_bend_not_modelled` (the drawing prints a bend the engine's
shape does not build, so the engine length is short of the real bar),
`ring_lap_unconfirmed` (since 2026-11-06: a lapped ring whose lap is not on the drawing
and no verified shop rule covers it; the engine ran on its placeholder lap, reported as
`placeholder_lap_in`, and `provisional_length_in` is an estimate only) or
`unverified_dimension` (added 2026-11-06, rectangular cages only: a dimension the cut
length is built from is an unaccepted markup / unverified revision / conflict, is
deferred to a referenced detail that is not in hand, or is otherwise UNRESOLVED; `field`
is the first such dimension and `fields` lists them all). Such a row keeps
its mark, size, qty, shape, legs and evidence; only its cut-length columns are blank —
and for a straight row `DimB` too, since that column restates the length.
`transverse_unresolved` (added 2026-11-06, additive) is a circular cage whose ring/tie note
is unreadable or contradictory: the ring rule does not run and its row carries the ring
size only — `qty`, `length_in`, every leg, `weight_lb` and the mark are null/blank, and
`barlist.csv` has a blank `Quantity` and cut length. Its `review_reasons` quote the note
and the engine refusal. The cage's other rows (verticals, braces) are generated as usual,
`dimension_authority.approval_ready` is false, and `engine_review.json` / `.csv` carry one
item with status `TRANSVERSE_WITHHELD`, `approval_ready` false and `withholds_bars` false
(the item does not pull the cage's rows out of the barlist). Bulk accept
(`POST /jobs/{id}/accept`) skips rows with a blank `Quantity` and lists them in
`skipped_open_quantity`.
`engineering_conflict` (added 2026-11-09, additive) is the same withholding raised by the
Engineering Investigator V1 (see `cage_investigation.json` below); `field` names the fact in
question and `why` states the conflict.
`cage_investigation.json` (added 2026-11-09, additive; written only when a page carries a
cage read, `VISTA_CAGE_INVESTIGATOR=off` disables it): one object per page with
`structures`, `budget` (`max_steps`, `steps_used`, `model_calls` — always 0 in V1), `steps`,
`findings` (`check`, `severity` = `impossible` | `conflict` | `unusual` | `info`, `field`,
`structure_ref`, `statement`, `question`, `evidence` ids, affected engine `rows`),
`questions` (one line each) and the `evidence` they cite (`text_layer` spans with font and
position, `pdf_comment` with author/date/position, `model_read` verbatims). Evidence is never
an instruction and never a value applied to a bar; a typed diameter is used only as an
UNKNOWN-authority candidate when no cage read has a usable one, and every cut built on it is
withheld. Refused cages in `engine_review.json` carry `investigation_questions`.
`cross_view_rows` (added 2026-11-11, additive, present only when non-empty): generic rows
moved OUT of `barlist.csv` because they are a SOLVED cage's own printed callouts, listed by
another, unlinked read of the page (identical normalised callout text that exactly one solved
cage consumed, same bar size, no other detail named, and the same place on the sheet or a
second shared callout from that read). Each entry keeps the full row summary (`bar_size`,
`quantity`, `cut_length`, `structure_ref`, `evidence_text`, `bbox_xywh`, `source_evidence_json`,
…) plus `consumed_verbatim`, `consumed_from_view`, `absorbed_by` and `basis`; the cage rows of
the same bar size say so in `NeedsReviewReason` (`cross_view_duplicate: …`).
`total_weight_lb` keeps its v1.1 meaning (every engine row) and now equals
`fabrication_ready_weight_lb + withheld_weight_lb`. A withheld row's `weight_lb` is
computed from the engine's own length, which for an unmodelled bend is a LOWER BOUND on
the fabricated bar; it is never extrapolated into a fabrication-ready weight.

**Default end clearances (2026-11-12).** A circular cage vertical or a rectangular cage
longitudinal is cut at `extent - top clearance - bottom clearance`. When the drawing states no
clearance the engine runs its 3" default (`COMPANY_STANDARD`). That row now carries
`shop_default_not_on_drawing`: `CutLength`, `CutLengthFinal` and `FabricatorCutLength` are blank,
`EstimatedCutLength` holds the engine length, and bar size, quantity, shape and evidence are
unchanged. Rings, ties and spirals are not affected by this rule. "Accept flagged" does not
release the cut. It is released only by a reviewer decision that names the clearance value and
the person (`reviewer_decisions[structure_ref]["accepted"][top_clear_in | bot_clear_in] =
{"value": inches, "accepted_by": name, "note": ..., "accepted_at": ...}`); each silent clearance
needs its own. The decision is recorded on the row (`classic_engine_row.provenance.<field>`:
`accepted_by`, `accepted_at`, `accepted_note`, `value`) and in `NeedsReviewReason`; the class
stays `COMPANY_STANDARD` and the row stays flagged. A model-written approval is stripped.
Inside the application the approval is made through `/api/v1/jobs/{job_id}/clearance-approvals`
(append-only history, bound to the cage's inputs and drawing file); see
`docs/CLEARANCE_APPROVAL.md`.

Provenance classes: `OBSERVED` (read from the drawing), `INFERRED` (derived from drawing
facts), `COMPANY_STANDARD` (engine/shop default, drawing silent), `UNRESOLVED` (needed but
not determinable; default used). Any bar depending on a COMPANY_STANDARD or UNRESOLVED
value has `needs_review` true and a reason naming the field. The same payload rides on
`BarRecord.classic_engine_row` for in-process consumers.

In `barlist.csv`, Classic legs A/B/C/G map to DimA/DimB/DimC/DimG (same letters, same
meaning); BendChartType is the Classic bend number (`2`, `SPI`, `T3`, `T13`; blank for
straight); BarShape is `straight`/`u_bar`/`spiral`/`ring`. Legs D/E/F/J/K/O/R appear only here.

---

## §2 review_dashboard.csv — Risk-Prioritized Review Queue

Same rows as barlist.csv, filtered and scored for manual triage. Sorted highest risk first.

| Column | Type | Notes |
|---|---|---|
| `JobID` | string | |
| `PageNumber` | int | |
| `StructureKey` | string | |
| `StructureRef` | string | |
| `StructureLabel` | string | |
| `BarMark` | string | |
| `BarSize` | string | |
| `Quantity` | int | |
| `CutLengthFinal` | string | |
| `BendChartType` | string | |
| `NeedsReview` | bool | |
| `NeedsReviewReason` | string | |
| `Confidence` | float | |
| `ReadyForUse` | bool | `True` when NeedsReview=False AND Confidence >= 0.8 |
| `RiskScore` | int | 0–100. Higher = inspect first. |
| `ReviewLevel` | string | `low` / `medium` / `high` / `critical` |
| `Recommendation` | string | `ready_for_use` / `quick_review` / `manual_check_required` |

---

## §3 review_queue.csv — Structure-Level Review Items

Subset of `structures.csv` where `NeedsReview=True`. Same columns as §4.

---

## §4 structures.csv — All Extracted Structures

| Column | Type | Notes |
|---|---|---|
| `JobID` | string | |
| `SheetNumber` | string | Sheet number if detected |
| `PageNumber` | int | |
| `ElementType` | string | Structure type (e.g. `concrete_pad`, `slab_on_grade`, `general_rebar`) |
| `ElementLabel` | string | Human label |
| `LocationRef` | string | Location reference |
| `EvidenceText` | string | Supporting drawing text |
| `BBox` | string | `x,y,w,h` or empty |
| `Confidence` | float | |
| `NeedsReview` | bool | |
| `NeedsReviewReason` | string | |
| `ExtractionSource` | string | `region` or `whole_page` |
| `RegionID` | string | Region identifier if from region extraction |

---

## §5 structure_links.csv — Detail/Callout Links (Milestone 2)

| Column | Type | Notes |
|---|---|---|
| `JobID` | string | |
| `PageNumber` | int | |
| `StructureKey` | string | |
| `ElementType` | string | |
| `ElementLabel` | string | |
| `LocationRef` | string | |
| `DetailKind` | string | Type of detail link |
| `DetailRef` | string | Drawing reference for the detail |
| `DetailSheet` | string | Sheet where the detail lives |
| `EvidenceText` | string | |
| `BBox` | string | |
| `Confidence` | float | |
| `NeedsReview` | bool | |
| `NeedsReviewReason` | string | |

---

## §6 structure_measurements.csv — Per-Structure Dimensions (Milestone 5)

| Column | Type | Notes |
|---|---|---|
| `JobID` | string | |
| `PageNumber` | int | |
| `StructureKey` | string | |
| `StructureRef` | string | |
| `StructureLabel` | string | |
| `ElementType` | string | |
| `LocationRef` | string | |
| `StructureDimensionsRaw` | string | Raw dimension text |
| `DimsSource` | string | `explicit_plan_dim` or `inferred_from_barlist` |
| `LengthIn` | float | Length in inches |
| `WidthIn` | float | Width in inches |
| `AreaSqFt` | float | Area in square feet |
| `DimsParseOK` | bool | Whether dimensions parsed cleanly |
| `DimsParseReason` | string | Failure reason if not |
| `NeedsReview` | bool | |
| `NeedsReviewReason` | string | |
| `AvgBarConfidence` | float | |
| `BarRowsUsed` | int | |

---

## §7 structure_inventory.csv / structure_inventory_summary.csv (Milestone 4)

Grouped view of structures for workflow planning. See `export.py:export_structure_inventory` for column definitions.

---

## §8 interactive_report.html

Self-contained single HTML file. Embeds all page images as relative paths (`pages/page_NNN.png`). Must be opened from `<job_dir>/` so image paths resolve. No backend required.

The web app should link to this file and serve `<job_dir>/` as a static directory.

---

## §9 audit.json

```json
{
  "trial_tag": "<string or null>",
  "total_records": <int>,
  "records": [ <StructureRecord model_dump()>, ... ]
}
```

---

## web_status.json (web jobs only)

```json
{
  "job_id": "<string>",
  "status": "running" | "ok" | "failed",
  "input_pdf": "<filename>",
  "model": "<model string>",
  "dpi": <int>,
  "pages": "<pages string or empty>",
  "ocr": <bool>,
  "started_at": "<ISO timestamp>",
  "finished_at": "<ISO timestamp>",
  "error": "<error string, only on failure>"
}
```

---

#

- **Primary display files:** `barlist.csv` (main table), `review_dashboard.csv` (review queue), `interactive_report.html` (visual).
- **Download links:** `barlist.csv`, `review_dashboard.csv`, `structures.csv`.
- **Job status polling:** read `web_status.json` — poll until `status != "running"`.
- **Page images:** served from `pages/page_NNN.png` relative to job dir. 1-indexed.
- **Confidence threshold:** treat `Confidence < 0.8` as "lower certainty" in UI highlighting.
- **ReadyForUse:** use `ReadyForUse=True` rows from `review_dashboard.csv` as the "clean" set for display.
- **Do not** rename or reorder columns — regression scorer and review dashboard parse by name.
