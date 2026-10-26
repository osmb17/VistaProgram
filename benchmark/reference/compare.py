"""Compare PRO barlist rows (prediction) with a structured estimator reference.

Every reference line is classified, never silently dropped; every prediction
row lands in exactly one association or in prediction_only. Association of a
reference family with the drawing callout it comes from is curated per case
(`associations`), because the reference page and the drawing page are
different documents. Categories:

  matched                 qty, length and shape agree
  quantity_discrepancy    both known, different
  length_discrepancy      both known, different (any reference length)
  shape_discrepancy       both known, different
  reference_only_geometry shape differs, but the prediction pages do not draw that geometry
  unresolved_geometry     prediction keeps the family but leaves qty/length/shape open
  duplicate_candidates    the same callout predicted in more than one view
  missing                 reference family drawn on the prediction pages, no prediction
  reference_only          reference family not drawn on the prediction pages
  prediction_only         prediction rows no reference family claims
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

_ALIASES = {
    "bar_size": ("bar_size", "BarSize"), "quantity": ("quantity", "Quantity"),
    "evidence_text": ("evidence_text", "EvidenceText"), "structure_ref": ("structure_ref", "StructureRef"),
    "bar_shape": ("bar_shape", "BarShape"), "dim_a": ("dim_a", "DimA"), "dim_b": ("dim_b", "DimB"),
    "dim_g": ("dim_g", "DimG"), "cut_length": ("cut_length", "CutLength"),
    "needs_review_reason": ("needs_review_reason", "NeedsReviewReason"), "location": ("location", "Location"),
}


def _g(row: Dict[str, Any], key: str) -> Any:
    for k in _ALIASES.get(key, (key,)):
        if k in row and row[k] not in ("", None):
            return row[k]
    return None


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9#@]+", " ", str(text or "").lower().replace("’", "'")).strip()


def _int(v: Any) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _ref_shape(line: Dict[str, Any], shapes: Dict[str, Any]) -> str:
    legs = (shapes.get(line.get("mark") or "") or {}).get("legs") or {}
    if not legs:
        return "unknown"            # no diagram printed for this line
    if "R" in legs or "O" in legs:
        return "arc"
    return "u_bar" if len(legs) >= 3 else ("right_angle" if len(legs) == 2 else "other")


def compare(reference: Dict[str, Any], predictions: List[Dict[str, Any]], case: Dict[str, Any]) -> Dict[str, Any]:
    lines = {ln["item"]: ln for ln in reference["lines"] if ln.get("kind") == "bar"}
    shapes = reference.get("shapes") or {}
    claimed: set = set()
    rows_out = []
    for assoc in case["associations"]:
        items = [lines[i] for i in assoc["items"] if i in lines]
        ref = {"items": assoc["items"], "total_qty": sum(_int(l["total_qty"]) or 0 for l in items),
               "lengths": sorted({l["length"] for l in items if l.get("length")}),
               "shapes": sorted({_ref_shape(l, shapes) for l in items}),
               "lbs": sum(_int(l["total_lbs"]) or 0 for l in items)}
        res: Dict[str, Any] = {"id": assoc["id"], "reference": ref, "categories": []}
        if assoc.get("formula"):
            from src.drawing_variables import resolve_formula
            res["formula"] = [resolve_formula(assoc["formula"], v, case.get("drawing_variables") or [])
                              for v in assoc.get("views") or [None]]
        if assoc.get("on_prediction_pages") is False:
            res["categories"].append("reference_only")
            rows_out.append(res)
            continue
        keys = [_norm(k) for k in assoc.get("drawing_callouts") or []]
        hits = [(i, p) for i, p in enumerate(predictions)
                if i not in claimed and str(_g(p, "bar_size") or "") == assoc.get("bar_size")
                and any(k and k in _norm(_g(p, "evidence_text")) for k in keys)]
        claimed.update(i for i, _ in hits)
        preds = [p for _, p in hits]
        res["prediction"] = [{k: _g(p, k) for k in ("structure_ref", "quantity", "bar_shape", "dim_a", "dim_b",
                                                    "dim_g", "cut_length", "evidence_text")} for p in preds]
        if not preds:
            res["categories"].append("missing")
            rows_out.append(res)
            continue
        views = {str(_g(p, "structure_ref") or "") for p in preds}
        if len(views) > 1:
            res["categories"].append("duplicate_candidates")
        qtys = [_int(_g(p, "quantity")) for p in preds]
        lens = [_g(p, "cut_length") for p in preds]
        shp = {str(_g(p, "bar_shape") or "") for p in preds}
        open_parts = [n for n, bad in (("quantity", any(q is None for q in qtys)),
                                       ("length", any(not ln for ln in lens))) if bad]
        if open_parts:
            res["categories"].append("unresolved_geometry")
            res["open"] = open_parts
        known_q = [q for q in qtys if q is not None]
        if known_q and len(views) == 1 and sum(known_q) != ref["total_qty"]:
            res["categories"].append("quantity_discrepancy")
        if known_q and len(views) > 1 and all(q != ref["total_qty"] for q in known_q):
            res["categories"].append("quantity_discrepancy")
        known_l = {ln for ln in lens if ln}
        if known_l and not known_l & set(ref["lengths"]):
            res["categories"].append("length_discrepancy")
        if "unknown" not in ref["shapes"] and shp and not shp & set(ref["shapes"]):
            # Shape geometry the prediction pages do not draw (e.g. an arc shown
            # only on the reference sheet) is not an extraction failure.
            res["categories"].append("reference_only_geometry"
                                     if assoc.get("geometry_on_prediction_pages") is False
                                     else "shape_discrepancy")
        if not res["categories"]:
            res["categories"].append("matched")
        rows_out.append(res)
    extra = [{k: _g(p, k) for k in ("structure_ref", "bar_size", "quantity", "location", "evidence_text")}
             for i, p in enumerate(predictions) if i not in claimed]
    summary: Dict[str, int] = {}
    for r in rows_out:
        for c in r["categories"]:
            summary[c] = summary.get(c, 0) + 1
    if extra:
        summary["prediction_only"] = len(extra)
    ref_lbs = sum(_int(l["total_lbs"]) or 0 for l in lines.values())
    return {"case_id": case.get("case_id"), "reference_status": (case.get("reference") or {}).get("status"),
            "reference_bar_lines": len(lines), "reference_lbs": ref_lbs,
            "summary": summary, "families": rows_out, "prediction_only": extra}
