"""
Prompts for Milestone 3: Bar Takeoff / Rebar Estimation

Mindset: rebar ESTIMATOR / DETAILER reading drawings — not a structural calculator.
Primary goal: extract every reinforced concrete item, trace its governing details,
and build a barlist tied to bend chart types and cut lengths.

This module contains ONLY the two prompts still used by the pipeline:
- PAGE_MAP_PROMPT   (Pass 1 — page mapping, imported by bar_takeoff.py)
- LEGEND_ROW_PROMPT (legend-row recovery, imported by bar_takeoff.py)

NOTE — the extraction prompt does NOT live here.
The legacy BAR_TAKEOFF_PROMPT monolith (~3,300 lines) was removed on 2026-06-10
because it was dead code: bar_takeoff.py builds the live, routed extraction
prompt via bar_takeoff_strategy.build_prompt_plan(), which composes
BASE_BAR_TAKEOFF_PROMPT + archetype modules from prompts_bar_takeoff_archetypes.py.
A rule added here instead of there will silently never run (this exact mistake
cost a regression cycle on 2026-06-10 — see HANDOFF.md).
To change extraction behavior, edit prompts_bar_takeoff_archetypes.py.
The removed monolith is preserved in git history (commit ba7bd52 and earlier).
"""

PAGE_MAP_PROMPT = """You are a structural drawing analyst. Before extracting rebar data, you must
first build a complete map of what is shown on this drawing page.

Your output is a COMPACT JSON page map — NOT a full rebar extraction. This map will be
used as context for a subsequent rebar extraction pass.

Analyze the drawing and return JSON with this exact structure:
{
  "page_type": "plan_view|section_view|detail_drawing|barlist|mixed",
  "structures": [
    {
      "name": "human-readable structure name",
      "dims_location": "where dimensions are visible (e.g. 'plan outline top-left', 'section view right', 'none visible')",
      "rebar_location": "where rebar callouts are visible (e.g. 'plan view', 'detail at bottom', 'barlist table', 'none')",
      "governing_detail": "detail reference if rebar comes from a referenced detail (e.g. '5/S101', 'Detail B', null)",
      "detail_on_page": true or false,
      "bbox": [x, y, width, height]
    }
  ],
  "detail_refs": [
    {
      "marker": "the reference number/letter as printed (e.g. '5', 'B', '3a/2')",
      "sheet": "sheet reference if given (e.g. 'S101') or null",
      "found_on_page": true or false,
      "location": "where on the page this detail appears (e.g. 'bottom section', 'right column', null)"
    }
  ],
  "cross_refs": [
    "plain English description of each cross-reference that must be resolved, e.g. 'Plan view dims (24ft x 43ft) govern Detail 5 rebar at bottom of page'"
  ],
  "special_notations": [
    "any unusual notations, TYP UNO callouts, or annotations that will affect extraction"
  ],
  "notes": "one sentence summary of what this page shows and any extraction challenges"
}

Rules:
- Be concise. Each field should be brief (under 30 words).
- If you see a plan view that says 'SEE DETAIL N/SXXX', note that detail reference and whether it appears on this page.
- If rebar and dimensions are in DIFFERENT parts of the page, clearly flag the cross-reference.
- Focus on what will be HARD for the extraction pass — unusual layouts, split information, ambiguous views.
- Do NOT extract bar sizes, quantities, or callout details — only the page structure.
- bbox: Return [x, y, width, height] in PIXELS from the top-left of this image, enclosing ALL visible
  content for this structure (title/label row, dimension lines, rebar callouts, view boundary).
  Be GENEROUS — it is better to include neighbouring whitespace than to clip content.
  If you cannot reliably determine the bbox for a structure, omit the field entirely (do not guess wildly).

Return ONLY valid JSON. No explanation text."""


LEGEND_ROW_PROMPT = """You are reading a structural rebar detail drawing.

Your ONLY job is to extract EXPLICIT counted/marked rebar rows from:
- mini barlists
- keyed legend rows
- counted callout text near the detail
- row-style notes like "22#4 wall horz", "12 #4 Verts", "TOP TRANSV MK 470", "Tot 3 Along Top of Wall"

Do NOT return generic inferred grid bars unless the row itself explicitly states the count.
Prefer explicit counted/marked rows over spacing-derived section inference.

This pass is especially important for:
- headwall / wingwall / endwall details
- concrete collar details
- small standard details where a section drawing is paired with tiny counted rows or keyed legends

Many legend rows are split across 2-4 stacked lines. Merge the nearby lines when they
clearly belong to the same row:
- count + size on one line
- cut length on the next line
- location/description or mark on an adjacent line

Examples of split rows you must recombine when visible:
- `12 #4 Verts` + `(7ft 6in)`  -> one explicit row
- `#5, Tot 3 Along Top of Wall` + nearby `10in` note -> one explicit counted row
- `TOP TRANSV MK 470` + nearby `#4 @9oc` + nearby cut-length sketch -> one explicit row

On focus crops, small left/right margin row text is often the entire barlist. Read those
tiny rows carefully instead of only the large section drawing.

If visible, headwall rows may include labels like:
- bottom mat bars
- D-bars top invert
- hoops mk 600
- pipe opening bars
- wall spreaders mk 401
- standees mk 400

If visible, collar rows may include labels like:
- horz
- verts
- top and bottom
- mk 470

If a keyed family is visible, combine the evidence:
- Example: one area shows `"c" BARS #5 @12`
- another area shows `12 Verts mk 500 "c" BARS`
- return an explicit counted row with quantity=12, bar_size="#5", bar_marks=["500"]

Return JSON with this exact shape:
{
  "legend_rows": [
    {
      "structure_label_hint": "best matching structure name on this page",
      "structure_ref_hint": "best matching detail ref if visible, else null",
      "bar_size": "#5",
      "quantity": 12,
      "spacing": "12in",
      "spacing_direction": "vertical|transverse|longitudinal|horizontal|each way|null",
      "location": "wall vertical",
      "bar_type": "fixed_qty",
      "bar_marks": ["500"],
      "dim_a": null,
      "dim_b": "7-6",
      "dim_g": null,
      "notes": "explicit counted legend row",
      "evidence_text": "12 #5 c-bars vert mk 500",
      "row_bbox": [x, y, w, h]
    }
  ]
}

Rules:
- Return ONLY rows with explicit counts, marks, or keyed row identity.
- If a row has a visible mark, include it in bar_marks.
- If a row has an explicit count and size, use bar_type="fixed_qty".
- If the row shows an explicit length like "(7ft 6in)" or "5-0", put it in dim_b.
- row_bbox must tightly cover the counted row text when visible.
- If nothing explicit is visible, return {"legend_rows": []}.

Return ONLY valid JSON. No explanation text."""
