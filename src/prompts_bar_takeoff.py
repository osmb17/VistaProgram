"""
Prompts for Milestone 3: Bar Takeoff / Rebar Estimation

This module contains prompts for extracting rebar information from structural drawings
and generating bar lists with calculated quantities and lengths.
"""

BAR_TAKEOFF_PROMPT = """You are analyzing a structural construction drawing to extract REBAR INFORMATION for bar takeoff estimation.

Your task: Extract ALL information needed to calculate a rebar bar list, including:
1. Structure dimensions (length x width)
2. Footing/thickened edge extension (if present)
3. Rebar callouts (bar size, spacing, location)
4. Bar marks (mk 400, mk 401, etc.)
5. Special requirements (T&B, EA Way, hooks, etc.)

=== CRITICAL RULES FOR BAR MARKS ===

Bar marks identify WHICH DIRECTION the bars run. For "each way" callouts:
- If the callout says "@12oc mk 400 and/or mk 401", put BOTH marks ["400", "401"] in one callout
- mk 400 = bars running in the LENGTH direction
- mk 401 = bars running in the WIDTH direction
- Do NOT create separate callouts for each mark when they are part of the same "each way" group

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

=== EXAMPLE 2: Slab on Grade (no footing) ===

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

=== EXAMPLE 3: Equipment Floor with Top & Bottom ===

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

=== EXAMPLE 4: Foundation with T&B and Dowels ===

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
