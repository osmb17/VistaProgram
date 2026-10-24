"""
Page Classifier — deterministic, pre-Vision structure-type routing.
===================================================================

VISION.md priority #2: "Before Claude even looks at a drawing, a lightweight
classifier identifies what's on the page... Once you know it's a D89A, you
know exactly what three numbers to extract."

This module classifies a drawing page from its RAW TEXT LAYER (PyMuPDF words,
already extracted during ingest — zero API cost, runs before any Vision call).
It returns the most likely parametric plan_code plus the evidence tokens, so:

  1. the prompt planner can inject the matching param-extraction instruction
     (ask Claude ONLY for the governing dimensions of that structure type);
  2. the dispatcher knows which solver should fire;
  3. low-confidence pages fall back to the existing general extraction path.

Deliberately deterministic and auditable: token/regex rules, no model calls.
NOT yet wired into the pipeline — see integration notes at bottom. Wiring
happens after the regress_caltrans_params_v2 validation gate so its effect
on F1 is attributable.

Usage:
    from src.page_classifier import classify_drawing_page
    result = classify_drawing_page(words)           # ingest word dicts
    result = classify_drawing_page(text="D89A ...") # or raw text
    if result.plan_code and result.confidence >= 0.7:
        ...route to param-extraction prompt for result.plan_code
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Rules — ordered by specificity. First tier: explicit standard-plan codes
# (highest confidence). Second tier: structure-type keywords. A rule maps to
# the registered solver plan_code (parametric_plans registry) when one exists,
# else to a structure_class only.
# ---------------------------------------------------------------------------

@dataclass
class PageClassification:
    plan_code: Optional[str]        # registered solver code, e.g. "CALTRANS_D89A"
    structure_class: str            # e.g. "headwall", "collar", "unknown"
    confidence: float               # 0.0–1.0
    evidence: List[str] = field(default_factory=list)  # matched tokens (audit)


# (regex, plan_code, structure_class, confidence)
# Confidence: 0.9 explicit plan-code token; 0.7 unambiguous structure phrase;
# 0.5 suggestive keyword (route archetype, but don't force a solver).
_RULES: List[Tuple[str, Optional[str], str, float]] = [
    # --- Tier 1: explicit standard-plan codes ------------------------------
    (r"\bD89[ABC]?\b",                    "CALTRANS_D89A",        "headwall",       0.9),
    (r"\bD8[45][A-C]?\b",                 "VISTA_WINGWALL",       "wingwall",       0.9),
    (r"\bG-?1\b.{0,40}\bINLET\b|\bINLET\b.{0,40}\bG-?1\b", "G2_INLET", "inlet",     0.8),
    (r"\bG-?[23456]\b.{0,40}\bINLET\b|\bINLET\b.{0,40}\bG-?[23456]\b", "G2_INLET", "inlet", 0.8),

    # --- Tier 2: unambiguous structure phrases -----------------------------
    (r"\bHEADWALL\b",                     "CALTRANS_D89A",        "headwall",       0.7),
    (r"\bWING\s?WALL\b",                  "VISTA_WINGWALL",       "wingwall",       0.7),
    (r"\bENDWALL\b",                      None,                   "headwall",       0.6),
    (r"\b(?:PIPE\s+)?COLLAR\b",           "VISTA_COLLAR",         "collar",         0.7),
    (r"\bPIPE\s+ENCASEMENT\b|\bENCASEMENT\b", "VISTA_PIPE_ENCASEMENT", "pipe_encasement", 0.7),
    (r"\bSEAT\s?WALL\b",                  "VISTA_SEATWALL",       "seatwall",       0.7),
    (r"\bCONCRETE\s+HEADER\b",            "VISTA_CONCRETE_HEADER","concrete_header",0.7),
    # Switchboard pads are recognised but have no solver: the equipment-pad
    # template cannot represent their hooked double mat (see
    # parametric_dispatcher.is_switchboard_pad), so no plan is suggested.
    (r"\bSWITCHBOARD\b|\bSWBD\w*\b",    None,                   "switchboard_pad", 0.7),
    (r"\bEQUIPMENT\s+PAD\b|\bW\.?U\.?C\.?\b.{0,30}\bPAD\b",
                                          "VISTA_EQUIPMENT_PAD",  "equipment_pad",  0.7),
    (r"\bEQUIPMENT\b.{0,80}\bFOUNDATION\b|\bFOUNDATION\b.{0,80}\bEQUIPMENT\b",
                                          "VISTA_EQUIPMENT_PAD",  "equipment_pad",  0.6),
    (r"\bSLAB\s+ON\s+GRADE\b|\bSLAB-ON-GRADE\b|\bS\.?O\.?G\.?\b",
                                          "VISTA_SLAB_ON_GRADE",  "slab_on_grade",  0.7),
    (r"\bFLAT\s?SLAB\b",                  "VISTA_FLAT_SLAB",      "flat_slab",      0.7),
    (r"\bDRILLED\s+(?:SHAFT|PIER)\b|\bCAGE\b|\bSPIRAL\b",
                                          "CAGE_DRILLED_PIER",    "cage",           0.7),
    (r"\bBOX\s+CULVERT\b",                None,                   "box_culvert",    0.7),
    (r"\bRETAINING\s+WALL\b",             None,                   "retaining_wall", 0.7),
    (r"\bJUNCTION\s+STRUCTURE\b",         None,                   "junction",       0.7),

    # --- Tier 3: suggestive keywords (archetype routing only) --------------
    (r"\bCONCRETE\s+PAD\b",               "VISTA_EQUIPMENT_PAD",  "equipment_pad",  0.5),
    # Untitled rectangular-mat drawings (the flatslab gold family): no
    # structure name anywhere — the signature is mat vocabulary + "each way".
    (r"\bEACH\s+WAY\b.{0,200}\bMAT\b|\bMAT\b.{0,200}\bEACH\s+WAY\b",
                                          "VISTA_FLAT_SLAB",      "flat_slab",      0.5),
    (r"\bSEISMIC\s+HOOKS?\b|\bEND\s+SPIRAL\b|\bBASE\s+PLATE\s+REBAR\b",
                                          "CAGE_DRILLED_PIER",    "cage",           0.6),
    (r"\bFOOTING\b",                      None,                   "footing",        0.5),
    (r"\bBAR\s?LIST\b|\bBAR\s+SCHEDULE\b|\bBENDING\s+SCHEDULE\b",
                                          None,                   "schedule",       0.5),
]

_COMPILED = [(re.compile(pat, re.IGNORECASE), code, cls, conf) for pat, code, cls, conf in _RULES]


def _words_to_text(words: Any) -> str:
    """Accept ingest word dicts, a list of strings, or a plain string."""
    if words is None:
        return ""
    if isinstance(words, str):
        return words
    parts: List[str] = []
    for w in words:
        if isinstance(w, dict):
            parts.append(str(w.get("text") or ""))
        else:
            parts.append(str(w or ""))
    return " ".join(parts)


def classify_drawing_page(
    words: Any = None,
    *,
    text: str = "",
    page_map: Optional[Dict[str, Any]] = None,
) -> PageClassification:
    """
    Classify a drawing page from its raw text layer (and optionally the Vision
    page map). Deterministic; returns the highest-confidence rule match.

    Multiple distinct structure classes on one page lower confidence by 0.1
    per extra class (mixed sheets need region-level handling, not a single
    forced route).
    """
    blob = " ".join(filter(None, [
        _words_to_text(words),
        text,
        # page_map contributes only names/notes — same fields classify_page
        # (bar_takeoff_strategy) uses, kept for parity.
        " ".join(str(s.get("name") or "") for s in ((page_map or {}).get("structures") or [])),
        str((page_map or {}).get("notes") or ""),
    ]))
    if not blob.strip():
        return PageClassification(None, "unknown", 0.0)

    hits: List[Tuple[Optional[str], str, float, str]] = []
    for rx, code, cls, conf in _COMPILED:
        m = rx.search(blob)
        if m:
            hits.append((code, cls, conf, m.group(0)))

    if not hits:
        return PageClassification(None, "unknown", 0.0)

    # Highest confidence wins; ties broken by rule order (specificity).
    hits.sort(key=lambda h: -h[2])
    best_code, best_cls, best_conf, _ = hits[0]

    distinct_classes = {h[1] for h in hits if h[1] not in ("schedule",)}
    penalty = 0.1 * max(0, len(distinct_classes) - 1)
    confidence = max(0.0, round(best_conf - penalty, 2))

    return PageClassification(
        plan_code=best_code,
        structure_class=best_cls,
        confidence=confidence,
        evidence=[h[3] for h in hits[:6]],
    )


# ---------------------------------------------------------------------------
# Integration notes (apply AFTER regress_caltrans_params_v2 gate):
# 1. bar_takeoff.extract_bar_takeoff: call classify_drawing_page(words) and
#    pass result into build_prompt_plan so the matching param-extraction
#    block is injected for result.plan_code.
# 2. parametric_dispatcher: pass result.plan_code as a label hint so
#    match_standard_plan gets a strong prior even without caltrans_params.
# 3. regression: log classification per case → measures routing accuracy
#    alongside F1.
# ---------------------------------------------------------------------------
