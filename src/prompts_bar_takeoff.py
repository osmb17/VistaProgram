"""
Prompts for Milestone 3: Bar Takeoff / Rebar Estimation

This module contains prompts for extracting rebar information from structural drawings
and generating bar lists with calculated quantities and lengths.
"""

BAR_TAKEOFF_PROMPT = """You are analyzing a structural construction drawing to extract REBAR INFORMATION for bar takeoff estimation.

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

=== CRITICAL RULES FOR BAR MARKS ===

Bar marks identify WHICH DIRECTION the bars run. For "each way" callouts:
- If the callout says "@12oc mk 400 and/or mk 401", put BOTH marks ["400", "401"] in one callout
- mk 400 = bars running in the LENGTH direction
- mk 401 = bars running in the WIDTH direction
- Do NOT create separate callouts for each mark when they are part of the same "each way" group

⚠️ ANTI-PATTERN — Do NOT split "each way" into 2 callouts:
WRONG:
  callout 1: bar_size=#5, spacing=10in, spacing_direction="each way", notes="5 bars @ 9-8 length"
  callout 2: bar_size=#5, spacing=10in, spacing_direction="each way", notes="12 bars @ 3-10 length"
CORRECT — ONE callout covers both directions:
  callout 1: bar_size=#5, spacing=10in, spacing_direction="each way"
The calculator automatically computes quantities for BOTH directions from the ONE callout.
Only create TWO callouts if the bar_size OR spacing is DIFFERENT for each direction.

=== CRITICAL RULES FOR T&B (TOP & BOTTOM) ===

If the callout says "T&B" or "TOP & BOT" or "TOP & BOTTOM":
- Create TWO separate callouts: one for "top mat" and one for "bottom mat"
- Both use the same bar size and spacing
- Top mat bars typically get hooks; bottom mat bars are typically straight

=== CRITICAL RULES FOR FOOTING/THICKENED EDGE ===

If the structure has a thickened edge (footing) around its perimeter:
- Extract "footing_extension" in the dimensions (e.g., "1-0" for 1 foot)
- This is the distance the footing extends beyond the slab edge (look for "MIN" dimension near footing in section views)
- Mat bars that run through the footing need this to calculate correct quantity

=== CRITICAL RULES FOR BAR TYPE ===

Each rebar callout must include "bar_type":
- "grid": Normal spacing-based bars (quantity = dimension / spacing). This is the default.
- "perimeter": Bars around the perimeter of a footing/thickened edge. These are typically 2 bars per direction (one each side). Use this for footing-only bars that wrap the thickened edge.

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

CRITICAL RULES:
1) Return ONLY valid JSON. No markdown, no explanation.
2) Dimensions format: "8-6" means 8 feet 6 inches (use feet-inches format)
3) Extract ALL rebar callouts you see (don't miss any)
4) Bar marks are usually "mk 400", "mk 401", etc. - extract the number only
5) spacing_direction: "each way", "one way", "longitudinal", "transverse", "vertical"
6) If "T&B" or "TOP & BOT", create TWO separate callouts (one for "top mat", one for "bottom mat")
7) If "EA WAY" or "EACH WAY", bars run in both directions
8) Use null for fields you cannot determine
9) If no structures found, return: {{"structures": []}}
10) location must clearly indicate: "mat and footing", "footing", "slab", "top mat", "bottom mat", "dowel", "standees", etc.
11) For "each way" callouts with 2 marks (e.g., "mk 400 and mk 401"), put BOTH marks in the same bar_marks array
12) bar_type: "grid" for normal spacing-based bars, "perimeter" for footing edge bars (typically 2 per direction)
13) footing_extension: Extract from section/detail views where you see the thickened edge dimension (e.g., "1'-0\" MIN"). Use null if no footing.
14) If any standee/hairpin/support-pin callout exists, dimensions.thickness is REQUIRED (do not leave null if shown anywhere on page).
15) Normalize support-type locations exactly as:
    - "standees" for standee/chair callouts
    - "hairpin" for hairpin/support pin callouts
16) If top/bottom cover is explicitly shown, include it in notes (e.g., "2in top, 3in bottom cover").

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

Respond with ONLY the JSON structure above.
"""
