"""
Inlet release confirmation (docs/superpowers/specs/2026-12-03-inlet-release-confirmation-design.md).

A G Inlet whose height H was worked out (not printed) has every cut held
(``unverified_dimension: y_dim_ft``, src/vista_engine_adapter.GInletSolver). This module is
the only path that releases it, inside the same reviewer workflow as the cage clearances
(src/clearance_approval.py: same decisions table, reviewer, fingerprint and history):

  * Inlet height: ONE decision per inlet. The reviewer confirms the shown height or enters
    the right one (owner pick, 2026-12-03: confirm or correct). The pinned Classic G Inlet
    engine is re-run through the pipeline's own solver -> calculator -> gate path with that
    height, and ALL of the inlet's rows are released together, or none is.
  * Inlet count: a structure value. Entered (a whole number), it changes no row; it only
    sets how many inlets a total covers.

Never released (the reason is shown instead):
  * the stored rows cannot be reproduced from the stored inputs;
  * the height adds, drops or changes the size / shape of any bar;
  * any row cannot be matched to exactly one barlist row, has a revised length, or carries
    a restriction other than the height hold;
  * a G1 / G3 / G5 height past the 6'-6" standard maximum (a detailer decides).

Pure functions over stored artifacts and decision records. No model call, no writes.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .clearance_approval import (APPROVED_VALUE_TOKEN, STRUCTURE_FAMILY, _cell, _ft_in, _match_row,
                                 field_state, fingerprint)
from .fabrication_gate import restriction

INLET_FAMILY = "inlet"
HEIGHT, COUNT = "inlet_height_in", "inlet_count"
TEMPLATE = "G Inlet"
HOLD_TOKEN, HOLD_FIELD = "unverified_dimension", "y_dim_ft"
FIXED_BOX = ("G1", "G3", "G5")
STANDARD_MAX_IN = 78.0          # 6'-6": Caltrans D72B maximum for the fixed-box types
MIN_IN, MAX_IN = 24.0, 144.0    # the range the inlet read accepts (2 to 12 ft)
HEIGHT_SPEC = {"kind": "enter", "unit": "in", "min": MIN_IN}
COUNT_SPEC = {"kind": "enter", "unit": "inlets", "min": 1.0, "max": 500.0, "integer": True}

# Columns a re-run may change. Identity (page, structure, mark, size, shape) never changes.
PATCH_COLUMNS = ("Quantity", "Description", "Location", "BendType", "BendChartType", "DimA", "DimB", "DimC",
                 "DimD", "DimG", "HookLeft", "HookRight", "Length", "EstimatedCutLength", "FabricatorCutLength",
                 "JipDeduction", "CutLength", "CutLengthRaw", "CutLengthFinal", "NeedsReview",
                 "NeedsReviewReason", "EngineGeometryJson")
# Columns the stored rows must reproduce exactly before anything is built on them.
_REPRODUCE = ("Quantity", "BendChartType", "DimA", "DimB", "DimC", "DimD", "DimG", "EstimatedCutLength")


def is_inlet(s: Dict[str, Any]) -> bool:
    return str((s.get("engine") or {}).get("template") or "") == TEMPLATE


def _height_pv(s: Dict[str, Any]) -> Dict[str, Any]:
    return (s.get("provenance") or {}).get(HOLD_FIELD) or {}


def height_open(s: Dict[str, Any]) -> bool:
    """The inlet read set a height that is not printed, and its rows are held on it."""
    pv = _height_pv(s)
    held = any(HOLD_FIELD in ((b.get("fabrication_withheld") or {}).get("fields") or [])
               for b in s.get("bars") or [])
    return pv.get("source") == "inlet_read" and pv.get("class") != "OBSERVED" and held


def count_open(s: Dict[str, Any]) -> bool:
    c = s.get("structure_count")
    return isinstance(c, dict) and c.get("value") is not None and c.get("class") != "OBSERVED"


def height_state(s: Dict[str, Any]) -> Dict[str, Any]:
    pv = _height_pv(s)
    inlet_type = str((s.get("inputs") or {}).get("inlet_type") or "").upper()
    top = STANDARD_MAX_IN if inlet_type in FIXED_BOX else MAX_IN
    v = round(float(pv["value"]) * 12.0, 2) if pv.get("value") is not None else None
    return {"field": HEIGHT, "label": "Inlet height", **HEIGHT_SPEC, "max": top, "options": [],
            "value": v, "value_in": v, "class": pv.get("class"),
            "source": "unresolved" if pv.get("class") in (None, "UNRESOLVED", "REVIEW") else "inferred",
            "why": pv.get("evidence"), "source_ref": pv.get("evidence"),
            "standard_max_in": STANDARD_MAX_IN if inlet_type in FIXED_BOX else None}


def count_state(s: Dict[str, Any]) -> Dict[str, Any]:
    c = s.get("structure_count") or {}
    return {"field": COUNT, "label": "Inlet count", **COUNT_SPEC, "options": [], "value": c.get("value"),
            "class": c.get("class"), "source": "inferred", "why": c.get("evidence"), "source_ref": c.get("evidence")}


def bar_set_change(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> List[str]:
    """Bars a re-run adds or drops, by (mark, size, shape). Empty when the set is the same."""
    def keys(rows: List[Dict[str, Any]]) -> List[Tuple[str, str, str]]:
        return [(str(r.get("mark") or ""), str(r.get("size") or ""), str(r.get("shape") or "")) for r in rows]
    a, b = keys(before), keys(after)
    return ([f"{' '.join(k)} dropped" for k in a if k not in b] +
            [f"{' '.join(k)} added" for k in b if k not in a])


def _norm(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v).strip()


def engine_rows(s: Dict[str, Any], h_ft: float) -> List[Dict[str, Any]]:
    """The inlet's barlist rows at height ``h_ft``, built the way a printed-height job is:
    solver (pinned Classic G Inlet) -> calculator -> fabrication gate -> barlist row."""
    from .bar_takeoff import convert_barlist_to_records
    from .export import bar_row
    from .fabrication_gate import gate_records
    from .parametric_dispatcher import apply_parametric_solvers
    from .rebar_calculator import generate_full_barlist
    inp = s.get("inputs") or {}
    params: Dict[str, Any] = {"plan_code": "G_INLET", "inlet_type": inp.get("inlet_type"), "H_ft": h_ft,
                              "h_trust": "OBSERVED", "h_evidence": "reviewer decision"}
    if inp.get("wall_thick_in") is not None:
        params["T_in"] = inp["wall_thick_in"]
    if str(inp.get("inlet_type") or "").upper() not in FIXED_BOX:
        params.update(L1_ft=inp.get("x_dim_ft"), grate_type=inp.get("grate_type"))
    struct = {"structure_label": s.get("structure_label"), "structure_ref": s.get("structure_ref"),
              "element_type": "inlet", "page_number": s.get("page_number"), "dimensions": {},
              "rebar_callouts": [], "caltrans_params": params,
              "inlet_read": {"marks": [], "height": {"class": "OBSERVED"}}}
    ex = apply_parametric_solvers({"structures": [struct]}, None)
    out = ex["structures"][0]
    if isinstance(out.get("engine_refusal"), dict) or not out.get("rebar_callouts"):
        raise ValueError("the G Inlet engine does not accept this height")
    bars = convert_barlist_to_records(generate_full_barlist(ex), "reviewer", int(s.get("page_number") or 1))
    gate_records(bars)
    return [bar_row(b) for b in bars]


def _by_key(rows: List[Dict[str, Any]]) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in rows:
        k = (_norm(r.get("BarMark")), _norm(r.get("BarSize")), _norm(r.get("BarShape")))
        if k in out:
            raise ValueError(f"two engine rows share mark {k[0]} {k[1]} {k[2]}")
        out[k] = r
    return out


def _only_the_height_hold(reason: str) -> List[str]:
    """Restrictions on a stored row other than the inlet height hold."""
    toks = set((restriction(reason) or {}).get("tokens") or [])
    other = sorted(t for t in toks if t != HOLD_TOKEN)
    if HOLD_TOKEN in toks and str(reason).count(f"{HOLD_TOKEN}:") != str(reason).count(f"{HOLD_TOKEN}: {HOLD_FIELD}"):
        other.append(f"{HOLD_TOKEN} (another dimension)")
    return other


def _approved_line(head: Dict[str, Any], s: Dict[str, Any]) -> str:
    v = float(head["value_in"])
    pv = _height_pv(s)
    was = pv.get("value")
    shown = "" if was is None else f"; shown {_ft_in(float(was) * 12.0)}"
    return (f"{APPROVED_VALUE_TOKEN}: inlet height {_ft_in(v)} (inlet read: {pv.get('evidence') or 'no evidence'}"
            f"{shown}); approved by {head['reviewer_id']} at {head['decided_at']} (decision #{head['id']})")


def release_patches(s: Dict[str, Any], rows: List[Dict[str, Any]], head: Dict[str, Any],
                    revised: set) -> Tuple[Dict[int, Dict[str, Any]], List[str]]:
    """({row index: patch}, blockers) for the whole inlet at the approved height.
    Any blocker means no patch at all: the inlet is released whole or not at all."""
    blockers: List[str] = []
    bars = s.get("bars") or []
    idxs = [_match_row(s, b, rows) for b in bars]
    if any(i is None for i in idxs):
        blockers.append(f"{sum(i is None for i in idxs)} of the inlet's bars could not be matched to exactly "
                        "one barlist row")
    if any(i in revised for i in idxs if i is not None):
        blockers.append("a row of this inlet has a revised length; an approval does not apply to it")
    for i in idxs:
        if i is not None:
            other = _only_the_height_hold(_cell(rows[i], "NeedsReviewReason"))
            if other:
                blockers.append(f"{', '.join(other)}: row {_cell(rows[i], 'BarMark')} is also restricted for "
                                "another reason")
    found: List[int] = [i for i in idxs if i is not None]
    if blockers:
        return {}, blockers
    h = _height_pv(s).get("value", (s.get("inputs") or {}).get(HOLD_FIELD))
    if not isinstance(h, (int, float)) or isinstance(h, bool):
        return {}, ["the stored inlet height is missing; re-run the job before approving"]
    stored_h = float(h)
    try:
        base = _by_key(engine_rows(s, stored_h))
    except Exception as exc:                       # noqa: BLE001 — never release on an engine problem
        return {}, [f"the engine no longer accepts the stored inputs ({exc})"]
    stored = {(_cell(rows[i], "BarMark"), _cell(rows[i], "BarSize"), _cell(rows[i], "BarShape")): rows[i]
              for i in found}
    # A held straight bar has DimB blank: there DimB restates the cut (src/fabrication_gate).
    if set(base) != set(stored) or any(_norm(base[k].get(c)) != _norm(stored[k].get(c))
                                       for k in base for c in _REPRODUCE
                                       if not (c == "DimB" and k[2] == "straight")):
        return {}, ["the stored calculation could not be reproduced from the stored inputs; re-run the job "
                    "before approving"]
    try:
        v_in = float(head["value_in"])
        # Confirming the shown value (rounded to 0.01") re-runs the exact stored height.
        new_h = stored_h if abs(v_in - round(stored_h * 12.0, 2)) < 0.005 else v_in / 12.0
        after = _by_key(engine_rows(s, new_h))
    except Exception as exc:                       # noqa: BLE001
        return {}, [f"the engine refuses the approved height ({exc})"]
    changed = bar_set_change([{"mark": k[0], "size": k[1], "shape": k[2]} for k in base],
                             [{"mark": k[0], "size": k[1], "shape": k[2]} for k in after])
    if changed:
        return {}, ["the approved height changes which bars the inlet has (" + ", ".join(changed) + "); "
                    "re-run the job with it"]
    line = _approved_line(head, s)
    patches: Dict[int, Dict[str, Any]] = {}
    for i in found:
        new = after[(_cell(rows[i], "BarMark"), _cell(rows[i], "BarSize"), _cell(rows[i], "BarShape"))]
        left = restriction(new.get("NeedsReviewReason"))
        if left or not _norm(new.get("CutLengthFinal")):
            return {}, [f"row {_cell(rows[i], 'BarMark')} is still restricted at the approved height "
                        f"({', '.join((left or {}).get('tokens') or ['no cut length'])})"]
        # Only the cells the approved height changes; the rest keep exactly what the job wrote.
        patch = {c: ("" if new.get(c) is None else new.get(c)) for c in PATCH_COLUMNS
                 if _norm(new.get(c)) != _norm(rows[i].get(c))}
        if "Quantity" in patch:
            q = _norm(patch["Quantity"])
            patch["Quantity"] = int(q) if q.isdigit() else q
        reason = _norm(new.get("NeedsReviewReason"))
        patch["NeedsReviewReason"] = f"{reason} | {line}" if reason else line
        patch["NeedsReview"] = True
        patches[int(i)] = patch
    return patches, []


def _head_fields(head: Optional[Dict[str, Any]], st: str) -> Dict[str, Any]:
    return {"needs_approval": True, "state": st, "head_id": int(head["id"]) if head else None,
            "approved_value_in": head["value_in"] if st == "approved" and head else None,
            "decided_by": head["reviewer_id"] if head else None, "decided_at": head["decided_at"] if head else None}


def _item(job_id: str, s: Dict[str, Any], key: str, family: str, label: str, dim: Dict[str, Any],
          fp: str, revision: Optional[str], effective: Dict[str, Any], outcome: Dict[str, Any],
          patches: Optional[Dict[int, Dict[str, Any]]]) -> Dict[str, Any]:
    return {
        "structure_key": key, "structure_ref": s.get("structure_ref"), "structure_label": s.get("structure_label"),
        "page_number": s.get("page_number"), "family": family, "family_label": label,
        "row_idx": None, "bar": None, "estimated_length": None, "extent": None, "clearances": [dim],
        "evidence": {"text": dim.get("why"), "bbox": None, "approximate": [], "page": s.get("page_number"),
                     "review_reasons": []},
        "other_restrictions": [], "calc_fingerprint": fp, "drawing_revision": revision, "outcome": outcome,
        "approvals_in_force": {f: {k: a[k] for k in ("id", "value_in", "reviewer_id", "reviewer_kind",
                                                         "decided_at", "reason")} for f, a in effective.items()},
        "_effective": effective, "_reason": "", "_structure": s, "_calc": None, "_patches": patches,
    }


def inlet_items(job: Dict[str, Any], s: Dict[str, Any], key: str, rows: List[Dict[str, Any]],
                heads: Dict[Tuple[str, str, str], Dict[str, Any]], revision: Optional[str],
                revised: set) -> List[Dict[str, Any]]:
    """The held values of one inlet: its height (all rows) and its count (no row)."""
    job_id = str(job.get("job_id"))
    out: List[Dict[str, Any]] = []
    if height_open(s):
        fp = fingerprint(job_id, s, INLET_FAMILY, "", revision)
        head = heads.get((key, INLET_FAMILY, HEIGHT))
        st = field_state(head, fp)
        dim = {**height_state(s), **_head_fields(head, st)}
        effective: Dict[str, Dict[str, Any]] = {HEIGHT: head} if st == "approved" and head else {}
        blockers: List[str] = []
        patches: Dict[int, Dict[str, Any]] = {}
        if revision is None:
            blockers.append("the job's drawing file is not available, so a decision cannot be tied to a revision")
        if not effective:
            blockers.append("inlet height has no approval in force")
        elif not blockers:
            v = float(effective[HEIGHT]["value_in"])
            if not (dim["min"] <= v <= dim["max"]):
                blockers.append(f"inlet height {_ft_in(v)} is outside {_ft_in(dim['min'])} to {_ft_in(dim['max'])}"
                                + (" (the standard maximum for this type; a detailer decides)"
                                   if dim.get("standard_max_in") else ""))
            else:
                patches, blockers = release_patches(s, rows, effective[HEIGHT], revised)
        out.append(_item(job_id, s, key, INLET_FAMILY, "Inlet height (all bars of this inlet)", dim, fp, revision,
                         effective, {"released": bool(patches) and not blockers, "cut_length": None,
                                     "cut_length_in": None, "rows": len(s.get("bars") or []),
                                     "blockers": blockers}, patches if not blockers else {}))
    if count_open(s):
        fp = fingerprint(job_id, s, STRUCTURE_FAMILY, "", revision)
        head = heads.get((key, STRUCTURE_FAMILY, COUNT))
        st = field_state(head, fp)
        dim = {**count_state(s), **_head_fields(head, st)}
        effective = {COUNT: head} if st == "approved" and head else {}  # type: Dict[str, Dict[str, Any]]
        blockers = []
        if revision is None:
            blockers.append("the job's drawing file is not available, so a decision cannot be tied to a revision")
        if not effective:
            blockers.append("inlet count has no approval in force")
        count = int(round(float(effective[COUNT]["value_in"]))) if effective and not blockers else None
        out.append(_item(job_id, s, key, STRUCTURE_FAMILY, "Inlet count", dim, fp, revision, effective,
                         {"released": count is not None, "cut_length": None, "cut_length_in": None,
                          "inlet_count": count, "blockers": blockers}, None))
    return out


def unchecked_item(job: Dict[str, Any], s: Dict[str, Any], key: str, revision: Optional[str],
                   exc: Exception) -> Dict[str, Any]:
    """The inlet as one held item when its values could not be checked: nothing releases,
    the reason is shown, and the job's other approvals are unaffected."""
    dim = {"field": HEIGHT, "label": "Inlet height", **HEIGHT_SPEC, "max": MAX_IN, "options": [],
           "value": None, "class": None, "source": "unresolved", "why": None, "source_ref": None,
           "needs_approval": False, "state": "unavailable", "head_id": None, "approved_value_in": None,
           "decided_by": None, "decided_at": None}
    return _item(str(job.get("job_id")), s, key, INLET_FAMILY, "Inlet height (all bars of this inlet)", dim, "",
                 revision, {}, {"released": False, "cut_length": None, "cut_length_in": None,
                                "rows": len(s.get("bars") or []),
                                "blockers": [f"the inlet's held values could not be checked ({exc}); its cuts "
                                             "stay withheld"]}, {})
