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
- `_review_reason` (2026-11-14) — from `src/review_reason_view.py`: the served `NeedsReviewReason` split
  for display, or `null` when the row has no note. The column itself is served unchanged, and so are
  the tokens the fabrication gate, `_evidence` and clearance approval read from it.
  - `summary`: one line. On a withheld row it is the clause that withholds the cut, written
    `<token>: <its reason up to the first " — ">`; that is the plain sentence where the pipeline wrote
    one. A token-only note gives `<token>: <what the restriction means>` (`fabrication_gate.RULES`). Any
    other restriction token on the row follows as `(also: …)`. Any other row: its first clause.
  - `details[]`: `{kind, text}` for every clause, verbatim and in order. `kind` is one of `withholding`,
    `estimate`, `open_input`, `company_standard`, `question`, `engine`, `evidence`, `approval`, `checks`
    or `note`. Then come `conflict` (the row's `ConflictSummary`) and `field` (`<field>: <why>` from
    `FieldProvenanceJson`; provenance values such as an unused calculation are not copied).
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
