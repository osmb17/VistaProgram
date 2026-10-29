from __future__ import annotations
from typing import Dict, Any, Optional, Tuple
from typing import get_args

from .schema import ElementType, StructureRecord

# The structure record's own element-type vocabulary (headwall, wingwall,
# box_culvert, ... were added to the schema but this allowlist was never
# updated, so a correctly detected headwall was rewritten to "unknown").
VALID_TYPES = set(get_args(ElementType))

TYPE_MAP = {
    "FTG": "footing",
    "FOOTING": "footing",
    "COL": "column",
    "COL.": "column",
    "SOG": "slab_on_grade",
}

def _norm(s: Optional[str]) -> Optional[str]:
    if s is None:
        return None
    return str(s).strip()

def normalize_element_type(et: Optional[str]) -> Optional[str]:
    if et is None:
        return None
    et0 = _norm(et)
    if not et0:
        return None
    et_up = et0.upper()
    if et_up in TYPE_MAP:
        return TYPE_MAP[et_up]
    et_low = et0.lower().strip().replace(" ", "_")
    return et_low

def clean_raw(raw: Dict[str,Any]) -> Dict[str,Any]:
    raw = dict(raw or {})
    raw["element_type"] = normalize_element_type(raw.get("element_type"))
    if raw.get("element_type") not in VALID_TYPES:
        raw["element_type"] = "unknown"

    try:
        raw["confidence"] = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    except Exception:
        raw["confidence"] = 0.0

    nr = bool(raw.get("needs_review", False))
    reason = _norm(raw.get("needs_review_reason")) or ""
    # Milestone 1: keep evidence short
    ev = _norm(raw.get("evidence_text"))
    if ev and len(ev) > 80:
        raw["evidence_text"] = ev[:80]
        nr = True
        reason = (reason + " evidence_too_long").strip()

    if raw["confidence"] < 0.6:
        nr = True
        reason = (reason + " low_confidence").strip()
    if not _norm(raw.get("evidence_text")):
        nr = True
        reason = (reason + " missing_evidence").strip()
    if raw["element_type"] in ("unknown","general_rebar") and not nr:
        nr = True
        reason = (reason + " unclear_element_type").strip()

    raw["needs_review"] = nr
    raw["needs_review_reason"] = reason or None
    return raw

def llm_bbox_to_page_xywh(llm_bbox: Optional[Dict[str,Any]], region_xywh: Optional[Tuple[int,int,int,int]]) -> Optional[Tuple[int,int,int,int]]:
    if not llm_bbox:
        return region_xywh
    try:
        x = float(llm_bbox["x"]); y = float(llm_bbox["y"])
        w = float(llm_bbox["w"]); h = float(llm_bbox["h"])
    except Exception:
        return region_xywh
    if w <= 0 or h <= 0:
        return region_xywh
    if region_xywh is not None:
        rx, ry, _, _ = region_xywh
        x += rx; y += ry
    return (int(round(x)), int(round(y)), int(round(w)), int(round(h)))

def attach(job_id: str, sheet_number: Optional[str], page_number: int,
           region_id: Optional[str],
           region_xywh: Optional[Tuple[int,int,int,int]],
           raw: Dict[str,Any],
           extraction_source: str) -> StructureRecord:

    raw = clean_raw(raw)
    bbox_xywh = llm_bbox_to_page_xywh(raw.get("bbox"), region_xywh)
    if any(e.get("unresolved") for e in raw.get("_coordinate_provenance", [])):
        bbox_xywh = None  # do not replace a rejected model box with a region box
        raw["needs_review"] = True
        raw["needs_review_reason"] = (str(raw.get("needs_review_reason") or "") +
                                      " coordinate_frame_unresolved").strip()

    return StructureRecord(
        job_id=job_id,
        sheet_number=sheet_number,
        page_number=page_number,
        element_type=raw.get("element_type"),
        element_label=_norm(raw.get("element_label")),
        location_ref=_norm(raw.get("location_ref")),
        evidence_text=_norm(raw.get("evidence_text")),
        bbox_xywh=bbox_xywh,
        confidence=float(raw.get("confidence", 0.5)),
        needs_review=bool(raw.get("needs_review", False)),
        needs_review_reason=raw.get("needs_review_reason"),
        extraction_source="region" if extraction_source=="region" else "whole_page",
        region_id=region_id
    )
