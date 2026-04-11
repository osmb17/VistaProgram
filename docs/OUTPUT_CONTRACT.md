# Vista Rebar Estimator — Output Contract

**Version:** 1.0
**Status:** FROZEN — do not change column names, types, or file paths without bumping version and updating consumers (web app, regression scorer, review dashboard).

This document defines every artifact the pipeline writes per job. The web app and any downstream tooling must consume these files exactly as specified here. prretty much a big legend of what you get

---

## Job Output Directory Layout

Each job writes its outputs to a single directory (referred to as `<job_dir>` below). For web jobs this is `out/web_jobs/<job_id>/`. For regression runs it is `out/<regression_out>/<case_stem>/`.

```
<job_dir>/
  barlist.csv               ← Primary estimating output (see §1)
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
| `Quantity` | int | Number of bars |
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
