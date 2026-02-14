\
# Prompts for Vista Steel Milestone 1
# CRITICAL: JSON only, null allowed, never guess.

ELEMENT_TYPES = [
  "footing","pile_cap","mat_foundation","grade_beam",
  "wall","retaining_wall","shear_wall","stem_wall",
  "column","pier","pedestal",
  "slab","slab_on_grade","suspended_slab",
  "beam","girder",
  "general_rebar","unknown"
]

REGION_EXTRACTION_PROMPT = f"""You are analyzing a CROPPED REGION from a structural construction drawing (often for storm drain inlets, vaults, manholes, or foundations).

MILSTONE 1 OUTPUT: Identify STRUCTURAL ELEMENTS that require reinforcing steel.
Return records for elements like: slab, wall, footing, beam, column, etc.

CRITICAL: This is NOT a bar takeoff task.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or full rebar design sentences.
- EvidenceText must be SHORT (<=80 chars) and only prove the structure exists.
- If you see "#4 @ 12\"", "#5 bars", "2x7 #5", or any rebar callout → DO NOT include it in evidence_text
- Evidence should be the structure name ONLY, not the rebar specification.

CORRECT Evidence Examples:
✅ "6\" THICK CONCRETE SLAB" (good - just the structure)
❌ "6\" THICK CONCRETE SLAB WITH #4 REINFORCING BAR @ 12\" O.C." (BAD - includes rebar)

=== FEW-SHOT EXAMPLES (Learn from these!) ===

Example 1: If you see "G2 INLET" or "EXPANDED G2 INLET" in plan view:
{{
  "structures": [
    {{
      "element_type": "slab_on_grade",
      "element_label": "G2 Inlet Slab",
      "location_ref": "G2",
      "evidence_text": "G2 INLET",
      "bbox": {{"x": 120, "y": 80, "w": 200, "h": 30}},
      "confidence": 0.9,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

Example 2: If you see "4' WALLS" or "VAULT WALL" near a structure:
{{
  "structures": [
    {{
      "element_type": "wall",
      "element_label": "Vault Wall",
      "location_ref": null,
      "evidence_text": "4' WALLS",
      "bbox": {{"x": 50, "y": 120, "w": 150, "h": 25}},
      "confidence": 0.85,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

Example 3: If you see "6\" SLAB" or "BOTTOM MAT":
{{
  "structures": [
    {{
      "element_type": "slab_on_grade",
      "element_label": "Bottom Mat",
      "location_ref": null,
      "evidence_text": "6\\" SLAB",
      "bbox": {{"x": 200, "y": 150, "w": 100, "h": 20}},
      "confidence": 0.9,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

Example 4: If you see "FOOTING" or "FTG F-1":
{{
  "structures": [
    {{
      "element_type": "footing",
      "element_label": "F-1",
      "location_ref": "F-1",
      "evidence_text": "FTG F-1",
      "bbox": {{"x": 100, "y": 200, "w": 80, "h": 20}},
      "confidence": 0.95,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

=== END EXAMPLES ===

WHAT COUNTS AS A STRUCTURE RECORD:
✅ Inlet labels: "G2 INLET", "G4 INLET", "T11 INLET"
✅ Vault structures: "VALVE VAULT", "MANHOLE", "UTILITY VAULT"
✅ Walls: "WALL W2", "4' WALLS", "RETAINING WALL"
✅ Slabs: "SOG", "6\" SLAB", "BOTTOM MAT", "TOP SLAB"
✅ Footings: "FTG F-1", "FOOTING", "SPREAD FOOTING"
✅ Beams/Columns: "BEAM B3", "COLUMN C2"

WHAT DOES NOT COUNT (Milestone 2/3 stuff):
❌ Bar lists / bending schedules / fabrication tables
❌ Long strings like "2x7 #5 x 3'-7" @ 8" T&B ..."
❌ Individual bar marks like "A004" or "#5 @ 12\""
If you see these, DO NOT expand them.

SPECIAL RULE FOR BAR LIST / SCHEDULE:
- If the region is primarily a bar list/schedule table, return EITHER:
  a) {{ "structures": [] }}  (preferred), OR
  b) one record:
     element_type="general_rebar", element_label="Bar List", evidence_text="BAR LIST" (short)

Respond with ONLY valid JSON matching this schema:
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
4) evidence_text MUST be <= 80 characters. Keep it short.
5) bbox (if provided) is around the SHORT evidence text INSIDE THIS CROP:
   {{ "x": <number>, "y": <number>, "w": <number>, "h": <number> }}
   If unsure, bbox=null.
6) If multiple structures are present, return multiple records.
7) needs_review=true if:
   - element_type is "unknown" or unclear
   - evidence text is unclear/partial
   - confidence < 0.7
8) If no structures, return: {{ "structures": [] }}.
"""

WHOLE_PAGE_EXTRACTION_PROMPT = f"""You are analyzing a COMPLETE structural construction drawing PAGE (often for storm drain inlets, vaults, manholes, or foundations).

MILSTONE 1 OUTPUT: Extract STRUCTURAL ELEMENTS that require reinforcing steel.
Return records for elements like: slab, wall, footing, beam, column, etc.

CRITICAL: DO NOT DO REBAR TAKEOFF.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or long rebar callout strings.
- EvidenceText must be SHORT (<=80 chars) and only prove the structure exists.
- If you see "#4 @ 12\"", "#5 bars", "2x7 #5", or any rebar callout → DO NOT include it in evidence_text
- Evidence should be the structure name ONLY, not the rebar specification.


=== COMMON PATTERNS IN INLET/VAULT DRAWINGS ===
Look for these typical elements:
1. **Inlet labels**: "G2 INLET", "G4 INLET", "EXPANDED G2", "T11 INLET"
2. **Plan views**: Top-down view showing slab outline with dimensions
3. **Walls**: "4' WALLS", "WALL HEIGHT = X'", "VAULT WALL"
4. **Slabs**: "6\" SLAB", "BOTTOM MAT", "TOP SLAB", "SOG"
5. **Footings**: "FOOTING", "FTG F-1", "SPREAD FOOTING"
6. **Section callouts**: "SECTION A-A", "DETAIL 3" (note these but don't extract as structures)
7. **Dimensions**: "H=6'6\"", "3'-0\" x 4'-6\"" (these describe structures, look nearby for the structure label)

HOW TO SCAN:
- Start with plan view: Look for the main structure outline and its label
- Check section views: Each section might show walls, slabs, footings
- Read title blocks: Often contain structure type
- Prioritize: plan view labels, section/detail titles, element tags (S1/W2/F-1/B3/C2), and notes that name elements.
- If you see a BAR LIST / REBAR SCHEDULE table: DO NOT expand it.
  Either ignore it, or output ONE general record:
  element_type="general_rebar", element_label="Bar List", evidence_text="BAR LIST"

Respond with ONLY valid JSON matching this schema:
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
4) evidence_text MUST be <= 80 characters. Keep it short.
5) bbox (if provided) is in PAGE pixel coordinates around the short evidence text.
   If unsure, bbox=null.
6) needs_review=true if:
   - element_type is "unknown" or unclear
   - evidence text is unclear/partial
   - confidence < 0.7
7) If page contains NO structures, return: {{ "structures": [] }}.
"""