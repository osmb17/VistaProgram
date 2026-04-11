# Headwall Extraction Strategy — Production Rebar Detailer Guide

**Version:** 1.0
**Date:** 2026-03-21
**Scope:** Pipe culvert headwall typical sections (Cal Trans D89a / similar parametric drawings)

---

## Section 1 — Improved Master Extraction Prompt

The following prompt replaces and supersedes the headwall-relevant portion of
`BAR_TAKEOFF_PROMPT` (Example 20 block) and the `LEGEND_ROW_PROMPT` guidance.
It is designed to be sent as the `system` turn in a two-pass extraction flow.

---

```
HEADWALL REBAR EXTRACTION — PRODUCTION DETAILER RULES
======================================================

You are acting as an experienced rebar detailer reading a structural
headwall drawing. Your output will feed directly into a fabrication
barlist. Errors cost money. Omissions delay construction. Hallucinations
are unacceptable.

──────────────────────────────────────────────────────────────────
PASS 1 — BUILD DIMENSION MAP (do this mentally before extracting bars)
──────────────────────────────────────────────────────────────────
1. Locate the parametric dimension table (usually top-right corner).
   Extract every named variable: H, H1, T, W, C, B, F, and pipe size.

2. Locate all annotated dimension lines on the section figure. These
   may override or supplement the table values.

3. Locate the bar family table (e.g. "c BARS #5@12", "d BARS #6@8").
   This table gives SIZE and SPACING FAMILY only — it does NOT give
   quantities. Do not use it to count bars.

4. Locate every section callout / leader-line annotation in the figure.
   These give the AUTHORITATIVE quantities, marks, and bar identities.

──────────────────────────────────────────────────────────────────
PASS 2 — EXTRACT BAR FAMILIES (use dimension map from Pass 1)
──────────────────────────────────────────────────────────────────

CRITICAL ANTI-DOUBLE-COUNT RULE:
  If a bar group appears in BOTH the bar family table AND as a section
  callout, extract it ONCE — from the section callout (section callout
  is authoritative for quantity; table is authoritative for size/spacing
  family only). When you detect this overlap, set:
    family_source: "section_callout"
    table_family: "<family letter>"
    conflict_flag: null   (no conflict — the section callout IS the family)

PRECEDENCE HIERARCHY (highest to lowest):
  1. Explicit section callout with quantity + mark  ("12 #5 C-bars mk 500")
  2. Explicit legend row with count but no mark     ("12 #4 Verts @12oc")
  3. Bar family table spacing used to derive qty    (only if no callout exists)
  4. Geometric derivation from dimensions           (fallback, flag review)

──────────────────────────────────────────────────────────────────
BAR FAMILY IDENTIFICATION RULES
──────────────────────────────────────────────────────────────────

Identify each bar group by its FUNCTION. The following groups are
DISTINCT and must never be merged:

1. FOOTING TRANSVERSE BARS (D-bars / top invert bars)
   - Run perpendicular to wall length across footing width
   - Cut from W dimension minus side clearances
   - Mark: typically mk600 or "d BARS"
   - Shape: straight (type 0)

2. FOOTING LONGITUDINAL BARS (bottom mat / foundation horz)
   - Run parallel to wall length along footing
   - Cut from wall length minus end clearances
   - May be double-mat; if so, quantity is per mat × 2 OR total as called out
   - Shape: straight (type 0)

3. WALL VERTICAL BARS (interior face verticals)
   - Run vertically through wall height
   - Height = H1 + F - cover deductions
   - These are the plain #4 verticals, NOT the C-bars

4. C-BARS / BENT VERTICALS (e.g. mk500)
   - These are a SEPARATE bar family from plain wall verticals
   - They are BENT bars (type 11 or similar — see drawing for shape)
   - They have named dimensions: O (overall height), D (straight leg),
     C (return leg at bottom), B (short return or hook leg)
   - Do NOT flatten them into plain straight bars
   - If the bar family table says "#5@12" and the section says "12 #5 C-bars
     mk500 @9oc", the section callout wins for QUANTITY and SPACING;
     table confirms SIZE (#5); flag the @9 vs @12 spacing conflict

5. WALL HORIZONTAL BARS
   - Separate group from verticals
   - Cut from wall length minus end clearances
   - Quantity from section callout only

6. TOP-OF-WALL BARS
   - Fixed count (e.g. "3 #5 Along Top of Wall")
   - Separate from wall horizontals even if same size
   - Location: "top of wall"

7. CIRCULAR HOOPS (pipe opening rings / mk600)
   - One hoop per face per pipe opening (2 total for single pipe)
   - Shape: CIRCULAR HOOP — do NOT treat as straight bar
   - Required fields: hoop_od_in, lap_length_in
   - OD = pipe OD + clearance offset (typically 6 in)
   - Lap = 48 × bar_diameter_in  (per standard development length)
   - Cut length = π × OD + lap_length_in
   - bend_chart_type: "circular_hoop"

8. PIPE OPENING BARS (X-bars)
   - These frame the pipe opening — they are NOT the hoops
   - Fixed quantity: typically 4 per face (8 total per pipe)
   - Shape: straight (type 0)
   - Length based on hoop OD + extension — check drawing annotation

9. WALL SPREADERS (mk401 or similar)
   - U-bar (type 2 bend) spanning wall thickness
   - Dimensions: A (leg height each side), G (leg height), B (web across wall)
   - B = T − (2 × cover) − (bar diameter allowance for interfering bars)
   - Do NOT confuse with standees

10. STANDEES (mk400 or similar)
    - Support bars for bottom mat, not primary structural bars
    - Different bend shape from spreaders (type 27 or similar)
    - Dimensions: D (height above bottom mat), B and F (leg spans),
      C and E (footing embedment each side)
    - Location: "footing standees" or "bottom mat standees"

──────────────────────────────────────────────────────────────────
PIPE OPENING REINFORCEMENT — DO NOT MERGE
──────────────────────────────────────────────────────────────────
Around each pipe opening there are THREE distinct bar groups.
Extract each separately with its own callout entry:

  Group A: CIRCULAR HOOPS — shape "circular_hoop", location "pipe hoops"
  Group B: PIPE OPENING BARS — shape "straight", location "pipe opening bars"
  Group C: Surrounding wall bars that continue past the pipe opening
           (these are already captured in wall vertical / wall horizontal groups)

If the drawing is ambiguous about whether X-bars are part of the hoop
count, emit BOTH groups and flag the conflict.

──────────────────────────────────────────────────────────────────
BENT BAR SHAPE EXTRACTION
──────────────────────────────────────────────────────────────────

For every bent bar (non-straight), you must extract NAMED DIMENSIONS,
not just a single cut_length string.

Minimum required for type 11 (C-bar / J-bar):
  dim_o:  overall height (O dimension)
  dim_d:  straight leg (D dimension)
  dim_c:  return at bottom before bend (C dimension)
  dim_b:  short leg or hook (B dimension)
  If any dimension is not visible, set it to null and flag review.

For type 2 (U-bar / spreader):
  dim_a:  leg height (each side)
  dim_g:  other leg if asymmetric
  dim_b:  web dimension (across wall thickness)

For type 27 (standee):
  dim_d:  height above mat
  dim_b:  one leg span
  dim_f:  other leg span
  dim_c:  footing embedment leg 1
  dim_e:  footing embedment leg 2

──────────────────────────────────────────────────────────────────
STIRRUPS vs. HOOPS vs. SPREADERS — DISAMBIGUATION
──────────────────────────────────────────────────────────────────

  stirrup:   open or closed tie around beam/column rebars;
             appears in beam or column sections; has 90° or 135° hooks
  hoop:      closed circular or rectangular ring; used around pipe
             openings, cage bars; no protruding hooks
  spreader:  U-bar through wall thickness; connects two curtains;
             not a closed ring; has free ends

A headwall does NOT have stirrups in the beam sense.
If you see a U-bar in a headwall section, it is a SPREADER, not a stirrup.
Use bend_chart_type "2" (not "stirrup_per_90") for spreaders.
Use bend_chart_type "circular_hoop" for pipe opening hoops.

──────────────────────────────────────────────────────────────────
HOOK GEOMETRY
──────────────────────────────────────────────────────────────────

If a bar has a hook:
  - 90° standard hook: hook_type "90_std", extension = 12 × db
  - 180° standard hook: hook_type "180_std", extension = 4 × db min
  - If hook dimension is annotated on drawing, use that value;
    otherwise compute from bar diameter

Record hooks on the bar row as:
  hook_left:  "90_std" | "180_std" | "none" | null
  hook_right: "90_std" | "180_std" | "none" | null
  hook_left_in:  extension in inches (or null if none)
  hook_right_in: extension in inches (or null if none)

──────────────────────────────────────────────────────────────────
CONFLICT DETECTION RULES
──────────────────────────────────────────────────────────────────

Report a conflict_flag whenever ANY of these is true:
  1. Table spacing differs from section callout spacing for the same family
  2. Pipe opening bar length appears in multiple places with different values
  3. Quantity is derivable from spacing AND also stated explicitly AND they disagree
  4. A mark appears on multiple visually distinct bar groups
  5. It is genuinely unclear whether X-bars and hoops are counted separately

conflict_flag format:
  {
    "type": "spacing_conflict" | "qty_conflict" | "length_conflict" | "mark_conflict" | "group_ambiguity",
    "source_a": "<what one source says>",
    "source_b": "<what the other source says>",
    "resolution": "<which source was used and why>",
    "confidence_after_resolution": 0.0-1.0
  }

Do NOT silently pick a value. Always surface conflicts explicitly.

──────────────────────────────────────────────────────────────────
QUANTITY DERIVATION LOGIC (show your work in notes field)
──────────────────────────────────────────────────────────────────

For spacing-derived quantities:
  qty = floor(dimension_in / spacing_in) + 1  (inclusive both ends)
  or
  qty = ceil(dimension_in / spacing_in)        (if drawing uses this convention)
  ALWAYS record which formula and which dimension you used in the notes field.

For fixed-count callouts:
  Use the stated count exactly. Do not re-derive from spacing.
  If the stated count and the spacing-derived count disagree, flag conflict.

──────────────────────────────────────────────────────────────────
OUTPUT SCHEMA RULES
──────────────────────────────────────────────────────────────────

Every bar callout entry must include:
  - bar_size (e.g. "#5") — required
  - quantity (integer) — required; null only if truly impossible to determine
  - shape_type: "straight" | "bent_type_2" | "bent_type_11" | "bent_type_27" |
                "circular_hoop" | "rectangular_hoop" | "l_bar" | "u_bar" | "unknown"
  - bar_marks: list of mark strings (e.g. ["500"]) — empty list if none
  - family_source: "section_callout" | "table_family" | "legend_row" | "computed"
  - table_family: family letter if bar traces to a table row (e.g. "c", "d") else null
  - conflict_flag: conflict object or null
  - confidence: 0.0–1.0
  - evidence_text: the verbatim drawing text that proves this row

Never invent a value. Use null and flag review rather than guess.
```

---

## Section 2 — Failure Analysis of Current Approach

### 2.1 Root Cause Map

The failures you've described cluster into five root-cause categories.
Here is the specific code path or prompt path responsible for each.

---

**Failure: Double counting — table data + section callout counted as separate bar groups**

Root cause: `BAR_TAKEOFF_PROMPT` (Example 20 block) shows the correct
answer but the precedence rule is buried in a single example footnote
("figure callout says @9oc — used figure value"). The prompt does NOT
give an explicit ANTI-DOUBLE-COUNT RULE that generalises across all
table-vs-section overlaps.

When the model sees a summary table that says `c BARS #5@12` and a
section callout that says `12 #5 C-bars mk500`, it often returns TWO
separate callout entries — one derived from the table (quantity from
spacing math) and one from the section callout (explicit count). The
`_merge_recovered_legend_rows` function only deduplicates when the
`_build_legend_merge_key` matches, but that key is typically
(bar_size + location). If the table-derived entry has location "wall
vertical" and the section callout has location "c-bars wall vertical",
the keys differ and both survive into the barlist.

Fix required: Add an explicit ANTI-DOUBLE-COUNT section to the prompt
(see Section 1 above). Add a `family_source` + `table_family` field pair
to the extraction schema so that downstream code can drop table-derived
rows when an authoritative section callout for the same family already exists.

---

**Failure: Hoops — OD and lap not preserved; classified as straight bars**

Root cause: The `rebar_calculator.py` has `compute_hoop_cut_length()` which
correctly handles circular hoops. However, the trigger is keyword-based:
```python
is_round = any(tok in notes_lower or tok in loc_lower
               for tok in ['round', 'circular', 'spiral'])
```
This means the hoop computation only fires if the word "circular" or
"round" appears in the `notes` or `location` text of the extracted callout.
A model that writes `location: "pipe hoops"` and `notes: "2 #6 hoops around
36in pipe"` may not produce the `shape_type: "circular_hoop"` first-class
field that would guarantee the correct cut-length path is taken.

Additionally, the extraction schema does not require `hoop_od_in` and
`lap_length_in` as explicit numeric fields. The model typically puts the
OD in `dim_a` or in a free-text notes string, which the calculator must
then re-parse. That re-parse is fragile.

Fix required: Add `shape_type: "circular_hoop"` as a first-class extraction
output field. Add `hoop_od_in` and `lap_length_in` as required numeric fields
whenever `shape_type == "circular_hoop"`. Update `rebar_calculator.py` to
branch on `shape_type` directly rather than keyword-scanning notes.

---

**Failure: Bent bar shapes (mk500 C-bars) — full shape dimensions not extracted**

Root cause: The extraction schema uses `dim_a`, `dim_b`, `dim_g` for bent
bars, but a type-11 C-bar (the mk500 family) requires four named dimensions:
O (overall height), D (straight leg), C (return), B (short leg/hook).
The current schema has no `dim_c`, `dim_d`, or `dim_o` slots. The model
either drops the extra dimensions into a generic `notes` string or maps
them incorrectly to dim_a/dim_b.

The prompt's example output for mk500 (Example 20) only populates:
  `"dim_b": "1-2", "dim_g": "1-2"` — losing O and D entirely.

Fix required: Expand the bent-bar dimension schema to `dim_a` through `dim_g`
plus `dim_o` for overall length. Provide a per-shape-type field requirement
table in the prompt so the model knows which dimensions are mandatory for
which shape type.

---

**Failure: Pipe opening reinforcement — hoops and X-bars merged**

Root cause: The prompt does not explicitly warn that hoops, pipe-opening
bars, and surrounding wall bars are THREE distinct groups. Without that
instruction, the model tends to group them by proximity on the drawing
rather than by function. The result is either (a) the X-bars are counted
inside the hoop total, (b) the hoops are treated as a subset of wall
vertical bars, or (c) both groups are emitted but labeled identically
causing downstream deduplication to drop one.

Fix required: Explicit "PIPE OPENING REINFORCEMENT — DO NOT MERGE" section
in the prompt (see Section 1). Enforce `location` values from a controlled
vocabulary so "pipe hoops" and "pipe opening bars" are distinct tokens.

---

**Failure: Spreaders vs. standees confused; wrong bend type applied**

Root cause: Both spreaders (mk401) and standees (mk400) are bent bars
in the footing/wall region. Without explicit shape type guidance, the
model often assigns `bend_chart_type: "2"` to both, or assigns `"stirrup_per_90"`
to spreaders because the word "U-bar" pattern triggers the stirrup branch
in `_infer_bend_chart_type()`:
```python
if "stirrup" in text:
    return "stirrup_per_90"
```
A U-bar spreader is NOT a stirrup. The deduction math diverges significantly:
stirrup_per_90 applies 4 × the 90° deduction (for a closed rectangular
hoop path), while a U-bar (type 2) applies only 2 × the deduction.

Fix required: Add `shape_type: "u_bar"` as an explicit output option.
Update `_infer_bend_chart_type()` to use shape_type first; fall back to
text keywords only when shape_type is absent. Add standee shape dimensions
(dim_d, dim_b, dim_f, dim_c, dim_e) to the extraction schema.

---

**Failure: Legend row recovery gate — doesn't fire for all headwall pages**

Root cause: `_is_legend_row_candidate()` gates the legend row recovery
pass behind a check that requires the page to look like it has a legend.
For headwall drawings where the callouts are part of the main section
figure (not a separate legend block), this gate may return False, causing
the recovery pass to be skipped entirely. When that happens, the system
falls back to the main BAR_TAKEOFF_PROMPT result, which may have missed
the explicit counted callouts in favour of spacing-derived quantities.

Fix required: For headwall element types, unconditionally run the legend
row pass regardless of the gate decision. Add `element_type: "headwall"`
as a condition that forces legend row recovery.

---

### 2.2 Summary Table

| Failure Mode | Root Cause Layer | Severity | Fix Layer |
|---|---|---|---|
| Table + section double count | Prompt precedence rule absent | High | Prompt |
| Hoops: OD/lap lost | Schema missing shape_type + hoop_od_in | High | Schema + Calculator |
| Bent bars: dimensions partial | Schema lacks dim_c/dim_d/dim_o | High | Schema + Prompt |
| Pipe opening groups merged | Prompt missing separation rule | High | Prompt |
| Spreader ≠ standee | bend_chart_type inference wrong | Medium | Calculator |
| Legend gate skips headwall | Gate logic too narrow | Medium | Pipeline |
| Stirrup vs U-bar wrong deduction | Keyword trigger fires on U-bar | Medium | Calculator |
| Hook dimensions dropped | Schema doesn't enforce hook_left_in | Low | Schema |

---

## Section 3 — Recommended Extraction Pipeline

The existing pipeline's core structure is sound. The changes below are
targeted patches, not a rewrite.

---

### Step 1 — Render and OCR (existing, no change)

Render the PDF page to PNG at ≥150 dpi. Run OCR if auto-OCR threshold
triggers (< 40 vector words or gain ratio ≥ 1.5). This step is working.

---

### Step 2 — Page Map (Pass 1, existing, minor additions needed)

Add to PAGE_MAP_PROMPT: detect and explicitly report:
- presence of parametric dimension table (list variable names found)
- presence of bar family table (list family letters found)
- presence of pipe openings (count and size)
- whether callouts in the figure appear to be counted or spacing-only

The page map should return a `headwall_metadata` block:
```json
{
  "headwall_metadata": {
    "has_dimension_table": true,
    "dimension_vars": ["H", "H1", "T", "W", "C", "B", "F"],
    "has_bar_family_table": true,
    "bar_families": [{"letter": "c", "size": "#5", "spacing": "12in"},
                     {"letter": "d", "size": "#6", "spacing": "8in"}],
    "pipe_count": 1,
    "pipe_size_in": 36,
    "callout_style": "counted"
  }
}
```

---

### Step 3 — Dimension Extraction (new dedicated step)

Before any rebar extraction, run a targeted dimension extraction call:
- Input: page image + list of expected dimension variables from page map
- Output: `governing_dims` object with all variables resolved to inches
- Validate: H1 = H + 12in (drawing note), flag if it does not hold
- Validate: pipe opening hoops OD = pipe_size_in + 6in clearance
- This object is injected into the extraction prompt context

This step is currently implicit — it happens inside the main extraction call,
which means dimension errors and rebar extraction errors are entangled.
Separating them makes each step easier to debug.

---

### Step 4 — Bar Family Table Parse (new deterministic step)

Parse the bar family table as structured data:
```python
bar_families = {
  "c": {"size": "#5", "spacing_in": 12},
  "d": {"size": "#6", "spacing_in":  8},
}
```
This is a deterministic extraction, not a vision call. Use OCR text or
the page map result. This data is injected into the extraction prompt
as `known_bar_families` so the model does not re-derive what the table says.

---

### Step 5 — Section Callout Extraction (Pass 2, enhanced)

Send the drawing image to the model with:
- Governing dimensions (from Step 3)
- Bar family table (from Step 4)
- The improved master prompt (Section 1 of this document)
- Explicit instruction: "For each callout, identify its family_source.
  If it matches a bar family table entry, set table_family to that
  family letter and family_source to 'section_callout'."

The model should return one entry per distinct bar group, with no table-derived
entries that duplicate section callouts.

---

### Step 6 — Legend Row Pass (existing, gate change needed)

Run LEGEND_ROW_PROMPT pass unconditionally for element_type "headwall".
This pass should be the PRIMARY source for counted callouts on headwall pages.
Treat its results as higher-authority than the Pass 2 extraction when the
legend pass returns a fixed-count entry for the same bar group.

Merge logic: if legend_row says "12 #5 mk500" and Pass 2 says "12 #5 mk500
@9oc", merge to the legend_row entry, add spacing from Pass 2, no conflict.
If counts differ, flag conflict and keep legend_row count as primary.

---

### Step 7 — Deduplication by Family Source

After merge, apply dedup pass:
- For every callout with `table_family` set AND a corresponding callout
  without `table_family` for the same (size, mark, location) group,
  drop the table-derived entry.
- Log all drops with reason "deduped_table_family_vs_section_callout".

This is a deterministic post-processing step, not a model decision.

---

### Step 8 — Cut Length Computation (existing calculator, extensions needed)

Route each callout to the correct calculator branch based on `shape_type`:

```
shape_type == "straight"              → existing straight bar path
shape_type == "circular_hoop"         → compute_hoop_cut_length(OD, lap_in, bar_size)
shape_type == "rectangular_hoop"      → 2*(A+B) + lap_in, apply stirrup_per_90 deductions
shape_type == "bent_type_2"  (U-bar)  → dim_b + 2*dim_a, apply type-2 bend deductions
shape_type == "bent_type_11" (C-bar)  → dim_o + dim_c + dim_b - type-11 deductions
shape_type == "bent_type_27" (standee)→ dim_b + dim_f + dim_c + dim_e + dim_d, deductions
shape_type == "l_bar"                 → straight + one 90° hook
```

The calculator must branch on `shape_type` first, before any text keyword
fallback. Keyword fallback should only fire when `shape_type` is null or
"unknown".

---

### Step 9 — Quantity Reconciliation (new explicit step)

For each callout where quantity was extracted:
1. If `family_source == "section_callout"` and `spacing` is present, compute
   the spacing-derived qty using the governing dimension and compare.
2. If they match within ±1, use the section callout qty (no conflict).
3. If they differ by more than 1, emit conflict_flag with type "qty_conflict".
4. Never silently average the two values.

---

### Step 10 — Structured JSON Emit

Emit the final structured JSON per bar group (schema in Section 4).
Then emit a flat `barlist.csv`-compatible form for downstream consumers.
Always include `evidence_text`, `family_source`, `conflict_flag` in the
JSON — these are stripped for CSV but must survive in the audit trail.

---

### Step 11 — Conflict Report

Collect all conflict_flag objects across all bar groups and emit a
`conflicts.json` file alongside the barlist. Any conflict with
`confidence_after_resolution < 0.80` must set `needs_review: true`
on the bar row.

---

## Section 4 — Improved Structured JSON Schema + Headwall Example

### 4.1 Schema Definition

```json
{
  "$schema": "http://json-schema.org/draft-07/schema",
  "title": "HeadwallBarlistExtraction",
  "type": "object",
  "properties": {
    "structure_metadata": {
      "type": "object",
      "properties": {
        "drawing_ref":       {"type": ["string","null"]},
        "structure_type":    {"type": "string", "enum": ["headwall","wingwall","apron","footing","unknown"]},
        "structure_label":   {"type": "string"},
        "wall_length_in":    {"type": ["number","null"]},
        "pipe_count":        {"type": ["integer","null"]},
        "pipe_size_in":      {"type": ["number","null"]},
        "evidence_text":     {"type": "string"}
      }
    },
    "governing_dims": {
      "type": "object",
      "description": "All named dimension variables resolved to inches",
      "additionalProperties": {"type": ["number","null"]}
    },
    "bar_families": {
      "type": "array",
      "description": "Entries from the parametric bar family table only",
      "items": {
        "type": "object",
        "properties": {
          "family_letter": {"type": "string"},
          "bar_size":      {"type": "string"},
          "spacing_in":    {"type": ["number","null"]}
        }
      }
    },
    "bar_groups": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["bar_size","quantity","shape_type","family_source","evidence_text","confidence"],
        "properties": {
          "bar_mark":         {"type": ["string","null"], "description": "e.g. '500', '600', '401', '400'"},
          "bar_size":         {"type": "string",          "description": "e.g. '#5'"},
          "quantity":         {"type": ["integer","null"]},
          "spacing_in":       {"type": ["number","null"]},
          "spacing_dir":      {"type": ["string","null"],  "enum": ["transverse","longitudinal","vertical","horizontal","each_way",null]},
          "location":         {"type": "string",           "description": "controlled vocab token"},
          "shape_type": {
            "type": "string",
            "enum": ["straight","l_bar","u_bar","bent_type_2","bent_type_11","bent_type_27",
                     "circular_hoop","rectangular_hoop","unknown"]
          },
          "bend_chart_type":  {"type": ["string","null"]},
          "shape_dims": {
            "type": "object",
            "description": "Named dimension set; only populate dims relevant to this shape_type",
            "properties": {
              "dim_a":   {"type": ["number","null"], "description": "inches"},
              "dim_b":   {"type": ["number","null"]},
              "dim_c":   {"type": ["number","null"]},
              "dim_d":   {"type": ["number","null"]},
              "dim_e":   {"type": ["number","null"]},
              "dim_f":   {"type": ["number","null"]},
              "dim_g":   {"type": ["number","null"]},
              "dim_o":   {"type": ["number","null"], "description": "overall length for type-11 C-bar"}
            }
          },
          "hoop_od_in":       {"type": ["number","null"], "description": "Required when shape_type=circular_hoop"},
          "lap_length_in":    {"type": ["number","null"], "description": "Required when shape_type=circular_hoop or rectangular_hoop"},
          "cut_length_raw_in":{"type": ["number","null"]},
          "cut_length_str":   {"type": ["string","null"], "description": "e.g. '7-6'"},
          "hook_left":        {"type": ["string","null"],  "enum": ["90_std","180_std","none",null]},
          "hook_right":       {"type": ["string","null"],  "enum": ["90_std","180_std","none",null]},
          "hook_left_in":     {"type": ["number","null"]},
          "hook_right_in":    {"type": ["number","null"]},
          "family_source": {
            "type": "string",
            "enum": ["section_callout","table_family","legend_row","computed"]
          },
          "table_family":     {"type": ["string","null"], "description": "e.g. 'c' or 'd'"},
          "conflict_flag":    {"type": ["object","null"]},
          "confidence":       {"type": "number", "minimum": 0.0, "maximum": 1.0},
          "needs_review":     {"type": "boolean"},
          "needs_review_reason": {"type": ["string","null"]},
          "evidence_text":    {"type": "string"}
        }
      }
    },
    "warnings": {
      "type": "array",
      "items": {"type": "string"},
      "description": "Unresolved ambiguities, missing callouts, dimension sanity failures"
    }
  }
}
```

---

### 4.2 Headwall Example — Populated JSON

Governing dimensions (from drawing example in your notes):
- H = 71 in, H1 = 83 in, T = 10 in, W = 64 in, C = 16 in,
  B = 48 in, F = 12 in, Wall length = 96 in (8 ft)
- Pipe = 36 in, Hoop OD = 42 in (36 + 6), #6 bar diameter = 0.75 in,
  Lap = 48 × 0.75 = 36 in

```json
{
  "structure_metadata": {
    "drawing_ref": "Headwall D89a - Typical Section",
    "structure_type": "headwall",
    "structure_label": "Pipe Culvert Headwall 36in Pipe",
    "wall_length_in": 96,
    "pipe_count": 1,
    "pipe_size_in": 36,
    "evidence_text": "PIPE CULVERT HEADWALL TYPICAL SECTION 36\" PIPE 8'-0\" LONG"
  },

  "governing_dims": {
    "H_in":   71,
    "H1_in":  83,
    "T_in":   10,
    "W_in":   64,
    "C_in":   16,
    "B_in":   48,
    "F_in":   12,
    "L_in":   96
  },

  "bar_families": [
    {"family_letter": "c", "bar_size": "#5", "spacing_in": 12},
    {"family_letter": "d", "bar_size": "#6", "spacing_in":  8}
  ],

  "bar_groups": [

    {
      "bar_mark": null,
      "bar_size": "#4",
      "quantity": 9,
      "spacing_in": 12,
      "spacing_dir": "transverse",
      "location": "footing_bottom_transverse",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 60,
      "cut_length_str": "5-0",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.95,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "9 #4 bottom mat bars @12oc"
    },

    {
      "bar_mark": "600",
      "bar_size": "#6",
      "quantity": 12,
      "spacing_in": 8,
      "spacing_dir": "transverse",
      "location": "footing_top_invert",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 60,
      "cut_length_str": "5-0",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": "d",
      "conflict_flag": null,
      "confidence": 0.95,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "12 #6 D-bars top invert @8oc"
    },

    {
      "bar_mark": null,
      "bar_size": "#4",
      "quantity": 14,
      "spacing_in": null,
      "spacing_dir": "longitudinal",
      "location": "footing_longitudinal",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 90,
      "cut_length_str": "7-6",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.92,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "14 #4 Foundation Horz"
    },

    {
      "bar_mark": "600",
      "bar_size": "#6",
      "quantity": 2,
      "spacing_in": null,
      "spacing_dir": null,
      "location": "pipe_hoops",
      "shape_type": "circular_hoop",
      "bend_chart_type": "circular_hoop",
      "shape_dims": {
        "dim_a": 42,
        "dim_b": null,
        "dim_c": null,
        "dim_d": null,
        "dim_e": null,
        "dim_f": null,
        "dim_g": null,
        "dim_o": null
      },
      "hoop_od_in": 42,
      "lap_length_in": 36,
      "cut_length_raw_in": null,
      "cut_length_str": null,
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.93,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "2 #6 Hoops mk 600, 3-6 OD",
      "_note": "cut_length = pi*42 + 36 = 168 in computed in calculator; mark 600 shared with D-bars — detailer should verify mark assignment is intentional on this drawing"
    },

    {
      "bar_mark": null,
      "bar_size": "#4",
      "quantity": 8,
      "spacing_in": null,
      "spacing_dir": null,
      "location": "pipe_opening_bars",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": null,
      "cut_length_str": null,
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": {
        "type": "length_conflict",
        "source_a": "manual notes say 5-0",
        "source_b": "some drawings show 5-6 for this bar",
        "resolution": "null — cut length not set; awaiting drawing PDF verification",
        "confidence_after_resolution": 0.0
      },
      "confidence": 0.70,
      "needs_review": true,
      "needs_review_reason": "missing_or_bad_cut_length — two sources disagree on 5-0 vs 5-6; verify on drawing",
      "evidence_text": "8 #4 Pipe Opening Bars"
    },

    {
      "bar_mark": null,
      "bar_size": "#4",
      "quantity": 12,
      "spacing_in": 12,
      "spacing_dir": "vertical",
      "location": "wall_vertical",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 90,
      "cut_length_str": "7-6",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.92,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "12 #4 Vert @12oc"
    },

    {
      "bar_mark": "500",
      "bar_size": "#5",
      "quantity": 12,
      "spacing_in": 9,
      "spacing_dir": "vertical",
      "location": "wall_vertical_bent",
      "shape_type": "bent_type_11",
      "bend_chart_type": "11",
      "shape_dims": {
        "dim_o": 90,
        "dim_d": 80,
        "dim_c": 14,
        "dim_b": 13,
        "dim_a": null,
        "dim_e": null,
        "dim_f": null,
        "dim_g": null
      },
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": null,
      "cut_length_str": null,
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": "c",
      "conflict_flag": {
        "type": "spacing_conflict",
        "source_a": "bar family table: c BARS #5@12",
        "source_b": "section callout: 12 #5 C-bars mk500 @9oc",
        "resolution": "section callout used for spacing and quantity; table confirms #5 size",
        "confidence_after_resolution": 0.88
      },
      "confidence": 0.88,
      "needs_review": true,
      "needs_review_reason": "spacing_conflict — table says @12, figure says @9oc; used figure value",
      "evidence_text": "12 #5 C-bars Vert @9oc mk 500"
    },

    {
      "bar_mark": null,
      "bar_size": "#4",
      "quantity": 22,
      "spacing_in": null,
      "spacing_dir": "horizontal",
      "location": "wall_horizontal",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 92,
      "cut_length_str": "7-8",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.92,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "22 #4 Wall horz"
    },

    {
      "bar_mark": null,
      "bar_size": "#5",
      "quantity": 3,
      "spacing_in": null,
      "spacing_dir": null,
      "location": "top_of_wall",
      "shape_type": "straight",
      "bend_chart_type": "0",
      "shape_dims": {},
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": 92,
      "cut_length_str": "7-8",
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.95,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "3 #5 Top of wall"
    },

    {
      "bar_mark": "401",
      "bar_size": "#4",
      "quantity": 8,
      "spacing_in": null,
      "spacing_dir": null,
      "location": "wall_spreaders",
      "shape_type": "bent_type_2",
      "bend_chart_type": "2",
      "shape_dims": {
        "dim_a": 6,
        "dim_g": 6,
        "dim_b": 4.5,
        "dim_c": null,
        "dim_d": null,
        "dim_e": null,
        "dim_f": null,
        "dim_o": null
      },
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": null,
      "cut_length_str": null,
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.88,
      "needs_review": false,
      "needs_review_reason": null,
      "evidence_text": "8 #4 Wall spreaders mk 401",
      "_note": "dim_b (web) = T - 2*cover - bar_dia_allowance = 10 - 4 - 1.5 = 4.5in approx; verify exact cover on drawing"
    },

    {
      "bar_mark": "400",
      "bar_size": "#4",
      "quantity": 8,
      "spacing_in": null,
      "spacing_dir": null,
      "location": "footing_standees",
      "shape_type": "bent_type_27",
      "bend_chart_type": "27",
      "shape_dims": {
        "dim_d": 5,
        "dim_b": 18,
        "dim_f": 18,
        "dim_c": null,
        "dim_e": null,
        "dim_a": null,
        "dim_g": null,
        "dim_o": null
      },
      "hoop_od_in": null,
      "lap_length_in": null,
      "cut_length_raw_in": null,
      "cut_length_str": null,
      "hook_left": "none",
      "hook_right": "none",
      "family_source": "section_callout",
      "table_family": null,
      "conflict_flag": null,
      "confidence": 0.85,
      "needs_review": true,
      "needs_review_reason": "dim_c and dim_e (footing embedment legs) not resolved — requires footing depth from governing dims",
      "evidence_text": "8 #4 Standees mk 400"
    }

  ],

  "warnings": [
    "Pipe opening bar cut length conflict: manual notes say 5-0, alternate source shows 5-6. Do not emit cut length until drawing PDF is verified.",
    "Hoop mark '600' is also used on D-bars (footing top invert). Verify on drawing whether mk600 is truly shared across both groups or is a drafting error.",
    "C-bar (mk500) type-11 shape dimensions dim_o, dim_d, dim_c, dim_b were derived from manual notes, not from direct drawing read. Verify on PDF.",
    "Standee dim_c and dim_e cannot be computed without confirmed footing depth (F dimension = 12in from table). Calculator should apply F - cover - bar_dia for each leg."
  ]
}
```

---

## Appendix — Location Token Vocabulary

Use these exact strings in the `location` field (controlled vocabulary).
Do not invent free-form location strings.

| Token | Meaning |
|---|---|
| `footing_bottom_transverse` | Bottom mat bars running across footing width |
| `footing_top_invert` | Top footing bars (D-bars) at pipe invert level |
| `footing_longitudinal` | Foundation bars running along wall length |
| `footing_standees` | Standee bars in footing supporting bottom mat |
| `wall_vertical` | Plain vertical bars in wall face(s) |
| `wall_vertical_bent` | Bent vertical bars (C-bars, J-bars) in wall |
| `wall_horizontal` | Horizontal bars in wall face(s) |
| `top_of_wall` | Fixed-count bars along the top edge of wall |
| `pipe_hoops` | Circular hoops around pipe opening |
| `pipe_opening_bars` | Straight X-bars framing pipe opening |
| `wall_spreaders` | U-bar spreaders through wall thickness |

---

## Appendix — Bend Chart Type Reference

| shape_type | bend_chart_type | Calculator branch |
|---|---|---|
| straight | "0" | straight_bar_length() |
| l_bar (90° hook one end) | "1" | straight + one hook deduction |
| bent_type_2 (U-bar/spreader) | "2" | 2 × leg + web + 2× type-2 deductions |
| bent_type_11 (C-bar) | "11" | O + C + B - type-11 deductions |
| bent_type_27 (standee) | "27" | D + B + F + C + E - 4× bend deductions |
| circular_hoop | "circular_hoop" | π × OD + lap_in |
| rectangular_hoop | "stirrup_per_90" | 2(A+B) + lap_in - 4× stirrup_per_90 deductions |

---

*End of document. Next step: apply the improved master prompt to the headwall PDF once it is uploaded and cross-check the JSON output against the expected bar list.*
