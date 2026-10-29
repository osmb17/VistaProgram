"""
Standard-plan solver rows vs the drawing: label company values, flag conflicts,
and keep approval readiness separate from estimator sign-off.

A solver row may carry ``value_provenance`` ({field: {"class", "basis"}}) and a
``table_family`` (the standard plan's own bar label, e.g. D89A "c" / "d"). The
drawing callouts the model read for the same structure may name the same
family ("\"c\" BARS #5 @ 12"). This module compares the two and records every
disagreement on the row. It never changes a solver value: the calculation
stands until the conflict is resolved by the estimator.

Per row (in value_provenance):
  conflicts   [{"field", "drawing", "solver", "why", "evidence"}]
  approval    {"approval_ready":   the row's values do not contradict the drawing
                                   and its geometry is fully modelled,
               "estimator_signoff_required": some value is a company standard
                                   (count table, shop formula, shop item) that the
                                   drawing does not state,
               "blocking": [...why not approval-ready...]}
Approval readiness is a property of the evidence; estimator sign-off is a
separate, always-explicit human step for company-standard values.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional

COMPANY_STANDARD = "COMPANY_STANDARD"
_SPACING_TOLERANCE_IN = 1.0     # implied vs printed spacing
_END_COVER_IN = 3.0             # per end, the solvers' own L - 6in convention
_WALL = re.compile(r"\bwall\b|\bvert", re.I)
_FOOTING = re.compile(r"\bfooting\b|\bfoundation\b|\bbottom mat\b|\btransverse\b", re.I)


def _spacing_in(text: Any) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|in\b|inch)?", str(text or ""))
    return float(m.group(1)) if m else None


def _zone(text: str) -> Optional[str]:
    """The element a location names first ("wall vertical ..., hooked into
    footing" is a wall bar), or None when it names neither."""
    wall, ftg = _WALL.search(text), _FOOTING.search(text)
    if wall and (not ftg or wall.start() < ftg.start()):
        return "wall"
    if ftg:
        return "footing"
    return None


def _drawing_family_callouts(struct: Dict[str, Any], family: str) -> List[Dict[str, Any]]:
    return [c for c in (struct.get("rebar_callouts") or [])
            if isinstance(c, dict) and str(c.get("table_family") or "").strip().lower() == family.lower()
            and not c.get("parametric_plan")]


def check_rows_against_drawing(rows: List[Dict[str, Any]], struct: Dict[str, Any],
                               run_length_in: Optional[float]) -> List[Dict[str, Any]]:
    """Copies of solver ``rows`` with conflicts, approval and sign-off recorded.
    ``struct`` is the structure as extracted (its drawing callouts)."""
    out: List[Dict[str, Any]] = []
    for row in rows:
        r = copy.deepcopy(row)
        prov = r.get("value_provenance")
        if not isinstance(prov, dict):
            out.append(r)
            continue
        conflicts: List[Dict[str, Any]] = []
        fam = str(r.get("table_family") or "").strip()
        for c in _drawing_family_callouts(struct, fam) if fam else []:
            ev = c.get("evidence_text")
            if c.get("bar_size") and r.get("bar_size") and str(c["bar_size"]).strip() != str(r["bar_size"]).strip():
                conflicts.append({"field": "bar_size", "drawing": c["bar_size"], "solver": r["bar_size"],
                                  "why": f"drawing family '{fam}' is {c['bar_size']}", "evidence": ev})
            s = _spacing_in(c.get("spacing"))
            q = int(r.get("quantity") or 0)
            if s and q > 1 and run_length_in:
                implied = (float(run_length_in) - 2 * _END_COVER_IN) / (q - 1)
                if abs(implied - s) > _SPACING_TOLERANCE_IN:
                    conflicts.append({
                        "field": "quantity", "drawing": f"@ {s:g}in", "solver": q,
                        "why": f"{q} bars over {run_length_in:g}in imply about {implied:.1f}in spacing; "
                               f"the drawing gives {s:g}in for family '{fam}'",
                        "evidence": ev})
            dz, rz = _zone(str(c.get("location") or "")), _zone(str(r.get("location") or ""))
            if dz and rz and dz != rz:
                conflicts.append({"field": "placement", "drawing": c.get("location"), "solver": r.get("location"),
                                  "why": f"the drawing places family '{fam}' in the {dz}; the solver row is in the {rz}",
                                  "evidence": ev})
        company = sorted(k for k, v in prov.items()
                         if isinstance(v, dict) and v.get("class") == COMPANY_STANDARD)
        geo = r.get("engine_geometry") if isinstance(r.get("engine_geometry"), dict) else {}
        blocking = [f"conflict: {c['field']}" for c in conflicts] + \
                   [f"not modelled: {u}" for u in geo.get("unmodelled") or []]
        prov = dict(prov)
        if conflicts:
            prov["conflicts"] = conflicts
        prov["approval"] = {"approval_ready": not blocking,
                            "estimator_signoff_required": bool(company),
                            "company_standard_fields": company,
                            "blocking": blocking}
        r["value_provenance"] = prov
        reasons = [f"drawing_conflict_{c['field']}: {c['why']} (kept the solver value pending estimator review)"
                   for c in conflicts]
        if company:
            reasons.append("company_standard_values: " + ", ".join(company) + " (estimator sign-off)")
        if reasons:
            prior = str(r.get("needs_review_reason") or "").strip()
            r["needs_review"] = True
            r["needs_review_reason"] = " | ".join([x for x in [prior, *reasons] if x])
        out.append(r)
    return out
