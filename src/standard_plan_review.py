"""
Structures whose reinforcement is governed by a standard plan PRO cannot solve.

A drawing often says only "HEADWALL PER CALTRANS STD DRAWINGS D-85, TYPE D,
H=6', L=24'" or "BOX CULVERT PER LACDPW 3053-0": no bar is drawn, the steel
comes from the referenced standard sheet. When PRO has no solver for that
plan, the solver it has is for a different kind of structure, or the solver's
inputs were not read, the structure used to produce no rows and no word about
why. This module turns that silence into one explicit review item
(``engine_refusal``, the same record the cage/slab withholds use):

  STANDARD_PLAN_UNSUPPORTED    no PRO solver for the referenced plan
  STANDARD_PLAN_INCOMPATIBLE   a solver exists, but for another structure kind;
                               it is NOT run (no forcing a headwall through a
                               wingwall template)
  STANDARD_PLAN_INPUTS_MISSING a compatible solver exists, but the inputs it
                               needs were not read
  STANDARD_PLAN_REFERENCE_INCOMPLETE  "per standard plan" with no plan number
  STANDARD_PLAN_SOLVER_REFUSED  the compatible solver raised on the read inputs
                               (e.g. a size outside its tables); its message is kept

It never generates reinforcement. The extracted parameters (H, L, type, ...)
and the drawing evidence are kept on the item for the estimator.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

STANDARD_PLAN_UNSUPPORTED = "STANDARD_PLAN_UNSUPPORTED"
STANDARD_PLAN_INCOMPATIBLE = "STANDARD_PLAN_INCOMPATIBLE"
STANDARD_PLAN_INPUTS_MISSING = "STANDARD_PLAN_INPUTS_MISSING"
STANDARD_PLAN_REFERENCE_INCOMPLETE = "STANDARD_PLAN_REFERENCE_INCOMPLETE"
STANDARD_PLAN_SOLVER_REFUSED = "STANDARD_PLAN_SOLVER_REFUSED"
STANDARD_PLAN_STATUSES = (STANDARD_PLAN_UNSUPPORTED, STANDARD_PLAN_INCOMPATIBLE,
                          STANDARD_PLAN_INPUTS_MISSING, STANDARD_PLAN_REFERENCE_INCOMPLETE,
                          STANDARD_PLAN_SOLVER_REFUSED)

# Which structure kinds each PRO standard-plan solver models. A plan code that
# maps to a solver of another kind is incompatible, never "close enough".
PLAN_STRUCTURE_KINDS: Dict[str, Tuple[str, ...]] = {
    "CALTRANS_D89A": ("headwall",),
    "CALTRANS_D89B": ("headwall",),
    "VISTA_WINGWALL": ("wingwall",),
    "G2_INLET": ("inlet",),
}

_AGENCY = r"(?:CAL\s*TRANS|CALTRANS|LACDPW|LADPW|SPPWC|APWA|COUNTY|CITY)"
_CODE = r"([A-Z]{1,2}\s?-?\s?\d{1,3}[A-Z]?|\d{3,4}-\d{1,2})"
_STD = r"(?:STD\.?|STANDARD)\s*(?:PLANS?|DRAWINGS?|DWGS?\.?|DETAILS?|SHEETS?)?"
_REF_RES = [
    re.compile(rf"\b(?:{_AGENCY}\s+)?{_STD}\s*,?\s*(?:NO\.?\s*)?{_CODE}(?![\w-])", re.I),
    re.compile(rf"\b({_AGENCY})\s+(?:{_STD}\s*)?(?:NO\.?\s*)?{_CODE}(?![\w-])", re.I),
]
_AGENCY_RE = re.compile(_AGENCY, re.I)
_BARE_REF_RE = re.compile(rf"\bPER\s+(?:{_AGENCY}\s+)?{_STD}\b", re.I)
_TYPE_RE = re.compile(r"\bTYPE\s+([A-Z]{1,2}\b|\d{1,2}\b)", re.I)
_KIND_WORDS = (("headwall", r"\bhead\s?walls?\b|\bendwalls?\b"),
               ("wingwall", r"\bwing\s?walls?\b"),
               ("inlet", r"\binlets?\b|\bcatch\s+basins?\b"),
               ("box_culvert", r"\bbox\s+culverts?\b|\bRCB\b"))
_TEXT_FIELDS = ("structure_label", "structure_ref", "element_label", "governing_detail_ref",
                "source_details", "location_ref", "evidence_text", "notes")


def _text(struct: Dict[str, Any]) -> str:
    return " | ".join(str(struct.get(f) or "") for f in _TEXT_FIELDS if struct.get(f))


def plan_references(struct: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every standard-plan reference written on the structure, in order:
    {"code": "D85", "agency": "CALTRANS", "type": "D", "verbatim": "..."}."""
    text = _text(struct)
    refs: List[Dict[str, Any]] = []
    cp = struct.get("caltrans_params")
    if isinstance(cp, dict) and cp.get("plan_code"):
        refs.append({"code": str(cp["plan_code"]).upper().replace("-", ""), "agency": None,
                     "type": None, "verbatim": f"caltrans_params.plan_code={cp['plan_code']}"})
    for rx in _REF_RES:
        for m in rx.finditer(text):
            raw_code = m.groups()[-1]
            code = re.sub(r"[\s-]", "", raw_code.upper()) if re.match(r"[A-Z]", raw_code, re.I) else raw_code
            agency_m = _AGENCY_RE.search(m.group(0))
            agency = re.sub(r"\s", "", agency_m.group(0).upper()) if agency_m else None
            tail = text[m.end():m.end() + 40]
            type_m = _TYPE_RE.search(tail)
            ref = {"code": code, "agency": agency, "type": type_m.group(1).upper() if type_m else None,
                   "verbatim": text[max(0, m.start()):m.end() + (type_m.end() if type_m else 0)].strip()}
            if not any(r["code"] == ref["code"] for r in refs):
                refs.append(ref)
    return refs


def structure_kind(struct: Dict[str, Any]) -> Optional[str]:
    et = str(struct.get("element_type") or "").lower()
    for kind, _ in _KIND_WORDS:
        if et.startswith(kind) or (kind == "box_culvert" and et in ("rcb",)):
            return kind
    if et in ("drainage_inlet", "catch_basin"):
        return "inlet"
    label = " ".join(str(struct.get(f) or "") for f in ("structure_label", "element_label", "structure_ref"))
    for kind, rx in _KIND_WORDS:
        if re.search(rx, label, re.I):
            return kind
    return None


def _solver_for(plan_code: str):
    try:
        from .parametric_plans import _ensure_solvers_loaded, list_solvers
        _ensure_solvers_loaded()
        return next((s for s in list_solvers() if getattr(s, "plan_code", None) == plan_code), None)
    except Exception:
        return None


def _extracted_params(struct: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k in ("dimensions", "caltrans_params", "cage_params"):
        if isinstance(struct.get(k), dict) and struct[k]:
            out[k] = {kk: vv for kk, vv in struct[k].items() if vv not in (None, "", [], {})}
    text = _text(struct)
    for name, rx in (("H", r"\bH\s*=\s*([\d'\"\-\s/]+?)(?=[,;)|]|\s+[A-Z]|$)"),
                     ("L", r"\bL\s*=\s*([\d'\"\-\s/]+?)(?=[,;)|]|\s+[A-Z]|$)"),
                     ("W", r"\bW\s*=\s*([\d'\"\-\s/]+?)(?=[,;)|]|\s+[A-Z]|$)")):
        m = re.search(rx, text)
        if m:
            out.setdefault("stated", {})[name] = m.group(1).strip()
    return out


def review_unsolved_standard_plan(struct: Dict[str, Any], plan_aliases: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The review item (see _review), its reason naming the structure: two
    structures on one detail (upstream / downstream headwall) stay two items."""
    item = _review(struct, plan_aliases)
    if item is not None and item.get("structure_label"):
        item["reason"] = f"{item['structure_label']}: {item['reason']}"
    return item


def _review(struct: Dict[str, Any], plan_aliases: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """
    The review item for a structure that references a standard plan but got
    no rows (no drawn callouts, no solver run, no other review item), or None.
    The struct is not modified here.
    """
    if struct.get("rebar_callouts") or struct.get("engine_refusal") or struct.get("parametric_plan") \
            or struct.get("parametric_plan_augment"):
        return None
    refs = plan_references(struct)
    text = _text(struct)
    if not refs and not _BARE_REF_RE.search(text):
        return None
    kind = structure_kind(struct)
    item: Dict[str, Any] = {
        "plan_code": None,
        "structure_ref": struct.get("structure_ref"),
        "structure_label": struct.get("structure_label") or struct.get("element_label"),
        "structure_kind": kind,
        "element_type": struct.get("element_type"),
        "standard_plan_references": refs,
        "extracted_params": _extracted_params(struct),
        "evidence": {f: struct.get(f) for f in ("evidence_text", "source_details", "governing_detail_ref",
                                                 "row_bbox", "bbox") if struct.get(f)},
        "problems": [],
        "withheld_callouts": [],
        "fabrication_rows": 0,
        "approval_ready": False,
    }
    if not refs:
        item.update(status=STANDARD_PLAN_REFERENCE_INCOMPLETE,
                    reason="reinforcement is 'per standard plan' but no plan number was read; "
                           "no reinforcement generated")
        return item
    ref = refs[0]
    item["plan_reference"] = ref["code"] if not ref["agency"] else f"{ref['agency']} {ref['code']}"
    plan_code = plan_aliases.get(ref["code"].upper())
    solver = _solver_for(plan_code) if plan_code else None
    if solver is None:
        item.update(status=STANDARD_PLAN_UNSUPPORTED, plan_code=plan_code,
                    reason=f"reinforcement is governed by {item['plan_reference']}"
                           + (f" Type {ref['type']}" if ref["type"] else "")
                           + "; PRO has no solver for this standard plan and the plan sheet is not on the "
                             "drawing. No reinforcement generated — detail from the standard plan")
        return item
    item["plan_code"] = plan_code
    kinds = PLAN_STRUCTURE_KINDS.get(plan_code)
    if kinds and kind and kind not in kinds:
        item.update(status=STANDARD_PLAN_INCOMPATIBLE,
                    reason=f"{item['plan_reference']}" + (f" Type {ref['type']}" if ref["type"] else "")
                           + f" is referenced for a {kind}, but PRO's {plan_code} solver models "
                           + "/".join(kinds) + " structures only; it was not run. No reinforcement "
                           "generated — detail from the standard plan")
        return item
    cp = struct.get("caltrans_params") if isinstance(struct.get("caltrans_params"), dict) else None
    if cp:
        dims = {k: v for k, v in cp.items() if k != "plan_code" and v is not None}
        try:
            rows = solver.solve(dims)
            err = None if rows else "solver returned no rows"
        except Exception as exc:  # the solver's own reason
            err = f"{type(exc).__name__}: {exc}"
        if err:
            item.update(status=STANDARD_PLAN_SOLVER_REFUSED,
                        reason=f"{item['plan_reference']} solver ({plan_code}) could not solve the read inputs "
                               f"{dims}: {err}. No reinforcement generated")
            return item
    item.update(status=STANDARD_PLAN_INPUTS_MISSING,
                reason=f"{item['plan_reference']} has a PRO solver ({plan_code}), but the inputs it needs "
                       f"were not read from the drawing (read: {sorted(item['extracted_params'])}). "
                       "No reinforcement generated")
    return item
