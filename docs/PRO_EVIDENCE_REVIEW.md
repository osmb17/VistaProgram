# PRO evidence-linked review (API)

Additive API for the PRO review view (frontend: `RebarGenerator/desktop`, not in
this repo). No CSV column, filename or artifact changes.

## Row -> drawing: `GET /api/v1/jobs/{id}/rows`
Each row gains:
- `_evidence` — from `src/row_evidence.py`, computed from the pipeline's row (never from human edits):
  - `status`: `confirmed` (exact box, highlight allowed) | `approximate` (text/page known, or box
    flagged ambiguous/mislocated — point to page, do **not** draw an exact highlight) | `missing`.
  - `locations[]`: `{page, bbox:[x,y,w,h], exact, source, text}` in rendered page pixels
    (`pages/page_NNN.png`); de-duplicated; may span sheets (`SourceEvidenceJson` entries with their own `page`).
  - Synthesized fallback text (`"<qty> <size> <location>"`) is not counted as evidence.
- `_original` — `{field: {ai_value, by}}` for every overridden field (AI prediction preserved).
- `_reviewed_by`, `_review_note`, `_review_evidence` (snapshot stored at review time).
Response gains `evidence_summary: {counts, pages}`.

## Drawing -> row: `GET /api/v1/jobs/{id}/evidence/at?page=&x=&y=&pad=`
`hits` (exact boxes containing the point, smallest first), `candidates` (ambiguous boxes),
`page_only` (rows with text on that page but no box). No proximity guessing.

## Confirm / Correct: `POST /api/v1/jobs/{id}/rows/{i}/review`
Existing endpoint, extended:
- optional `evidence_location: {page, bbox}` — where the reviewer verified the row; stored as
  reviewer provenance in `job_row_review.evidence_json` with the pipeline evidence snapshot. It never
  replaces the row's `BBox`.
- `Quantity` must be a whole number, `BarSize` a `#2`–`#18` token; invalid values are rejected (400), not coerced.
- Bend type / dims stay calculator-derived (`DERIVED_FIELDS`); size corrections recalculate through
  `derived_recalc.recalculate_after_correction`, quantity-only fixes recalculate nothing.
