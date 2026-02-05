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

REGION_EXTRACTION_PROMPT = f"""You are analyzing a CROPPED REGION from a structural construction drawing.

MILSTONE 1 OUTPUT: Identify STRUCTURAL ELEMENTS that require reinforcing steel.
Return records for elements like: slab, wall, footing, beam, column, etc.

IMPORTANT: This is NOT a bar takeoff task.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or full rebar design sentences.
- EvidenceText must be SHORT and only prove the structure exists.

WHAT COUNTS AS A STRUCTURE RECORD:
✅ "WALL W2" / "SOG S1" / "FTG F-1" / "BEAM B3" / "COLUMN C2"
✅ "Valve Vault Wall" / "Foundation Plan" / "Slab on Grade"
✅ Notes like "ALL CONCRETE WALLS SHALL BE REINFORCED" -> element_type="wall", label null

WHAT DOES NOT COUNT (Milestone 2/3 stuff):
❌ Bar lists / bending schedules / fabrication tables
❌ Long strings like "2x7 #5 x 3'-7" @ 8" T&B ..."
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

WHOLE_PAGE_EXTRACTION_PROMPT = f"""You are analyzing a COMPLETE structural construction drawing PAGE.

MILSTONE 1 OUTPUT: Extract STRUCTURAL ELEMENTS that require reinforcing steel.
Return records for elements like: slab, wall, footing, beam, column, etc.

DO NOT DO REBAR TAKEOFF.
- Do NOT output bar marks, bar lengths, quantities, bend shapes, or long rebar callout strings.
- EvidenceText must be SHORT (<=80 chars) and only prove the structure exists.

HOW TO SCAN:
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