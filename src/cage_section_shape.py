"""Which cage engine reads a cage: the section the DRAWING describes, not the label's wording.

Why (43 recorded replays, 2026-11-14, main 4fac311). The cage schema -- and with it the
engine -- was chosen from label words alone (``parametric_plans.best_label_match``). The
circular solver scores any "cage" / "pier cage" label 0.40; the rectangular one scores 0.30
unless the label also says square / rectangular / pedestal / column. On G07, a 2'-6" SQUARE
pier with "#4 CLOSED STIRRUPS @ 12" O.C. & (2) WITHIN TOP 5" OF PIER":

  * GPT-5.1 r3 and Sonnet 4.6 r3 labelled it "Concrete pier with cage reinforcement" and gave
    no cage_params, so the CIRCULAR schema was asked. GPT filed the closed stirrups under
    "rings" and the plan side as a "hole diameter"; the circular engine produced 5 #4 circular
    rings and circular rack braces. Sonnet was refused.
  * Gemini 3.1 r2 / r3 read it perfectly ("Pier", "A", 12 #6 verticals, closed stirrups), but the
    label matched no cage keyword, so no cage engine ran: generic rows, no tie count.

The same models asked the rectangular schema for the same drawing (r1 / r2) produced the
right families. The printed bar callouts already say which cage it is.

Rules:
  * Evidence is drawing text the read quotes: callout ``evidence_text`` / ``source_evidence``
    and the cage_params bar and section-dimension verbatims. Never the reader's own label,
    ``element_type``, ``shape_type`` or ``source_ref`` -- those are its interpretation.
  * Rectangular: "CLOSED STIRRUPS / TIES / HOOPS", "STIRRUPS", "SQUARE", "RECTANGULAR".
    Circular: "SPIRAL", "RING", "ROUND", "CIRCULAR", "Ø", "DIA". Plain "TIES" / "HOOPS" say
    nothing (a round pole base prints "#3 REBAR TIES").
  * Hardware text is not section evidence ("Ø1 1/4" x 36" ANCHOR RODS"), nor is a bar or bend
    diameter, nor the code phrase "STIRRUP OR HOOP" that names both.
  * Only unanimous evidence decides. Mixed or no evidence: the label routes, exactly as before.
  * A read whose label routes to no cage reaches one only when it is a cage-like read (its own
    type / label: pier, column, pedestal, ...) that quotes BOTH a longitudinal and a transverse
    bar family AND the section shape is decided.
Nothing is inferred into the read: this only chooses which schema is asked and which engine
solves what the drawing says.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

ARCHETYPE_FOR_SHAPE = {"circular": "drilled_shaft_cage", "rectangular": "rectangular_cage"}
PLAN_FOR_SHAPE = {"circular": "CAGE_DRILLED_PIER", "rectangular": "CAGE_RECTANGULAR"}
SHAPE_FOR_PLAN = {plan: shape for shape, plan in PLAN_FOR_SHAPE.items()}

_RECTANGULAR = re.compile(r"\bCLOSED\s+(?:STIRRUPS?|TIES?|HOOPS?)\b|\bSTIRRUPS?\b|\b(?:SQUARE|RECTANGULAR)\b", re.I)
_CIRCULAR = re.compile(r"\bSPIRALS?\b|\bRINGS?\b|\b(?:ROUND|CIRCULAR)\b|[Øø⌀]|\bDIA(?:METER)?\b", re.I)
# Wording that names no section: a bar / bend / pin diameter, the code phrase listing both kinds.
_NEUTRAL = re.compile(r"\b(?:[\w-]*BARS?|BEND|PIN|HOOK)[\s-]+DIA(?:METER)?S?\b"
                      r"|\bSTIRRUPS?\s*(?:OR|/|AND)\s*HOOPS?\b|\bHOOPS?\s*(?:OR|/|AND)\s*STIRRUPS?\b", re.I)
# Hardware, not a cage bar: its diameter is the rod's, not the section's.
_HARDWARE = re.compile(r"\b(?:ANCHOR|BOLTS?|RODS?|CONDUITS?|WIRES?|PLATES?|GROUT|NUTS?|WASHERS?)\b", re.I)
_TRANSVERSE = re.compile(r"\b(?:TIES?|STIRRUPS?|HOOPS?|SPIRALS?|RINGS?)\b", re.I)
_LONGITUDINAL = re.compile(r"\bVERT(?:S|ICALS?)?\b|\bLONGITUDINAL\b|\bQUARTER\s+POINTS\b|\bEQ(?:UALLY|\.)?\s*SPACED\b",
                           re.I)
_CAGE_BAR_KEYS = ("vertical_bars", "rings", "longitudinal_bars", "ties")
_SECTION_DIM_KEYS = ("hole_diameter", "ring_od", "section_width", "section_depth")


def _callout_texts(struct: Dict[str, Any]) -> List[str]:
    texts: List[str] = []
    for c in struct.get("rebar_callouts") or []:
        if not isinstance(c, dict):
            continue
        texts.append(str(c.get("evidence_text") or ""))
        texts += [str(e.get("text") or "") for e in c.get("source_evidence") or [] if isinstance(e, dict)]
    return texts


def _cage_param_texts(struct: Dict[str, Any]) -> List[str]:
    cp = struct.get("cage_params")
    if not isinstance(cp, dict):
        return []
    texts = [str(e.get("verbatim") or "") for k in _CAGE_BAR_KEYS for e in cp.get(k) or [] if isinstance(e, dict)]
    for key in _SECTION_DIM_KEYS:
        v = cp.get(key)
        if isinstance(v, str):
            texts.append(v)
        elif isinstance(v, dict):
            texts.append(str(v.get("verbatim") or ""))
            texts += [str(c.get("verbatim") or "") for c in v.get("candidates") or [] if isinstance(c, dict)]
    return texts


def section_shape_evidence(struct: Dict[str, Any]) -> Dict[str, List[str]]:
    """{"rectangular": [quoted texts], "circular": [quoted texts]} from the drawing text the read quotes."""
    out: Dict[str, List[str]] = {"rectangular": [], "circular": []}
    for text in _callout_texts(struct) + _cage_param_texts(struct):
        t = " ".join(text.split())
        if not t or _HARDWARE.search(t):
            continue
        scrubbed = _NEUTRAL.sub(" ", t)
        for shape, rx in (("rectangular", _RECTANGULAR), ("circular", _CIRCULAR)):
            if rx.search(scrubbed) and t not in out[shape]:
                out[shape].append(t)
    return out


def section_shape(struct: Dict[str, Any]) -> Optional[str]:
    """"rectangular" / "circular" when the quoted drawing text names only one; else None."""
    ev = section_shape_evidence(struct)
    shapes = [s for s, quotes in ev.items() if quotes]
    return shapes[0] if len(shapes) == 1 else None


def _bar_families(struct: Dict[str, Any]) -> Tuple[bool, bool]:
    """(longitudinal, transverse): does the read quote a bar callout of each kind?"""
    longitudinal = transverse = False
    for c in struct.get("rebar_callouts") or []:
        if not isinstance(c, dict) or not c.get("bar_size"):
            continue
        t = str(c.get("evidence_text") or "")
        if _HARDWARE.search(t):
            continue
        if _TRANSVERSE.search(t):
            transverse = True
        elif _LONGITUDINAL.search(t):
            longitudinal = True
    return longitudinal, transverse


def _is_cage_read(struct: Dict[str, Any]) -> bool:
    """A cage-like read (its own type / label) that quotes both bar families of a cage."""
    from .parametric_dispatcher import _CAGE_KIND_RE
    kind = f"{struct.get('element_type') or ''} {struct.get('structure_label') or ''}".replace("_", " ")
    return bool(_CAGE_KIND_RE.search(kind)) and all(_bar_families(struct))


def cage_schema_route(struct: Dict[str, Any], label_plan: Optional[str]) -> Optional[Dict[str, Any]]:
    """Which cage schema / engine reads this structure, or None when it is not routed to a cage.

    ``label_plan`` is the label router's best plan (``best_label_match``), or None. A label that
    routes to a non-cage plan is left alone. The returned record says what decided:
    ``label`` (no section evidence, as before), ``label_and_drawing``, ``drawing_over_label``
    or ``drawing_without_cage_label``, with the quoted drawing text that decided it."""
    label_shape = SHAPE_FOR_PLAN.get(label_plan or "")
    if label_plan and not label_shape:
        return None
    shape = section_shape(struct)
    if label_shape:
        chosen = shape or label_shape
        decided_by = ("label" if shape is None else "label_and_drawing" if shape == label_shape
                      else "drawing_over_label")
    elif shape and _is_cage_read(struct):
        chosen, decided_by = shape, "drawing_without_cage_label"
    else:
        return None
    return {"plan": PLAN_FOR_SHAPE[chosen], "archetype": ARCHETYPE_FOR_SHAPE[chosen], "label_plan": label_plan,
            "section_shape": shape, "decided_by": decided_by,
            "evidence": list(section_shape_evidence(struct)[shape]) if shape else []}


def route_changed_by_drawing(route: Optional[Dict[str, Any]]) -> bool:
    """True when the drawing text, not the label, chose the cage engine."""
    return bool(route) and route["decided_by"] in ("drawing_over_label", "drawing_without_cage_label")
