"""
Engineering clearance approval: the reviewer workflow for an end clearance the
drawing does not state.

The cage engine cuts a circular vertical / rectangular longitudinal at
``extent - top clearance - bottom clearance``. When the drawing is silent on a
clearance the engine runs its 3" default and the cut is WITHHELD
(``shop_default_not_on_drawing``; cage_engine.fabrication_withheld). This module
is the only way that cut is released inside the application:

  1. ``pending_items``   what is withheld, with its evidence, and why
  2. ``validate``        a reviewer's decision (value, cage, freshness)
  3. ``recalculate``     the deterministic engine, with the approved value sent
                         through the engine's own reviewer-decision functions
                         (cage_engine.accepted_end_clearances / apply_accepted_clearance)
  4. ``row_patches``     the barlist rows a release changes, for every output

What it never does:
  * read a model output as an approval (decisions come only from the append-only
    ``clearance_approvals`` table, written from an authenticated request);
  * treat "Accept flagged" as an approval (Accept writes a NeedsReview override,
    nothing here reads it);
  * release a cut that has ANY other fabrication restriction, a revised length,
    or a stored calculation it cannot reproduce exactly;
  * keep an approval in force after the cage's engineering inputs change: every
    decision is bound to a fingerprint of those inputs and of the drawing file,
    and one that no longer matches is history, not authority.

Pure functions over stored artifacts (classic_barlist.json, barlist.csv rows)
and decision records. No model call, no network, no writes.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .cage_engine import (COMPANY_STANDARD, SHOP_DEFAULT_TOKEN, _END_CLEARANCE_NAMES, _END_CLEARANCE_ROWS,
                          _END_CLEARANCES, accepted_end_clearances, apply_accepted_clearance,
                          fabrication_withheld, run_classic_engine)
from .derived_recalc import ESTIMATE_LABEL, _format_inches_with_step
from .fabrication_gate import restriction, tokens_of

END_FIELDS: Tuple[str, ...] = tuple(_END_CLEARANCES)
FAMILIES: Dict[str, str] = {"rule_cage_verticals": "Circular cage vertical bars",
                            "rule_rect_cage_longs": "Rectangular cage longitudinal bars"}
assert set(FAMILIES) == set(_END_CLEARANCE_ROWS)
EXTENT_FIELD = {"rule_cage_verticals": "cage_depth_ft", "rule_rect_cage_longs": "cage_length_ft"}
FIELD_NAMES = dict(_END_CLEARANCE_NAMES)
ENGINE_DEFAULT_IN = 3.0
# The range the cage engine accepts for an end clearance (param_solver_bridge).
MIN_CLEAR_IN, MAX_CLEAR_IN = 0.0, 12.0
APPROVED_TOKEN = "clearance_approved"          # marks a released row; NOT a restriction token
MAX_REASON_CHARS = 500

# Columns a released row gains (a straight bar: every length column restates the cut).
_LENGTH_COLUMNS = ("Length", "DimB", "EstimatedCutLength", "FabricatorCutLength",
                   "CutLength", "CutLengthRaw", "CutLengthFinal")


class DecisionError(ValueError):
    """A decision that must not be recorded. ``status`` is the HTTP status to answer with."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


# ── stored artifacts ──────────────────────────────────────────────────────────

def load_structures(out_dir: Any) -> List[Dict[str, Any]]:
    """Engine structures as written by the pipeline (classic_barlist.json), or []."""
    p = Path(str(out_dir)) / "classic_barlist.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [s for s in (data.get("structures") or []) if isinstance(s, dict)]


def drawing_revision(job: Dict[str, Any]) -> Optional[str]:
    """sha256 of the job's drawing file: the revision an approval is tied to. None when
    the file is not there (then nothing can be approved)."""
    p = Path(str(job.get("pdf_path") or ""))
    try:
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def structure_key(s: Dict[str, Any]) -> str:
    return f"{_page(s.get('page_number'))}|{s.get('structure_ref') or ''}|{s.get('structure_label') or ''}"


def _page(v: Any) -> str:
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return str(v or "").strip()


def _cell(row: Dict[str, Any], col: str) -> str:
    v = row.get(col)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v).strip()


def _match_row(s: Dict[str, Any], bar: Dict[str, Any], rows: List[Dict[str, Any]]) -> Optional[int]:
    """Index of the ONE barlist row this engine bar was written as, or None.
    Ambiguity (two rows, or none) is never resolved by guessing."""
    r = bar.get("row") or {}
    hits = [i for i, c in enumerate(rows)
            if _page(c.get("PageNumber")) == _page(s.get("page_number"))
            and _cell(c, "StructureRef") == str(s.get("structure_ref") or "").strip()
            and _cell(c, "StructureLabel") == str(s.get("structure_label") or "").strip()
            and _cell(c, "BarMark") == str(r.get("mark") or "").strip()
            and _cell(c, "BarSize") == str(r.get("size") or "").strip()
            and _cell(c, "BarShape").lower() in ("straight", "str")]
    return hits[0] if len(hits) == 1 else None


def fingerprint(job_id: str, s: Dict[str, Any], family: str, row_reason: str, revision: Optional[str]) -> str:
    """Identity of the calculation a decision is made on: the job, the drawing file, the
    whole cage as the engine ran it (inputs, provenance, authority, every bar and its
    restrictions) and the pipeline's own review reason for the row. Any change to any of
    these produces a different value, and decisions made on the old one stop applying."""
    body = {
        "job_id": job_id, "drawing_revision": revision, "structure_key": structure_key(s), "family": family,
        "contract_version": s.get("contract_version"), "engine": s.get("engine"),
        "inputs": s.get("inputs"), "provenance": s.get("provenance"),
        "dimension_authority": s.get("dimension_authority"), "engine_warnings": s.get("engine_warnings"),
        "bars": [{"row": b.get("row"), "assumptions": b.get("assumptions"),
                  "review_reasons": b.get("review_reasons"), "fabrication_withheld": b.get("fabrication_withheld")}
                 for b in s.get("bars") or []],
        "row_reason": row_reason,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ── decisions ────────────────────────────────────────────────────────────────

def latest_decisions(decisions: List[Dict[str, Any]]) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """The head decision per (structure_key, family, field). Earlier ones are history."""
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for d in sorted(decisions, key=lambda d: int(d["id"])):
        out[(d["structure_key"], d["family"], d["field"])] = d
    return out


def field_state(head: Optional[Dict[str, Any]], fp: str) -> str:
    """missing | approved | superseded | revoked. Only ``approved`` authorises anything."""
    if not head:
        return "missing"
    if head["action"] == "revoke":
        return "revoked"
    return "approved" if head["calc_fingerprint"] == fp else "superseded"


def validate_value(value: Any) -> float:
    """The clearance in inches, or DecisionError. Never repaired or rounded."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DecisionError(422, "Clearance must be a number of inches (for example 3 or 2.5).")
    v = float(value)
    if math.isnan(v) or math.isinf(v):
        raise DecisionError(422, "Clearance must be a finite number of inches.")
    if not (MIN_CLEAR_IN <= v <= MAX_CLEAR_IN):
        raise DecisionError(422, f"Clearance must be between {MIN_CLEAR_IN:g} and {MAX_CLEAR_IN:g} inches "
                                 f"(the range the cage engine accepts).")
    return v


def validate_reason(reason: Any) -> str:
    text = " ".join(str(reason or "").split())
    if len(text) < 3:
        raise DecisionError(422, "A reason is required (where the value comes from).")
    if len(text) > MAX_REASON_CHARS:
        raise DecisionError(422, f"Reason is limited to {MAX_REASON_CHARS} characters.")
    return text


# ── recalculation ────────────────────────────────────────────────────────────

def _engine_rows(inputs: Dict[str, Any], family: str) -> list:
    if family == "rule_rect_cage_longs":
        from vistadetail.engine.templates.rectangular_cage import RectangularCageTemplate
        rows, _w = run_classic_engine(inputs, RectangularCageTemplate())
    else:
        rows, _w = run_classic_engine(inputs)
    return rows


def _one(rows: list, family: str, mark: Any) -> Any:
    hits = [r for r in rows if getattr(r, "source_rule", "") == family
            and str(getattr(r, "mark", "") or "") == str(mark or "")]
    return hits[0] if len(hits) == 1 else None


def _row_signature(r: Any) -> Tuple[Any, ...]:
    legs = tuple(getattr(r, f"leg_{L}_in", None) for L in "abcdgjko")
    return (getattr(r, "size", None), getattr(r, "qty", None), getattr(r, "length_in", None),
            getattr(r, "shape", None), getattr(r, "notes", None), legs)


def _other_rows_changed(before: list, after: list, family: str) -> List[str]:
    """Marks of the cage's OTHER bars whose engine output differs between two runs."""
    def by_key(rows: list) -> Dict[Tuple[str, str], Tuple[Any, ...]]:
        return {(str(getattr(r, "source_rule", "")), str(getattr(r, "mark", ""))): _row_signature(r)
                for r in rows if getattr(r, "source_rule", "") != family}
    a, b = by_key(before), by_key(after)
    return sorted({f"{mark or rule}" for (rule, mark) in set(a) | set(b) if a.get((rule, mark)) != b.get((rule, mark))})


def defaulted_fields(s: Dict[str, Any]) -> List[str]:
    """End clearances this cage ran on the engine default with no approval in the pipeline."""
    prov = s.get("provenance") or {}
    return [f for f in END_FIELDS if (prov.get(f) or {}).get("class") == COMPANY_STANDARD
            and not (prov.get(f) or {}).get("accepted_by")]


def recalculate(s: Dict[str, Any], bar: Dict[str, Any], family: str,
                approvals: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Re-run the deterministic engine with the approved clearances.

    Returns {"length_in", "blockers": [...]}. ``length_in`` is None unless every check
    passes:
      * the stored calculation is reproduced exactly from the stored inputs first, so a
        stored row the engine would no longer produce is never built on;
      * each defaulted clearance has an approval the engine's reviewer channel accepts
        (a named value and a named person);
      * the engine's own withholding rule, run on the stored provenance with only the
        approved clearances changed, has nothing left to withhold;
      * size and quantity are unchanged and the bar has a positive length.
    """
    blockers: List[str] = []
    stored = bar.get("row") or {}
    inputs = dict(s.get("inputs") or {})
    try:
        base_rows = _engine_rows(inputs, family)
        base = _one(base_rows, family, stored.get("mark"))
    except Exception as exc:                      # the engine refuses the stored inputs
        return {"length_in": None, "blockers": [f"the engine no longer accepts the stored inputs ({exc})"]}
    if base is None or stored.get("length_in") is None or \
            abs(float(base.length_in) - float(stored["length_in"])) > 1e-6 or \
            str(base.size) != str(stored.get("size")) or int(base.qty) != int(stored.get("qty") or -1):
        return {"length_in": None, "blockers": ["the stored calculation could not be reproduced from the stored "
                                                "inputs; re-run the job before approving"]}

    fields = defaulted_fields(s)
    accepted = accepted_end_clearances({"_accepted": {
        f: {"value": a.get("value_in"), "accepted_by": a.get("reviewer_id"), "note": a.get("reason"),
            "accepted_at": a.get("decided_at")} for f, a in approvals.items() if f in fields}})
    for f in fields:
        if f not in accepted:
            blockers.append(f"{FIELD_NAMES[f]} has no approval in force")
    if blockers:
        return {"length_in": None, "blockers": blockers}

    provenance = copy.deepcopy(s.get("provenance") or {})
    assumptions = [a for a in copy.deepcopy(bar.get("assumptions") or []) if a.get("field") not in fields]
    for f in fields:
        apply_accepted_clearance(f, accepted[f], inputs, provenance, assumptions, (family,))
    try:
        after = _engine_rows(inputs, family)
        row = _one(after, family, stored.get("mark"))
    except Exception as exc:
        return {"length_in": None, "blockers": [f"the engine refuses the approved value ({exc})"]}
    # The clearances also set the run the rings / ties / spiral are spaced along. Only this
    # family's row is re-issued here, so if the approved value changes ANY other bar of the
    # cage, releasing this cut would ship a cage whose rows disagree with each other.
    changed = _other_rows_changed(base_rows, after, family)
    if changed:
        return {"length_in": None, "blockers": [
            "the approved clearance also changes other bars of this cage (" + ", ".join(changed) + "), which "
            "were calculated with the engine default; the job must be re-run with this clearance before any "
            "of its cuts is released"]}
    if row is None:
        return {"length_in": None, "blockers": ["the engine did not produce this bar with the approved value"]}
    if str(row.size) != str(stored.get("size")) or int(row.qty) != int(stored.get("qty") or -1):
        blockers.append("bar size or quantity changed with the approved value")
    if not (float(row.length_in) > 0):
        blockers.append("the approved clearances leave no bar length")
    still = fabrication_withheld(row, provenance, assumptions)
    if still:
        blockers.append(f"{still.get('token')}: {still.get('why')}")
    return {"length_in": None if blockers else float(row.length_in), "blockers": blockers}


# ── review reason ────────────────────────────────────────────────────────────

_BLANK_CUT_WORDS = ("missing_or_bad_cut_length", "zero_length")


def approved_reason(reason: str, approvals: Dict[str, Dict[str, Any]]) -> str:
    """The row's review reason once its clearances are approved: the clearance withholding
    clause and the estimate label go, each approved clearance says who approved what, and
    EVERYTHING ELSE the pipeline wrote stays, so any other restriction still restricts."""
    out: List[str] = []
    for clause in [c.strip() for c in str(reason or "").split(" | ") if c.strip()]:
        if clause.startswith(ESTIMATE_LABEL):
            continue
        head = clause.split(f"{SHOP_DEFAULT_TOKEN}:", 1)
        if len(head) == 2 and "clearance" in head[1] and "not stated on the drawing" in head[1]:
            keep = " ".join(w for w in head[0].split() if w not in _BLANK_CUT_WORDS)
            if keep:
                out.append(keep)
            continue
        field = next((f for f in approvals if clause.startswith(f"company_standard: {f}")), None)
        if field:
            continue
        out.append(clause)
    for f in END_FIELDS:
        a = approvals.get(f)
        if a:
            out.append(f"{APPROVED_TOKEN}: {FIELD_NAMES[f]} {float(a['value_in']):g}\" is not on the drawing; "
                       f"approved by {a['reviewer_id']} at {a['decided_at']} (decision #{a['id']})")
    return " | ".join(out)


# ── the review view ──────────────────────────────────────────────────────────

def _dimension(s: Dict[str, Any], field: str) -> Dict[str, Any]:
    pv = (s.get("provenance") or {}).get(field) or {}
    cls = pv.get("class")
    on_drawing = cls == "OBSERVED" and not pv.get("assumed")
    return {"field": field, "value": pv.get("value", (s.get("inputs") or {}).get(field)), "class": cls,
            "source": ("drawing" if on_drawing else "company_default" if cls == COMPANY_STANDARD
                       else "unresolved" if cls == "UNRESOLVED" else "inferred"),
            "authority": pv.get("authority"), "verbatim": pv.get("verbatim"),
            "source_ref": pv.get("source_ref") or pv.get("evidence")}


def pending_items(job: Dict[str, Any], rows: List[Dict[str, Any]], decisions: List[Dict[str, Any]],
                  overrides: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every vertical / longitudinal family whose cut rests on a defaulted end clearance.

    ``rows`` are the pipeline's own barlist rows (no overrides, no patches). Each item
    carries the evidence a reviewer needs, the state of each missing clearance, and the
    outcome: the released length, or exactly what still withholds the cut.
    """
    revision = drawing_revision(job)
    heads = latest_decisions(decisions)
    revised = {int(o["row_idx"]) for o in overrides or [] if o.get("field") == "Length"}
    items: List[Dict[str, Any]] = []
    for s in load_structures(job.get("out_dir")):
        missing = defaulted_fields(s)
        if not missing:
            continue
        key = structure_key(s)
        for bar in s.get("bars") or []:
            r = bar.get("row") or {}
            family = str(r.get("source_rule") or "")
            if family not in FAMILIES:
                continue
            idx = _match_row(s, bar, rows)
            row = rows[idx] if idx is not None else {}
            reason = _cell(row, "NeedsReviewReason")
            fp = fingerprint(str(job.get("job_id")), s, family, reason, revision)
            states, effective = [], {}
            for f in END_FIELDS:
                dim = _dimension(s, f)
                if f in missing:
                    head = heads.get((key, family, f))
                    st = field_state(head, fp)
                    if st == "approved":
                        effective[f] = head
                    dim.update({"needs_approval": True, "state": st, "engine_default_in": ENGINE_DEFAULT_IN,
                                "head_id": int(head["id"]) if head else None,
                                "approved_value_in": head["value_in"] if st == "approved" else None,
                                "decided_by": head["reviewer_id"] if head else None,
                                "decided_at": head["decided_at"] if head else None})
                else:
                    dim.update({"needs_approval": False, "state": "stated"})
                states.append(dim)

            blockers: List[str] = []
            if idx is None:
                blockers.append("this bar could not be matched to exactly one barlist row")
            if revision is None:
                blockers.append("the job's drawing file is not available, so a decision cannot be tied to a revision")
            if idx in revised:
                blockers.append("this row has a revised length; a clearance approval does not apply to it")
            stored_w = bar.get("fabrication_withheld") or {}
            if stored_w and not (stored_w.get("token") == SHOP_DEFAULT_TOKEN
                                 and set(stored_w.get("fields") or [stored_w.get("field")]) <= set(END_FIELDS)):
                blockers.append(f"{stored_w.get('token')}: {stored_w.get('why')}")
            length_in = None
            if len(effective) == len(missing) and not blockers:
                calc = recalculate(s, bar, family, effective)
                blockers += calc["blockers"]
                if not blockers:
                    left = restriction(approved_reason(reason, effective))
                    if left:
                        blockers += [f"{t}: this row is also restricted for another reason" for t in left["tokens"]]
                    else:
                        length_in = calc["length_in"]
            else:
                blockers += [f"{FIELD_NAMES[f]} has no approval in force" for f in missing if f not in effective]
            other = sorted(set(tokens_of(reason)) & set((restriction(reason) or {}).get("tokens", []))
                           - {SHOP_DEFAULT_TOKEN})
            items.append({
                "structure_key": key, "structure_ref": s.get("structure_ref"),
                "structure_label": s.get("structure_label"), "page_number": s.get("page_number"),
                "family": family, "family_label": FAMILIES[family],
                "row_idx": idx,
                "bar": {"mark": r.get("mark"), "size": r.get("size"), "quantity": r.get("qty"),
                        "shape": "straight"},
                "estimated_length": _format_inches_with_step(float(r["length_in"]), step_in=0.25)
                if r.get("length_in") is not None else None,
                "extent": _dimension(s, EXTENT_FIELD[family]),
                "clearances": states,
                "evidence": {"text": _cell(row, "EvidenceText") or None, "bbox": _cell(row, "BBox") or None,
                             "page": s.get("page_number"), "review_reasons": bar.get("review_reasons") or []},
                "other_restrictions": other,
                "calc_fingerprint": fp, "drawing_revision": revision,
                "outcome": {"released": length_in is not None,
                            "cut_length": _format_inches_with_step(length_in, step_in=0.25)
                            if length_in is not None else None,
                            "cut_length_in": length_in, "blockers": blockers},
                "approvals_in_force": {f: {k: a[k] for k in ("id", "value_in", "reviewer_id", "reviewer_kind",
                                                                 "decided_at", "reason")}
                                       for f, a in effective.items()},
                "_effective": effective, "_reason": reason,
            })
    return items


def row_patches(items: List[Dict[str, Any]]) -> Dict[int, Dict[str, str]]:
    """{row index: {column: value}} for every RELEASED row. A row that is not released
    is not in the result and stays exactly as the pipeline wrote it: withheld."""
    out: Dict[int, Dict[str, str]] = {}
    for it in items:
        if not it["outcome"]["released"] or it["row_idx"] is None:
            continue
        cut = it["outcome"]["cut_length"]
        patch = {c: cut for c in _LENGTH_COLUMNS}
        patch["NeedsReviewReason"] = approved_reason(it["_reason"], it["_effective"])
        out[int(it["row_idx"])] = patch
    return out


def public_item(item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in item.items() if not k.startswith("_")}


_SAFE_ID_RE = re.compile(r"[A-Za-z0-9_.:\-]{1,128}")


def clean_request_id(value: Any) -> str:
    text = str(value or "")
    if not _SAFE_ID_RE.fullmatch(text) or len(text) < 8:
        raise DecisionError(422, "request_id must be 8-128 characters (letters, digits, - _ . :).")
    return text
