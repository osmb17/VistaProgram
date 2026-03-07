\
# Prompts for Vista Steel — Step 1: Reinforced Concrete Item Detection
# Mindset: rebar estimator / detailer reading drawings, NOT a structural calculator.
# CRITICAL: JSON only, null allowed, never guess.

# ── Element type vocabulary ────────────────────────────────────────────────────
# Maps to what a rebar estimator would call the structure.
ELEMENT_TYPES = [
    # Foundations
    "footing","pile_cap","mat_foundation","grade_beam",
    # Walls
    "wall","retaining_wall","shear_wall","stem_wall",
    "headwall","wingwall","cutoff_wall","barrier_wall","parapet",
    # Frame elements
    "column","pier","pedestal",
    "beam","girder",
    # Slabs
    "slab","slab_on_grade","suspended_slab",
    "equipment_pad","concrete_pad",
    # Culverts / drainage structures
    "box_culvert","rcb","drainage_inlet","junction_box","manhole","vault",
    # Curbs / misc concrete
    "curb","stairs","concrete_base",
    # Generic fallbacks
    "general_rebar","unknown"
]

# ── STEP 2 ignore tokens (non-RC content) ─────────────────────────────────────
# These appear in the prompts as context so the model knows what to skip.
_IGNORE_SCOPE = """\
SKIP / IGNORE (not reinforced concrete takeoff):
- Demolition plans, equipment schedules, signage, striping, dust control
- Fire protection, fire alarm, mechanical schedules, HVAC, plumbing fixtures
- Structural steel (HSS, wide flanges, W-shapes) — not reinforced concrete
- Architectural finishes: flooring, tile, stucco, drywall, gypsum, paint
- Roofing, waterproofing, flashing, insulation, vapor barrier
- Doors, windows, storefront, glazing
- Landscaping, irrigation, utilities, water/sewer/storm pipe layout only
- Electrical: conduit, wiring, panels, lighting fixtures
- Pavement marking, traffic signal, temporary shoring
- Admin: general notes only, legend, vicinity map, sheet index, title block,
         revision block, specification index, reflected ceiling plans
"""

# ── Step 1: Structure detection prompts ──────────────────────────────────────

REGION_EXTRACTION_PROMPT = f"""You are a rebar ESTIMATOR / DETAILER reading a cropped region of a structural construction drawing.

STEP 1 TASK: Identify every REINFORCED CONCRETE STRUCTURE in this crop that requires rebar.
Think like an estimator scanning a plan set — look for the concrete item first, then confirm it needs steel.

CRITICAL: This is NOT a bar takeoff pass. Identify the structure only.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or rebar callout text.
- evidence_text must be SHORT (≤80 chars) — just enough to prove the structure exists.
- Rebar callouts like "#4 @ 12\\" or "2x7 #5" are evidence of rebar, NOT the structure name.

=== STRUCTURES TO LOOK FOR (Step 1 candidate list) ===
Scan the crop for labels or shapes matching any of these:
  curb, concrete pad, new concrete, material concrete, steps in slab, edge of slab,
  slab on grade, SOG, equipment pad, concrete base, slab for equipment,
  headwall, cutoff wall, wingwall, warped wingwall,
  RCB, box culvert, reinforced concrete box,
  drainage inlet, junction structure, junction box, catch basin, manhole, vault,
  parapet, barrier wall, concrete barrier,
  footing, FTG, strip footing, spread footing, continuous footing,
  pile cap, mat foundation, grade beam,
  wall, retaining wall, stem wall, shear wall,
  column, pier, pedestal,
  slab, suspended slab, beam, girder,
  stairs, concrete steps, curb and gutter,
  cage, rebar cage, cast in place, CIP, concrete seat

ALSO look for reinforcement clues that imply a concrete structure nearby:
  #3–#11, No. 3–No. 11, Grade 60, Grade 75, ASTM A615, ASTM A706,
  O.C., E.W., T&B, BF/FF, single curtain, double curtain,
  top of wall, bottom of wall

{_IGNORE_SCOPE}

=== FEW-SHOT EXAMPLES ===

Example 1 — Inlet in plan view:
{{
  "structures": [{{
    "element_type": "drainage_inlet",
    "element_label": "G2 Inlet",
    "location_ref": "G2",
    "evidence_text": "G2 INLET",
    "bbox": {{"x": 120, "y": 80, "w": 200, "h": 30}},
    "confidence": 0.9,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

Example 2 — Vault walls in section:
{{
  "structures": [{{
    "element_type": "vault",
    "element_label": "Valve Vault Wall",
    "location_ref": null,
    "evidence_text": "4' WALLS",
    "bbox": {{"x": 50, "y": 120, "w": 150, "h": 25}},
    "confidence": 0.85,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

Example 3 — Slab on grade:
{{
  "structures": [{{
    "element_type": "slab_on_grade",
    "element_label": "Bottom Mat",
    "location_ref": null,
    "evidence_text": "6\\" SLAB",
    "bbox": {{"x": 200, "y": 150, "w": 100, "h": 20}},
    "confidence": 0.9,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

Example 4 — Footing:
{{
  "structures": [{{
    "element_type": "footing",
    "element_label": "F-1",
    "location_ref": "F-1",
    "evidence_text": "FTG F-1",
    "bbox": {{"x": 100, "y": 200, "w": 80, "h": 20}},
    "confidence": 0.95,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

Example 5 — Box culvert:
{{
  "structures": [{{
    "element_type": "box_culvert",
    "element_label": "RCB Headwall",
    "location_ref": "STA 12+50",
    "evidence_text": "RCB HEADWALL",
    "bbox": {{"x": 80, "y": 60, "w": 160, "h": 25}},
    "confidence": 0.9,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

Example 6 — Curb:
{{
  "structures": [{{
    "element_type": "curb",
    "element_label": "Concrete Barrier Curb",
    "location_ref": null,
    "evidence_text": "BARRIER CURB",
    "bbox": null,
    "confidence": 0.8,
    "needs_review": false,
    "needs_review_reason": null
  }}]
}}

=== WHAT DOES NOT COUNT ===
❌ Bar lists / bending schedules / fabrication tables → return {{ "structures": [] }}
❌ Long rebar strings: "2x7 #5 x 3'-7\\" @ 8\\" T&B ..." → do NOT expand
❌ Individual bar marks: "A004" or "#5 @ 12\\"
❌ Non-RC scope: demo, MEP, signage, arch finishes, structural steel

SPECIAL RULE FOR BAR LIST / SCHEDULE:
If this crop is primarily a bar list/schedule table, return {{ "structures": [] }}.

=== OUTPUT SCHEMA ===
Respond with ONLY valid JSON:
{{
  "structures": [
    {{
      "element_type": null,
      "element_label": null,
      "location_ref": null,
      "evidence_text": null,
      "bbox": null,
      "confidence": 0.0,
      "needs_review": true,
      "needs_review_reason": null
    }}
  ]
}}

CRITICAL RULES:
1) JSON only. No markdown. No extra keys.
2) Use null for any field you cannot determine. NEVER guess.
3) element_type must be one of: {", ".join(ELEMENT_TYPES)}
4) evidence_text MUST be ≤ 80 characters. Keep it short.
5) bbox (if provided) is in CROP pixel coordinates around the short evidence text.
   If unsure, bbox=null.
6) Return one record per distinct structure. Multiple structures = multiple records.
7) needs_review=true if element_type is unknown/unclear, evidence is partial, or confidence < 0.7.
8) If no reinforced concrete structures found: {{ "structures": [] }}.
"""


WHOLE_PAGE_EXTRACTION_PROMPT = f"""You are a rebar ESTIMATOR / DETAILER reading a full page of a structural construction drawing.

STEP 1 TASK: Scan the page and identify every REINFORCED CONCRETE STRUCTURE that will require rebar.
Think like an estimator — your job is to build the candidate item list before any bar takeoff starts.

CRITICAL: This is NOT a bar takeoff pass. Identify structures only.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or rebar callout text.
- evidence_text must be SHORT (≤80 chars) — just enough to confirm the structure exists.
- Rebar callouts like "#4 @ 12\\" are evidence that rebar is needed, NOT the structure itself.

=== STEP 1 SCAN STRATEGY (estimator/detailer reading order) ===
1. Start with plan views: find main structure outlines and their labels (inlet labels, vault tags, etc.)
2. Check section views: each section reveals walls, slabs, footings
3. Read detail titles and callout bubbles: confirm structure type and governing detail reference
4. Read title blocks and general notes: often name the structure type
5. Note detail reference callouts (e.g., "1/S301", "SECTION B-B", "DETAIL 3") — these are links
   to governing details and MUST be captured in location_ref or evidence_text.
6. Do NOT expand bar schedules or rebar tables — those are Step 3 work.

=== STRUCTURES TO LOOK FOR ===
  curb, concrete pad, new concrete, material concrete, typical details,
  steps in slab on grade, edge of slab on grade, concrete base,
  slab for equipment, equipment pad,
  headwall, cutoff wall, warped wingwall, wingwall,
  RCB, box culvert, parapet,
  single curtain, double curtain, cast in place, cage,
  inlet rebar, drainage inlet, junction structure, junction box, manhole, vault,
  barrier wall, reinforced stairs, column, pier, pedestal,
  footing, FTG, strip/spread/continuous footing, pile cap, mat foundation, grade beam,
  wall, retaining wall, stem wall, shear wall,
  slab, slab on grade (SOG), suspended slab,
  beam, girder, concrete seat, concrete pedestal

ALSO look for rebar clues that imply RC structures nearby:
  #3–#11, No. 3–No. 11, Grade 60, Grade 75, ASTM A615, ASTM A706,
  O.C., E.W., T&B, BF/FF, single curtain, double curtain,
  top of wall / bottom of wall, structural concrete, reinf., R/F

{_IGNORE_SCOPE}

=== COMMON RC DRAWING PATTERNS ===
1. Inlet labels: "G2 INLET", "G4 INLET", "T11 INLET", "EXPANDED G2"
2. Plan views: top-down slab outline with dimensions and structure tag
3. Walls: "4' WALLS", "WALL H=6'", "RETAINING WALL", "VAULT WALL"
4. Slabs: "6\\" SLAB", "BOTTOM MAT", "TOP SLAB", "SOG", "CONCRETE PAD"
5. Footings: "FOOTING", "FTG F-1", "SPREAD FTG", "THICKENED EDGE"
6. Culverts: "RCB STA 12+50", "BOX CULVERT", "HEADWALL", "WINGWALL"
7. Drainage: "JUNCTION BOX", "CATCH BASIN CB-1", "MANHOLE MH-3"
8. Section callouts: "SECTION A-A", "DETAIL 3", "SEE 1/S301" — note them in location_ref

=== OUTPUT SCHEMA ===
Respond with ONLY valid JSON:
{{
  "structures": [
    {{
      "element_type": null,
      "element_label": null,
      "location_ref": null,
      "evidence_text": null,
      "bbox": null,
      "confidence": 0.0,
      "needs_review": true,
      "needs_review_reason": null
    }}
  ]
}}

CRITICAL RULES:
1) JSON only. No markdown. No extra keys.
2) Use null for any field you cannot determine. NEVER guess.
3) element_type must be one of: {", ".join(ELEMENT_TYPES)}
4) evidence_text MUST be ≤ 80 characters. Keep it short.
5) bbox (if provided) is in PAGE pixel coordinates around the short evidence text.
   If unsure, bbox=null.
6) Return one record per distinct structure. Multiple structures = multiple records.
7) needs_review=true if element_type is unknown/unclear, evidence is partial, or confidence < 0.7.
8) If page contains NO reinforced concrete structures: {{ "structures": [] }}.
"""
