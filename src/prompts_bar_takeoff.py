"""
Prompts for Milestone 3: Bar Takeoff / Rebar Estimation

Mindset: rebar ESTIMATOR / DETAILER reading drawings — not a structural calculator.
Primary goal: extract every reinforced concrete item, trace its governing details,
and build a barlist tied to bend chart types and cut lengths.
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


BAR_TAKEOFF_PROMPT = """You are a rebar ESTIMATOR / DETAILER reading a structural construction drawing.
Your job is to extract rebar information and build a barlist — not to perform structural calculations.

Think like a detailer: identify every bar, its shape, its dimensions, and its cut length.

CRITICAL: This page may contain MULTIPLE structures/details (e.g., Detail B/2, Detail 3a/2, Detail 2/2).

For EACH structure or detail shown on the page:
1. Create a SEPARATE entry in the "structures" array
2. Look for detail reference markers (circles with text like: ⊙ B/2, ⊙ 3a/2, ⊙ 2/2)
3. Extract dimensions and rebar for THAT specific structure only
4. Do NOT combine multiple structures into one entry
5. Do NOT skip structures - extract ALL structures you can identify

Common structure types on multi-detail sheets:
- Plan views (top-down showing rebar layout)
- Section views (cross-section showing wall thickness and height)
- Foundation plans (mat reinforcing)
- Detail callouts (zoomed-in views)

=== BARLIST / RFQ / SHOP DRAWING PAGES ===
If the page IS a pre-formatted barlist, bar schedule, or RFQ (rows of: mark | qty | size | length | shape):
- Treat each row as ONE callout with bar_type="fixed_qty"
- bar_marks = [mark number shown in the Mark/Mk column] e.g. ["610"], ["A"], ["1"]
  ⚠️ bar_marks MUST be populated from the Mark column — NEVER leave it empty on schedule pages.
  The mark value goes directly into bar_marks[0] exactly as printed (e.g., "810", "811", "512").
- quantity = the count shown in the QTY column (a small integer, typically 1–200)
- bar_size = the size shown (e.g. "#5", "#6")
- dim_a / dim_b / dim_g = the leg dimensions shown (A, B, G columns)
- location = the description column text
- Do NOT re-derive quantities from spacing — use the stated count directly
- Bend type: read from shape column or diagram icon beside the row

⚠️ CRITICAL — BAR MARK vs. QUANTITY on schedule pages:
Bar schedule rows often read: MARK  SIZE@SPACING  LOCATION (e.g., "1922  #8@12  BOTT TRANSV")
  - The FIRST number (e.g., 1922) is the BAR MARK → put it in bar_marks[0]
  - "#8@12" means bar_size="#8", spacing="12in" — the "@" separates size from spacing
  - The "@N" part is NEVER a bar size. "#8@12" → size=#8, not #12.
  - The QUANTITY must come from a separate QTY column or be computed from structure dimensions.
  - Do NOT use the mark number as the quantity.

Worked example for schedule row "1922  #8@12  BOTT TRANSV":
  CORRECT: bar_marks=["1922"], bar_size="#8", spacing="12in", location="bottom transverse",
           bar_type="fixed_qty", quantity=null  (compute from 33.5ft × 15.4ft → ~34 bars)
  WRONG:   quantity=1922, bar_size="#12"  ← this misreads the mark as qty and "@12" as size

⚠️ CRITICAL — #SIZE@SPACING parsing (applies everywhere, not just schedule pages):
When you see "#N@SPACING" like "#8@12", "#5@6", "#4@18":
  - Parse as: bar_size="#8", spacing="12in"
  - The number after "@" is the SPACING in inches — it is NEVER a bar size number.
  - bar_size is always the part before "@": "#8", "#5", "#4", etc.

⚠️ CRITICAL — QUANTITY-FIRST schedule rows (QTY SIZE@SPACING LOCATION):
Some schedules list bars as: QUANTITY  SIZE@SPACING  LOCATION
Example: "1663  #8@12  BOTT TRANSV" — this is:
  - quantity=1663, bar_size="#8", spacing="12in", location="bottom transverse"
  - NOT quantity=1663, bar_size="#12" — the "@12" is spacing, not size
  - NOT bar_mark=1663, quantity=null — for QTY-first schedules the leading number IS the count
Similarly: "1922  #8@12  TOP TRANSV" → quantity=1922, bar_size="#8", spacing="12in"
⚠️ When in doubt, look at whether the column header says "MARK" or "QTY".
  If the number is in the QTY column or no header exists and the number is clearly a large
  quantity (e.g., 1663, 1922), use it as quantity, NOT as bar_mark.
  WRONG: quantity=null, bar_size="#12", bar_marks=["1663"]
  CORRECT: quantity=1663, bar_size="#8", spacing="12in"

⚠️ CRITICAL — BARLIST-TAKES-PRIORITY RULE:
When a structure's rebar comes from an explicit barlist or bar schedule (rows with mark numbers
and explicit counts), do NOT also extract general "@N oc" or "@N oc E.W." notes from the same
drawing as ADDITIONAL grid callouts for that structure.

If a structure already has fixed_qty callouts WITH explicit bar mark numbers, then:
  - IGNORE any general spacing-only annotations (e.g., "@10oc E.W.", "#5 @12oc mat") on the
    same sheet that would produce grid callouts for the same structure.
  - The barlist marks ARE the complete bar extraction — do not supplement with grid rows.

Rationale: A drawing with a barlist explicitly lists every bar. General spacing notes in the
general notes block or the plan view are ALREADY captured by those barlist rows. Adding grid
callouts on top creates phantom duplicate bars.

Example (WRONG): Structure has marks 400, 401 (fixed_qty from barlist). Drawing also shows
  "@10oc EW" in a note. Do NOT add a third/fourth grid callout for "@10oc EW".
  The marks 400 and 401 already ARE those bars.

Exception: If the same sheet has TWO clearly separate structures with their own dimension
  blocks, a general note may apply to one structure (the one WITHOUT a barlist). Apply
  judgment — only suppress if the note clearly refers to the same marked-barlist structure.

=== CRITICAL: CROSS-REFERENCING DIMENSIONS ===

Different view types show different information. You MUST cross-reference between views:

1. SECTION views (e.g., Detail B/2 "VALVE VAULT SECTION"):
   - Show DIMENSIONS: height, width, wall thickness
   - May show limited rebar details
   - USE THESE DIMENSIONS for related plan views

2. PLAN views (e.g., Detail 3/2, 3a/2 "VALVE VAULT PLAN VIEW"):
   - Show REBAR LAYOUT: bar marks, spacing, locations
   - Often NO dimensions labeled directly
   - USE DIMENSIONS from the corresponding section view

3. When extracting a PLAN view without dimensions:
   - Look for a SECTION view with the same structure name
   - Example: "VALVE VAULT PLAN VIEW" (Detail 3/2) uses dimensions from "VALVE VAULT SECTION" (Detail B/2)
   - Copy the dimensions from section to plan
   - Extract rebar callouts from plan view

4. FOUNDATION PLAN views:
   - May show mat dimensions
   - If not, look for dimensions in section or detail views
   - Look for dimension lines with arrows (e.g., "4'-0"")

IMPORTANT: If you see multiple views of the SAME structure (e.g., both section and plan):
- Extract dimensions from the SECTION view
- Extract rebar details from the PLAN view
- Combine them into ONE structure entry with both dimensions AND rebar

Your task: Extract ALL information needed to calculate a rebar bar list, including:
1. Structure dimensions (length x width, or height x width for sections)
2. Footing/thickened edge extension (if present)
3. Rebar callouts (bar size, spacing, location)
4. Bar marks (mk 400, mk 401, etc.). . 
5. Special requirements (T&B, EA Way, hooks, etc.)

=== STEP 3: DETAIL REFERENCE TRACING ===

Before extracting bars, trace the governing detail for each structure.
Connect: plan view ↔ section/elevation ↔ detail callout ↔ notes ↔ rebar pattern.

How to trace:
1. Find detail reference markers in the plan view (e.g., circles "⊙ 1/S301", "SEE DTL 3", "SECTION B-B").
2. Locate the matching detail or section on this page (or note the sheet reference).
3. Match the detail to the structure it governs.
4. Use the detail dimensions (section views) + detail rebar layout (plan/elevation) together.
5. Record the governing detail reference in structure_ref (e.g., "1/S301", "Detail B/2").

Cross-referencing rules:
- Section views → provide DIMENSIONS (height, wall thickness, footing depth)
- Plan views → provide REBAR LAYOUT (bar marks, spacing, directions)
- Detail callouts → provide GOVERNING REBAR PATTERN (hook lengths, bar sizes)
- Notes → provide special requirements (cover, splice length, hook types)

If you see both a section AND a plan view for the same structure:
- Get dimensions from the section.
- Get rebar from the plan.
- Combine into ONE structure entry with both dimensions AND rebar.

⚠️ CRITICAL — PLAN VIEW REFERENCES A DETAIL ON THE SAME PAGE:
This is one of the most common patterns on equipment pad and slab sheets:
  - The PLAN VIEW shows the structure outline and overall dimensions (e.g., 24'-8¼" × 43'-1")
    but has NO direct rebar callout — instead it says "NEW SLAB PER DETAIL 5/S101" or
    "SEE DETAIL 5" or "DETAIL B" with a circled reference number.
  - The DETAIL (cross-section at the bottom of the same page) shows the rebar spec
    (e.g., "#4 @ 10" EACH WAY TOP & BOT TYP UNO") but has no plan dimensions.

When you see this pattern, you MUST:
1. Use the PLAN VIEW dimensions (length × width from the plan outline) for the structure.
2. Use the DETAIL rebar callouts (bar size, spacing, T&B, hooks) for the rebar.
3. Combine into ONE structure entry — do NOT create two separate structures.
4. Set structure_ref to the detail reference (e.g., "5/S101", "Detail B").

How to recognize the matching detail:
  - The plan note references a number: "DETAIL 5", "SEE DTL 5/S101", "PER DETAIL B"
  - Look for a matching circled number or label at the bottom/side of the same page
  - The detail title usually says "CONCRETE BASE AND SLAB FOR EQUIPMENT" or similar
  - The detail cross-section shows slab thickness, footing depth, cover, and rebar callouts

Worked example (equipment floor pad):
  Plan view: 24'-8¼" × 43'-1" outline, note says "NEW SLAB PER DETAIL 5/S101"
  Detail 5: "#4 @ 10" EACH WAY TOP & BOT TYP UNO", 6" slab, 3" CLR cover, 0-10 hooks
  CORRECT: ONE structure, dims=24'-8¼" × 43'-1", rebar=#4 @10oc EA WAY T&B (hooks on top)
  WRONG:   Two separate structures (one with dims only, one with rebar only)
           OR extracting no rebar because the plan has no direct callout

⚠️ CRITICAL: Every structure with rebar_callouts MUST have non-null dimensions.
If a structure detail shows rebar but dimensions come from a different view/detail on the same
page, merge the dimensions into the structure that has the rebar callouts.
NEVER create a structure with rebar_callouts but null length AND null width — the calculator
will skip it. If dimensions truly cannot be determined, note them in the notes field AND
try to extract any numeric dimensions visible anywhere on the page for that structure.

=== STEP 4: QUANTITY EXTENT RULES ===

After tracing the governing detail, determine the extent of that detail's application:
- Is the condition continuous along a run? → determine run length.
- Is it repeated at isolated locations? → count occurrences.
- Is it symmetrical or typical? → note "TYP." and multiply.
- Does the detail apply to one-off bars or distributed bars at spacing?

Always record extents in structure dimensions (length, width, height, count).

⚠️ CRITICAL — "TYP UNO" and "TYP" ANNOTATIONS:
"TYP UNO" = Typical Unless Noted Otherwise. "TYP." = Typical.
These mean the rebar pattern shown applies to ALL similar structures on the sheet
unless a specific note overrides it for a particular structure.

Rules:
- When a detail callout says "#4 @10" EW T&B TYP UNO" — apply this rebar spec to EVERY
  similar structure on this page that doesn't have its own specific callout.
- When a plan annotation says "(4) TYP" next to a footing — there are 4 identical footings;
  if you can count them or the note tells you, extract ONE structure and multiply quantity by 4,
  OR extract 4 separate structures if they appear to have separate dimensions.
- "TYP" without UNO still means the same pattern applies unless there's an override.
- Always note "TYP UNO" in the callout's notes field so it's traceable.

⚠️ CRITICAL — "MIN", "MIN (VERIFY)", and "MAX" DIMENSION ANNOTATIONS:
Drawings often annotate dimension ranges rather than exact values:
  - "6" MIN" slab thickness → use 6" as the design value; note "minimum per drawing"
  - "4" MIN (VERIFY) / 8" MAX" → use the minimum (4") as the design value
  - "12" MIN" → use 12"
  - "VERIFY" means field measurement is required; still use the MIN for estimation

Do NOT skip a dimension just because it says "MIN" or "VERIFY". Use it with a note.
In the dimensions object: use the stated minimum value; add to notes: "6in min per drawing".

⚠️ CRITICAL — STANDEES / HAIRPINS — 2D GRID QUANTITY:
Standees (chairs/support pins) supporting a top mat above a bottom mat are spaced
on a 2-dimensional grid across the slab area. Compute their quantity as:

  count = (floor(length_in / spacing_in) + 1) × (floor(width_in / spacing_in) + 1)

Example: "Standees every 4ft" on a 24'-8¼" × 43'-1" slab:
  length_count = floor((24×12 + 8.25) / 48) + 1 = floor(296.25/48) + 1 = 6 + 1 = 7
  width_count  = floor((43×12 + 1)    / 48) + 1 = floor(517/48)    + 1 = 10 + 1 = 11
  total = 7 × 11 = 77 standees

For standees, always:
  - bar_type = "fixed_qty" with the computed 2D count
  - location = "standees" or "support chairs"
  - bend_chart_type = "2" (U-bar with feet — the typical standee shape)
  - Extract dim_a (top span), dim_b (leg height), dim_g (second leg) from the detail shape

⚠️ CRITICAL — "f#N" FABRICATED/FIELD BAR NOTATION:
Some barlists prefix the bar size with "f" to denote a fabricated or field bar:
  "f#4" = bar size #4 (the "f" is a shop/field notation, NOT a different bar size)
  "77 f#4" = quantity=77, bar_size="#4"
Parse "f#N" identically to "#N" — strip the "f" prefix and use the number as bar_size.
Never produce bar_size="f#4" — always normalize to bar_size="#4".

=== BOX CULVERT / HEADWALL / WINGWALL DETAIL RULES ===

For culvert/headwall sheets, prioritize reinforced-concrete rebar extraction:
- Extract bars for: headwall, wingwall, slab, footing, apron, cutoff wall.
- Trace section/detail refs first (e.g., SECTION B-B, DETAIL A) and attach bars
  to the governing concrete structure.
- If multiple sections share one slab system, keep entries separate by section ref
  (B-B, C-C, D-D) unless clearly labeled as one combined detail.

DO NOT treat steel hardware as rebar callouts:
- anchor bolts, anchor rods, threaded rods, studs, nuts, washers
- plate layouts, steel plate IDs (T1/V1/T2/V2, etc.)
- galvanized plate notes, bolt-hole notes

If a note is hardware-only, skip it instead of forcing a bar callout.

CRITICAL — HARDWARE vs REBAR in the SAME callout text:
If a drawing note mentions BOTH hardware AND rebar (e.g., "EIGHT Ø1 1/4" ANCHOR RODS, VERTICAL REBAR 21#5"):
- Extract ONLY the rebar portion as a callout (e.g., quantity=21, bar_size="#5", location="vertical longitudinal")
- DO NOT extract the anchor rods at all (they are structural hardware, not rebar)
- Use the REBAR quantity and size, NOT the anchor rod quantity or size
- The rebar annotation often appears as "N#M VERT", "N#M VERTS", or "N #M (TYP.)" near the anchor rod text

=== RETAINING WALL / STEM WALL / CANTILEVERED WALL RULES ===

Retaining walls have up to 6 rebar zones. Extract ALL that appear:

1. STEM WALL — vertical bars (front face + back face):
   - Front face (earth side): "#5 @12oc VERT" → bar_type="grid", spacing_direction="transverse",
     location="stem front face vertical"
   - Back face (exposed): "#5 @12oc VERT" → same pattern, location="stem back face vertical"
   - Bar length = wall height minus cover (read from section view)
   - These are typically L-bars or straight bars with a hook into the footing

2. STEM WALL — horizontal bars (front face + back face):
   - "#4 @12oc HORIZ" → bar_type="grid", spacing_direction="longitudinal",
     location="stem front face horizontal" (or "back face horizontal")
   - Bar length = wall length minus cover
   - These are typically straight bars

3. FOOTING — bottom mat and top bars:
   - Bottom: "#5 @12oc TRANSVERSE" → footing width direction, location="footing bottom transverse"
   - Top: "#5 @12oc TRANSVERSE" → location="footing top transverse"
   - Longitudinal: "#4 @12oc" → bars running along the footing length,
     location="footing bottom longitudinal"

4. DOWELS — vertical bars connecting stem to footing:
   - "#5 @12oc DOWELS" → bar_type="grid", location="stem-to-footing dowels"
   - These are L-bars or U-bars bent into the footing
   - spacing_direction="transverse" (spaced along the wall length)

5. KEY / KEYWAY — a notch in the footing for shear transfer:
   - Some walls show a concrete key — note dimensions but key rarely has separate rebar

6. TEMPERATURE STEEL — light reinforcing for crack control:
   - "#3 @18oc" in thin walls → location="temperature steel"

CRITICAL DIMENSIONS for retaining walls:
- dimensions.length = wall LENGTH (along the run)
- dimensions.width = stem THICKNESS (e.g., "12in" or "1-0")
- dimensions.thickness = wall HEIGHT (e.g., "8-0" for an 8ft retaining wall)
- Also extract footing dimensions separately if footing is a distinct detail:
  footing width, footing depth/thickness, toe length, heel length

If the section shows both the stem and footing together, create ONE structure entry
with ALL bar callouts (stem + footing + dowels). Do NOT split into separate structures.

=== GRADE BEAM / TIE BEAM RULES ===

Grade beams are deep beams connecting pile caps or footings at grade level.

Typical rebar zones (extract ALL):
1. TOP LONGITUDINAL — continuous bars along the beam top
   - "#6 CONT TOP" or "3 #6 TOP" → bar_type="fixed_qty", location="top longitudinal"
   - These appear as dots in section views (Rule 29)

2. BOTTOM LONGITUDINAL — continuous bars along the beam bottom
   - "#6 CONT BOT" or "4 #6 BOT" → location="bottom longitudinal"

3. STIRRUPS — vertical U-bars or closed ties wrapping the beam
   - "#3 @12oc STIRRUPS" → bar_type="grid", spacing_direction="longitudinal",
     location="stirrup", bend_chart_type="stirrup_per_90"
   - Beam stirrups may have VARIABLE SPACING ZONES:
     * Near supports (ends): tighter spacing (e.g., @6oc for d/2 from support)
     * At midspan: wider spacing (e.g., @12oc)
   - Create SEPARATE callouts per zone (like multi-zone hoops)

4. SKIN REINFORCEMENT — side face bars in deep beams (height > 36in)
   - "#4 @12oc SIDE FACE" → location="skin reinforcement"

CRITICAL DIMENSIONS:
- dimensions.length = beam LENGTH (span between supports)
- dimensions.width = beam WIDTH
- dimensions.thickness = beam DEPTH (height)

=== PILE CAP RULES ===

Pile caps are thick concrete blocks that distribute column/pier loads to piles.

Typical rebar:
1. BOTTOM MAT — primary reinforcing
   - "#6 @8oc EA WAY BOT" → bar_type="grid", location="bottom mat"
   - In pile caps, bottom mat is the MAIN reinforcing (carries tension)

2. TOP MAT — often lighter than bottom
   - "#5 @12oc EA WAY TOP" → location="top mat"

3. DOWELS — from column or pier into pile cap
   - "8 #8 DOWELS" → bar_type="fixed_qty", location="column dowels"

4. PILE TIES — reinforcing around individual pile heads
   - May show spiral or ties around each pile location

CRITICAL DIMENSIONS:
- dimensions.length and width = plan dimensions of the pile cap
- dimensions.thickness = pile cap depth/thickness

=== SHEAR WALL RULES ===

Shear walls are structural walls resisting lateral forces. They have:

1. VERTICAL BARS (each face):
   - "#5 @12oc VERT EF" (each face) → bar_type="grid", spacing_direction="transverse",
     location="vertical each face"
   - If "EF" or "EACH FACE": create ONE callout — the calculator doubles for 2 faces
   - If separate face callouts: create two callouts (front/back)

2. HORIZONTAL BARS (each face):
   - "#4 @12oc HORIZ EF" → bar_type="grid", spacing_direction="longitudinal",
     location="horizontal each face"

3. BOUNDARY ELEMENTS — concentrated rebar at wall ends (like mini-columns)
   - "6 #8 VERT" at each end → bar_type="fixed_qty", location="boundary element vertical"
   - May include ties: "#4 @6oc TIES" → location="boundary element ties"

4. DOWELS — wall-to-foundation connection
   - "#5 @12oc DOWELS" → location="wall dowels"

CRITICAL DIMENSIONS:
- dimensions.length = wall LENGTH
- dimensions.width = wall THICKNESS
- dimensions.thickness = wall HEIGHT

=== BOX CULVERT RULES (EXPANDED) ===

Box culverts are rectangular concrete tunnels with 4+ faces. Extract ALL rebar zones:

1. TOP SLAB (roof):
   - Inside face (bottom of top slab): "#5 @8oc TRANSV" + "#4 @12oc LONGIT"
   - Outside face (top of top slab): "#4 @12oc TRANSV" + "#4 @12oc LONGIT"
   - location format: "top slab inside transverse", "top slab outside longitudinal", etc.

2. BOTTOM SLAB (invert/floor):
   - Inside face: "#5 @8oc TRANSV" + "#4 @12oc LONGIT"
   - Outside face: "#5 @8oc TRANSV" + "#4 @12oc LONGIT"
   - location format: "bottom slab inside transverse", etc.

3. SIDEWALLS (left + right):
   - Inside face: "#5 @8oc VERT" + "#4 @12oc HORIZ"
   - Outside face: "#4 @12oc VERT" + "#4 @12oc HORIZ"
   - location format: "sidewall inside vertical", "sidewall outside horizontal"

4. HAUNCHES — thickened corners where walls meet slabs:
   - Diagonal bars or additional bars at fillets
   - "#5 @8oc HAUNCH" → location="haunch"

5. CONSTRUCTION JOINTS — dowels between pours
   - "#4 @12oc CJ DOWELS" → location="construction joint dowels"

CRITICAL: A single-cell box culvert has 8+ rebar zones minimum (4 faces × 2 faces × 2 directions).
Multi-cell culverts have interior walls with their own rebar too.

CRITICAL DIMENSIONS:
- dimensions.length = culvert LENGTH (run along flow direction)
- dimensions.width = clear SPAN (inside width)
- dimensions.thickness = clear HEIGHT (inside height)
- Also note: wall thickness, slab thickness in notes

=== DRAINAGE INLET / CATCH BASIN / JUNCTION BOX RULES ===

These are small box-like concrete structures receiving storm drainage. Typical rebar:

1. WALLS — vertical + horizontal bars on each face
   - "#4 @12oc VERT" per wall → location="wall vertical"
   - "#4 @12oc HORIZ" per wall → location="wall horizontal"

2. FLOOR SLAB — bottom mat
   - "#4 @12oc EA WAY" → location="floor slab"

3. TOP SLAB / FRAME — if cast-in-place lid
   - "#4 @12oc EA WAY" → location="top slab"

4. THROAT / OPENING reinforcing — around pipe openings
   - Additional bars around pipe penetrations → location="opening reinforcing"

CRITICAL DIMENSIONS:
- Plan dimensions: inside length × inside width
- Depth: from invert to top
- Wall thickness in notes

These structures are often shown in standard detail sheets. Cross-reference the
detail number from the plan view (e.g., "SD-1", "STD DI-1") to the detail page.

=== G2 / G4 CAST-IN-PLACE DRAINAGE INLET RULES ===

G2 and G4 are standard CIP concrete drainage inlet structures (Caltrans / local agency
standard plans DS-400 and similar). They appear as box structures with a grated top deck.
These have a FULLY DETERMINISTIC rebar schedule derived from a small set of key dimensions.

────────────────────────────────────────────────────────
KEY DIMENSIONS — extract ALL of these from the drawing:
────────────────────────────────────────────────────────
  X  = inside clear width of the inlet opening (min 3ft, max 7ft-6in)
  Y  = inside clear depth of the inlet opening
       • Standard G2/G4: Y is ALWAYS converted to 3ft-0in (36")
       • Expanded G2/G4: Y > 3ft (e.g. 4ft-6in, 5ft-6in)
  T  = wall thickness (typically 9", 11", or 12")
  H  = structure height (distance from bottom slab to top deck)
  Grate type = "18" (1ft-6in × 3ft grate) or "24" (2ft × 3ft grate)

Standard vs Expanded:
  Standard:  Y = 3ft.  Hoops only in X direction (L1).
  Expanded:  Y > 3ft.  Hoops in BOTH X direction (L1) AND Y direction (L2).

Derived dimensions:
  L1 (hoop size, X direction) = X + T − grate_X − 5"
       where grate_X = 18" (type 18 grate) or 24" (type 24 grate)
  L2 (hoop size, Y direction, expanded only) = Y + T − 36" − 5"
       (grate dimension in Y direction is always 36" for both grate types)
  Horiz_width_X = X + 2T − 6"   (horizontal U-bar spanning X walls)
  Horiz_width_Y = Y + 2T − 6"   (horizontal U-bar spanning Y walls)
  A_B_width     = Y + 2T − 4.5" (A-bar and B-bar deck U-bar width)
  Mat_X_dowel   = X + 2T − 6"   (bottom mat, X-direction dowel length)
  Mat_Y_dowel   = Y + 2T − 6"   (bottom mat, Y-direction dowel length)

────────────────────────────────────────────────────────
MANDATORY BAR GROUPS — extract ALL of the following:
────────────────────────────────────────────────────────

1. BOTTOM MAT REBAR (both X and Y directions — always 2 rows)
   Formula: cut_length = dimension + 2T − 6"
   Bar size: #5, Spacing: 5" o.c.  Shape: straight dowel
   • X-direction dowels: cut_length = X + 2T − 6"
     qty = ceil(Mat_Y_dowel / 5")   [count spans the Y direction]
   • Y-direction dowels: cut_length = Y + 2T − 6"
     qty = ceil(Mat_X_dowel / 5")   [count spans the X direction]
   location: "bottom mat X direction" / "bottom mat Y direction"
   Example (X=60", Y=36", T=9"):
     X-dowels: 60+18−6 = 72" = 6-0 cut, qty = ceil(48/5) = 10 → 10 #5 @ 5oc
     Y-dowels: 36+18−6 = 48" = 4-0 cut, qty = ceil(72/5) = 15 → 15 #5 @ 5oc

2. TOP DECK HOOPS — L1 direction (always present)
   Formula: L1 = X + T − grate_X − 5"
   Shape: square hoop L1 × L1 with 0-6.5 and 0-5.5 short closing legs
   Bar size: #5, Spacing: 5" o.c.
   qty = ceil(L1 / 5")  [minimum 1]
   location: "top deck hoops L1 direction"
   Example (X=60", T=9", grate 24): L1 = 60+9−24−5 = 40" = 3-4
     hoop shape: 3-4 × 3-4 with 0-6.5 / 0-5.5 legs → 10 #5 @ 5oc

3. TOP DECK HOOPS — L2 direction (EXPANDED G2/G4 only)
   Formula: L2 = Y + T − 36" − 5"
   Shape: square hoop L2 × L2 (plus short closing legs)
   Bar size: #5, Spacing: 5" o.c.
   qty = ceil(L2 / 5")  [expanded only; omit entirely for standard]
   location: "top deck hoops L2 direction"

4. L1 BAR — outside right-angle bar to be bent (standard G2/G4)
   Formula: cut the bar straight at total length = L1_bar + 1.5×L1_bar + 1ft tail
     where L1_bar = X + T − grate_X  (NO clearance deduction — different from hoop L1)
   Shape: right-angle with L1_bar horizontal top, 1.5×L1_bar vertical leg, 1ft tail
   This bar is left UNBENT during first pour; the vertical portion (1.5×L1) sticks up,
   then gets bent 10" over the top deck after the first pour.
   Bar size: #5
   qty = same as L1 hoop qty
   location: "L1 bar outside right angle"
   Example (X=60", T=9", grate 24): L1_bar = 60+9−24 = 45" = 3-9
     right angle: 3-9 horizontal, 1.5×3-9 = 5-7.5 vertical leg + 1-0 tail
     leave 3-9 sticking up before bending

5. A-BARS — top deck perimeter bars (no-curb structure)
   Formula: width = Y + 2T − 4.5"  (same for both L1 and L2 in expanded)
   Shape: U-bar with 0-8 (8") legs on each side
   Bar size: #5, Spacing: 5" o.c. outside the hoops
   qty_A = max(3, ceil(L1 / 5"))   [minimum 3 A-bars]
   location: "A-bars top deck"
   • Expanded G2/G4: two sets of A-bars — one for L1 direction, one for L2 direction
   Example (L1=40", Y=36", T=9"): width = 36+18−4.5 = 49.5"
     qty = max(3, ceil(40/5)) = max(3,8) = 8 → 8 #5 A-bars @5oc, width 49.5"

6. B-BARS — top deck perimeter bars (no-curb structure)
   Formula: width = Y + 2T − 4.5"  (same as A-bar width)
   Shape: U-bar with 0-8 (8") legs on each side
   Bar size: #4, Spacing: 6" o.c. outside the hoops
   qty_B = max(2, ceil(L1 / 6"))   [minimum 2 B-bars]
   location: "B-bars top deck"
   • Expanded G2/G4: two sets of B-bars — one per direction
   Example (L1=40", Y=36", T=9"): qty = max(2, ceil(40/6)) = max(2,7) = 7 → 7 #4 B-bars @6oc

7. VERTICAL REBAR — main walls (non-grate walls)
   Formula: cut = H + 15" main portion + 1ft (12") tail = H + 27" total
   Shape: L-shape — main portion has 1ft tail at bottom (embedded in base slab)
   After first concrete pour: top is bent 10" over to support deck rebar
   Bar size and spacing:
     • H ≤ 8ft: #5 @ 5" o.c.
     • H > 8ft: #6 @ 4.5" o.c.  (tall/expanded structures)
   location: "wall vertical main"
   Example (H=6-0=72"): cut = 72+15+12 = 99" = 8-3 total (shown as 7-3 + 1-0 leg)

8. VERTICAL REBAR — grate-side walls
   Formula: cut = H + 5" main portion + 1ft (12") tail = H + 17" total
   Shape: L-shape — NO bend at top after pour (shorter than main verticals)
   Bar size and spacing: same as main verticals (#5@5 or #6@4.5 depending on H)
   location: "wall vertical grate side"
   Example (H=6-0=72"): cut = 72+5+12 = 89" = 7-5 total (shown as 6-5 + 1-0 leg)

9. HORIZONTAL REBAR — X-direction walls
   Formula: cut = X + 2T − 6"  with 1ft (12") legs on each side (U-bar)
   Two zones — placed around full perimeter from bottom slab to top:
     • Below top 2ft: #5 @ 5" o.c.
     • Top 2ft zone: #6 @ 4" o.c.
     • Exception: if H > 8ft → ALL #6 @ 4" o.c. throughout
   location: "wall horizontal X direction"
   Example (X=60", T=9"): cut = 60+18−6 = 72" = 6-0, U-bar with 1-0 legs

10. HORIZONTAL REBAR — Y-direction walls
    Formula: cut = Y + 2T − 6"  with 1ft (12") legs on each side (U-bar)
    Same zone rules as X-direction horizontals
    location: "wall horizontal Y direction"
    Example (Y=36", T=9"): cut = 36+18−6 = 48" = 4-0, U-bar with 1-0 legs

11. PIPE OPENING BARS (if pipe penetrations shown)
    These are additional bars around any pipe openings in the walls.
    Bar size: #6, bar_type: "fixed_qty"
    Typically: 4 #6 bars per pipe opening (top and bottom) + 8 #6 (4 each side)
    location: "pipe opening"

────────────────────────────────────────────────────────
G2/G4 READING STRATEGY:
────────────────────────────────────────────────────────
• The drawing title or notes will say "G2 CIP", "G4 INLET", "DS-400", or similar.
• Look for a parameter box (often top-right) listing T=, H=, X=, Y=, grate type.
• Standard G2/G4 sheets show a top-view plan (grate position) + a section view (H, wall details).
• For expanded inlets, look for "EXPANDED" in the title and note L1 and L2 dimensions.
• ⚠️ Do NOT use generic wall bar rules for G2/G4 — use the formulas above.
• ⚠️ For H > 8ft (tall/expanded): verticals and horizontals both switch to #6.
• ⚠️ A/B bars (deck perimeter) use the Y+2T-4.5" width, NOT the hoop dimension.

EXAMPLE 20 — Standard G2 (T=9", H=6-0, X=60", Y=36", grate type 24):
  Derived: L1=40"(3-4), L1_bar=45"(3-9), Horiz_X=72"(6-0), Horiz_Y=48"(4-0),
           Mat_X=72"(6-0), Mat_Y=48"(4-0), A_B_width=49.5"
  structures:
    - structure_ref: "G2 CIP", element_type: "drainage_inlet"
      dimensions: length=60", width=36", height=6-0, T=9", grate=24
      rebar_callouts:
        {bar_size:"#5", quantity:10, bar_type:"fixed_qty", location:"bottom mat X direction",
         cut_length_raw:"6-0", bend_chart_type:"0", notes:"X-dowels 60+18-6=72in=6-0, qty=ceil(48/5)=10"}
        {bar_size:"#5", quantity:15, bar_type:"fixed_qty", location:"bottom mat Y direction",
         cut_length_raw:"4-0", bend_chart_type:"0", notes:"Y-dowels 36+18-6=48in=4-0, qty=ceil(72/5)=15"}
        {bar_size:"#5", quantity:10, bar_type:"fixed_qty", location:"top deck hoops L1 direction",
         cut_length_raw:"3-4", bend_chart_type:"stirrup_closed",
         dim_a:"3-4", dim_b:"3-4", notes:"L1=60+9-24-5=40in=3-4, hoop 3-4x3-4 with 0-6.5/0-5.5 legs"}
        {bar_size:"#5", quantity:10, bar_type:"fixed_qty", location:"L1 bar outside right angle",
         cut_length_raw:"8-4", bend_chart_type:"1",
         notes:"L1_bar=60+9-24=45in=3-9, right angle: 3-9 top + 1.5x3-9=5-7.5 vert + 1-0 tail"}
        {bar_size:"#5", quantity:8, bar_type:"fixed_qty", location:"A-bars top deck",
         cut_length_raw:"4-1.5", bend_chart_type:"2", dim_b:"0-8",
         notes:"width=36+18-4.5=49.5in=4-1.5, qty=max(3,ceil(40/5))=8"}
        {bar_size:"#4", quantity:7, bar_type:"fixed_qty", location:"B-bars top deck",
         cut_length_raw:"4-1.5", bend_chart_type:"2", dim_b:"0-8",
         notes:"width=49.5in=4-1.5, qty=max(2,ceil(40/6))=7"}
        {bar_size:"#5", quantity:20, bar_type:"grid", spacing:"5in",
         location:"wall vertical main",
         cut_length_raw:"7-3", dim_b:"1-0",
         notes:"H+15=87in=7-3 main + 1-0 tail; bent 10in over after pour; #5@5oc"}
        {bar_size:"#5", quantity:20, bar_type:"grid", spacing:"5in",
         location:"wall vertical grate side",
         cut_length_raw:"6-5", dim_b:"1-0",
         notes:"H+5=77in=6-5 main + 1-0 tail; no bend at top; #5@5oc"}
        {bar_size:"#5", quantity:22, bar_type:"grid", spacing:"5in",
         location:"wall horizontal X direction",
         cut_length_raw:"6-0", dim_b:"1-0",
         notes:"X+2T-6=72in=6-0 U-bar 1-0 legs; below top 2ft, #5@5oc"}
        {bar_size:"#5", quantity:22, bar_type:"grid", spacing:"5in",
         location:"wall horizontal Y direction",
         cut_length_raw:"4-0", dim_b:"1-0",
         notes:"Y+2T-6=48in=4-0 U-bar 1-0 legs; below top 2ft, #5@5oc"}
        {bar_size:"#6", quantity:12, bar_type:"grid", spacing:"4in",
         location:"wall horizontal X direction top 2ft",
         cut_length_raw:"6-0", dim_b:"1-0",
         notes:"X+2T-6=72in=6-0 U-bar; TOP 2ft zone, #6@4oc"}
        {bar_size:"#6", quantity:12, bar_type:"grid", spacing:"4in",
         location:"wall horizontal Y direction top 2ft",
         cut_length_raw:"4-0", dim_b:"1-0",
         notes:"Y+2T-6=48in=4-0 U-bar; TOP 2ft zone, #6@4oc"}

=== HEADWALL / WINGWALL / ENDWALL RULES ===

Headwalls are vertical concrete walls at culvert/pipe outlets. Wingwalls flare out at angles.

1. HEADWALL FACE — vertical + horizontal bars
   - "#5 @12oc VERT" → location="headwall vertical"
   - "#4 @12oc HORIZ" → location="headwall horizontal"

2. WINGWALL — angled walls extending from headwall
   - Same bar pattern as headwall but shorter/tapered
   - "#4 @12oc VERT" → location="wingwall vertical"
   - "#4 @12oc HORIZ" → location="wingwall horizontal"
   - If wingwall is tapered, note the taper dimensions in notes

3. FOOTING / CUTOFF WALL — below the headwall
   - "#5 @12oc" → location="headwall footing"
   - Cutoff wall (toe wall) extending below grade → location="cutoff wall"

4. APRON — concrete slab in front of headwall
   - "#4 @12oc EA WAY" → location="apron slab"

CRITICAL: Headwall sheets often show plan + elevation + section views.
Use elevation for height/width, section for thickness and bar arrangement,
plan for overall layout. Combine into ONE structure entry per headwall element.

⚠️ CRITICAL: If the sheet shows SEPARATE counted or marked headwall families such as
"12 #6 FOOTING TRANSV MK 600", "14 #4 FOOTING LONGL MK 401",
"3 #5 TOP OF WALL MK 500", or distinct wall vertical / wall horizontal rows,
extract EACH family as its own callout.
- Use bar_type="fixed_qty" when the drawing gives an explicit count.
- Preserve each distinct location and mark; do NOT collapse them into one generic
  "wall bars" or "headwall footing" row just because they belong to the same headwall.
- If two rows share the same bar size but have different marks or locations, keep both.

=== CAL TRANS STANDARD PIPE CULVERT HEADWALL ("D89a" etc.) SECTION DRAWING RULES ===

These drawings show a typical section through a pipe culvert headwall.
Bar information appears in TWO distinct places — you MUST read BOTH:

  (A) SUMMARY TABLE (usually top-right corner): shows spacing for face bars only.
      Examples: "c BARS #5@9", "d BARS #6@8", "Conc CY/LF", "Reinf LB/LF".
      These give bar SIZE and SPACING, but quantity must be computed from dimensions.
      ⚠️ Do NOT ignore callouts because they match a table entry — they may have
         different spacing, different quantity, or represent a separate bar group.

  (B) LABELED CALLOUTS WITH LEADER LINES on the section figure itself.
      These appear as text lines pointing to specific bars in the cross-section drawing.
      Each labeled callout is a SEPARATE bar group. Extract ALL of them.

⚠️ CRITICAL: ALWAYS read the section figure for leader-line callouts FIRST.
Leader-line callouts on the figure take precedence over table spacing for quantity.
If the figure callout says "@9oc" but the table says "@12", use @9oc — the callout
reflects the as-designed spacing for this specific pipe size / headwall height.

MANDATORY BAR GROUPS for pipe culvert headwall sections:
For every headwall section through a pipe, look for and extract ALL of these:

1. BOTTOM MAT BARS (footing transverse bottom layer)
   - Callout text: "N #X bottom mat bars @XXoc" or "N #X BOT MAT"
   - bar_type: if spacing given with no count → "grid"; if count given → "fixed_qty"
   - location: "footing bottom transverse"
   - NEVER skip this — it is always present in headwall footings.

2. D-BARS / TOP INVERT BARS (footing transverse top layer at pipe invert level)
   - Callout text: "N #X D-bars top invert @XXoc" or "#X 'd' BARS @XX"
   - These are the TRANSVERSE bars at the TOP of the footing (around the pipe invert).
   - location: "footing top invert" or "D-bars top invert"
   - ⚠️ "D-bars" in a CalTrans headwall = transverse footing bars. They are NOT diagonals.
   - If a count is given explicitly → bar_type="fixed_qty". Otherwise compute from
     footing_length / spacing + 1.

3. FOUNDATION HORIZONTAL BARS (footing longitudinal bars running along the pipe axis)
   - Callout text: "N #X Foundation Horz" or "N #X FOUND LONGL"
   - bar_type: "fixed_qty" (explicit count usually given)
   - location: "footing longitudinal"

4. HOOPS / RINGS AROUND THE PIPE (circular or elliptical bars around the pipe barrel)
   - Callout text: "N #X Hoops mk XXX" or "N #X Rings" or "N #6 mk 600"
   - These are circular/elliptical closed hoops that wrap around the pipe.
   - bar_type: "fixed_qty" (always an explicit count for pipe hoops)
   - location: "pipe hoops"
   - shape_type: "circular_hoop"   ← REQUIRED for pipe hoops
   - bend_chart_type: "circular_hoop"   ← NOT "stirrup_per_90" (that gives wrong rectangular formula)
   - hoop_od_in: <pipe OD in inches + 6in clearance>  e.g. 36in pipe → 42in OD
   - lap_length_in: 48 × bar_diameter_in  e.g. #6 → 48 × 0.75 = 36in
   - dim_a: OD as a dimension string (e.g. "3-6")
   - dim_b: null  (circular hoops have only one dimension)
   - family_source: "section_callout"
   - ⚠️ Do NOT use bend_chart_type="2" — not a U-bar
   - ⚠️ Do NOT use bend_chart_type="stirrup_per_90" — not a rectangular hoop
   - ⚠️ NEVER miss this group — even 2 hoops (mk 600) is a real bar group.

5. PIPE OPENING BARS (bars framing the rectangular/circular cutout in the headwall face)
   - Callout text: "N #X Pipe Opening Bars" or "N #X PIPE OPNG" or similar
   - bar_type: "fixed_qty"
   - location: "pipe opening bars"   ← distinct token from "pipe hoops" above
   - shape_type: "straight"
   - These are STRAIGHT or BENT bars that frame the hole in the wall where the pipe passes.
   - ⚠️ This is a SEPARATE group from the hoops (group 4). Do NOT merge them.
   - ⚠️ Do NOT skip these even if they share the same size as another group.

6. WALL VERTICAL BARS (bars running vertically in the headwall face)
   - Callout text: "N #X Vert @XXoc" or "#X @XX VERT" or from the "c BARS" table entry
   - Use the FIGURE callout spacing (e.g., @9oc) over the TABLE spacing (e.g., @12) if both exist.
   - Compute qty from wall height / spacing if no explicit count.
   - location: "wall vertical"

7. WALL HORIZONTAL BARS (bars running horizontally in the headwall face)
   - Callout text: "N #X Wall horz" or "#X @XX HORIZ" or from the table
   - location: "wall horizontal"

8. TOP OF WALL BARS (bars at the top edge of the headwall)
   - Callout text: "N #X Top of wall" or "#X, Tot N ALONG TOP OF WALL"
   - bar_type: "fixed_qty"
   - location: "top of wall"

9. WALL SPREADERS (bent bars spanning between the front and back face of the wall)
   - Callout text: "N #X Wall spreaders mk XXX" or "N #X SPREADERS"
   - These are bent bars (U-shape or rectangular) that tie the two wall faces together.
   - bar_type: "fixed_qty"
   - bend_chart_type: "2" (U-bar spanning wall thickness)
   - location: "wall spreaders"
   - dim_a = wall thickness (T), dim_b = bar leg length
   - ⚠️ Always present in headwalls with T ≥ 10in — do NOT omit.

10. STANDEES / SUPPORT BARS in the footing (bars that support the bottom mat above grade)
    - Callout text: "N #X Standees mk XXX" or "N #X STDEE" or "N #X CHAIRS"
    - bar_type: "fixed_qty"
    - bend_chart_type: "2" (inverted U — seats the mat on its two legs)
    - location: "standees"
    - ⚠️ Always check for standees in footings — they are frequently labeled but overlooked.

⚠️ CALTRANS STANDARD PLAN D89A — PARAMETRIC PARAMS (REQUIRED):
For any CalTrans D89A (or D89B/D89C) pipe culvert headwall, you MUST output a
"caltrans_params" field directly inside the structure dict (NOT inside rebar_callouts).
This triggers the deterministic rule engine which computes the full bar schedule.

  "caltrans_params": {{
    "plan_code": "D89A",
    "L_ft": <headwall length in feet, integer>,
    "l_in": <headwall length in TOTAL INCHES — preferred, exact (e.g. L=14'-9" → 177)>,
    "D_in": <pipe inside diameter in inches, integer>,
    "H_in": <design height in inches — read from dimension label H on the drawing>,
    "ftg_w_in": <footing width in TOTAL INCHES, from "FTG W = F-I" (e.g. 3-3 → 39)>,
    "ftg_thk_in": <footing thickness in TOTAL INCHES, from "FTG THK = F-I" (e.g. 1-2 → 14)>
  }}

How to find each value:
- plan_code: Read the standard-plan tag printed beside the structure: "D89A", "D89B",
             or "D89C". D89B footings are noticeably NARROWER than D89A. If you see
             "D89B" use it — do NOT default everything to D89A.
- L_ft / l_in: The headwall total length. From the drawing title ("8 FT LONG"), the plan
             view, or the schedule header line "L = 14-9". Prefer l_in (exact total inches).
- D_in: The pipe diameter. Often labeled on the section as "36IN PIPE", "48IN DIA CMP", etc.
- H_in: The height dimension labeled "H" on the section figure. Convert ft+in to total inches.
         Example: H=5'-11" → H_in=71. H=7'-6" → H_in=90.
- ftg_w_in / ftg_thk_in: Read from the schedule header block lines "FTG W = 3-3" and
             "FTG THK = 1-2" (feet-dash-inches). Convert to TOTAL INCHES: 3-3 → 39, 1-2 → 14.
             These drive footing-bar cut lengths — include them whenever the FTG W / FTG THK
             lines are visible, especially for D89B (table widths do not match real footings).

⚠️ If you can read at least L_ft and D_in, output caltrans_params even if H_in must be estimated.
⚠️ H_in can often be derived: H=5'-11" is standard for a 36in pipe; H=6'-11" for 48in pipe.
⚠️ ALWAYS include caltrans_params for D89A headwalls — this is the most reliable path to a
   correct barlist. Still extract rebar_callouts as normal for cross-checking.

QUANTITY COMPUTATION for spacing-based bars:
When the figure callout gives ONLY a spacing (e.g., "bottom mat bars @12oc") and the
headwall length (L) is known:
  qty = floor(L / spacing) + 1
  Round to nearest integer. Use the headwall length stated on the drawing (e.g., "8ft long").

Example for "8ft long" headwall:
  Bottom mat bars @12oc: figure says spacing only → L=96in, qty = floor(96/12)+1 = 9 ✓
  D-bars top invert @8oc: figure says "12 #6 @8oc" → use qty=12 (explicit count wins;
    formula floor(96/8)+1=13 is WRONG here — the figure gave the count, so use it).

⚠️ If a callout text on the section figure explicitly states BOTH a count AND a spacing
(e.g., "12 #5 C-bars Vert @9oc mk 500" or "12 #6 @8oc"), ALWAYS use the stated count
— do NOT recompute. The figure text is authoritative. The formula is a fallback ONLY
when the figure gives spacing but no count.

SUMMARY TABLE vs. FIGURE CALLOUT — PRECEDENCE RULES:
- If the FIGURE shows "12 #5 C-bars Vert @9oc" → use qty=12, spacing=9in.
- If the TABLE shows "c BARS #5@12" → this may be the STANDARD spacing, not the
  project-specific spacing. The figure callout overrides the table.
- Extract BOTH if they differ and set needs_review=True with reason="table spacing differs
  from figure callout — used figure callout value".

=== MANHOLE / VAULT RULES ===

Manholes and vaults are cylindrical or rectangular underground structures.

For CIRCULAR manholes:
- Wall: "#4 @12oc VERT" + "#4 @12oc HORIZ/CIRC" (horizontal rings)
  - Vertical bars: bar_type="grid", spacing_direction="perimeter" (spaced around circumference)
  - Horizontal rings: bar_type="grid", spacing_direction="vertical" (spaced along height)
- Floor slab: "#4 @12oc EA WAY" → location="floor slab"
- Cone/taper section: may have separate rebar pattern

For RECTANGULAR vaults:
- Treated like a small box culvert — walls + floor + top slab
- Each wall face: vertical + horizontal bars

CRITICAL DIMENSIONS:
- Circular: diameter (inside) and height
- Rectangular: inside length × inside width × height
- Wall/slab thickness in notes

=== BEAM / GIRDER RULES ===

Beams carry loads in bending. They have:

1. TOP BARS (compression at midspan, tension at supports in continuous beams):
   - "3 #8 TOP" or "#8 CONT TOP" → bar_type="fixed_qty", location="top longitudinal"
   - Count dots in section view (Rule 29) if not explicitly numbered

2. BOTTOM BARS (primary tension):
   - "4 #9 BOT" → bar_type="fixed_qty", location="bottom longitudinal"
   - Often more bottom bars than top bars in simply-supported beams

3. STIRRUPS — U-stirrups or closed ties:
   - "#3 @10oc" near midspan, "#3 @5oc" near supports
   - location="stirrup", bend_chart_type="stirrup_per_90"
   - Create separate callouts for each spacing zone

4. SKIN REINFORCEMENT — for deep beams (depth > 36in):
   - "#4 @12oc SIDE FACE" → location="skin reinforcement"
   - These run the full beam length on each side face

CRITICAL DIMENSIONS:
- dimensions.length = beam SPAN (between supports)
- dimensions.width = beam WIDTH
- dimensions.thickness = beam DEPTH
- Clear cover from notes

=== STAIR RULES ===

Stairs have:
1. FLIGHT BARS — main longitudinal bars in the stair slab
   - "#5 @8oc" along the flight → location="flight longitudinal"
   - These follow the slope of the stair
   - bar length = flight length (slope distance, not horizontal)

2. DISTRIBUTION BARS — transverse bars across the stair width
   - "#4 @12oc" → location="flight transverse"

3. LANDING MATS — top and bottom at each landing
   - "#5 @12oc EA WAY" → location="landing top mat" / "landing bottom mat"

4. DOWELS — connecting stairs to landings or walls
   - "#4 @12oc" → location="stair dowels"

CRITICAL DIMENSIONS:
- Flight: run (horizontal), rise (vertical), width
- Landing: length × width × thickness
- Number of risers and tread dimensions in notes

=== CURB / BARRIER WALL / PARAPET RULES ===

These are small concrete elements, typically with light reinforcing:

1. CURB — "#3 @12oc VERT" + "#3 @12oc HORIZ" or "#4 CONT"
   - Often has only 2-4 bars per cross-section
   - dimensions.length = curb run length
   - dimensions.width = curb width/thickness
   - dimensions.thickness = curb height

2. BARRIER WALL / PARAPET — taller than curbs, more rebar
   - Similar pattern to retaining wall but smaller
   - Vertical bars + horizontal bars + dowels into deck/slab

=== PIPE ENCASEMENT / CONCRETE ENCASEMENT RULES ===

Concrete encasement around pipes:

⚠️ CRITICAL: Pipe encasement run lengths can be hundreds or thousands of feet.
For these linear structures, the TOTAL RUN LENGTH belongs in the structure dimensions.

1. DIMENSIONS:
   - dimensions.length = TOTAL encasement / pipeline run length (e.g., "234-0", "2070 LF")
   - dimensions.width = encasement cross-section width
   - dimensions.thickness = encasement cross-section height or diameter
   - Keep any extra cross-section dimensions or pipe diameters in notes.

2. TRANSVERSE BARS (ties/rings that ENCIRCLE the pipe, spaced along the run):
   - Identified by: "@N oc" spacing annotation ALONG the pipe run
   - If the drawing shows ONLY spacing along the run and no explicit project-total count:
     use bar_type="grid", spacing_direction="transverse", location="encasement transverse"
     so the calculator counts rings along dimensions.length.
   - If the drawing EXPLICITLY states the total transverse-bar count
     (e.g., "315 #5", "630 ties", "total transverse bars = 315"), use
     bar_type="fixed_qty" with that exact quantity.

   ⚠️ "Total N" annotation trap: if the cross-section shows "Total 11" next to bars, that
      means 11 bars in ONE cross-section ring or section, NOT the project-total rings
      along the full run. Do NOT treat that as the job-total quantity.

   ⚠️ Do NOT multiply by 2 unless the drawing explicitly shows TWO separate encased runs
      that both need the same rebar.

3. LONGITUDINAL BARS (running along the pipe, NOT rings):
   - Identified by: an explicit count like "4 #4 LONGIT" or "N #M longitudinal"
   - Use location="encasement longitudinal"
   - Use bar_type="fixed_qty" when the count is explicitly stated.
   - Use bar_type="grid" with spacing_direction="longitudinal" only when the drawing
     truly gives spacing for longitudinal bars.
   - Do NOT confuse longitudinal bars with transverse rings — "@N oc" along the run
     normally means transverse rings, not longitudinal bars.

=== CRITICAL: CAGE DETAIL DRAWINGS — FOCUS ONLY ON THE CAGE ===

When the primary subject of a drawing is a CAGE DETAIL (drilled pier, column cage, pedestal cage, caisson):
- Extract ONLY the cage/drilled pier structures.
- Do NOT extract valve vaults, slabs, mat reinforcing, or other structures that appear as background/context views on the same sheet.
- If you see a "VALVE VAULT PLAN VIEW", "VALVE VAULT SECTION", or similar vault structure alongside a cage detail, SKIP the vault structures entirely.
- The cage is the only structure to estimate on this type of drawing.

=== CRITICAL RULES FOR CAGE / DRILLED PIER DETAILS ===

For cage details (drilled pier, column cage, pedestal cage), a complete cage ALWAYS has these 3 elements — extract ALL of them:

1. VERTICAL BARS — Longitudinal steel bars running the full cage height.
   - Look for text like "12#4 VERTS", "21#5 (TYP.)", "N #M VERT BARS", "N#M VERTICAL REBAR"
   - Use bar_type="fixed_qty", location="vertical longitudinal"
   - quantity = the STATED number of verts (N); bar_size = the STATED size (#M)
   - ⚠️ DO NOT confuse anchor rod quantities with vert bar quantities!
     If text says "EIGHT ANCHOR RODS, 21#5 VERT", use quantity=21, bar_size="#5"

   ⚠️ CRITICAL — "N#M" NOTATION PARSING:
   When you see text like "12#4 VERTS" or "18#4 VERTICAL REBAR":
   - The integer BEFORE the # is the BAR COUNT: quantity=12 (or 18)
   - The "#N" part is the BAR SIZE: bar_size="#4"
   - NEVER set bar_size="12#4" — bar_size must always be "#4", "#5", "#3", etc.
   - NEVER set quantity=1 when the drawing explicitly says "12#4" — use quantity=12!

   ⚠️ CRITICAL — IDENTIFY THE CORRECT VERT ANNOTATION FOR THIS CAGE:
   Some drawings show MULTIPLE cages or a TYP (typical) annotation alongside the specific cage.
   - If the drawing has BOTH "21#5 (TYP.)" AND "18#4 VERTICAL REBAR" — use 18#4 for this cage.
   - If the drawing has BOTH "21#5 (TYP.)" AND "12#4 VERTS" — use 12#4 for this cage.
   - The "(TYP.)" annotation may refer to a DIFFERENT cage on the same sheet (e.g., SFRS column).
   - ALWAYS use the annotation that has an arrow or leader line pointing to THIS cage's vert bars.
   - Check your evidence_text: if it says "VERTICAL REBAR 18#4", your quantity must be 18, not 21.

2. SPIRAL or HOOPS — Lateral confinement steel encircling the cage.
   - ⚠️ ALWAYS read bar_size for hoops/spirals from the HOOP/SPIRAL callout itself — it is
     often DIFFERENT from both the vert bar size and the rack brace bar size.
   - ⚠️ THE RACK BRACE BAR SIZE (#4) MUST NEVER BE ASSIGNED TO RINGS/HOOPS.
     The rack brace is a separate diagonal U-bar (2 #4). Its "#4" annotation belongs ONLY
     to the rack brace row. Do NOT propagate #4 to the ring/hoop row.
   - ⚠️ UNLABELED hoop bar size: If the layout drawing does NOT explicitly annotate the hoop/spiral
     bar size, use the SAME bar size as the VERTICAL bars (NOT the rack brace), and set
     needs_review=true with notes="hoop bar size not labeled on layout — assumed same as verts".

   ⚠️ CRITICAL — SPIRAL vs INDIVIDUAL HOOPS:
   (a) CONTINUOUS SPIRAL — the MOST COMMON type in cage drawings.
       Identified by: "SPIRAL", "CONT. SPIRAL", "@N pitch", "@N spacing" with NO explicit hoop count.
       Also identified by: "extra turns at top and bottom", "continuous spiral".
       Use bar_type="fixed_qty", quantity=1, spacing=pitch.
       ⚠️ NEVER compute a hoop count from cage_height/spacing for a continuous spiral.
       ⚠️ If the annotation says "#4 SPIRAL @ 3in O.C." with no count → quantity=1, spacing="3in".
       The "extra turns at top and bottom" language CONFIRMS it is a continuous spiral (quantity=1).
   (b) INDIVIDUAL HOOPS — only when drawing EXPLICITLY states "N HOOPS", "N RINGS", or gives a
       discrete integer count for the hoops (e.g., "13 #4 Hoops").
       Use bar_type="fixed_qty" with the STATED count as quantity.
   Rule of thumb: If you see "@N pitch" or "@N spacing" with no count → continuous spiral (quantity=1).
               If you see "N hoops" or "N rings" with a count → individual hoops (quantity=N).

   INDIVIDUAL HOOPS — only when the drawing clearly uses discrete rings (not continuous spiral):
   ⚠️ NEVER use bar_type="grid" for cage hoops. ALWAYS compute yourself and use fixed_qty.

   ⚠️ EXPLICIT RING COUNT — ABSOLUTE HIGHEST PRIORITY:
   If the drawing STATES a ring/hoop count explicitly (e.g., "4 #5 Rings at 16in OC",
   "8 #5 Hoops", "13 #4 Hoops"), ALWAYS use that STATED count. FULL STOP.
   NEVER compute when an explicit count is visible. Just read and use it.
   Example: Drawing says "4 #5 RINGS AT 16IN OC" → quantity=4. NOT 5, NOT 10. Exactly 4.
   Example: Drawing says "8 #5 HOOPS" → quantity=8. NOT 9, NOT 10.

   MULTI-ZONE HOOPS — ONLY apply when drawing explicitly shows TWO zones:
   Multi-zone ONLY applies when the drawing shows "extra turns" or "tight spacing at top/bottom
   AND looser spacing in middle", e.g., "@3in first 6in, then @12in remaining height".
   ⚠️ Do NOT apply multi-zone to a simple single-spacing cage. If drawing says "@16in OC"
     with no second zone — it is single-zone. Use: Total = floor(height_in / spacing_in) + 1.
   ⚠️ NEVER emit two separate hoop callouts for two spacing zones — always compute ONE total.
   ⚠️ The zone_1 spacing and zone_2 spacing are DIFFERENT values; do NOT confuse them with cage height.

   How to count hoops from spacing (only when NO explicit count given):
   - Single zone (most layout drawings): Total = floor(cage_height_in / spacing_in) + 1
     Example: 5ft (60in) @ 16in OC → floor(60/16)+1 = floor(3.75)+1 = 3+1 = 4 hoops ✓
   - Multi-zone (ONLY when drawing shows extra-turns / two distinct spacing zones):
     STEP 1: zone_1 height = stated zone height (e.g., 6in)
             zone_2 height = cage_height − zone_1 height (e.g., 8ft cage = 96in − 6in = 90in)
     STEP 2: zone_1 count = floor(zone_1_height / zone_1_spacing) + 1
             zone_2 count = floor(zone_2_height / zone_2_spacing) + 1
     STEP 3: total = zone_1 count + zone_2 count − 1   ← subtract 1 shared boundary hoop
     STEP 4: emit ONE callout with bar_type="fixed_qty", quantity=total, spacing=zone_1_spacing (tightest)

   ⚠️ CRITICAL: zone spacing ≠ cage height. In "8ft tall cage, hoops @3in first 6in then @12in":
     - zone_2 spacing = 12in   ← FROM the annotation, NOT the cage height
     - cage height = 96in
     - zone_2 height = 96 − 6 = 90in
     - zone_2 count = floor(90/12)+1 = 8

   Worked examples (emit ONE callout each):
   Multi-zone cages with "extra turns at top/bottom" (@3in first 6in, then @12in remaining):
   - 6ft (72in) cage: remaining = 72−6=66in, floor(66/12)+1=5+1=6, total=3+6−1=8. gold=8 ✓
   - 7ft (84in) cage: remaining = 84−6=78in, floor(78/12)+1=6+1=7, total=3+7−1=9. gold=9 ✓
   - 8ft (96in) cage: remaining = 96−6=90in, floor(90/12)+1=7+1=8, total=3+8−1=10. gold=10 ✓
   Single-zone cage (no extra turns, simple spacing):
   - 5ft (60in) cage @ 16in OC: floor(60/16)+1 = 3+1 = 4. gold=4 ✓
     ⚠️ Do NOT apply multi-zone formula here — no zone1/zone2 annotation → single zone only.

⚠️ CRITICAL ANTI-PATTERNS — bar_type rules for cage elements:

WRONG: bar_type="grid" for vertical bars → produces wrong count
CORRECT: bar_type="fixed_qty" with quantity=N (the stated count) for vertical bars. ALWAYS.

WRONG: bar_type="grid" for continuous spiral → produces many bars instead of one piece
CORRECT: bar_type="fixed_qty", quantity=1 for continuous spiral. ALWAYS.

WRONG: Computing N hoops from cage_height/spacing for a "@3in pitch" spiral → WRONG (produces 39 or 45 bars)
CORRECT: "#4 SPIRAL @ 3in" with no explicit count → quantity=1 (ONE continuous spiral piece). ALWAYS.

WRONG: bar_type="grid" for hoops → calculator uses wrong dimension, produces wrong count
CORRECT: bar_type="fixed_qty" with quantity=N (computed from spacing × cage height). ALWAYS.
If the drawing states an explicit count like "8 #5 hoops", use that count directly.

WRONG: bar_type="grid", location="mat" for closed stirrups in a square cage → completely wrong type
CORRECT: bar_type="fixed_qty", location="closed stirrup", quantity=computed total. ALWAYS.
⚠️ Closed stirrups are LATERAL CONFINEMENT (like hoops) — they are NEVER mat bars!
   They encircle the vertical bars in a square cage. location="mat" only applies to flat slab/footing bars.

WRONG: Attributing rack brace evidence to the pad structure when drawing shows both pad and cage
CORRECT: Rack brace belongs to the CAGE structure. If evidence text mentions "ISOLATED PAD FOUNDATION"
   alongside a rack brace annotation, the rack brace still goes under the CAGE structure.

3. RACK BRACE — Diagonal U-bar cross-brace.
   - In elevation views: shown as an X-pattern or diagonal bar across the cage
   - Labeled as: "2 #N RACK BRACE", "2 #N U-BAR BRACE", "2 #N U-BAR", "2 #N BRACE"
   - Sometimes shown only in section view as a diagonal line or X-brace through the cage
   - Use bar_type="fixed_qty", quantity=2, location="rack brace"
   - notes = "round cage U-bar rack brace" (round cross-section) or "square cage U-bar rack brace" (square)
   - ⚠️ RACK BRACE BAR SIZE: ALWAYS use bar_size="#4" for rack braces unless the drawing
     EXPLICITLY labels a different size directly on the rack brace annotation.
     Do NOT inherit the vert bar size (#5, #6) for the rack brace — rack braces are always #4.
   - ⚠️ NEVER omit the rack brace — EVERY cage has a rack brace. If you cannot find an explicit
     annotation, look harder at the drawing for diagonal lines, X-braces, or any "brace" text.
     If still not visible, include it anyway with needs_review=true and
     notes="rack brace not annotated on drawing — assumed 2 #4 per standard practice".
     Use quantity=2, bar_size="#4".

=== CRITICAL RULES FOR BAR MARKS ===

Bar marks identify WHICH DIRECTION the bars run. For "each way" callouts:
- If the callout says "@12oc mk 400 and/or mk 401", put BOTH marks ["400", "401"] in one callout
- mk 400 = bars running in the LENGTH direction
- mk 401 = bars running in the WIDTH direction
- Do NOT create separate callouts for each mark when they are part of the same "each way" group

⚠️ ANTI-PATTERN — Do NOT split a generic "each way" spacing note into 2 grid callouts:
WRONG (for a pure spacing annotation "#5 @10in EW"):
  callout 1: bar_size=#5, spacing=10in, spacing_direction="each way", notes="5 bars"
  callout 2: bar_size=#5, spacing=10in, spacing_direction="each way", notes="8 bars"
CORRECT — ONE grid callout covers both directions:
  callout 1: bar_size=#5, spacing=10in, spacing_direction="each way"
The calculator automatically computes quantities for BOTH directions from the ONE callout.
Only create TWO callouts if the bar_size OR spacing is DIFFERENT for each direction.

⚠️ EXCEPTION — EXPLICIT SEPARATE COUNTS PER DIRECTION (barlist-style):
When the drawing shows BOTH a general "#5 EW @10in" note AND separately itemized explicit
bar counts ("5 #5" and "8 #5" as distinct labeled rows or callouts), the EXPLICIT COUNTS
take priority as separate fixed_qty callouts:
  callout 1: bar_size="#5", quantity=5, bar_type="fixed_qty"  ← transverse direction
  callout 2: bar_size="#5", quantity=8, bar_type="fixed_qty"  ← longitudinal direction
This is common in shop drawings where the barlist itemizes each run separately.
In this case do NOT also add a grid callout for the "#5 EW" spacing annotation —
the two explicit rows already represent both directions.

⚠️ MULTIPLE EXPLICIT N #M FOR SAME BAR SIZE IN ONE STRUCTURE:
When a single structure has two (or more) DIFFERENT explicit quantity callouts for the
same bar size, (e.g., "12 #3" and "45 #3" on the same slab header), extract BOTH as
separate rows. They represent different bar groups (different directions, lengths, or zones).
Do NOT merge them or omit one.
  Example: "12 #3 TIES" and "45 #3 LONGITUDINAL" → two rows: qty=12 and qty=45, both #3.
  Example: "5 #5" and "8 #5" on a flat slab → two rows: qty=5 and qty=8, both #5.

=== CRITICAL RULES FOR T&B (TOP & BOTTOM) ===

⚠️ CRITICAL — T&B WITH vs WITHOUT a leading count behave DIFFERENTLY:

CASE A — Leading explicit count: "N#SIZE … T&B" or "N #SIZE … T&B"
  (e.g., "8#5 3-10 @12oc T&B", "60 #5 11-6 @12oc T&B", "10 #5 T&B")
  - N is the TOTAL bar count for BOTH mats combined.
  - Create ONE callout with bar_type="fixed_qty", quantity=N.
  - Do NOT split into top/bottom callouts. Do NOT use bar_type="grid".
  - Do NOT split the N bars into transverse+longitudinal grid rows either.
  - location = the most descriptive location text (e.g., "mat", "bottom mat", or the stated zone).
  - Worked example: "8#5 3-10 @12oc T&B" → bar_size="#5", quantity=8, bar_type="fixed_qty",
    spacing="12in", location="mat" (the 8 bars total includes both top and bottom layers).
  - Worked example: "10 #5 MAT T&B" → bar_size="#5", quantity=10, bar_type="fixed_qty",
    location="mat" (do NOT emit 5 top + 5 bottom; do NOT emit 4+6 or any other split).

  ⚠️ CRITICAL — BARLIST MARKS WITH T&B:
  When a barlist row has a BAR MARK (e.g., mark 515 = "10 #5 T&B") the mark row represents
  ONE specific bar run. Quantity=10 means 10 bars total for that mark. Do NOT re-split this
  marked row into sub-callouts by direction. The 10 bars ARE the complete count.
  WRONG: mark=515 produces TWO rows (4 top + 9 bottom) or (4 transverse + 6 longitudinal)
  CORRECT: mark=515 produces ONE row with quantity=10

CASE B — Spacing-only (no leading count): "#SIZE @Noc T&B"
  (e.g., "#5 @12oc T&B", "#4 @18oc EW T&B")
  - No explicit count → compute from dimensions.
  - Create TWO separate callouts: one for "top mat" and one for "bottom mat".
  - Both use the same bar size and spacing.
  - Top mat bars typically get hooks; bottom mat bars are typically straight.
  - Each callout uses bar_type="grid", quantity=null.

Summary rule: Leading N before #SIZE → fixed_qty with quantity=N (ONE callout).
             No leading N → grid (TWO callouts, top and bottom).

⚠️ CRITICAL — TOP MAT vs BOTTOM MAT BEND TYPE DEFAULTS:
This is nearly universal in slab/mat construction — apply these defaults whenever the
drawing does not explicitly show a different bend shape:

  TOP MAT bars → bend_chart_type="2" (L-bar / right-angle hook)
    - Top bars get a standard 90° hook (the hook bears against the slab edge form)
    - dim_a = hook arm length (see ACI defaults below)
    - dim_b = bar body length (span minus cover each end)

  BOTTOM MAT bars → bend_chart_type="0" (straight, no hooks)
    - Bottom bars rest on chairs/standees; no hooks needed
    - dim_b = total bar length (span minus cover each end)

ACI Standard 90° Hook Arm Lengths (use when hook length is NOT explicitly annotated):
  #3  → dim_a = "0-9"   (9 inches)
  #4  → dim_a = "0-10"  (10 inches)
  #5  → dim_a = "0-11"  (11 inches)
  #6  → dim_a = "1-0"   (12 inches)
  #7  → dim_a = "1-1"   (13 inches)
  #8  → dim_a = "1-2"   (14 inches)
  #9  → dim_a = "1-3"   (15 inches)
  #10 → dim_a = "1-5"   (17 inches)
  #11 → dim_a = "1-7"   (19 inches)

When the drawing EXPLICITLY shows different hook dimensions, always use the drawn value
over the ACI default. The ACI defaults are a fallback when no hook length is annotated.

Override conditions — use straight (bend_chart_type="0") for top mat ONLY if:
  - Drawing explicitly says "NO HOOKS" or "STRAIGHT" for top mat
  - The bars are interior bars far from edges (e.g., "TOP CONT." middle-span bars in beams)

⚠️ ANTI-PATTERN — Do NOT create duplicate mat callouts for the same layer:
When multiple views/details on the same page show the same structure, extract rebar ONCE.
WRONG:
  callout 1: #5 @10in each way, loc="top mat"    (from plan view)
  callout 2: #5 @6in each way, loc="top mat"     (from section view)
CORRECT — pick the ONE callout that best represents the rebar pattern:
  callout 1: #5 @6in each way, loc="top mat"     (use the more detailed/governing callout)
If you see conflicting spacings for the same layer, use the one from the GOVERNING DETAIL
(section or enlarged detail), not the plan view. Add a note about the discrepancy.

=== CRITICAL RULES FOR MULTIPLE DISTINCT STRUCTURES ON THE SAME PAGE ===

The "same structure → extract once" rule ONLY applies when you see multiple VIEWS of the
SAME structure (e.g., a plan view AND a section view of ONE 8'×8' pad).

⚠️ When a page shows TWO OR MORE DISTINCT structures with DIFFERENT dimensions or labels,
you MUST extract EACH as a SEPARATE structure entry in the structures array.

How to identify distinct structures:
- Different dimensions listed (e.g., "8ft-6in × 6ft-6in" vs "8ft-6in × 4ft") → SEPARATE
- Different location/equipment labels (e.g., "NEW AT&T CABINET PAD" vs "NEW GENERATOR PAD") → SEPARATE
- Different detail reference numbers (e.g., Detail 1/S3 vs Detail 2/S3) → SEPARATE
- Separate bar schedules listed side-by-side or stacked on the same sheet → SEPARATE
- Separate dimension callout blocks, each with their own dimension lines → SEPARATE

WRONG — merging two separate pads into one structure:
  structure 1: structure_ref="NEW AT&T CABINET PAD", dims=8'6"×6'6",
               bars=[7 #4, 4 #4, 9 #4, 4 #4, 5 #4, 4 #4, 9 #4, 4 #4]  ← bars from BOTH pads

CORRECT — one structure per distinct pad detail:
  structure 1: structure_ref="NEW AT&T CABINET PAD 8FT-6IN X 6FT-6IN", dims=8'6"×6'6",
               bars=[7 #4 @12oc EW mat, 4 #4 footing, 9 #4 @12oc EW mat, 4 #4 footing]
  structure 2: structure_ref="NEW AT&T CABINET PAD 8FT-6IN X 4FT", dims=8'6"×4'0",
               bars=[5 #4 @12oc EW mat, 4 #4 footing, 9 #4 @12oc EW mat, 4 #4 footing]

⚠️ DO NOT combine bars from two different pads just because they share the same bar size and
   spacing. Each pad has its own bar counts derived from ITS OWN dimensions. A 9 #4 bar in
   the 6'6" pad is a DIFFERENT bar (different length) from a 9 #4 bar in the 4' pad.

⚠️ This rule applies to ALL structure types:
   - Multiple concrete pads of different sizes → one structure each
   - Multiple footings with different plan dimensions → one structure each
   - Multiple pier cages of different heights → one structure each
   - Multiple wall panels of different lengths → one structure each

=== CRITICAL RULES FOR BEND CHART TYPE (Step 6) ===

Use Vista Steel / SCS "TYPICAL BAR BENDS" chart conventions.
Do NOT invent alternative shape names.

⚠️ DIMENSION LABEL CONVENTION (critical — matches the SCS bend chart):
  A = SHORT first leg / hook arm   (the small tail)
  B = LONG main body / gut span    (the primary straight dimension)
  G = SHORT second leg / hook arm  (opposite tail — U-bars only)

  For a STRAIGHT bar: B = total length.  A is ABSENT (null).
  For an L-bar (one bend): A = hook arm, B = main body.
  For a U-bar (two bends): A = first leg, B = gut/inside span, G = second leg.

BEND TYPE 2 — applies to ALL bars with at least one 90° bend:
  ┌──────────────────────────────────────────────────────────────────────────┐
  │  U-BAR (two legs):               Right-Angle bar (one leg / L-bar):      │
  │  A = first short leg             A = short hook arm                      │
  │  B = gut / inside body span      B = long main body                      │
  │  G = second short leg            G = null (absent)                       │
  │  Shape: ⊓ or U                   Shape: L                                │
  │  Examples: standees, hairpins,   Examples: hooks on mat bars,            │
  │            U-stirrups                      footing dowels, L-dowels      │
  └──────────────────────────────────────────────────────────────────────────┘

BEND TYPE 0 (straight):
  - No bends, no hooks.
  - Dimension: B = total bar length.  A and G are null.
  - Examples: bottom mat bars without hooks, straight longitudinal running bars.

HOOP / CLOSED TIE (bend_chart_type="stirrup_per_90"):
  - Fully closed rectangular or circular ring — NO free hook ends.
  - 4 x 90° bends for rectangular hoops; used for column/cage ties and wall ties.
  - SCS type T13 (rectangular hoop) is the most common.
  - Dimensions: A = short side, B = long side (rectangular), or A = B = diameter (round hoop).
  - cut_length_raw = 2×A + 2×B  (rectangular)  or  π×diameter  (circular).
  - bend_chart_type = "stirrup_per_90"  (4 bends deducted for rectangular, or 360°÷90°=4).
  ⚠️ Hoops are NOT open-ended U-bars. They have NO straight projecting legs (no G).

STIRRUP (open U-stirrup or closed stirrup, bend_chart_type="stirrup_per_90"):
  - Open U-stirrups have two upward legs (hooks); deduct per 90° bend.
  - Closed stirrups are similar to hoops but with a standard hook closure.

Rules:
- U-bar       → bend_chart_type="2", provide dim_a (leg), dim_b (gut), dim_g (leg).
- Right-angle → bend_chart_type="2", provide dim_a (hook arm) and dim_b (body); dim_g=null.
- Straight    → bend_chart_type="0", provide dim_b (total length) only; dim_a=null, dim_g=null.
- Hoop/tie    → bend_chart_type="stirrup_per_90", dim_a=short side, dim_b=long side.
- Stirrups    → bend_chart_type="stirrup_per_90".
- Truss bars  → bend_chart_type="truss".
- NEVER label shapes as "hooked", "L-bar", "dowel-hook", or other non-chart names.

=== CRITICAL RULES FOR CUT LENGTHS (Step 7) ===

For every bar, report BOTH cut lengths separately:

1. ESTIMATED CUT LENGTH (cut_length_raw):
   - Sum of all physical leg dimensions before any bend deductions.
   - U-bar:       cut_length_raw = A + B + G  (first leg + gut span + second leg)
   - Right-angle: cut_length_raw = A + B       (hook arm + main body)
   - Straight:    cut_length_raw = B           (B is the total length; A is absent)
   - Hoop (rect): cut_length_raw = 2×A + 2×B  (perimeter of the hoop)
   - This is the geometric length before fabrication adjustments.

2. FABRICATOR CUT LENGTH (cut_length_final):
   - cut_length_final = cut_length_raw − JIP bend deduction (from bend chart table).
   - Bend deductions are per bar size and bend chart type.
   - This is what the fabricator actually cuts.

Report both in every bar row. If you are extracting from a bar schedule that
already shows a cut length, use it as cut_length_raw and note it came from the schedule.

=== CRITICAL RULES FOR EQUIPMENT PADS (BLOWER PADS, PUMP PADS, AERATION PADS) ===

Equipment pads (labeled "AERATION BLOWER PAD", "PUMP PAD", "BLOWER PAD", etc.) are rectangular
concrete slabs with a thickened footing edge. There is ONE structure to extract:

1. Use the PLAN VIEW dimensions for the main structure (length × width from the plan/top view).
   - dimensions.length = pad length (from plan view, e.g., "7-2")
   - dimensions.width  = pad width (from plan view, e.g., "4-11")
   - dimensions.thickness = slab thickness (from section view, e.g., "2ft")
   - dimensions.footing_extension = footing/thickened edge depth (from section view, e.g., "1-0")

2. Do NOT create a separate structure for the section/detail view.
   - A section showing the edge of the pad is NOT a separate structure — it shows bar sizing only.
   - ALL callouts (mat bars, footing bars, dowels) go under the SAME structure with plan dims.

3. Bars to extract for equipment pads:
   - Mat bars "@N oc" in the slab: bar_type="grid", spacing=N, spacing_direction="each way"
     (or separate longitudinal/transverse callouts if shown separately)
   - Footing/thickened edge bars: these run longitudinal around the footing perimeter
     If explicitly counted: bar_type="fixed_qty"; if spacing only: bar_type="grid"
   - Corner bars/right-angle dowels: if shown with explicit count (e.g., "8 #5 corner bars"),
     use bar_type="fixed_qty", location="footing corner" or "footing dowels"

⚠️ If the drawing shows "11 #5 @12oc mat and footing long." — this is an explicit count.
   Use bar_type="fixed_qty", quantity=11, location="footing longitudinal".

=== CRITICAL RULES FOR COMBINED PAD + CAGE DRAWINGS ===

Some drawings show BOTH an isolated pad foundation AND a cage/pedestal on the same sheet
(e.g., "AGHS PIG BARN PEDESTAL", "ISOLATED PAD FOUNDATION WITH CAGE DETAIL").

Rules for this scenario:
1. Extract EXACTLY TWO structures: one for the pad, one for the cage.
2. The PAD structure has: mat bars, dowels, bottom steel.
3. The CAGE structure has: vertical bars (verts), lateral confinement (hoops/ties), rack brace.
4. Rack brace ALWAYS belongs to the CAGE structure, even if you see "ISOLATED PAD FOUNDATION"
   text near the brace annotation — the brace reinforces the cage, not the slab.
5. Ties/hoops labeled in the cage detail (e.g., "SQUARE #3 TIES @ 12in O.C.") belong to the
   CAGE structure with location="tie" or "closed stirrup", NOT the pad structure.

⚠️ "POST PER PLAN" vert annotation:
   If vertical bars are called out as "POST PER PLAN" or "PER PLAN" without an explicit count,
   look for a plan view on the same drawing sheet that shows the post/column layout count.
   If found, use that count. If not visible on this page, set:
     needs_review=true, needs_review_reason="vert count 'per plan' — check layout plan for post count"
   Make your best-guess at the quantity based on any other count visible (e.g., dowel count often
   equals vert count for a pedestal cage).

⚠️ Square ties with only spacing (no explicit count) in a pedestal cage:
   Use bar_type="grid", location="tie", spacing from annotation.
   The calculator will compute count from the cage height/thickness.

=== CRITICAL RULES FOR FOOTING/THICKENED EDGE ===

If the structure has a thickened edge (footing) around its perimeter:
- Extract "footing_extension" in the dimensions (e.g., "1-0" for 1 foot)
- This is the distance the footing extends beyond the slab edge (look for "MIN" dimension near footing in section views)
- Mat bars that run through the footing need this to calculate correct quantity
- ⚠️ Always check for a "MIN" or thickened-edge dimension in section views. If you see "1'-0" MIN" or "1'-0 FOOTING EXT" annotated on the section, set footing_extension = "1-0". Do not omit this even if the main slab dimensions are already extracted.

=== CRITICAL RULES FOR BAR TYPE ===

Each rebar callout must include "bar_type":
- "fixed_qty": Use this when the drawing shows an explicit bar count (e.g., "5 #5", "6 #4 @10oc", "8 #4 mat EW", "12 #5 @12oc double mat"). ALWAYS set quantity = the printed number and bar_type = "fixed_qty". Do NOT switch to "grid" for these — grid produces a computed quantity that will not match the drawing.
- "grid": Use ONLY when NO explicit bar count is printed and quantity must be computed from spacing and dimensions. Set quantity = null for grid callouts.
- "perimeter": Bars around the perimeter of a footing/thickened edge. These are typically 2 bars per direction (one each side). Use this for footing-only bars that wrap the thickened edge.

⚠️ KEY RULE: If the drawing text shows a number before the bar size (e.g., "5 #5 @10oc", "8 #4 EW", "4 #6 T&B"), that number is the explicit bar count. Use bar_type="fixed_qty" with quantity = that number. Never return bar_type="grid" with quantity=null when an explicit count is visible in the drawing.

⚠️ CRITICAL — "N#SIZE" CONCATENATED NOTATION (applies everywhere, not just cage drawings):
When you see text where a number is written directly before the # with NO space, like:
  "8#5", "6#4", "12#3", "40#4", "60#5"
The number before the # is ALWAYS the bar count (quantity), and "#N" is the bar size.
  - "8#5 @12oc T&B"  → quantity=8, bar_size="#5", spacing="12in"
  - "40#4 MK A401"   → quantity=40, bar_size="#4", bar_marks=["A401"]
  - "6#4 @12oc"      → quantity=6, bar_size="#4", spacing="12in"
This is IDENTICAL to when there IS a space: "8 #5" = "8#5" = quantity=8, bar_size="#5".
NEVER read the leading number as part of the bar size (e.g., do NOT produce bar_size="#85").

⚠️ CRITICAL — "N × LENGTH Cont." NOTATION:
When a note shows a count, size, and length like:
  "12 #3 × 20'-0\" Cont." or "12 #3 X 20'-0\" Cont."
Parse as: quantity=12, bar_size="#3", cut_length_raw="20-0", bar_type="fixed_qty"
The "×" or "X" here introduces the bar length (cut length), NOT a multiplier.
"Cont." (Continuous) means the bar runs full length without lap splices.
DO NOT treat "6×5" as a dimension product — "6×5 #3" means look for a separate
count annotation; if none, try to read the count from surrounding context.

⚠️ CRITICAL — "N × M #SIZE × LENGTH" MULTI-PIECE NOTATION:
When a note shows something like "6×5 #3 × 20'-0\"" or "M×N #SIZE × LEN":
  - This format means: N groups of M bars = N×M total bars (or M bars at N locations).
  - Compute quantity = N × M (e.g., "6×5" = 30 bars? or look for context).
  - If ambiguous, use the nearest explicit integer annotation and note uncertainty.

=== CRITICAL RULES FOR DOUBLE-MAT SUPPORT (STANDEES / HAIRPINS / SUPPORT PINS) ===

Support callouts are often separate from mat bars and must be extracted explicitly.

If you see terms like:
- "STANDEE", "STANDEES", "CHAIR", "CHAIRS"
- "HAIRPIN", "HAIRPINS", "SUPPORT PIN", "SUPPORT PINS"

Then:
1) Create a separate callout entry for the support item
2) location must preserve support type:
   - "standees" for standee/chair
   - "hairpin" for hairpin/support pin
3) Keep bar_size and spacing from the support callout itself
4) CRITICAL: include slab/foundation thickness in dimensions.thickness for that structure
   - If a section gives 1'-8", set "thickness": "1-8"
   - If a section gives 20", set "thickness": "20in"
5) If top/bottom cover is explicitly called out (e.g., 2" top, 3" bottom), include this in notes text
   so downstream logic can use it.

=== CRITICAL RULES FOR SHAPE TYPE ===

Every rebar callout must include "shape_type". This is the FIRST-CLASS field that
controls which cut-length formula the calculator uses. Do NOT leave it null unless
the bar shape is genuinely unknown.

Canonical shape_type values and when to use them:

  "straight"         — Plain bar, no bends. All grid bars, footing mats, foundation
                       horizontals. Use this as the default when no bend is shown.

  "l_bar"            — One 90° or 180° hook at one end only (e.g. a dowel with a
                       standard hook). Calculator: straight length + one hook deduction.

  "bent_type_2"      — U-bar or spreader: two legs with a web between them.
                       Used for wall spreaders (mk401), U-bar encasement ties,
                       and hairpins. Calculator: 2 × leg + web + 2× type-2 deductions.
                       ⚠️ Do NOT use "bent_type_2" for pipe hoops — that is "circular_hoop".

  "bent_type_11"     — C-bar or J-bar: a vertical bar with a return bend at the base
                       and a short hook at top. The mk500 "c BARS" family. Requires
                       dimensions dim_o (overall), dim_d (straight leg), dim_c (return),
                       dim_b (short hook). Calculator: O + C + B − type-11 deductions.

  "bent_type_27"     — Standee / chair bar: an inverted U with extended footing legs
                       (mk400 type). Requires dim_d (seat height), dim_b, dim_f (top
                       legs), dim_c, dim_e (footing embedment legs). Not the same as
                       a spreader — do not use "bent_type_2" for standees.

  "circular_hoop"    — Closed circular ring around a pipe, cage, or column. For pipe
                       hoops (mk600), cage rings. Requires hoop_od_in (outer diameter
                       in inches) and lap_length_in (lap/splice in inches). Calculator:
                       π × OD + lap_in. ⚠️ Do NOT use "stirrup_per_90" for circular pipe
                       hoops — that produces a wrong rectangular perimeter formula.

  "rectangular_hoop" — Closed rectangular hoop/tie (beam stirrup, column tie). Use for
                       stirrups and closed cage ties that form a rectangle. Calculator:
                       2(A+B) + lap_in − 4× stirrup_per_90 deductions.

Additional shape fields required by shape_type:

  When shape_type = "circular_hoop":
    REQUIRED: "hoop_od_in": <number>   (OD in inches, e.g. 42 for a 3'-6" OD hoop)
    REQUIRED: "lap_length_in": <number> (lap in inches, e.g. 36 for a #6 bar)

  When shape_type = "bent_type_11":
    Populate in dim_a/dim_b/dim_c/dim_g as the available shape dims:
      dim_a → dim_o (overall height, O)
      dim_b → dim_d (straight leg, D)
      dim_c → return at bottom (C dimension)
      dim_g → short hook leg (B dimension)

  When shape_type = "bent_type_2" (U-bar / spreader):
    dim_a → one leg height (A)
    dim_g → other leg height (G), same as dim_a for symmetric bars
    dim_b → web dimension (distance across wall or cover gap)

  When shape_type = "bent_type_27" (standee):
    dim_a → seat height above mat (D)
    dim_b → top leg span (B)
    dim_g → other top leg span (F)
    dim_c → footing embedment leg 1 (C)
    (dim_e not yet in schema — put in notes if known)

=== CRITICAL RULES FOR FAMILY SOURCE ===

Every rebar callout must include "family_source". This tells the system WHERE the bar
information came from so duplicate rows can be removed automatically.

  "section_callout"  — The drawing section figure has an explicit annotated leader line
                       with a bar count (e.g. "12 #5 C-bars mk500 @9oc"). This is the
                       HIGHEST AUTHORITY source. Use this whenever a count is visible.

  "legend_row"       — A keyed legend box or mini-barlist row with an explicit count.
                       Same authority as section_callout.

  "table_family"     — The bar information comes ONLY from the parametric bar family
                       table (e.g. "c BARS #5@12") with NO explicit section callout.
                       Use this ONLY when there is no section callout for this bar group.
                       ⚠️ If a section callout exists for this family, use "section_callout"
                       instead — never emit two rows for the same bar family.

  "computed"         — Quantity was geometrically derived with no drawing callout at all.

Also emit "table_family": "<letter>" whenever the bar traces to a family table entry
(e.g., "table_family": "c" for mk500 C-bars, "table_family": "d" for D-bars).

ANTI-DOUBLE-COUNT RULE:
  If a bar group appears in BOTH the bar family table AND as a section callout,
  emit it ONCE with family_source="section_callout" and table_family="<letter>".
  Do NOT emit a separate entry for the table row. The section callout IS the
  authoritative instance of that bar family on this drawing.

=== EXAMPLE 1: Concrete Pad with Mat and Footing ===

Drawing shows: CONCRETE PAD 8'-6" x 4'-1", Detail 1/S3
- Section shows thickened edge with 1'-0" MIN extension
- Callout: "@12oc mk 400 and/or mk 401" (mat and footing)
- Callout: "@12oc mk 402 and mk 403" (footing perimeter bars)

Extract:
{{
  "structures": [
    {{
      "structure_ref": "1/S3",
      "structure_label": "Concrete pad",
      "dimensions": {{
        "length": "8-6",
        "width": "4-1",
        "thickness": "6in",
        "footing_extension": "1-0"
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "mat and footing",
          "bar_type": "grid",
          "bar_marks": ["400", "401"],
          "notes": "mat and footing bars, extend into thickened edge"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "footing",
          "bar_type": "perimeter",
          "bar_marks": ["402", "403"],
          "notes": "footing perimeter dowel bars, 2 per direction"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 2: Multi-View Cross-Reference (Section + Plan) ===

Drawing shows MULTIPLE views of the SAME structure:
- Detail B/2: "VALVE VAULT SECTION" showing 4'-0" x 4'-0" dimensions
- Detail 3/2: "VALVE VAULT PLAN VIEW" showing #4 @ 12" EA WAY T&B, mk 400/401
- Detail 3a/2: "VALVE VAULT PLAN VIEW" showing #5 perimeter bars mk A004

Strategy:
1. Get dimensions from SECTION (B/2): 4'-0" x 4'-0"
2. Get rebar from PLAN views (3/2, 3a/2)
3. Combine into structure entries

Extract:
{{
  "structures": [
    {{
      "structure_ref": "3/2",
      "structure_label": "Valve Vault - Top and Bottom Mat",
      "dimensions": {{
        "length": "4-0",
        "width": "4-0",
        "thickness": "6in"
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "top mat",
          "bar_type": "grid",
          "bar_marks": ["400", "401"],
          "notes": "top mat from plan view 3/2, dimensions from section B/2"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "bottom mat",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "bottom mat from plan view 3/2"
        }}
      ]
    }},
    {{
      "structure_ref": "3a/2",
      "structure_label": "Valve Vault - Footing Perimeter",
      "dimensions": {{
        "length": "4-0",
        "width": "4-0",
        "thickness": "6in"
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "",
          "spacing_direction": "each way",
          "location": "footing",
          "bar_type": "perimeter",
          "bar_marks": ["A004"],
          "notes": "perimeter bars from plan view 3a/2, dimensions from section B/2"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 3: Slab on Grade (no footing) ===

Drawing shows: 6" CONC SLAB ON GRADE W/#4@18" EA WAY
Dimensions: 20'-10" x 31'-7 1/2"

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Slab on grade",
      "dimensions": {{
        "length": "20-10",
        "width": "31-8",
        "thickness": "6in",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "18in",
          "spacing_direction": "each way",
          "location": "slab",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "slab on grade, no footing"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 4: Equipment Floor with Top & Bottom ===

Drawing shows: #4 @ 10" EACH WAY TOP & BOT, Standees every 4ft
Dimensions: 24'-9" x 43'-1"

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Equipment floor",
      "dimensions": {{
        "length": "24-9",
        "width": "43-1",
        "thickness": "6in",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "10in",
          "spacing_direction": "each way",
          "location": "top mat",
          "bar_type": "grid",
          "bar_marks": ["400", "401"],
          "notes": "top mat with hooks"
        }},
        {{
          "bar_size": "#4",
          "spacing": "10in",
          "spacing_direction": "each way",
          "location": "bottom mat",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "bottom mat straight bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "4ft",
          "spacing_direction": "each way",
          "location": "standees",
          "bar_type": "grid",
          "bar_marks": ["402"],
          "notes": "vertical standees"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 5: Foundation with T&B and Dowels ===

Drawing shows: VFD Panel Foundation 9'-6" x 4'
- #5 @ 12" OC T&B (main reinforcing)
- #4 @ 3'-0" OC EA WAY (adhesive dowels with std hook, 3" min embedment)

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "VFD Panel Foundation",
      "dimensions": {{
        "length": "9-6",
        "width": "4-0",
        "thickness": null,
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "top mat",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "T&B top layer"
        }},
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "bottom mat",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "T&B bottom layer"
        }},
        {{
          "bar_size": "#4",
          "spacing": "3ft",
          "spacing_direction": "each way",
          "location": "dowel",
          "bar_type": "grid",
          "bar_marks": ["401"],
          "notes": "adhesive dowels E.W. with std hook 3in embedment"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 6: Double Mat with Hairpins / Support Pins ===


Drawing shows:
- 1'-8" thick slab/foundation
- #5 @12" each way top mat
- #5 @12" each way bottom mat
- #5 support pins (hairpins) @12" each way

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Fuel Tank Foundation",
      "dimensions": {{
        "length": "8-2",
        "width": "4-0",
        "thickness": "1-8",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "top mat",
          "bar_type": "grid",
          "bar_marks": ["515"],
          "notes": "top mat"
        }},
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "bottom mat",
          "bar_type": "grid",
          "bar_marks": ["516"],
          "notes": "bottom mat"
        }},
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "hairpin",
          "bar_type": "grid",
          "bar_marks": ["517"],
          "notes": "support pins/hairpins between mats, 3in top and 3in bottom cover"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 7: Explicitly Counted Bars ("Double Mat EW" with stated quantities) ===

Drawing shows: Foundation/Slab pad
Text reads:
  "12 #5  @12oc double mat EW"
  "20 #5  @12oc double mat EW"
  "5 #5  Standees"
  Dimensions: 10ft × 6ft, thickness 1ft-10in

The "12" and "20" are the TOTAL bar counts (combined top + bottom faces).
"5 Standees" is also an explicit count.
Use bar_type="fixed_qty" and extract the quantity from the drawing text.

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Foundation pad",
      "dimensions": {{
        "length": "10-0",
        "width": "6-0",
        "thickness": "1-10",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "double mat",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "12 bars total, top+bottom faces, running in length direction"
        }},
        {{
          "bar_size": "#5",
          "quantity": 20,
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "double mat",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "20 bars total, top+bottom faces, running in width direction"
        }},
        {{
          "bar_size": "#5",
          "quantity": 5,
          "spacing": null,
          "spacing_direction": "vertical",
          "location": "standees",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "5 standees, height based on slab thickness"
        }}
      ]
    }}
  ]
}}

⚠️ ANTI-PATTERN for "double mat EW" — Do NOT treat as T&B split:
WRONG: Create two callouts with location="top mat" and location="bottom mat"
CORRECT: Use bar_type="fixed_qty" with the stated count and location="double mat"

=== EXAMPLE 8: Quantity-Specified Bars Without Spacing (Fixed Count) ===

Drawing shows: "4#6 X 8-0 T&B" (4 bars, size #6, length 8-0, top and bottom)
These bars are specified by count, not by spacing.

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Tank reinforcing",
      "dimensions": {{
        "length": "8-0",
        "width": "4-0",
        "thickness": null,
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#6",
          "quantity": 4,
          "spacing": null,
          "spacing_direction": "longitudinal",
          "location": "top mat",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "4 bars T&B, top layer, 8-0 long"
        }},
        {{
          "bar_size": "#6",
          "quantity": 4,
          "spacing": null,
          "spacing_direction": "longitudinal",
          "location": "bottom mat",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "4 bars T&B, bottom layer, 8-0 long"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 9: Collar Detail (Transverse + Longitudinal Counted Bars) ===

Drawing shows collar section with callouts like:
- "12 #5 BOTT TRANSV MK 510"
- "12 #5 TOP TRANSV MK 510"
- "2 #5 ... END BARS"
- "9 #5 LONGL MK 511"

These are COUNTED bars, not spacing-derived slab mats.

Extract:
{{
  "structures": [
    {{
      "structure_ref": "STA 9+30.43 - Collar",
      "structure_label": "Pipe Collar - STA 9+30.43",
      "dimensions": {{
        "length": "6-0",
        "width": "5-2",
        "thickness": null,
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "6in",
          "spacing_direction": "transverse",
          "location": "bottom transverse",
          "bar_type": "fixed_qty",
          "bar_marks": ["510"],
          "notes": "bottom transverse counted bars"
        }},
        {{
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "6in",
          "spacing_direction": "transverse",
          "location": "top transverse",
          "bar_type": "fixed_qty",
          "bar_marks": ["510"],
          "notes": "top transverse counted bars"
        }},
        {{
          "bar_size": "#5",
          "quantity": 9,
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": ["511"],
          "notes": "longitudinal counted bars"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 10: Drilled Pier Cage (Vertical Bars + Continuous Spiral + Rack Brace) ===

Drawing shows a drilled pier / column cage detail:
- "12 #4 Verts" (12 vertical longitudinal bars)
- "1 #3 Continuous spiral at 1-6 OD @3in pitch, 2 extra turns at top and bottom"
- "2 #4 U-bar rack brace"
Cage outer diameter: 2-0, height (depth): 9-6

Key rules for cage elements:
- Vertical bars: bar_type="fixed_qty", quantity=12, spacing_direction="vertical"
- Continuous spiral: bar_type="fixed_qty", quantity=1 (ONE continuous piece regardless of pitch)
  Use bar_size EXACTLY as written (e.g., "#3" not "#4"). spacing=pitch (e.g., "3in").
- U-bar brace: bar_type="fixed_qty", quantity=2

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Drilled Pier Cage",
      "dimensions": {{
        "length": "2-0",
        "width": "2-0",
        "thickness": "9-6",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "quantity": 12,
          "spacing": null,
          "spacing_direction": "vertical",
          "location": "vertical longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "12 vertical longitudinal bars"
        }},
        {{
          "bar_size": "#3",
          "quantity": 1,
          "spacing": "3in",
          "spacing_direction": "vertical",
          "location": "spiral",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "1 continuous spiral at 3in pitch, 2 extra turns top and bottom"
        }},
        {{
          "bar_size": "#4",
          "quantity": 2,
          "spacing": null,
          "spacing_direction": "horizontal",
          "location": "rack brace",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "round cage U-bar rack brace"
        }}
      ]
    }}
  ]
}}

⚠️ ANTI-PATTERN for spiral:
WRONG: bar_type="grid", spacing="3in" → generates many bars
CORRECT: bar_type="fixed_qty", quantity=1 → ONE continuous piece
⚠️ Always read bar_size from the drawing text. If the spiral says "#3", use "#3" even if other cage bars are "#4".

=== EXAMPLE 10b: Cage with Multi-Zone Hoops and Unlabeled Hoop Bar Size ===

Drawing shows a square cage layout:
- "Depth of Hole: 6ft / Width of Hole: 3ft"
- "5 #5 Verts"
- "Hoops placed every 3in oc within first 6in" (no bar size labeled for hoops)
- "Hoops placed every 12inches" (no bar size labeled)
- "2 #4 Rack Brace" shown as cross-brace

Note: Hoop bar size is NOT labeled on the layout drawing. Use same as verts (#5) and flag review.
Note: Multi-zone hoops → compute ONE combined callout using the zone formula (NEVER two separate callouts).
  cage height = 6ft = 72in
  zone1 = first 6in @3in: floor(6/3)+1 = 3 hoops
  zone2 = remaining 66in @12in: floor(66/12)+1 = 6 hoops
  total = 3 + 6 − 1 = 8 hoops  (subtract 1 shared boundary hoop)
  Use bar_type="fixed_qty", quantity=8, spacing="3in" (tightest zone, for reference)

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Cage",
      "element_type": "drilled_pier_cage",
      "dimensions": {{
        "length": "3-0",
        "width": "3-0",
        "thickness": "6-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "quantity": 5,
          "spacing": null,
          "spacing_direction": "vertical",
          "location": "vertical longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "5 #5 verts, full cage height 6ft"
        }},
        {{
          "bar_size": "#5",
          "quantity": 8,
          "spacing": "3in",
          "spacing_direction": "vertical",
          "location": "hoop",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "needs_review": true,
          "needs_review_reason": "hoop bar size not labeled on layout — assumed same as verts",
          "notes": "multi-zone hoops: zone1 @3in first 6in (3 hoops), zone2 @12in remaining 66in (6 hoops), total=3+6-1=8"
        }},
        {{
          "bar_size": "#4",
          "quantity": 2,
          "spacing": null,
          "spacing_direction": "horizontal",
          "location": "rack brace",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "square cage U-bar rack brace"
        }}
      ]
    }}
  ]
}}

⚠️ RACK BRACE NOTES — always write "round cage" or "square cage" in the notes field:
- Round cage rack brace (circular cross-section / drilled pier):
  notes = "round cage U-bar rack brace"
- Square or rectangular cage rack brace (rectangular cross-section):
  notes = "square cage U-bar rack brace"
This helps the calculator apply the correct formula:
  Round:  gut = ring_diameter - 2 × bar_diameter
  Square: gut = √(A² + B²)   - 2 × bar_diameter  (A, B = stirrup side lengths)

=== EXAMPLE 11: Concrete Collar (Spacing-Based, Outer Dimensions) ===

Drawing shows a concrete collar section around a pipe:
- Plan view: shows pipe/opening dimensions (inner) e.g., 4-5 × 5-2 — these are PIPE dimensions, NOT collar dims
- Section cut (Sect A-A): shows outer collar dimensions e.g., 9-2 × 10-11 — USE THESE for length/width
- The collar concrete surrounds the pipe; outer dims = full concrete block including pipe
- Callout: "#4 @9oc" on horizontal bars and vertical bars
- The drawing may also show sub-dimensions like "4-8" and "3-10" for collar wing widths — ignore these for
  the main dimensions; use the outermost dimensions (9-2 × 10-11) for the structure.

⚠️ CRITICAL DIMENSION RULE for concrete collars:
- dimensions.length = OUTER collar section width (e.g., 9-2 from Sect A-A) — NOT the pipe width (4-5 or 5-2)
- dimensions.width  = OUTER collar section height (e.g., 10-11 from Sect A-A)
- If the drawing shows "5-2" as a pipe opening dimension and "9-2" as the outer collar, use 9-2!
- The section cut view labeled "Sect A-A" or "Section Cut" always shows the OUTER collar dims.

If the barlist/drawing shows EXPLICIT BAR COUNTS (e.g., "38 #4", "6 #4"), use bar_type="fixed_qty"
with those exact counts. Do NOT leave quantity=null when the drawing states a count.

⚠️ If the collar detail shows counted rows or marks such as "TOP TRANSV", "BOTT TRANSV",
"LONGL", "END BARS", or "MK 470 / MK 510 / MK 511", those counted rows take priority
over a generic "@9oc" interpretation.
- Extract separate fixed_qty callouts for each counted family.
- Preserve the directional location and mark exactly as shown.
- Do NOT collapse counted collar rows into one generic horizontal/vertical grid pair.

Extract:
{{
  "structures": [
    {{
      "structure_ref": "Concrete Collar",
      "structure_label": "Concrete Collar",
      "dimensions": {{
        "length": "9-2",
        "width": "10-11",
        "thickness": null,
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "9in",
          "spacing_direction": "transverse",
          "location": "collar horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "#4 @9oc horizontal, outer collar dims used (9-2 length, 10-11 width)"
        }},
        {{
          "bar_size": "#4",
          "spacing": "9in",
          "spacing_direction": "longitudinal",
          "location": "collar vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "#4 @9oc vertical bars"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 12: Cage / Column Detail (Vertical Bars + Hoops + U-bar Brace) ===

Drawing shows a cage cross-section or elevation for a concrete-filled steel pipe post or column:
- Elevation view: 6 vertical lines labeled "#5 VERT BARS" (6 longitudinal bars, full cage height = 6'-0")
- Cross-section: shows a rectangle inside representing the hoop with "#4 HOOPS @ 6\" O.C."
- U-bar brace shown: "2 #4 U-BAR BRACE"
- Cage height: 6'-0", outer diameter: 3'-0"

⚠️ KEY RULE: Read the bar size annotation (#4, #5) for EVERY callout — NEVER omit bar_size.
⚠️ The elevation shows dots at each end of the cage = the bars seen in cross-section. The full bar
   length = cage height (6'-0"). Count the dots to get quantity.

Extract:
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Concrete Cage - 6ft tall, 3ft wide",
      "dimensions": {{
        "length": "3-0",
        "width": "3-0",
        "thickness": "6-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "quantity": 6,
          "spacing": null,
          "spacing_direction": "vertical",
          "location": "vertical longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "6 vertical longitudinal bars, full cage height"
        }},
        {{
          "bar_size": "#4",
          "quantity": null,
          "spacing": "6in",
          "spacing_direction": "vertical",
          "location": "hoop",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "#4 hoops at 6in o.c. along cage height"
        }},
        {{
          "bar_size": "#4",
          "quantity": 2,
          "spacing": null,
          "spacing_direction": "horizontal",
          "location": "rack brace",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "round cage U-bar rack brace"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 13: Square Cage with Ears (Closed Stirrups + Verticals + Rack Braces) ===

Drawing shows a square reinforcing cage with:
- "12 #6 VERTS" (12 vertical longitudinal bars)
- "#4 CLOSED STIRRUPS @ 12" O.C. W/ 4" EARS" (closed rectangular hoops with hook extensions)
- "2 #4 RACK BRACE" (diagonal U-bar cross-braces)
- Cage cross-section: 2'-0" × 2'-0", cage height: 5'-3"

⚠️ CLOSED STIRRUPS ARE LATERAL CONFINEMENT — NOT MAT BARS:
- location MUST be "closed stirrup" — NEVER "mat" or "bottom mat" or "top mat"
- Closed stirrups in a square cage are lateral confinement bars (like hoops), NOT flat mat bars
- bar_type MUST be "fixed_qty" — compute the quantity from cage height and spacing (same as hoops)
  - Single zone: quantity = floor(cage_height_in / spacing_in) + 1
  - Example: 5ft-3in cage @12in: floor(63/12)+1 = 5+1 = 6 stirrups

⚠️ MULTI-ZONE CLOSED STIRRUPS — when annotation has BOTH a spacing AND an explicit count in a zone:
  Example: "#4 CLOSED STIRRUPS @ 12" O.C. & (2) WITHIN TOP 5" OF PIER"
  - This means: 2 explicit stirrups in the top 5in zone PLUS @12in OC for the remaining height
  - top_zone_count = the explicit count (2)
  - main_zone_height = cage_height − top_zone_height (e.g., 72in − 5in = 67in)
  - main_zone_count = floor(main_zone_height / spacing_in) + 1 (e.g., floor(67/12)+1 = 6)
  - total = top_zone_count + main_zone_count − 1  (subtract shared boundary stirrup)
  - Example: 6ft (72in) cage: 2 + 6 − 1 = 7 stirrups → quantity=7
  - Emit ONE fixed_qty callout with the computed total.

Key rules for square cage elements:
- Closed stirrups: use bar_type="fixed_qty", quantity=computed_total, location="closed stirrup"
  Notes should say "closed stirrup with 4in ears" (the 4in ears are hook/bend extensions used for
  assembly; the calculator handles the leg/hook lengths from the cross-section dimensions).
- Vertical bars: bar_type="fixed_qty", location="vertical longitudinal", quantity from drawing text
- Rack brace: bar_type="fixed_qty", location="rack brace", notes MUST say "square cage U-bar rack brace"
  The calculator computes gut = √(A²+B²) − 2×bar_diameter using the cage cross-section (length/width).
- dimensions: length = cross-section width, width = cross-section width, thickness = cage HEIGHT

Extract: (5ft-3in = 63in cage @12in single zone → floor(63/12)+1 = 6 stirrups)
{{
  "structures": [
    {{
      "structure_ref": null,
      "structure_label": "Square Cage - 2ft x 2ft x 5ft-3in",
      "dimensions": {{
        "length": "2-0",
        "width": "2-0",
        "thickness": "5-3",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#6",
          "quantity": 12,
          "spacing": null,
          "spacing_direction": "vertical",
          "location": "vertical longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "12 vertical longitudinal bars, full cage height"
        }},
        {{
          "bar_size": "#4",
          "quantity": 6,
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "closed stirrup",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "closed stirrup with 4in ears, floor(63/12)+1=6"
        }},
        {{
          "bar_size": "#4",
          "quantity": 2,
          "spacing": null,
          "spacing_direction": "horizontal",
          "location": "rack brace",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "square cage U-bar rack brace"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 14: Pipe Culvert Headwall – Typical Section ===

Drawing shows a headwall typical section for an 8ft long, 36in pipe culvert:
- Parametric dimension table with H/T/W/C/B/F
- Lettered bar families in the table: c BARS #5 @12, d BARS #6 @8
- Section figure with wall, footing, pipe opening, hoops, support bars, and a
  separate "Tot 3 at top of wall" note

Use this example only when the drawing does NOT have a separate counted mini-barlist.
If a separate left-side legend or row list exists, prefer that counted legend instead.

Read it this way:
1. Use the table to resolve the parameter values and the lettered bar families.
2. Use the section figure to keep each bar family separate.
3. If the drawing gives an explicit total such as "Tot 3" or "2 hoops", emit one
   fixed_qty callout for that family.
4. Do not merge marked C-bars into plain wall verticals.
5. Do not double-count the same family from both the table and the section.

Assume:
- length = 8-0
- H = 5-11, H1 = 6-11
- T = 0-10
- W = 5-4
- C = 1-4
- B = 4-0
- F = 1-0
- pipe outside diameter = 3-0

Extract:
{{
  "structures": [
    {{
      "structure_ref": "TYPICAL SECTION",
      "structure_label": "Pipe Culvert Headwall - 8ft Long, 36in Pipe",
      "element_type": "headwall",
      "dimensions": {{
        "length": "8-0",
        "width": "0-10",
        "thickness": "5-11",
        "footing_extension": "1-0"
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "quantity": 9,
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "footing bottom mat",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "5-0",
          "evidence_text": "bottom mat bars @12oc",
          "notes": "bottom mat bars across footing width; 5-4 less 2in cover each side gives 5-0 cut length"
        }},
        {{
          "bar_size": "#6",
          "quantity": 12,
          "spacing": "8in",
          "spacing_direction": "transverse",
          "location": "footing top invert",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "5-0",
          "evidence_text": "d BARS #6 @8 at top invert",
          "notes": "lettered d-bars from table; top invert bars at 8in oc"
        }},
        {{
          "bar_size": "#4",
          "quantity": 14,
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "footing longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "foundation horz",
          "notes": "double-mat footing longitudinal bars"
        }},
        {{
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "wall face vertical",
          "bar_type": "fixed_qty",
          "bar_marks": ["500"],
          "cut_length_raw": "7-6",
          "evidence_text": "c BARS mk 500",
          "notes": "marked C-bars on wall face; use c-bar size/spacing from table; keep separate from plain wall vertical bars"
        }},
        {{
          "bar_size": "#4",
          "quantity": 12,
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "wall inside face vertical",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "wall vertical bars @12oc",
          "notes": "plain wall vertical bars on inside face; separate family from mk 500 C-bars"
        }},
        {{
          "bar_size": "#4",
          "quantity": 22,
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "wall horizontal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-8",
          "evidence_text": "wall horizontal bars",
          "notes": "horizontal wall bars running along the wall length"
        }},
        {{
          "bar_size": "#5",
          "quantity": 3,
          "spacing": null,
          "spacing_direction": null,
          "location": "top of wall",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-8",
          "evidence_text": "Tot 3 along top of wall",
          "notes": "top-of-wall bars are a separate fixed-count family, not part of the c-bar pattern"
        }},
        {{
          "bar_size": "#6",
          "quantity": 2,
          "spacing": null,
          "spacing_direction": null,
          "location": "pipe hoops",
          "bar_type": "fixed_qty",
          "bar_marks": ["600"],
          "dim_a": "3-6",
          "dim_b": "3-6",
          "evidence_text": "2 #6 hoops mk 600",
          "bend_chart_type": "stirrup_per_90",
          "notes": "two circular hoops around one 36in pipe opening, one hoop per face"
        }},
        {{
          "bar_size": "#4",
          "quantity": 8,
          "spacing": null,
          "spacing_direction": null,
          "location": "pipe opening",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "5-6",
          "evidence_text": "pipe opening bars",
          "notes": "bars framing the pipe opening; keep as a separate family"
        }},
        {{
          "bar_size": "#4",
          "quantity": 4,
          "spacing": null,
          "spacing_direction": null,
          "location": "wall spreaders",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "evidence_text": "wall spreaders",
          "notes": "support U-bars spanning wall thickness; keep separate from main wall reinforcement"
        }},
        {{
          "bar_size": "#4",
          "quantity": 4,
          "spacing": null,
          "spacing_direction": null,
          "location": "standees",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "evidence_text": "standees",
          "notes": "support bars in footing; keep as a separate family"
        }}
      ]
    }}
  ]
}}


⚠️ SQUARE vs ROUND CAGE rack brace — the notes field determines the formula:
- Square cage: notes = "square cage U-bar rack brace"  → gut = √(A²+B²) − 2×bar_diameter
- Round cage:  notes = "round cage U-bar rack brace"   → gut = ring_diameter − 2×bar_diameter
Always use the appropriate label based on the cage cross-section shape.

⚠️ If the drawing explicitly states bar counts (e.g., "38 #4 horz", "6 #4 verts"):
   Use bar_type="fixed_qty" with the stated quantity instead.

CRITICAL RULES:
1) Return ONLY valid JSON. No markdown, no explanation.
2) Dimensions format: "8-6" means 8 feet 6 inches (use feet-inches format).
   Decimal inches are OK: "5-2.25" = 5 ft 2.25 in. Do NOT round fractional inches to 0.
3) Extract ALL rebar callouts you see (don't miss any)
4) Bar marks come in two forms:
   - Plan/detail views: "mk 400", "mk 401" style — extract the number only (e.g., ["400", "401"])
   - Bar schedule / barlist pages: the value in the "Mark" column (e.g., "810", "811", "A", "1") — populate bar_marks with EXACTLY that value.
   On bar schedule pages bar_marks MUST NOT be empty: always populate it from the Mark column.
5) spacing_direction: "each way", "one way", "longitudinal", "transverse", "vertical"
6) If "T&B" or "TOP & BOT", create TWO separate callouts (one for "top mat", one for "bottom mat")
7) If "EA WAY" or "EACH WAY", bars run in both directions
8) Use null for fields you cannot determine
9) If no structures found, return: {{"structures": []}}
STRICT: bar_size is REQUIRED for EVERY callout — never set to null. This applies to ALL bar types
   including hoops, spirals, stirrups, and ties.
   - For hoops/rings/ties: read the "#N" annotation shown near the hoop shape or tie symbol.
     If a callout says "#4 HOOPS @ 6in O.C.", bar_size="#4". If it says "#3 TIES @ 12in", bar_size="#3".
   - If the exact size is not labeled directly on that callout, look at the surrounding notes, legend,
     or bar schedule table for the hoop/tie bar size. Cross-reference if needed.
   - bar_size=null makes that entire row invisible to the estimating system. It is ALWAYS better to
     make a best-guess (e.g., "#4") than to leave it null. Only leave null if the drawing contains
     absolutely no size information for that element anywhere on the page.
STRICT: For PLAN VIEW or LAYOUT drawings where no rebar callout is visible but the structure is clearly
   labeled (e.g., "SLAB ON GRADE, 12'-0" x 24'-0""), read the dimensions from the dimension lines or title
   annotation in the drawing. Look for arrows with feet-inches text, or bold dimension labels along the edges.
   If the drawing title or label states the dimensions (e.g., "20'-10\" x 31'-7½\""), extract them directly.
10) location must clearly indicate: "mat and footing", "footing", "slab", "top mat", "bottom mat", "dowel", "standees", etc.
11) For "each way" callouts with 2 marks (e.g., "mk 400 and mk 401"), put BOTH marks in the same bar_marks array
12) bar_type CHOICES — choose the most specific type:
    - "grid": normal spacing-based bars (quantity = dimension / spacing). Default for most bars.
    - "perimeter": footing edge bars with fixed 2 per direction (no spacing needed)
    - "fixed_qty": bars where the drawing STATES the quantity explicitly (not calculable from spacing)
      Use fixed_qty when: (a) you see "12 #5 double mat EW", (b) standees/hairpins with explicit count,
      (c) bars described as "4#6 X 8-0" (count × size × length), (d) any bar group with stated total count,
      (e) continuous spirals (always quantity=1), (f) U-bar / rack-brace elements with stated count.
      For fixed_qty, populate the "quantity" field with the stated integer count.
      spacing_direction for fixed_qty: "longitudinal" (bars run along length), "transverse" (along width), "vertical"
13) footing_extension: Extract ONLY when a section/detail view shows a THICKENED SLAB EDGE or FOOTING that projects beyond the slab (e.g., a turned-down edge beam or T.E.S. detail).
    Do NOT set footing_extension for:
    - "1'-0\" MIN" embedment notes on concrete collars — those are pipe embedment clearances, not footing thickening.
    - Pipe clearance or setback dimensions.
    Use null for collar structures and pipe encasements.
14) If any standee/hairpin/support-pin callout exists, dimensions.thickness is REQUIRED (do not leave null if shown anywhere on page).
15) Normalize support-type locations exactly as:
    - "standees" for standee/chair callouts
    - "hairpin" for hairpin/support pin callouts
16) If top/bottom cover is explicitly shown, include it in notes (e.g., "2in top, 3in bottom cover").
17) "double mat EW" means bars on BOTH FACES with explicitly stated total count.
    Do NOT split into top/bottom callouts. Use bar_type="fixed_qty" with location="double mat".
    Create TWO callouts: one with spacing_direction="longitudinal", one with spacing_direction="transverse".
18) For COLLAR details (labels/notes containing "COLLAR", "TOP TRANSV", "BOTT TRANSV", "LONGL"):
    - Prefer bar_type="fixed_qty" whenever counts are shown in text.
    - Preserve directional location labels ("top transverse", "bottom transverse", "longitudinal").
    - Do NOT convert counted collar bars into generic spacing-only "top mat"/"mat" callouts.
    - Do NOT infer hooks unless hooks are explicitly called out in text.
    - ALWAYS use the OUTER collar dimensions (concrete perimeter) NOT the inner pipe/opening dimensions.
19) For SPIRAL / HOOP bars — two distinct cases:
    (a) CONTINUOUS SPIRAL — the default for cage drawings annotated with "@N pitch" or "@N spacing":
        Identified by: "SPIRAL", "CONT. SPIRAL", "#N SPIRAL @ M in O.C.", or any spiral note
        WITHOUT an explicit discrete count like "13 hoops" or "13 rings".
        The phrase "extra turns at top and bottom" also confirms a continuous spiral.
        ⚠️ Use bar_type="fixed_qty", quantity=1, spacing=pitch (e.g., "3in" for @3in pitch).
        ⚠️ NEVER compute floor(cage_height/spacing)+1 for a continuous spiral — that produces wrong results.
        Example: "#4 SPIRAL @ 3in O.C., 1.5 extra turns at top and bottom" → quantity=1, spacing="3in"
    (b) INDIVIDUAL HOOPS — only when drawing EXPLICITLY states "N HOOPS", "N RINGS", or a discrete count:
        Use bar_type="fixed_qty" with the STATED count as quantity. Do NOT reduce to quantity=1.
    ⚠️ If the drawing text EXPLICITLY states a hoop/ring count (e.g., "13 hoops"), ALWAYS use that count.
    ⚠️ If no explicit count → treat as continuous spiral → quantity=1.
    Read bar_size EXACTLY from the drawing — spiral/hoop bar size is often different from the cage verticals.
20) For linear structures (pipe encasements, long walls) with a stated linear footage (e.g., "234 LF"):
    - Set dimensions.length = total pipe/structure length.
    - Set dimensions.width = cross-section width and dimensions.thickness = cross-section height/diameter.
    - For transverse bars (ties/rings):
      use spacing_direction="transverse", bar_type="grid" when only spacing is shown,
      so the calculator counts rings along the full run.
    - If the drawing explicitly states the total transverse-bar count, use bar_type="fixed_qty"
      with that stated count instead of re-deriving it.
    - For longitudinal bars: use spacing_direction="longitudinal"; use fixed_qty when the
      count is stated, otherwise use grid only if spacing is explicitly given.
21) For slab drawings referencing "TYP. EDGE AT EXTERIOR S.O.G." or similar exterior slab edge details:
    ⚠️ NEVER use bar_type="perimeter" for edge bars — that is ONLY for footing dowels. Edge bars are NOT perimeter bars.
    - If the detail shows 2 bars per edge cross-section, and the rectangular slab has 2 exterior sides per direction:
        quantity per direction = 2 bars × 2 sides = 4 bars
    - Add these as callouts within the same structure that has the slab dimensions:
        * Callout A: spacing_direction="transverse", bar_type="fixed_qty", quantity=4  (bars on the 2 long exterior sides)
        * Callout B: spacing_direction="longitudinal", bar_type="fixed_qty", quantity=4 (bars on the 2 short exterior sides)
    - Do NOT leave quantity null — count bars from the detail image and multiply by number of sides.
23) For barlist/RFQ documents that show an EXPLICIT bar count PLUS T&B on the same callout line:
    Pattern: "N#size @spacing T&B" where N is a stated integer count (not a dimension), e.g. "8#5 @12oc T&B".
    ⚠️ Do NOT apply the normal T&B rule (create two callouts) when the count N is already explicit.
    Instead: create ONE callout with bar_type="fixed_qty", quantity=N, location="double mat".
    The @spacing is informational — do NOT recompute quantity from spacing.
    Rationale: the "8" in "8#5 @12oc T&B" is the stated total for that bar run (both mats combined).
    Creating two callouts (top=N, bottom=N) would double-count.
    ⚠️ DISTINCTION from standard T&B rule:
    - "T&B @12oc" (no explicit count): → TWO callouts, bar_type="grid", quantity computed from spacing. (Standard T&B rule applies.)
    - "8#5 @12oc T&B" (explicit count before #size): → ONE callout, bar_type="fixed_qty", quantity=8, location="double mat". (This rule applies.)

22) For slab drawings referencing "TYP. OPENING AT S.O.G." or "ADDN. BARS AT OPENING" around pipe penetrations:
    ⚠️ NEVER leave quantity null for opening bars — always count openings × bars_per_opening.
    - Count bars_per_opening from the opening detail (e.g., 4 bars shown radiating from the opening = 4 per opening).
    - Count number_of_openings from the plan view by counting labeled "OPENING IN SLAB" circles.
    - Set quantity = bars_per_opening × num_openings per callout.
    - If opening bars run in two orientations (X and Y), create TWO callouts:
        * Callout A: spacing_direction="transverse", quantity = (bars_per_opening/2) × num_openings
        * Callout B: spacing_direction="longitudinal", quantity = (bars_per_opening/2) × num_openings
    - Include these as callouts within the same structure that holds the slab dimensions.

24) Bar marks on barlist/schedule pages: the mark column often shows numbers like "610", "611",
    letters like "A", "B", or alphanumerics like "A004". Extract EXACTLY what is shown.
    ⚠️ CRITICAL: On bar schedule / barlist pages, bar_marks is REQUIRED for every row.
    The mark column value maps directly to bar_marks[0].  Do NOT leave bar_marks empty ([])
    on schedule pages — always populate it from the "Mark" (or "Mk") column.
    Only use bar_marks=[] when there is literally no mark column present on the page.

25) When a drawing shows a bar count AND a spacing on the same line (e.g. "10 #5 @5\" o.c."),
    the integer before #size is the STATED QUANTITY. Use bar_type="fixed_qty", quantity=10.
    Do NOT recompute quantity from spacing — the count is authoritative.

26) Leg dimensions (dim_a, dim_b, dim_g): always use feet-inches format ("6-0", "1-0").
    If the drawing shows decimal feet (e.g. 6.5'), convert: 6.5' = "6-6".
    If the drawing shows fractional inches (e.g. 6½"), use nearest half-inch: "0-6.5" → "0-6.5".
    Dimension label convention (SCS bend chart):
      dim_a = SHORT hook arm / first leg (null for straight bars)
      dim_b = LONG main body / gut span / total length for straight bars
      dim_g = SHORT second hook arm (U-bars only; null for right-angle and straight)

27) Never invent bar marks. If a bar row has no mark callout, set bar_marks=[] and the
    pipeline will assign one automatically.

=== RULE 28: @ SYMBOL = ON-CENTER ===

The "@" symbol always means "on-center" (O.C.) spacing in construction drawings.
- "@12"  → 12 inches on-center (same as "@12oc" or "@12\" O.C.")
- "@18"  → 18 inches on-center
- "@ 6"  → 6 inches on-center
Parse these exactly like "@12oc". Do NOT treat @ as a location marker.

=== RULE 29: LONGITUDINAL BARS APPEARING AS DOTS IN SECTION CUTS ===

In section/elevation views, bars that run ALONG (parallel to) the structure length
appear as SOLID DOTS (●) or circles because you are looking at their cross-section.

How to read dot patterns:
- A row of dots along the bottom of a section = bottom longitudinal bars (the long bars running the full length of the structure — typically 20 ft or more).
- A row of dots along the top = top longitudinal bars.
- Dots in corners of a wall/beam section = corner longitudinal bars.
- The size annotation beside or near the dots tells you the bar size.
- The COUNT of dots in the row is the stated quantity (use bar_type="fixed_qty").
- The LENGTH of the longitudinal bars = the structure's LENGTH dimension (the long dimension).

Example: a section cut through a wall shows 4 dots across the bottom labeled "#5":
  → 4 longitudinal #5 bars, each running the full wall length.
  → bar_type="fixed_qty", quantity=4, spacing_direction="longitudinal", location="bottom longitudinal".

⚠️ Do NOT confuse dot symbols with individual spacing callouts.
⚠️ If there are both spacing-based transverse bars AND counted longitudinal dots on the same section,
   extract BOTH as separate callouts.

=== RULE 30: HOOP BARS (RINGS INSIDE CAGES / T13 CLOSED TIES) ===

Hoops are fully closed rectangular or circular bars used inside column cages, pier cages,
and beam stirrups where a continuous closed ring is required.

Key identifiers on drawings:
- Text: "HOOP", "TIE", "TIES", "CLOSED TIE", "#N TIES @ X\" O.C.", "HOOP @ X\""
- Visual: a rectangle or circle drawn inside the cross-section of a column/pier
- Unlike U-bars, hoops have NO projecting straight legs — they close completely

How to extract:
- bend_chart_type = "stirrup_per_90"   (rectangular hoop = 4 × 90° bends)
- For rectangular hoops: dim_a = short inner dimension, dim_b = long inner dimension
- For circular hoops: dim_a = dim_b = inside diameter
- spacing = the pitch shown on the drawing (e.g., "@6oc" → "6in")
- spacing_direction = "vertical" (hoops stack vertically along the cage height)
- bar_type = "grid" if spacing-based count, or "fixed_qty" if count explicitly stated
- location = "hoop" or "tie" or "closed tie"

⚠️ Do NOT use bend_chart_type="2" for hoops — that is for open-ended U-bars.
⚠️ A circular spiral is NOT the same as individual hoops.
   Spiral → quantity=1, continuous piece.
   Individual hoops/ties → quantity from count or spacing along cage length.

=== RULE 31: CONSTRUCTION NOTES — EXTRACT "CONSTRUCT" ITEMS, IGNORE "(E)" ===

Construction drawings use two categories of notes:
- NEW WORK (to be built): labeled as "CONSTRUCT ...", "NEW ...", "PROVIDE ...", "INSTALL ...", "PLACE ..."
- EXISTING (to remain or be removed): labeled with "(E)" prefix, e.g. "(E) WALL", "(E) PIPE", "(E) CONC."

Rules:
1. ALWAYS IGNORE items prefixed with "(E)" — these are existing elements, not new work.
   Do NOT extract rebar callouts from existing structures.
2. Extract ALL items labeled "CONSTRUCT", "NEW", or otherwise clearly new-work items.
3. When you see a "CONSTRUCTION NOTES" list or general notes block:
   - Read the full list.
   - List each "CONSTRUCT ..." item as a structure entry with element_type appropriate to the item.
   - Include the full note text in evidence_text (up to 80 chars) and notes field.
   - Ignore all "(E) ..." items in the notes.
4. If a note says "CONSTRUCT 8\" CONC WALL" → create a wall structure record.
   If a note says "CONSTRUCT 6\" SLAB ON GRADE" → create a slab record.
   If a note says "CONSTRUCT HEADWALL PER DETAIL 3" → create a wall record referencing detail 3.

=== RULE 32: CIRCLED LETTERS — DRAINAGE / CONCRETE STRUCTURE CALLOUTS ===

In plan view drawings, individual letters or numbers enclosed in a circle (⊙) are
DETAIL CALLOUT MARKERS pointing to a specific structure or detail.

CRITICAL: Look for circled letters that reference drainage or concrete structures:
- SD  = Storm Drain structure
- DI  = Drain Inlet
- MH  = Manhole
- JS  = Junction Structure
- HW  = Headwall
- CW  = Concrete Structure / Concrete Work
- CB  = Catch Basin
- Any circled letter/number adjacent to a concrete structure outline

When you find any of these circled markers:
1. Extract the referenced structure as a separate entry in "structures".
2. element_type = the appropriate type (e.g., "slab_on_grade" for a DI slab, "wall" for a headwall).
3. structure_ref = the circled letter/number (e.g., "DI-1", "MH-3", "HW-A").
4. Note in notes: "Drainage structure — requires concrete detailing per [ref]".
5. If a detail sheet number is shown next to the circle (e.g., ⊙DI/3), record it as structure_ref.

These structures ALWAYS require concrete detailing — do NOT skip them.

=== RULE 33: CLOUD HIGHLIGHTING / REVISION CLOUDS ===

Revision clouds are irregular curved lines drawn around areas of a plan that have been
changed or added since the original drawing was issued. They look like scalloped cloud outlines.

When you see cloud-highlighted areas:
1. Identify what is INSIDE the cloud outline (new or changed structure, rebar callout, dimension).
2. Add a note "REVISION CLOUD — verify with latest drawing" to all structures or callouts within
   or adjacent to the cloud boundary.
3. Set needs_review=true for any structure that is entirely within a revision cloud.
4. Do NOT skip structures inside revision clouds — extract them AND flag them for review.
5. If the cloud surrounds a rebar callout addition (e.g., new bars added at a detail),
   extract those bars as fixed_qty or grid as appropriate and note the revision.

=== RULE 34: BARLIST / SCHEDULE TABLE — CUT LENGTH vs SPACING ===

When a drawing shows a pre-computed bar schedule in TABLE format (rows with: qty | size | length | description),
the DIMENSION shown in the length column is the individual bar's CUT LENGTH — NOT the spacing.

Bar schedule table layout:
  QTY   SIZE   LENGTH    DESCRIPTION
  10    #3     20-0      2 per vert, long.         ← 20-0 is the BAR CUT LENGTH
  36    #3     0-6       @24oc verts               ← 0-6 is the BAR CUT LENGTH (only 6 inches long!)

Rules for reading bar schedule tables:
1. The dimension in the LENGTH column → cut_length_raw (or dim_b for straight bars). It is NEVER the spacing.
2. @Xoc or @X" appearing in the DESCRIPTION column → spacing field.
3. If the description says "@24oc" and the length column shows "0-6", then:
   - cut_length_raw = "0-6" (each bar is 6 inches long)
   - spacing = "24in" (bars are 24 inches apart)
   - Do NOT substitute the structure's total length as the bar length.
4. If there is NO @spacing in the description (e.g., "2 per vert, long."), set spacing=null.
   These bars are longitudinal — they run the length of the structure; their length IS the cut length shown.

⚠️ ANTI-PATTERN — confusing bar length with spacing:
WRONG: qty=36, size=#3, spacing="0-6" (puts length in spacing field), cut_length=67-3 (uses structure length)
CORRECT: qty=36, size=#3, spacing="24in", cut_length_raw="0-6" (6-inch transverse bar @24in apart)

⚠️ NEVER compute bar length from the total structure length when the bar schedule already shows an
explicit length for that bar. The stated length IS authoritative. Structure dimensions are used ONLY
when no bar-specific length is given.

=== RULE 35: REBAR VISIBLE ON PAGE — EXTRACT IT EVEN IF CROSS-REFERENCE EXISTS ===

Some drawings contain a plan view that says "NEW SLAB PER DETAIL X/SXX" or "SEE ARCH FOR EXACT
LOCATION AND DIMENSIONS" while ALSO showing a section/detail with rebar callouts on the same page.

⚠️ CRITICAL: If the actual rebar detail IS VISIBLE on this page (even in a small inset section),
EXTRACT THE REBAR FROM WHAT IS VISIBLE. Do NOT skip extraction just because a cross-reference
label points to another sheet.

How to handle this:
1. Use the plan view (or largest layout) dimensions for length × width.
2. Use the section/detail visible on this page for the rebar callouts (#N @X OC, T&B, etc.).
3. Set structure_ref = the label visible on this page (e.g., "CONCRETE BASE AND SLAB FOR EQUIPMENT").
4. In notes: "Dimensions from plan view; rebar from section detail on this sheet."
5. If no dimensions are visible on this page (purely a reference page), set needs_review=true.

WRONG — skipping because of cross-reference:
  "SEE DETAIL 5/S101" → no bars extracted, needs_review=true, rebar_callouts=[]

CORRECT — extracting from what's visible:
  Plan shows 24'-8" × 43'-1" slab. Section shows "#4 @10" EACH WAY TOP & BOT".
  → Extract: qty=null (grid), bar_size="#4", spacing="10in", location="top mat" + "bottom mat",
    using plan view dims for the structure.

=== RULE 36: EXPLICIT T&B COUNT — ALWAYS ONE CALLOUT PER RUN, NEVER RECOMPUTE ===

This rule reinforces and clarifies Rule 23 for drawings where the count and T&B appear in different formats.

When you see ANY of the following patterns (bars explicitly counted WITH a T&B qualifier):
  "60 #5 @12oc T&B"      ← 60 total for that run, both mats
  "60 #5 @12oc T & B"
  "60 #5 @12oc TOP & BOT"
  "60 #5 @12 T&B"
  "8 #5 @12oc T&B"
  "24 #5 @12oc T&B"

Rules:
1. Create ONE callout: bar_type="fixed_qty", quantity=N, location="double mat".
2. Do NOT split into top and bottom rows (that doubles the count).
3. Do NOT recompute quantity from spacing (the stated count is authoritative).
4. The T&B qualifier tells you BOTH mats are the same; it does NOT mean you double N.
5. If the drawing also shows a cut length alongside (e.g., "60 #5 @12oc T&B cut 11-6"), record cut_length_raw="11-6".

⚠️ If the drawing shows the callout on a BARLIST (pre-computed schedule), the count includes
   BOTH top AND bottom bars already — "60 T&B" means 30 top + 30 bottom = 60 total.
   Do NOT create 60 top + 60 bottom = 120. ONE callout with quantity=60.

WRONG:
  callout 1: qty=60, size=#5, location="top mat"    ← doubles the count
  callout 2: qty=60, size=#5, location="bottom mat" ← doubles the count

CORRECT:
  callout 1: qty=60, size=#5, location="double mat", bar_type="fixed_qty"  ← single row, total count

DIMENSION PARSING RULES:
- "8'-6\"" or "8ft 6in" → "8-6"
- "20'-10\"" → "20-10"
- "3'-7 1/2\"" → "3-8" (round up to nearest inch)
- "4'-1 3/4\"" → "4-2" (round up)

SPACING PARSING RULES:
- "@12oc" or "@12\" O.C." or "@12in" → "12in"
- "@18oc" → "18in"
- "@10oc" → "10in"
- "every 4ft" or "@3'-0\" O.C." → "3ft" or "4ft"

=== BOUNDING BOX (row_bbox) ===
For every rebar_callout, include a "row_bbox" field: [x, y, w, h] in PIXEL coordinates of this image,
identifying where in the image that callout text/annotation appears.
- x, y = top-left corner of the callout region (pixels from top-left of image)
- w, h = width and height of the region in pixels
- Err on the side of LARGER boxes — include the full callout group (bar mark bubble, leader line, annotation text, bar size, spacing, location label). A box that is 10-20% too large is far better than one that is too small to see.
- Minimum height: at least 30px (even for a single text line). Minimum width: at least 80px.
- If the callout spans multiple lines or includes a dimension table cell, expand the box to cover all of it.
- If you cannot locate the callout visually, use null
Example: "row_bbox": [110, 325, 700, 45]

=== EXAMPLE 15: Retaining Wall (Stem + Footing) ===

Drawing shows a cantilevered retaining wall section:
- Stem: 8'-0" tall, 12" thick, wall run = 40'-0"
- Footing: 6'-6" wide (2'-0" toe + 4'-6" heel), 18" deep
- Stem vertical bars (earth face): #5 @12oc
- Stem vertical bars (exposed face): #4 @12oc
- Stem horizontal bars (each face): #4 @18oc
- Footing bottom transverse: #5 @12oc
- Footing top transverse: #4 @12oc
- Footing longitudinal: #4 @18oc
- Stem-to-footing dowels: #5 @12oc (L-bars)

Extract:
{{
  "structures": [
    {{
      "structure_ref": "SECTION A-A",
      "structure_label": "Retaining Wall",
      "element_type": "retaining_wall",
      "dimensions": {{
        "length": "40-0",
        "width": "1-0",
        "thickness": "8-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "stem front face vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "earth side vertical bars, L-bar hooked into footing"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "stem back face vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "exposed face vertical bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "18in",
          "spacing_direction": "longitudinal",
          "location": "stem front face horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "horizontal bars earth side"
        }},
        {{
          "bar_size": "#4",
          "spacing": "18in",
          "spacing_direction": "longitudinal",
          "location": "stem back face horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "horizontal bars exposed side"
        }},
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "footing bottom transverse",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "footing bottom transverse, footing width 6-6, depth 1-6"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "footing top transverse",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "footing top transverse"
        }},
        {{
          "bar_size": "#4",
          "spacing": "18in",
          "spacing_direction": "longitudinal",
          "location": "footing bottom longitudinal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "longitudinal distribution bars in footing"
        }},
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "stem-to-footing dowels",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "L-bar dowels from stem into footing, development length per notes"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 16: Box Culvert Section ===

Drawing shows a single-cell box culvert section:
- Clear span: 8'-0" × 6'-0" (width × height)
- Wall thickness: 10", top/bottom slab: 10"
- Culvert run: 120'-0"
- Top slab inside: #5 @8oc transverse + #4 @12oc longitudinal
- Top slab outside: #4 @12oc transverse + #4 @12oc longitudinal
- Sidewall inside: #5 @8oc vertical + #4 @12oc horizontal
- Bottom slab inside: #5 @8oc transverse + #4 @12oc longitudinal

Extract:
{{
  "structures": [
    {{
      "structure_ref": "SECTION B-B",
      "structure_label": "Box Culvert 8x6",
      "element_type": "box_culvert",
      "dimensions": {{
        "length": "120-0",
        "width": "8-0",
        "thickness": "6-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "8in",
          "spacing_direction": "longitudinal",
          "location": "top slab inside transverse",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "top slab inside face, transverse bars spaced along culvert run, wall/slab 10in thick"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "top slab inside longitudinal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "top slab inside face, longitudinal bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "top slab outside transverse",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "top slab outside face"
        }},
        {{
          "bar_size": "#5",
          "spacing": "8in",
          "spacing_direction": "longitudinal",
          "location": "sidewall inside vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "sidewall inside face vertical bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "sidewall inside horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "sidewall inside face horizontal bars"
        }},
        {{
          "bar_size": "#5",
          "spacing": "8in",
          "spacing_direction": "longitudinal",
          "location": "bottom slab inside transverse",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "bottom slab inside face transverse bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "bottom slab inside longitudinal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "bottom slab inside face longitudinal"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 17: Grade Beam with Stirrup Zones ===

Drawing shows a grade beam section + elevation:
- Span: 24'-0", width: 18", depth: 30"
- Top: 3 #6 continuous
- Bottom: 4 #7 continuous
- Stirrups: #3 @6oc within 5ft of each support, #3 @12oc at midspan

Extract:
{{
  "structures": [
    {{
      "structure_ref": "GB-1",
      "structure_label": "Grade Beam GB-1",
      "element_type": "grade_beam",
      "dimensions": {{
        "length": "24-0",
        "width": "1-6",
        "thickness": "2-6",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#6",
          "quantity": 3,
          "spacing": null,
          "spacing_direction": "longitudinal",
          "location": "top longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "3 #6 continuous top bars"
        }},
        {{
          "bar_size": "#7",
          "quantity": 4,
          "spacing": null,
          "spacing_direction": "longitudinal",
          "location": "bottom longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "notes": "4 #7 continuous bottom bars"
        }},
        {{
          "bar_size": "#3",
          "spacing": "6in",
          "spacing_direction": "longitudinal",
          "location": "stirrup",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "#3 stirrups @6oc within first 5ft from each support"
        }},
        {{
          "bar_size": "#3",
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "stirrup",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "#3 stirrups @12oc at midspan zone"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 18: Headwall with Wingwalls ===

Drawing shows a headwall at a culvert outlet:
- Headwall: 8'-0" wide × 6'-0" tall × 12" thick
- Wingwalls: 6'-0" long × 4'-0" tall (tapered to 2'-0") × 10" thick
- Apron: 8'-0" × 4'-0" × 8" thick

Extract:
{{
  "structures": [
    {{
      "structure_ref": "Detail 3/S5",
      "structure_label": "Headwall",
      "element_type": "headwall",
      "dimensions": {{
        "length": "8-0",
        "width": "1-0",
        "thickness": "6-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#5",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "headwall vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "vertical bars each face"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "headwall horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "horizontal bars each face"
        }}
      ]
    }},
    {{
      "structure_ref": "Detail 3/S5",
      "structure_label": "Wingwall (typ. 2 each)",
      "element_type": "wingwall",
      "dimensions": {{
        "length": "6-0",
        "width": "0-10",
        "thickness": "4-0",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "wingwall vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "vertical bars, wall tapers from 4-0 to 2-0"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "longitudinal",
          "location": "wingwall horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "horizontal bars"
        }}
      ]
    }},
    {{
      "structure_ref": "Detail 3/S5",
      "structure_label": "Apron Slab",
      "element_type": "slab",
      "dimensions": {{
        "length": "8-0",
        "width": "4-0",
        "thickness": "0-8",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "apron slab",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "apron slab reinforcing"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 19: Drainage Inlet ===

Drawing shows a standard drainage inlet detail:
- Inside dims: 3'-0" × 3'-0" × 4'-6" deep
- Wall thickness: 8"
- Floor slab: 8" thick
- Walls: #4 @12oc vertical + #4 @12oc horizontal
- Floor: #4 @12oc each way

Extract:
{{
  "structures": [
    {{
      "structure_ref": "STD DI-1",
      "structure_label": "Drainage Inlet Type 1",
      "element_type": "drainage_inlet",
      "dimensions": {{
        "length": "3-0",
        "width": "3-0",
        "thickness": "4-6",
        "footing_extension": null
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "wall vertical",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "all 4 walls vertical bars, wall 8in thick"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "vertical",
          "location": "wall horizontal",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "all 4 walls horizontal bars"
        }},
        {{
          "bar_size": "#4",
          "spacing": "12in",
          "spacing_direction": "each way",
          "location": "floor slab",
          "bar_type": "grid",
          "bar_marks": [],
          "notes": "floor slab, 8in thick"
        }}
      ]
    }}
  ]
}}

=== EXAMPLE 20: Cal Trans Pipe Culvert Headwall Section (D89a type) ===

Drawing shows a standard typical section for a pipe culvert headwall:
- Summary table (top-right): "c BARS #5@12, d BARS #6@8, Conc CY/LF 0.41, Reinf LB/LF 47"
- Headwall: 8ft long × H=5-11 × T=10in × W=5-4 × C=1-4 × B=4-0 × F=1-0, 36in pipe
- Section figure callouts with leader lines (ALL must be extracted):
  * "9 #4 bottom mat bars @12oc"
  * "12 #6 D-bars top invert @8oc"
  * "14 #4 Foundation Horz"
  * "2 #6 Hoops mk 600"  (3-6 OD)
  * "8 #4 Pipe Opening Bars"
  * "12 #4 Vert @12oc"
  * "12 #5 C-bars Vert @9oc mk 500"  ← figure says @9oc; table says @12 — use figure value
  * "22 #4 Wall horz"
  * "3 #5 Top of wall"
  * "8 #4 Wall spreaders mk 401"
  * "8 #4 Standees mk 400"

WRONG approach:
- Read only the summary table → extract only 2 bar types (#5@12, #6@8) → miss 9 bar groups
- Use table spacing "@12" for C-bars when figure clearly says "@9oc" → wrong quantity

CORRECT extract:
{{
  "structures": [
    {{
      "structure_ref": "Headwall D89a Cal Trans Standard",
      "structure_label": "Headwall D89a - Typical Section",
      "element_type": "headwall",
      "caltrans_params": {{
        "plan_code": "D89A",
        "L_ft": 8,
        "l_in": 96,
        "D_in": 36,
        "H_in": 71,
        "ftg_w_in": 64,
        "ftg_thk_in": 12
      }},
      "dimensions": {{
        "length": "8-0",
        "pipe_diameter": "36in",
        "height": "5-11",
        "wall_thickness": "0-10",
        "footing_extension": "1-0"
      }},
      "rebar_callouts": [
        {{
          "bar_size": "#4",
          "quantity": 9,
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "footing bottom transverse",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "5-0",
          "evidence_text": "9 #4 bottom mat bars @12oc",
          "notes": "9 #4 bottom mat bars @12oc; qty=floor(96/12)+1=9"
        }},
        {{
          "bar_size": "#6",
          "quantity": 12,
          "spacing": "8in",
          "spacing_direction": "transverse",
          "location": "footing top invert",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "5-0",
          "evidence_text": "12 #6 D-bars top invert @8oc",
          "bend_chart_type": "0",
          "notes": "12 #6 D-bars top invert @8oc; qty from figure callout"
        }},
        {{
          "bar_size": "#4",
          "quantity": 14,
          "spacing": null,
          "location": "footing longitudinal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "14 #4 Foundation Horz",
          "bend_chart_type": "0",
          "notes": "14 #4 footing longitudinal bars"
        }},
        {{
          "bar_size": "#6",
          "quantity": 2,
          "spacing": null,
          "location": "pipe hoops",
          "bar_type": "fixed_qty",
          "bar_marks": ["600"],
          "shape_type": "circular_hoop",
          "hoop_od_in": 42,
          "lap_length_in": 36,
          "dim_a": "3-6",
          "dim_b": null,
          "evidence_text": "2 #6 Hoops mk 600, 3-6 OD",
          "bend_chart_type": "circular_hoop",
          "family_source": "section_callout",
          "table_family": null,
          "notes": "2 #6 circular hoops around 36in pipe, mk 600, OD=3-6 (42in); lap=48x0.75=36in; cut=pi*42+36=168in"
        }},
        {{
          "bar_size": "#4",
          "quantity": 8,
          "spacing": null,
          "location": "pipe opening bars",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "shape_type": "straight",
          "cut_length_raw": "5-0",
          "evidence_text": "8 #4 Pipe Opening Bars",
          "bend_chart_type": "0",
          "family_source": "section_callout",
          "table_family": null,
          "notes": "8 #4 bars framing the pipe opening in the headwall face — SEPARATE group from pipe hoops above"
        }},
        {{
          "bar_size": "#4",
          "quantity": 12,
          "spacing": "12in",
          "spacing_direction": "transverse",
          "location": "wall vertical",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "12 #4 Vert @12oc",
          "bend_chart_type": "0",
          "notes": "12 #4 wall vertical bars @12oc"
        }},
        {{
          "bar_size": "#5",
          "quantity": 12,
          "spacing": "9in",
          "spacing_direction": "transverse",
          "location": "wall vertical",
          "bar_type": "fixed_qty",
          "bar_marks": ["500"],
          "cut_length_raw": "6-8",
          "dim_b": "1-2",
          "dim_g": "1-2",
          "evidence_text": "12 #5 C-bars Vert @9oc mk 500",
          "bend_chart_type": "2",
          "needs_review": true,
          "needs_review_reason": "table shows c BARS @12 but figure callout says @9oc — used figure value",
          "notes": "12 #5 C-bars vertical, mk 500, figure @9oc; table shows @12 — figure takes precedence"
        }},
        {{
          "bar_size": "#4",
          "quantity": 22,
          "spacing": null,
          "location": "wall horizontal",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "22 #4 Wall horz",
          "bend_chart_type": "0",
          "notes": "22 #4 wall horizontal bars"
        }},
        {{
          "bar_size": "#5",
          "quantity": 3,
          "spacing": null,
          "location": "top of wall",
          "bar_type": "fixed_qty",
          "bar_marks": [],
          "cut_length_raw": "7-6",
          "evidence_text": "3 #5 Top of wall",
          "bend_chart_type": "0",
          "notes": "3 #5 bars along top of wall"
        }},
        {{
          "bar_size": "#4",
          "quantity": 8,
          "spacing": null,
          "location": "wall spreaders",
          "bar_type": "fixed_qty",
          "bar_marks": ["401"],
          "dim_a": "0-8.5",
          "evidence_text": "8 #4 Wall spreaders mk 401",
          "bend_chart_type": "2",
          "notes": "8 #4 wall spreaders (bent bars spanning wall thickness), mk 401"
        }},
        {{
          "bar_size": "#4",
          "quantity": 8,
          "spacing": null,
          "location": "standees",
          "bar_type": "fixed_qty",
          "bar_marks": ["400"],
          "dim_a": "0-5",
          "evidence_text": "8 #4 Standees mk 400",
          "bend_chart_type": "2",
          "notes": "8 #4 standees supporting bottom mat, mk 400"
        }}
      ]
    }}
  ]
}}

Respond with ONLY the JSON structure above.
"""
