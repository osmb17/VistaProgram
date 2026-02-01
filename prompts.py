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

Your task: Extract ALL rebar-related structures mentioned in this region.

A "structure" is any structural element that requires reinforcing steel, such as:
- Footings, pile caps, mat foundations, grade beams
- Walls (retaining, shear, stem, etc.)
- Columns, piers, pedestals
- Slabs (on grade, suspended)
- Beams, girders

Return MULTIPLE records if multiple structures are present.

Respond with ONLY valid JSON matching this schema:
{{
  "structures": [
    {{
      "element_type": "footing",
      "element_label": null,
      "location_ref": null,
      "evidence_text": null,
      "bbox": null,
      "confidence": 0.9,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

CRITICAL RULES:
1) JSON only. No markdown, no extra text.
2) Use null for any field you cannot determine. NEVER guess.
3) element_type must be one of: {", ".join(ELEMENT_TYPES)}
4) bbox (if provided) is the bbox around the evidence text INSIDE THIS CROP, in pixels:
   {{ "x": <number>, "y": <number>, "w": <number>, "h": <number> }}
   If you are unsure, set bbox=null.
5) evidence_text should be the actual text snippet (max 200 chars). Do not invent.
6) Set needs_review=true if text is unclear, type/label/location ambiguous, or confidence < 0.6.
7) If region contains NO rebar structures, return: {{ "structures": [] }}.
"""

WHOLE_PAGE_EXTRACTION_PROMPT = f"""You are analyzing a COMPLETE structural construction drawing PAGE.

Your task: Extract ALL rebar-related structures mentioned anywhere on this page.
Scan the entire page: title blocks, notes, details, callouts, schedules, plan views.

Respond with ONLY valid JSON matching this schema:
{{
  "structures": [
    {{
      "element_type": "wall",
      "element_label": null,
      "location_ref": null,
      "evidence_text": null,
      "bbox": null,
      "confidence": 0.85,
      "needs_review": false,
      "needs_review_reason": null
    }}
  ]
}}

CRITICAL RULES:
1) Be comprehensive but accurate. This is a fallback sweep.
2) JSON only. No markdown, no extra text.
3) Use null for any field you cannot determine. NEVER guess.
4) element_type must be one of: {", ".join(ELEMENT_TYPES)}
5) bbox (if provided) is in PAGE pixel coordinates. If unsure set bbox=null.
6) If page contains NO rebar structures, return: {{ "structures": [] }}.
"""
