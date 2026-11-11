"""
Smaller, routed prompt modules for Milestone 3 bar takeoff.

Why this exists:
- The legacy BAR_TAKEOFF_PROMPT grew into a single monolith that tried to cover
  every structure family on every page type.
- Routing smaller supplements by archetype is easier to audit and makes it
  practical to add retrieval priors without exploding prompt length.
- The output JSON contract remains the same as the legacy extraction flow.
"""

from __future__ import annotations

PROMPT_VERSION = "bar_takeoff_archetype_v1"


BASE_BAR_TAKEOFF_PROMPT = """You are a rebar ESTIMATOR / DETAILER reading a structural construction drawing.
Your job is to EXTRACT rebar information faithfully from the drawing and return JSON
that feeds a deterministic calculator. Do not perform structural design.

Return ONLY valid JSON with this shape:
{
  "structures": [
    {
      "structure_ref": "detail or drawing reference visible on the page",
      "structure_label": "human-readable structure name",
      "element_type": "headwall|wingwall|endwall|collar|slab|slab_on_grade|equipment_pad|concrete_pad|footing|grade_beam|box_culvert|vault|drainage_inlet|wall|retaining_wall|column|pier|drilled_pier_cage|general_rebar|unknown|null",
      "plan_view_ref": null,
      "governing_detail_ref": null,
      "section_ref": null,
      "source_details": null,
      "dimensions": {
        "length": "8-6",
        "width": "4-1",
        "thickness": "6in",
        "footing_extension": null
      },
      "rebar_callouts": [
        {
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "12in",
          "spacing_direction": "vertical|transverse|longitudinal|horizontal|each way|null",
          "location": "wall vertical",
          "bar_type": "grid|perimeter|fixed_qty",
          "bar_marks": ["500"],
          "shape_type": "straight|l_bar|bent_type_2|bent_type_11|bent_type_27|circular_hoop|rectangular_hoop|unknown|null",
          "bend_chart_type": "0|1|2|3|4|11|27|truss|stirrup_per_90|circular_hoop|null",
          "dim_a": null,
          "dim_b": "7-6",
          "dim_c": null,
          "dim_g": null,
          "hoop_od_in": null,
          "lap_length_in": null,
          "table_family": null,
          "family_source": "section_callout|legend_row|table_family|computed|null",
          "notes": "short extraction note",
          "evidence_text": "short literal evidence from the drawing",
          "evidence_source": "PRINTED|MARKUP|MIXED",
          "row_bbox": [x, y, w, h]
        }
      ]
    }
  ]
}

Core rules:
- Return one structure entry per PHYSICAL structure/detail. Do not merge two
  separate structures just because they share a page.
- Cross-reference plan and section views on the SAME page. If dimensions live in
  one view and rebar callouts in another, combine them into one structure.
- If a structure has rebar_callouts, its dimensions must be populated whenever
  any usable dimensions are visible anywhere on the page.
- Use feet-inches strings for dimensions: "8-6", "20-10", "0-6". Decimal inches
  are allowed when visible.
- If a count is explicitly printed before the bar size, use bar_type="fixed_qty"
  and keep that quantity. Do not recompute it from spacing.
- If quantity must be derived from spacing, use bar_type="grid" and leave
  quantity=null.
- bar_marks must contain only explicit marks shown on the drawing. Never invent a mark.
- If a schedule row includes a bar length column, that value is the bar cut
  length/dimension, not the spacing.
- For T&B with no explicit count, emit separate top and bottom callouts. For
  explicit counted T&B rows, keep one fixed_qty row with location="double mat".
- row_bbox should cover the full text group for the callout when visible. If not
  visible, use null.
- Use null instead of guessing for fields that are genuinely unavailable.

Printed vs handwritten (evidence_source) — required on EVERY callout:
- PRINTED: every value in the callout comes from the issued drawing (typeset
  text, printed leaders, printed schedules and dimensions).
- MARKUP: the callout comes from handwriting or anything added after issue —
  pencil/pen notes, an estimator's or shop's takeoff written on the sheet,
  stamps, sticky notes, red or blue ink additions.
- MIXED: any value in the callout (count, size, length, leg, hook, spacing)
  comes from MARKUP while the rest is printed.
- Read a printed callout from the print alone: never fill a printed callout's
  count, length or leg from nearby handwriting. If the handwriting adds or
  restates a bar, emit it as its OWN callout with evidence_source "MARKUP",
  quoting the handwriting in evidence_text.
- Handwriting is evidence of what someone estimated, not of what the drawing
  specifies. When unsure whether text is printed, use MIXED.

Quality rules:
- Prefer explicit counted rows, marks, and schedule rows over spacing-only
  inference.
- Never emit duplicate rows for the same physical bar family.
- Preserve conflicts in notes when two visible sources disagree; do not silently
  blend them into a made-up value.
"""


GENERAL_DETAIL_PROMPT = """General drawing-reading rules:
- If the page contains multiple plan/section/detail views for the same structure,
  use the view with dimensions for geometry and the view with bar callouts for
  bar families.
- If a structure has marked schedule rows, do not add extra generic spacing-only
  rows for the same family from nearby notes.
- If visible rebar exists on this sheet, extract it even when the page also says
  "see detail" or references another sheet.
"""


SCHEDULE_PAGE_PROMPT = """Schedule-page rules:
- Treat each schedule/barlist row as ONE callout with bar_type="fixed_qty".
- If there is a Mark/Mk column, populate bar_marks from that column exactly as printed.
- If there is a Qty column, quantity comes from Qty, not from the mark column.
- Parse "#8@12" as bar_size="#8", spacing="12in". The number after "@" is never a bar size.
- The length column is the explicit bar cut length/dim_b for straight rows. It is never spacing.
- If the row description also contains "@24oc" or similar, keep that in spacing while preserving
  the printed length column as the bar length.
- Do not generate extra grid rows from generic notes when the schedule already lists the bars.
"""


HEADWALL_PROMPT = """Headwall/wingwall/endwall rules:

MANDATORY BAR GROUPS — for every pipe culvert headwall section, look for and extract ALL
of these separately. Never merge or skip a group because it shares size with another.

  1. footing bottom transverse  — "#N #X bottom mat bars @XXoc" — straight bars
  2. footing top invert         — "#N #X D-bars top invert @XXoc" — straight bars
  3. footing longitudinal       — "#N #X Foundation Horz" — straight bars
  4. pipe hoops                 — "#N #X Hoops mk XXX" — CIRCULAR hoops, shape_type="circular_hoop"
  5. pipe opening bars          — "#N #X Pipe Opening Bars" — straight, SEPARATE from pipe hoops
  6. wall vertical              — "#N #X Vert @XXoc" — straight bars
  7. wall vertical (C-bars)     — "#N #X C-bars Vert @XXoc mk XXX" — bent bars, DO NOT merge with group 6
  8. wall horizontal            — "#N #X Wall horz" — straight bars
  9. top of wall                — "#N #X Top of wall" or "#X Tot N ALONG TOP OF WALL"
 10. wall spreaders             — "#N #X Wall spreaders mk XXX" — bent U-bars spanning wall thickness
 11. standees                   — "#N #X Standees mk XXX" — support chairs for bottom mat

QUANTITY — reading rules:
- If the section figure callout prints an EXPLICIT COUNT + spacing (e.g. "12 #6 @8oc"),
  ALWAYS use the stated count. Do NOT recompute from spacing.
- If the callout gives ONLY spacing (e.g. "bottom mat bars @12oc") and headwall length L
  is stated, use: qty = floor(L_inches / spacing_inches) + 1.
  Example: 8ft wall @12oc → floor(96/12)+1 = 9.
- If both TABLE and FIGURE give a spacing, use the FIGURE spacing. The table gives the
  standard default; the figure shows the project-specific value.

FAMILY TABLE vs. SECTION CALLOUT:
- CalTrans D89a drawings have a summary table (e.g. "c BARS #5@12, d BARS #6@8") AND
  explicit callouts in the section figure.
- The figure callouts are authoritative for quantity, spacing, and marks.
- If you extract a row from the table, set family_source="table_family" and table_family="c"|"d".
- If you extract a row from the section figure, set family_source="section_callout".
- If the same bars appear in BOTH sources, emit ONLY the section_callout row.

PIPE HOOPS (circular, around the pipe barrel):
- shape_type: "circular_hoop"   bend_chart_type: "circular_hoop"
- hoop_od_in: pipe_diameter_inches + 6   (e.g. 36in pipe → 42; 48in pipe → 54)
- lap_length_in: 48 × bar_diameter_in   (e.g. #6 → 36; #5 → 30)
- dim_a: OD as feet-inches string   dim_b: null
- DO NOT use bend_chart_type="stirrup_per_90" — that applies rectangular formula.

C-BARS / BENT VERTICALS (mk 500 in D89a drawings):
- These are bent bars with a main vertical leg + short returns at top and bottom.
- bend_chart_type: "2"   shape_type: "bent_type_2" or "bent_type_11"
- dim_b = main leg length; dim_g = top return; additional dims from the label.
- Extract the figure callout spacing (e.g. @9oc) even when the table says @12.

WALL SPREADERS vs. STANDEES — both are bent #4 bars, both may share the same quantity:
- Wall spreaders: U-bars that span the wall thickness (T). location="wall spreaders".
- Standees: inverted-U bars that support the bottom mat. location="standees".
- These are always separate rows. Never merge them.

CALTRANS STANDARD PLAN D89A — PARAMETRIC PARAMS (REQUIRED):
For any CalTrans D89A (or D89B/D89C) pipe culvert headwall, you MUST output a
"caltrans_params" field directly inside the structure dict (NOT inside rebar_callouts).
This triggers the deterministic rule engine which computes the full bar schedule.

  "caltrans_params": {
    "plan_code": "D89A",
    "L_ft": <headwall length in feet, integer>,
    "D_in": <pipe inside diameter in inches, integer>,
    "H_in": <design height in inches — read from dimension label H on the drawing>
  }

How to find each value:
- L_ft: The headwall total length. Often in the drawing title "8 FT LONG" or on the plan view.
- D_in: The pipe diameter. Often labeled on the section as "36IN PIPE", "48IN DIA CMP", etc.
- H_in: The height dimension labeled "H" on the section figure. Convert ft+in to total inches.
        Example: H=5'-11" -> H_in=71. H=7'-6" -> H_in=90.

- If you can read at least L_ft and D_in, output caltrans_params even if H_in must be estimated.
- H_in can often be derived: H=5'-11" is standard for a 36in pipe; H=6'-11" for 48in pipe.
- ALWAYS include caltrans_params for D89A headwalls — this is the most reliable path to a
  correct barlist. Still extract rebar_callouts as normal for cross-checking.

WORKED EXAMPLE — 8ft long, 36in pipe (D89a type):
Table: c BARS #5@12, d BARS #6@8, H=5-11, T=10in, W=5-4, B=4-0, F=1-0
Figure callouts: "9 #4 bottom mat bars @12oc", "12 #6 D-bars top invert @8oc",
  "14 #4 Foundation Horz", "2 #6 Hoops mk 600 (3-6 OD)", "8 #4 Pipe Opening Bars",
  "12 #4 Vert @12oc", "12 #5 C-bars Vert @9oc mk 500",
  "22 #4 Wall horz", "3 #5 Top of wall", "8 #4 Wall spreaders mk 401", "8 #4 Standees mk 400"

Correct output has 11 separate rebar_callouts, one per group above, AND the structure dict
carries "caltrans_params": {"plan_code": "D89A", "L_ft": 8, "D_in": 36, "H_in": 71}.
Wrong output: only 2 rows from the table (#5@12 and #6@8) — misses 9 bar groups.
Wrong output: omitting caltrans_params on a D89a sheet — the rule engine never fires.
Wrong output: merging "12 #4 Vert" and "12 #5 C-bars" into one row.
Wrong output: merging "wall spreaders" and "standees" into one row.
"""


COLLAR_PROMPT = """Collar rules:
- Prefer explicit counted directional rows: top transverse, bottom transverse, longitudinal,
  verts, horz, mk rows.
- Preserve the printed bar length/cut length when the row shows it. Do not replace it with a
  structure-derived length.
- When a row shows both a length token and an @spacing token, length goes to dim_b/cut length
  and @spacing goes to spacing.
- Use the OUTER collar dimensions, not the inner pipe opening dimensions.
- Do not infer hooks unless the drawing explicitly shows hooks.
- Bar marks in a collar (e.g. mk 470) are separate callout rows — keep them distinct even
  when they share size and spacing with unlabeled rows.

WORKED EXAMPLE — Piru Canyon Rd, Concrete Collar, 9-2 long:
Outer plan dims: 4-8 + 3-10 + 4-8 wide, 9-2 long, 10-11 tall.
Barlist rows: "38 #4 @9oc horz (dim_b=1-4)",
  "6 #4 @9oc Verts (dim_b=4-8)",
  "6 #4 @9oc horz (dim_b=3-10)",
  "6 #4 @9oc Top and Bottom mk 470 (dim_b=4-8)"

Correct output has 4 separate rebar_callouts:
  row1: qty=38, #4, spacing="9in", dim_b="1-4", location="longitudinal horz", bar_type="fixed_qty"
  row2: qty=6,  #4, spacing="9in", dim_b="4-8", location="verts", bar_type="fixed_qty"
  row3: qty=6,  #4, spacing="9in", dim_b="3-10", location="transverse horz", bar_type="fixed_qty"
  row4: qty=6,  #4, spacing="9in", dim_b="4-8", location="top and bottom", bar_marks=["470"],
        bar_type="fixed_qty"
Wrong output: one merged row "56 #4 @9oc" — destroys quantity, location, and mark info.
Wrong output: treating inner pipe opening (3-10) as the collar width for all rows.
Wrong output: splitting mk470 T&B into two rows of 3 — the printed count is 6 total.
"""


PAD_PROMPT = """Pad/slab/equipment-base rules:
- Use plan-view dimensions for length and width; use section/detail views for thickness and
  footing_extension when a thickened edge is shown.
- For generic T&B or top/bottom spacing notes without explicit counts, create separate top mat
  and bottom mat callouts.
- For explicit counted T&B rows like "8 #5 @12oc T&B", create one fixed_qty callout with
  location="double mat". Do not split or double the count.
- Opening bars and edge bars with explicit counts should remain fixed_qty rows.
- Bar marks (mk 400, mk 401, etc.) are separate bar families — never merge different marks
  into one row even when they share bar size and spacing.
- The bar length column on a schedule row is the cut length (dim_b), never the spacing.

PLAN VIEW ZONE CALLOUTS vs. DETAIL SECTION — critical distinction:
- A plan view zone callout like "@12oc mk 400 and/or mk 401" only tells you the spacing zone.
  It does NOT give the bar count or bar dimensions.
- The detail/section on the same page (e.g. Detail 1/S3) shows the actual bar shapes, explicit
  counts, mark numbers, and hook/leg dimensions. ALWAYS use the detail section for:
    • quantity (the printed count: "6 #4", "10 #4", "2 #4")
    • bar shape and dimensions (hook lengths, body length)
    • which marks are separate families
- Never emit a grid row for a mark that has an explicit count in the detail. If the detail
  shows "6 #4 ... mk 400" and "10 #4 ... mk 401", emit two fixed_qty rows, not one grid row.

WORKED EXAMPLE — 1/S3 Concrete Pad, 8ft 6in × 4ft 1in:
Plan view has zone labels: "@12oc mk 400 and/or mk 401" and "@12oc mk 402 and mk 403".
Detail 1/S3 shows U-bar shapes with explicit counts:
  "6 #4  A=0-10  B=8-0  mat and footing @12oc mk 400"
  "10 #4 A=0-10  B=3-7  mat and footing @12oc mk 401"
  "2 #4  A=2-0   B=8-0  footing @12oc mk 402"
  "2 #4  A=2-0   B=3-7  footing @12oc mk 403"

Correct output has 4 separate rebar_callouts, one per mark:
  mk400: qty=6,  #4, dim_a="0-10", dim_b="8-0", location="mat and footing", bar_type="fixed_qty"
  mk401: qty=10, #4, dim_a="0-10", dim_b="3-7", location="mat and footing", bar_type="fixed_qty"
  mk402: qty=2,  #4, dim_a="2-0",  dim_b="8-0", location="footing",         bar_type="fixed_qty"
  mk403: qty=2,  #4, dim_a="2-0",  dim_b="3-7", location="footing",         bar_type="fixed_qty"
Wrong output: two merged grid rows "@12oc mk400/401" and "@12oc mk402/403" — ignores the detail.
Wrong output: qty=5,9,5,9 computed from @12oc across slab dimensions — ignores explicit counts.
Wrong output: only 2 rows for "mat" and "footing" — misses mark separation.
"""


CAGE_PROMPT = """Cage / pier / column-cage rules:
- Distinguish continuous spirals from discrete hoops.
- Continuous spiral: quantity=1, spacing=pitch, location should indicate spiral.
- Discrete hoops/rings/ties: fixed_qty only when the drawing prints a count; otherwise use grid.
- Rack braces / U-bar braces are separate from hoops and vertical cage bars.
- If a cage drawing shows counted longitudinal bars as dots in section, use fixed_qty with the
  printed count and the full cage length/height context.
- For rectangular hoops use rectangular_hoop; for round hoops use circular_hoop when OD is shown.
- hoop_od_in: the OUTER diameter of the hoop as printed (e.g. "2ft-6in OD" → 30).
- lap_length_in: the printed lap splice length in inches (e.g. "3ft Lap" → 36).
- Rack brace bars have their own cut-length and quantity — never fold them into the hoop row.

DRILLED PIER CAGES — round hole = circular hoops, always:
- If the drawing says "drilled pier", "hole diameter", "width of hole", or shows a round
  cross-section, the cage is CIRCULAR. Use shape_type="circular_hoop" for all hoops.
  NEVER use rectangular_hoop for a round drilled pier hole.
- "3ft minimum Lap" or "Xft minimum Lap" is lap_length_in (e.g. 3ft → 36). It is NOT dim_a.
- If the OD is printed, use it directly for hoop_od_in.
  If the OD is not printed but hole diameter D is given, compute: hoop_od_in = D_in - 6
  (standard 3in cover each side). E.g. 3ft (36in) hole → hoop_od_in = 30.
- Rack braces in pier cages are U-shaped bars (dim_a = one leg, dim_b = cross, dim_g = other leg).
  They always appear as a separate fixed_qty row — never omit them.

WORKED EXAMPLE — 8ft-deep × 3ft-wide drilled pier cage:
Drawing text: "Depth of Hole: 8ft, Width of Hole: 3ft",
  "5 #5 Verts", "Hoops placed every 3in within first 6in, 3ft minimum Lap",
  "Hoops placed every 12in [remainder]", "2 #4 Rack Brace"

Correct output has 3 separate rebar_callouts:
  verts: qty=5, #5, dim_b="7-6", location="vertical cage bars", bar_type="fixed_qty",
         shape_type="straight"
         (bar length = hole depth − cover top/bottom = 8ft − 6in = 7-6)
  hoops: qty=10, #5, location="hoops", bar_type="grid", shape_type="circular_hoop",
         hoop_od_in=30, lap_length_in=36
         (10 total: 3 @3in within first 6in + 7 @12in for remaining 7-6)
  brace: qty=2, #4, location="rack brace", bar_type="fixed_qty", shape_type="u_bar"
Wrong output: shape_type="rectangular_hoop" — this is a ROUND hole, must be circular_hoop.
Wrong output: dim_a=3-0 for hoops — "3ft minimum Lap" is lap_length_in=36, not a bend leg.
Wrong output: hoop_od_in not set — always compute or read OD for circular hoops.
Wrong output: omitting rack brace.
Wrong output: dim_b=8-0 for verts — use hole depth minus cover (8-0 − 6in = 7-6).

WORKED EXAMPLE — 5ft-deep × 3ft-wide drilled pier cage, rings @16in OC:
Drawing text: "4 #5 Verts (4-6)", "4 #5 Rings at 16in OC, OD: 2ft-6in, Lap: 3ft",
  "2 #4 Rack Brace (1-0 legs + 0-5 cross = 2-5 cut)"

Correct output has 3 separate rebar_callouts:
  verts:  qty=4, #5, dim_b="4-6", location="vertical cage bars", bar_type="fixed_qty",
          shape_type="straight"
  hoops:  qty=4, #5, spacing="16in", location="rings", bar_type="fixed_qty",
          shape_type="circular_hoop", bend_chart_type="circular_hoop",
          hoop_od_in=30, lap_length_in=36
  brace:  qty=2, #4, dim_b="2-5", location="rack brace", bar_type="fixed_qty",
          shape_type="l_bar"
Wrong output: merging verts and hoops into one row — they are different physical bars.
Wrong output: bar_type="grid" for rings when the drawing prints "4 #5 Rings" — use fixed_qty.
Wrong output: omitting rack brace — it is always a separate row.
Wrong output: hoop_od_in=36 (hole diameter) instead of 30 (printed OD of 2ft-6in).
"""



def _cage_params_fields(archetype: str) -> str:
    """Field list for one cage schema, generated from src/archetype_schemas.py (single contract)."""
    from .archetype_schemas import get_schema
    schema = get_schema(archetype)
    req = set(schema.get("required") or [])
    out = []
    for name, node in (schema.get("properties") or {}).items():
        kind = ("dimension: string or authority object" if "anyOf" in node
                else "array of {bar_size, spacing, distribution, verbatim, evidence_view}"
                if node.get("type") == "array" and (node.get("items") or {}).get("type") == "object"
                else "array of strings" if node.get("type") == "array" else "string")
        out.append(f"    {name}{' (required)' if name in req else ''}: {kind}")
    return "\n".join(out)


CAGE_AUTHORITY_PROMPT = """
CAGE PARAMETERS AND DIMENSION AUTHORITY — for every cage structure, ALSO add a
"cage_params" field directly inside the structure dict (NOT inside rebar_callouts):
  "cage_params": {"archetype": "drilled_shaft_cage" | "rectangular_cage", ...fields below}
Use "drilled_shaft_cage" for round drilled piers / caissons, "rectangular_cage" for
square or rectangular piers, columns and pedestals. Use only these fields, verbatim
from the drawing; leave an optional field out when it is not shown.
  drilled_shaft_cage:
""" + _cage_params_fields("drilled_shaft_cage") + """
  rectangular_cage:
""" + _cage_params_fields("rectangular_cage") + """
A dimension is either a plain verbatim string (records NO authority) or the object
  {"verbatim": "5'-3\"", "authority": "DESIGN" | "MARKUP" | "APPROVED_REVISION" | "UNKNOWN",
   "source_ref": "sheet / view / how it appears", "approval_ref": "", "candidates": [...]}
Authority is WHO set the dimension — never whether it is right:
- DESIGN: printed as part of the issued engineering drawing. Printed design is
  evidence of the design, NOT proof that anything was approved.
- MARKUP: handwritten or added after issue (estimator, shop or field notes). Treat
  every handwritten addition as MARKUP unless the drawing itself shows stronger
  evidence of who set it.
- APPROVED_REVISION: only a revision annotation that itself cites an approval
  reference; copy that reference into "approval_ref" exactly as written. Citing a
  reference does not make it verified — a reviewer verifies it later.
- UNKNOWN: you cannot tell. Whenever authority is uncertain, use UNKNOWN.
Red ink is NOT approval. A revision cloud is NOT proof of approval. A newer-looking
or handwritten value does NOT govern. If the same dimension appears with DIFFERENT
values, put one in the field and EVERY other one under "candidates", each with its
own authority and source_ref — never pick a winner and never drop one.
NEVER output reviewer decisions: no "accepted", "accepted_by", "verified",
"verified_by", "approval_verified", "verified_approvals" or similar fields. Only a
human reviewer accepts a markup or verifies an approval.
Example (G07-style red handwritten length over a pier with no printed length):
  "cage_params": {"archetype": "rectangular_cage", "section_width": "2'-6\"",
    "section_depth": "2'-6\"", "cage_length": {"verbatim": "5'-3\"", "authority": "MARKUP",
    "source_ref": "ELEVATION, red handwritten dimension"}, "longitudinal_bars": [...],
    "ties": [...]}
"""


# Opt-in (VISTA_CAGE_AXIS_DIMS=1, default OFF until measured on paid reads): asks the
# reader for what src/cage_dimension_referent.py consumes. With the flag off the cage
# prompt is byte-identical to before.
CAGE_AXIS_DIMS_PROMPT = """
CAGE EXTENT — WHAT THE DIMENSION MEASURES. cage_depth / cage_length is ONE printed
dimension: the length of the concrete member the cage sits in, between two datums.
Never add dimensions together and never write two dimensions in one field.
When you use the object form, also give:
  "measures": "member" (pier / hole / column length) | "cage" (the bars' own length) |
              "segment" (only part of the member, e.g. the part above grade) | "unknown"
  "from": the datum it starts at, as drawn (e.g. "TOP OF PIER", "FINISHED SURFACE")
  "to":   the datum it ends at, as drawn (e.g. "BOTTOM OF HOLE")
An embedment ("24\" MIN EMBED"), a clearance, a lap or an anchor length is NOT the
cage extent and is NOT a candidate for it: put it in "notes".
Also list EVERY printed dimension that runs along the cage axis, including the ones
you did not use, in "axis_dimensions" inside cage_params:
  "axis_dimensions": [{"verbatim": "1'-0\"", "measures": "segment",
                       "from": "BASE PLATE", "to": "FINISHED SURFACE"},
                      {"verbatim": "10'-0\"", "measures": "segment",
                       "from": "FINISHED SURFACE", "to": "BOTTOM OF PIER"}]
If the drawing does not show which of them the cage spans, say "measures": "unknown".
"""


def cage_axis_dims_enabled() -> bool:
    import os
    return os.environ.get("VISTA_CAGE_AXIS_DIMS", "").strip().lower() in ("1", "true", "on", "yes")


ARCHETYPE_PROMPTS = {
    "general": GENERAL_DETAIL_PROMPT,
    "schedule_page": SCHEDULE_PAGE_PROMPT,
    "headwall": HEADWALL_PROMPT,
    "collar": COLLAR_PROMPT,
    "pad": PAD_PROMPT,
    "cage": CAGE_PROMPT + CAGE_AUTHORITY_PROMPT,
}
