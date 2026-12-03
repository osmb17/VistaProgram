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

from .cage_engine import (COMPANY_STANDARD, OBSERVED, SHOP_DEFAULT_TOKEN, UNVERIFIED_DIMENSION_TOKEN, _BRACES,
                          _END_CLEARANCE_NAMES, _END_CLEARANCE_ROWS, _END_CLEARANCES, _RINGS,
                          accepted_end_clearances, apply_accepted_clearance, fabrication_withheld,
                          run_classic_engine)
from .derived_recalc import ESTIMATE_LABEL, _format_inches_with_step
from .fabrication_gate import restriction, tokens_of

END_FIELDS: Tuple[str, ...] = tuple(_END_CLEARANCES)
FAMILIES: Dict[str, str] = {"rule_cage_verticals": "Circular cage vertical bars",
                            "rule_rect_cage_longs": "Rectangular cage longitudinal bars"}
assert set(FAMILIES) == set(_END_CLEARANCE_ROWS)
EXTENT_FIELD = {"rule_cage_verticals": "cage_depth_ft", "rule_rect_cage_longs": "cage_length_ft"}
FIELD_NAMES = dict(_END_CLEARANCE_NAMES)

# ── held values other than end clearances (owner, 2026-11-25) ─────────────────
# A circular-cage spiral whose drawing prints finishing turns different from Vista's
# convention, and rack braces whose legs / count are shop estimates, are held the same way.
# Same decisions table, same reviewer, same fingerprint, same re-run: one release path.
SPIRAL_FAMILY, BRACE_FAMILY = _RINGS, _BRACES
HELD_FAMILIES: Dict[str, str] = {SPIRAL_FAMILY: "Circular cage spiral", BRACE_FAMILY: "Rack braces"}
TURNS, BRACE_LEG, BRACE_COUNT = "spiral_end_turns", "brace_leg_in", "brace_count"
# Pile read (src/foundation_read.py, 2026-11-29): the cage depth worked out from the pile table
# (a row field of the verticals) and the number of cages a detail covers (a structure field:
# no row changes, no re-run; it only lets a total be shown).
DEPTH, COUNT = "cage_depth_ft", "cage_count"
VERTS_FAMILY, STRUCTURE_FAMILY = "rule_cage_verticals", "structure"
HELD_FAMILIES[STRUCTURE_FAMILY] = "Cage count"
HELD_FIELDS: Tuple[str, ...] = (TURNS, BRACE_LEG, BRACE_COUNT, DEPTH, COUNT)
FIELD_NAMES.update({TURNS: "finishing turns each end", BRACE_LEG: "brace leg", BRACE_COUNT: "brace count",
                    DEPTH: "cage depth", COUNT: "cage count"})
# kind: enter (type a value in range) | choose (one of the options) | confirm (the shown value only)
FIELD_SPECS: Dict[str, Dict[str, Any]] = {
    "top_clear_in": {"kind": "enter", "unit": "in", "min": 0.0, "max": 12.0},
    "bot_clear_in": {"kind": "enter", "unit": "in", "min": 0.0, "max": 12.0},
    TURNS: {"kind": "choose", "unit": "turns"},
    BRACE_LEG: {"kind": "enter", "unit": "in", "min": 6.0, "max": 48.0},
    BRACE_COUNT: {"kind": "confirm", "unit": "bars"},
    # Confirm only: a different depth also changes the ring count, so it releases nothing
    # until the job re-runs with it (recalculate's other-bars check); it is refused, not recorded.
    DEPTH: {"kind": "confirm", "unit": "in"},
    COUNT: {"kind": "enter", "unit": "cages", "min": 1.0, "max": 500.0, "integer": True},
}
# Inlet height / count (src/inlet_approval.py, 2026-12-03): same decisions table and release path.
FIELD_NAMES.update({"inlet_height_in": "inlet height", "inlet_count": "inlet count"})
APPROVED_VALUE_TOKEN = "value_approved"        # marks a released held row; NOT a restriction token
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
            and _cell(c, "BarShape").lower() in (("straight", "str") if _bar_shape(r) == "straight"
                                                 else (_bar_shape(r),))]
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
    if s.get("cage_count") is not None:          # only when read, so older fingerprints are unchanged
        body["cage_count"] = s.get("cage_count")
    if s.get("structure_count") is not None:     # inlets only (src/inlet_read.py)
        body["structure_count"] = s.get("structure_count")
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


def field_options(s: Dict[str, Any], field: str) -> List[Dict[str, Any]]:
    """The only values a reviewer may pick for a ``choose`` / ``confirm`` field.

    Spiral turns: the count the drawing prints and the confirmed convention, each with its
    source. Brace count: the count shown (confirm only; a different count needs a re-run).
    """
    pv = (s.get("provenance") or {}).get(field) or {}
    if field == TURNS:
        out: List[Dict[str, Any]] = []
        printed = pv.get("printed") or {}
        if printed.get("value") is not None:
            v = float(printed["value"])
            out.append({"value": v, "source": "drawing", "label": f"Drawing: {v:g} turn{'' if v == 1 else 's'} each end",
                        "class": printed.get("class"), "evidence": printed.get("evidence")})
        if pv.get("rule_id") and pv.get("value") is not None:
            v = float(pv["value"])
            if not any(abs(o["value"] - v) < 1e-9 for o in out):
                out.append({"value": v, "source": "shop_convention", "rule_id": pv["rule_id"],
                            "label": f"Vista standard ({pv['rule_id']}): {v:g} turns each end",
                            "evidence": pv.get("evidence")})
        return out
    if field == DEPTH:
        if pv.get("value") is None:
            return []
        v = round(float(pv["value"]) * 12.0, 2)
        return [{"value": v, "source": "pile_read", "label": f"{_ft_in(v)} from the pile read", "evidence": pv.get("evidence")}]
    if field == BRACE_COUNT:
        v = pv.get("value", (s.get("inputs") or {}).get(field))
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return [{"value": float(v), "source": "shop_default", "label": f"{float(v):g} braces (shown)"}]
    return []


def _open_default(pv: Dict[str, Any]) -> bool:
    return (pv.get("class") == COMPANY_STANDARD or bool(pv.get("assumed"))) and not pv.get("accepted_by")


def held_fields(s: Dict[str, Any], bar: Dict[str, Any]) -> List[str]:
    """Held values (not end clearances) this engine bar waits on, in decision order."""
    r = bar.get("row") or {}
    family, prov = str(r.get("source_rule") or ""), s.get("provenance") or {}
    if family == SPIRAL_FAMILY and r.get("shape") == "SPI":
        t = prov.get(TURNS) or {}
        if t.get("printed") and not t.get("accepted_by") and field_options(s, TURNS):
            return [TURNS]
        return []
    if family == BRACE_FAMILY:
        return [f for f in (BRACE_LEG, BRACE_COUNT) if _open_default(prov.get(f) or {})]
    if family == VERTS_FAMILY and _open_pile_depth(prov.get(DEPTH) or {}):
        return [DEPTH]
    return []


def _open_pile_depth(pv: Dict[str, Any]) -> bool:
    """A cage depth the pile read set and nobody has confirmed."""
    return pv.get("source") == "foundation_read" and pv.get("class") == "UNRESOLVED" \
        and pv.get("value") is not None and not pv.get("accepted_by")


def open_cage_count(s: Dict[str, Any]) -> bool:
    """The pile read gave this cage a count that is not printed (counted, size-matched,
    conflicting or missing), and the structure has no confirmed count."""
    c = s.get(COUNT)
    return isinstance(c, dict) and not c.get("accepted_by") and not (
        c.get("class") == "OBSERVED" and isinstance(c.get("value"), int))


def decision_fields(s: Dict[str, Any], bar: Dict[str, Any]) -> List[str]:
    """Every value a reviewer must decide before this bar's cut can be released."""
    family = str((bar.get("row") or {}).get("source_rule") or "")
    return (defaulted_fields(s) if family in FAMILIES else []) + held_fields(s, bar)


def validate_field_value(state: Dict[str, Any], value: Any) -> float:
    """The decided value in the field's own unit, or DecisionError. ``state`` is the field's
    entry in the item the reviewer was shown (kind, range, options)."""
    if state["field"] in END_FIELDS:
        return validate_value(value)
    name = FIELD_NAMES[state["field"]]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DecisionError(422, f"The {name} must be a number.")
    v = float(value)
    if math.isnan(v) or math.isinf(v):
        raise DecisionError(422, f"The {name} must be a finite number.")
    if state["kind"] in ("choose", "confirm"):
        allowed = [float(o["value"]) for o in state.get("options") or []]
        if not any(abs(v - a) < 1e-9 for a in allowed):
            raise DecisionError(422, f"The {name} must be one of: " + ", ".join(f"{a:g}" for a in allowed) + ".")
        return v
    if state.get("integer") and v != int(v):
        raise DecisionError(422, f"The {name} must be a whole number.")
    if not (float(state["min"]) <= v <= float(state["max"])):
        raise DecisionError(422, f"The {name} must be between {state['min']:g} and {state['max']:g} {state['unit']}.")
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


def apply_held_value(field: str, a: Dict[str, Any], inputs: Dict[str, Any],
                     provenance: Dict[str, Dict[str, Any]], assumptions: List[Dict[str, Any]]) -> None:
    """Run a reviewer's decided value and record who decided what. The value's earlier record
    (the drawing's printed count, the estimate it replaces) is kept on the provenance."""
    v = float(a["value_in"])
    old = copy.deepcopy(provenance.get(field) or {})
    who = {"accepted_by": a["reviewer_id"], "accepted_at": a.get("decided_at"), "accepted_note": a.get("reason"),
           "acceptance": "explicit_value", "decision_id": a.get("id")}
    if field == DEPTH:                     # entered / confirmed in inches; the engine runs feet
        provenance[field] = {**old, "class": OBSERVED, "value": round(v / 12.0, 4),
                             "original": {k: old.get(k) for k in ("value", "class", "evidence")}, **who}
        inputs[field] = round(v / 12.0, 4)
        return
    if field == TURNS:
        printed = old.get("printed") or {}
        convention = old.get("rule_id") and abs(float(old.get("value") or -1) - v) < 1e-9
        if not convention and printed.get("value") is not None and abs(float(printed["value"]) - v) < 1e-9:
            new = {"class": OBSERVED, "value": v, "value_origin": "drawing", "evidence": printed.get("evidence"),
                   "printed": printed, "shop_rule_not_applied": old.get("rule_id")}
        else:
            new = {**old, "value": v}
    else:
        new = {**old, "value": v, "assumed": False, "original": {k: old.get(k) for k in ("value", "class",
                                                                                     "value_origin")}}
    provenance[field] = {**new, **who}
    inputs[field] = int(round(v)) if field == BRACE_COUNT else v
    for x in assumptions:
        if x.get("field") == field:
            x["value"] = v


def _finished(row: Any, provenance: Dict[str, Any], assumptions: List[Dict[str, Any]]) -> Any:
    """A spiral row as the solver ships it: the confirmed hook tails are part of its length
    (src/spiral_finish.apply_hook_rule). Any other row is returned as the engine built it."""
    if row is None or str(getattr(row, "shape", "")) != "SPI":
        return row
    from . import spiral_finish as _sf
    return _sf.apply_hook_rule(row, {"assumptions": assumptions, "provenance": provenance})


def recalculate(s: Dict[str, Any], bar: Dict[str, Any], family: str,
                approvals: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Re-run the deterministic engine with the approved values.

    Returns {"length_in", "row", "blockers": [...]}. ``length_in`` is None unless every check
    passes:
      * the stored calculation is reproduced exactly from the stored inputs first, so a
        stored row the engine would no longer produce is never built on;
      * each value this bar waits on has an approval (a named value and a named person);
      * the engine's own withholding rule, run on the stored provenance with only the
        approved values changed, has nothing left to withhold;
      * size and quantity are unchanged, no other bar of the cage changes, and the bar has a
        positive length.
    """
    blockers: List[str] = []
    stored = bar.get("row") or {}
    inputs = dict(s.get("inputs") or {})
    try:
        base_rows = _engine_rows(inputs, family)
        base = _finished(_one(base_rows, family, stored.get("mark")),
                         copy.deepcopy(s.get("provenance") or {}), copy.deepcopy(bar.get("assumptions") or []))
    except Exception as exc:                      # the engine refuses the stored inputs
        return {"length_in": None, "row": None, "blockers": [f"the engine no longer accepts the stored inputs ({exc})"]}
    if base is None or stored.get("length_in") is None or \
            abs(float(base.length_in) - float(stored["length_in"])) > 1e-6 or \
            str(base.size) != str(stored.get("size")) or int(base.qty) != int(stored.get("qty") or -1):
        return {"length_in": None, "row": None, "blockers": ["the stored calculation could not be reproduced from "
                                                             "the stored inputs; re-run the job before approving"]}

    fields = decision_fields(s, bar)
    clear = [f for f in fields if f in END_FIELDS]
    accepted = accepted_end_clearances({"_accepted": {
        f: {"value": a.get("value_in"), "accepted_by": a.get("reviewer_id"), "note": a.get("reason"),
            "accepted_at": a.get("decided_at")} for f, a in approvals.items() if f in clear}})
    for f in fields:
        if (f in clear and f not in accepted) or (f not in clear and f not in approvals):
            blockers.append(f"{FIELD_NAMES[f]} has no approval in force")
    if blockers:
        return {"length_in": None, "row": None, "blockers": blockers}

    for f in fields:
        if f in approvals:          # never run a value the reviewer could not have entered or picked
            try:
                if f in clear:
                    validate_value(approvals[f].get("value_in"))
                else:
                    validate_field_value(_held_state(s, f), approvals[f].get("value_in"))
            except DecisionError as exc:
                blockers.append(f"{FIELD_NAMES[f]}: the recorded value is not allowed ({exc.detail})")
    if blockers:
        return {"length_in": None, "row": None, "blockers": blockers}

    provenance = copy.deepcopy(s.get("provenance") or {})
    assumptions = [a for a in copy.deepcopy(bar.get("assumptions") or []) if a.get("field") not in clear]
    for f in clear:
        apply_accepted_clearance(f, accepted[f], inputs, provenance, assumptions, (family,))
    for f in fields:
        if f not in clear:
            apply_held_value(f, approvals[f], inputs, provenance, assumptions)
    try:
        after = _engine_rows(inputs, family)
        row = _finished(_one(after, family, stored.get("mark")), provenance, assumptions)
    except Exception as exc:
        return {"length_in": None, "row": None, "blockers": [f"the engine refuses the approved value ({exc})"]}
    # A clearance also sets the run the rings / ties / spiral are spaced along. Only this
    # family's row is re-issued here, so if the approved value changes ANY other bar of the
    # cage, releasing this cut would ship a cage whose rows disagree with each other.
    changed = _other_rows_changed(base_rows, after, family)
    if changed:
        return {"length_in": None, "row": None, "blockers": [
            "the approved value also changes other bars of this cage (" + ", ".join(changed) + "), which "
            "were calculated with the earlier value; the job must be re-run with it before any of its cuts is "
            "released"]}
    if row is None:
        return {"length_in": None, "row": None, "blockers": ["the engine did not produce this bar with the approved value"]}
    if str(row.size) != str(stored.get("size")) or int(row.qty) != int(stored.get("qty") or -1):
        blockers.append("bar size or quantity changed with the approved value")
    if not (float(row.length_in) > 0):
        blockers.append("the approved values leave no bar length")
    still = fabrication_withheld(row, provenance, assumptions)
    if still:
        blockers.append(f"{still.get('token')}: {still.get('why')}")
    summary = None
    if str(row.shape) == "SPI" and not blockers:
        from . import spiral_finish as _sf
        summary = _sf.describe(row, {"provenance": provenance, "assumptions": assumptions})
    # The engine's notes as written for the stored row (raw, and as PRO showed them) and as the
    # re-run writes them with the approved values: approved_reason swaps the one for the other.
    from .cage_engine import pro_engine_note
    stored_flag = str(stored.get("review_flag") or "")
    stored_flags = [stored_flag, pro_engine_note(stored_flag, stored.get("source_rule") or family,
                                                 stored.get("leg_a_in"), s.get("provenance") or {})]
    rerun_flag = pro_engine_note(getattr(row, "review_flag", ""), getattr(row, "source_rule", family),
                                 getattr(row, "leg_a_in", None), provenance)
    return {"length_in": None if blockers else float(row.length_in), "row": None if blockers else row,
            "spiral": summary, "blockers": blockers, "stored_flags": stored_flags, "rerun_flag": rerun_flag}



# ── review reason ────────────────────────────────────────────────────────────

_BLANK_CUT_WORDS = ("missing_or_bad_cut_length", "zero_length")
_HOLD_TOKENS = (SHOP_DEFAULT_TOKEN, UNVERIFIED_DIMENSION_TOKEN)


def _strip_resolved(reason: str, fields: List[str], held_row: bool) -> List[str]:
    """The review reason's clauses without the holds these fields resolve. Everything else the
    pipeline wrote stays, so any other restriction still restricts."""
    out: List[str] = []
    held = [f for f in fields if f in HELD_FIELDS]
    for clause in [c.strip() for c in str(reason or "").split(" | ") if c.strip()]:
        if clause.startswith(ESTIMATE_LABEL):
            continue
        if any(clause.startswith(f"company_standard: {f}") for f in fields):
            continue
        dropped = False
        for tok in _HOLD_TOKENS:
            head = clause.split(f"{tok}:", 1)
            if len(head) != 2:
                continue
            body = head[1].strip()
            clearance_hold = tok == SHOP_DEFAULT_TOKEN and "clearance" in body and "not stated on the drawing" in body \
                and any(f in END_FIELDS for f in fields)
            if clearance_hold or any(body.startswith(f) for f in held):
                keep = " ".join(w for w in head[0].split() if w not in _BLANK_CUT_WORDS)
                if keep:
                    out.append(keep)
                dropped = True
                break
        if dropped:
            continue
        if held_row and TURNS in held and clause.startswith(("spiral finish", "engine: spiral length",
                                                              "unresolved: spiral_end_hook")):
            continue                     # restated below from the recalculated spiral (hook tails included)
        out.append(clause)
    return out


def _ft_in(inches: float) -> str:
    ft, rem = divmod(round(float(inches), 2), 12.0)
    return f"{int(ft)}'-{round(rem, 2):g}\""


def _fmt(v: Optional[float]) -> str:
    return _format_inches_with_step(float(v), step_in=0.25) if v is not None else ""


def _held_line(field: str, a: Dict[str, Any], s: Dict[str, Any]) -> str:
    v = float(a["value_in"])
    pv = (s.get("provenance") or {}).get(field) or {}
    who = f"approved by {a['reviewer_id']} at {a['decided_at']} (decision #{a['id']})"
    if field == TURNS:
        printed = (pv.get("printed") or {}).get("value")
        convention = pv.get("rule_id") and abs(float(pv.get("value") or -1) - v) < 1e-9
        src = (f"Vista standard {pv['rule_id']}; the drawing prints {float(printed):g}" if convention and printed is not None
               else f"Vista standard {pv.get('rule_id')}" if convention else "the drawing")
        return f"{APPROVED_VALUE_TOKEN}: {FIELD_NAMES[field]} {v:g} ({src}); {who}"
    if field == DEPTH:
        was = pv.get("value")
        return (f"{APPROVED_VALUE_TOKEN}: cage depth {_ft_in(v)} (pile read: {pv.get('evidence') or 'no evidence'}"
                f"{'' if was is None else f'; shown {_ft_in(float(was) * 12.0)}'}); {who}")
    if field == BRACE_LEG:
        return (f"{APPROVED_VALUE_TOKEN}: brace leg {v:g}\" (was {float(pv.get('value') or 0):g}\", "
                f"{pv.get('value_origin') or pv.get('class')}); {who}")
    return f"{APPROVED_VALUE_TOKEN}: {FIELD_NAMES[field]} {v:g} (shop default confirmed for this job); {who}"


def approved_reason(reason: str, approvals: Dict[str, Dict[str, Any]], s: Optional[Dict[str, Any]] = None,
                    calc: Optional[Dict[str, Any]] = None) -> str:
    """The row's review reason once its held values are approved: the holds they resolve and
    the estimate label go, each approval says who approved what, and EVERYTHING ELSE the
    pipeline wrote stays, so any other restriction still restricts."""
    fields = list(approvals)
    out = _strip_resolved(reason, fields, held_row=True)
    for f in END_FIELDS:
        a = approvals.get(f)
        if a:
            out.append(f"{APPROVED_TOKEN}: {FIELD_NAMES[f]} {float(a['value_in']):g}\" is not on the drawing; "
                       f"approved by {a['reviewer_id']} at {a['decided_at']} (decision #{a['id']})")
    for f in HELD_FIELDS:
        a = approvals.get(f)
        if a:
            out.append(_held_line(f, a, s or {}))
    sp = (calc or {}).get("spiral")
    if sp and TURNS in approvals:
        h = sp["hook"]
        line = (f"spiral finish recalculated: {sp['total_turns']} turns ({sp['active_turns']:.2f} active + "
                f"{sp['finishing_turns_each_end']['value']:g} finishing each end) x pi x {_fmt(sp['od_in'])} OD = "
                f"{_fmt(sp['body_length_in'])}")
        if h.get("tail_in") is not None:
            line += (f"; end hooks {h.get('angle_deg') or ''} deg: tail {h['tail_in']:g}\" each end from shop rule "
                     f"{h.get('rule_id')} = {_fmt(sp['length_with_hooks_in'])}")
        out.append(line)
    rerun = (calc or {}).get("row")
    if rerun is not None and any(f in HELD_FIELDS for f in approvals):
        # The engine's own notes on this row were written for the stored values (the mill-stock
        # length of a spiral body, the brace legs). The re-run with the approved values restates
        # them, so the stored ones go and the re-run's stand: a released note never quotes a
        # number the cut no longer has. A stored clause that carries a restriction is never
        # dropped here.
        stale = {c for flag in calc.get("stored_flags") or [] for c in _engine_clauses(flag) if not restriction(c)}
        out = [c for c in out if c not in stale]
        out += [c for c in _engine_clauses(calc.get("rerun_flag")) if c not in out]
    return " | ".join(out)


def _engine_clauses(flag: Optional[str]) -> List[str]:
    """The review-reason clauses an engine review flag becomes: "engine: " + flag, split on " | "."""
    text = str(flag or "").strip()
    return [c.strip() for c in f"engine: {text}".split(" | ") if c.strip()] if text else []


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


def _held_state(s: Dict[str, Any], field: str) -> Dict[str, Any]:
    pv = (s.get("provenance") or {}).get(field) or {}
    spec = FIELD_SPECS[field]
    out = {**_dimension(s, field), "label": FIELD_NAMES[field].capitalize(), "kind": spec["kind"],
           "unit": spec["unit"], "value_origin": pv.get("value_origin"), "rule_id": pv.get("rule_id"),
           "why": pv.get("evidence"), "options": field_options(s, field)}
    if spec["kind"] == "enter":
        out.update(min=spec["min"], max=spec["max"])
    if field == TURNS and pv.get("printed"):
        out["printed"] = pv["printed"]
    if spec.get("integer"):
        out["integer"] = True
    if field == DEPTH:
        out.update(value_in=round(float(pv["value"]) * 12.0, 2) if pv.get("value") is not None else None,
                   breakdown=pv.get("breakdown"), supports=pv.get("supports"))
    return out


def _count_state(s: Dict[str, Any]) -> Dict[str, Any]:
    c = s.get(COUNT) or {}
    spec = FIELD_SPECS[COUNT]
    return {"field": COUNT, "label": FIELD_NAMES[COUNT].capitalize(), "kind": spec["kind"], "unit": spec["unit"],
            "min": spec["min"], "max": spec["max"], "integer": True, "options": [],
            "value": c.get("value"), "class": c.get("class"),
            "source": "drawing" if c.get("class") == "OBSERVED" else "unresolved" if c.get("class") else "missing",
            "why": c.get("evidence"), "supports": c.get("supports"), "match": c.get("match"),
            "source_ref": c.get("evidence")}


def _bar_shape(r: Dict[str, Any]) -> str:
    return {"Str": "straight", "U": "u_bar", "SPI": "spiral", "Rng": "ring", "Rect": "closed_tie"}.get(
        str(r.get("shape") or ""), str(r.get("shape") or "").lower())


def pending_items(job: Dict[str, Any], rows: List[Dict[str, Any]], decisions: List[Dict[str, Any]],
                  overrides: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every engine bar whose cut waits on a reviewer's value: a defaulted end clearance
    (vertical / longitudinal), the spiral's finishing turns, or rack-brace legs / count.

    ``rows`` are the pipeline's own barlist rows (no overrides, no patches). Each item
    carries the evidence a reviewer needs, the state of each value, and the outcome: the
    released length, or exactly what still withholds the cut.
    """
    revision = drawing_revision(job)
    heads = latest_decisions(decisions)
    revised = {int(o["row_idx"]) for o in overrides or [] if o.get("field") == "Length"}
    items: List[Dict[str, Any]] = []
    for s in load_structures(job.get("out_dir")):
        key = structure_key(s)
        for bar in s.get("bars") or []:
            r = bar.get("row") or {}
            family = str(r.get("source_rule") or "")
            missing = decision_fields(s, bar)
            if not missing:
                continue
            clearance_family = family in FAMILIES
            idx = _match_row(s, bar, rows)
            row = rows[idx] if idx is not None else {}
            reason = _cell(row, "NeedsReviewReason")
            fp = fingerprint(str(job.get("job_id")), s, family, reason, revision)
            states, effective = [], {}
            shown = list(END_FIELDS) + [f for f in missing if f not in END_FIELDS] if clearance_family else missing
            for f in shown:
                dim = _dimension(s, f) if f in END_FIELDS else _held_state(s, f)
                if f in END_FIELDS:
                    dim.update(label=FIELD_NAMES[f].capitalize(), kind="enter", unit="in",
                               min=MIN_CLEAR_IN, max=MAX_CLEAR_IN)
                if f in missing:
                    head = heads.get((key, family, f))
                    st = field_state(head, fp)
                    if st == "approved":
                        effective[f] = head
                    dim.update({"needs_approval": True, "state": st,
                                "head_id": int(head["id"]) if head else None,
                                "approved_value_in": head["value_in"] if st == "approved" else None,
                                "decided_by": head["reviewer_id"] if head else None,
                                "decided_at": head["decided_at"] if head else None})
                    if f in END_FIELDS:
                        dim["engine_default_in"] = ENGINE_DEFAULT_IN
                else:
                    dim.update({"needs_approval": False, "state": "stated"})
                states.append(dim)

            blockers: List[str] = []
            if idx is None:
                blockers.append("this bar could not be matched to exactly one barlist row")
            if revision is None:
                blockers.append("the job's drawing file is not available, so a decision cannot be tied to a revision")
            if idx in revised:
                blockers.append("this row has a revised length; an approval does not apply to it")
            stored_w = bar.get("fabrication_withheld") or {}
            if stored_w and not (stored_w.get("token") in _HOLD_TOKENS
                                 and set(stored_w.get("fields") or [stored_w.get("field")]) <= set(missing)):
                blockers.append(f"{stored_w.get('token')}: {stored_w.get('why')}")
            length_in, calc = None, None
            if len(effective) == len(missing) and not blockers:
                calc = recalculate(s, bar, family, effective)
                blockers += calc["blockers"]
                if not blockers:
                    left = restriction(approved_reason(reason, effective, s, calc))
                    if left:
                        blockers += [f"{t}: this row is also restricted for another reason" for t in left["tokens"]]
                    else:
                        length_in = calc["length_in"]
            else:
                blockers += [f"{FIELD_NAMES[f]} has no approval in force" for f in missing if f not in effective]
            other = sorted(set((restriction(" | ".join(_strip_resolved(reason, missing, False))) or {})
                               .get("tokens", [])))
            items.append({
                "structure_key": key, "structure_ref": s.get("structure_ref"),
                "structure_label": s.get("structure_label"), "page_number": s.get("page_number"),
                "family": family, "family_label": FAMILIES.get(family) or HELD_FAMILIES[family],
                "row_idx": idx,
                "bar": {"mark": r.get("mark"), "size": r.get("size"), "quantity": r.get("qty"),
                        "shape": _bar_shape(r)},
                "estimated_length": _fmt(r.get("length_in")) or None,
                "extent": _dimension(s, EXTENT_FIELD[family]) if clearance_family else None,
                "clearances": states,
                "evidence": {"text": _cell(row, "EvidenceText") or None, "bbox": _cell(row, "BBox") or None,
                             "approximate": [] if _cell(row, "EvidenceText") else _candidate_texts(row),
                             "page": s.get("page_number"), "review_reasons": bar.get("review_reasons") or []},
                "other_restrictions": other,
                "calc_fingerprint": fp, "drawing_revision": revision,
                "outcome": {"released": length_in is not None,
                            "cut_length": _fmt(length_in) or None,
                            "cut_length_in": length_in, "blockers": blockers},
                "approvals_in_force": {f: {k: a[k] for k in ("id", "value_in", "reviewer_id", "reviewer_kind",
                                                                 "decided_at", "reason")}
                                       for f, a in effective.items()},
                "_effective": effective, "_reason": reason, "_structure": s, "_calc": calc,
            })
        if open_cage_count(s):
            items.append(_count_item(job, s, key, heads, revision))
        from . import inlet_approval as _inlet
        if _inlet.is_inlet(s):
            try:
                items += _inlet.inlet_items(job, s, key, rows, heads, revision, revised)
            except Exception as exc:     # noqa: BLE001 — an inlet problem never breaks the job's approvals
                items.append(_inlet.unchecked_item(job, s, key, revision, exc))
    return items


def _count_item(job: Dict[str, Any], s: Dict[str, Any], key: str, heads: Dict[Tuple[str, str, str], Dict[str, Any]],
                revision: Optional[str]) -> Dict[str, Any]:
    """The cage count as a structure-level held value: no barlist row, no re-run. Approved, it
    is the count a total may use; until then no total is shown (spec 2026-11-28)."""
    fp = fingerprint(str(job.get("job_id")), s, STRUCTURE_FAMILY, "", revision)
    head = heads.get((key, STRUCTURE_FAMILY, COUNT))
    st = field_state(head, fp)
    dim = {**_count_state(s), "needs_approval": True, "state": st,
           "head_id": int(head["id"]) if head else None,
           "approved_value_in": head["value_in"] if st == "approved" else None,
           "decided_by": head["reviewer_id"] if head else None, "decided_at": head["decided_at"] if head else None}
    effective = {COUNT: head} if st == "approved" else {}
    blockers: List[str] = []
    if revision is None:
        blockers.append("the job's drawing file is not available, so a decision cannot be tied to a revision")
    if not effective:
        blockers.append("cage count has no approval in force")
    count = int(round(float(head["value_in"]))) if effective and not blockers else None
    return {
        "structure_key": key, "structure_ref": s.get("structure_ref"), "structure_label": s.get("structure_label"),
        "page_number": s.get("page_number"), "family": STRUCTURE_FAMILY, "family_label": HELD_FAMILIES[STRUCTURE_FAMILY],
        "row_idx": None, "bar": None, "estimated_length": None, "extent": None, "clearances": [dim],
        "evidence": {"text": dim.get("why"), "bbox": None, "approximate": [], "page": s.get("page_number"),
                     "review_reasons": []},
        "other_restrictions": [], "calc_fingerprint": fp, "drawing_revision": revision,
        "outcome": {"released": count is not None, "cut_length": None, "cut_length_in": None,
                    "cage_count": count, "blockers": blockers},
        "approvals_in_force": {f: {k: a[k] for k in ("id", "value_in", "reviewer_id", "reviewer_kind",
                                                         "decided_at", "reason")} for f, a in effective.items()},
        "_effective": effective, "_reason": "", "_structure": s, "_calc": None,
    }


def _candidate_texts(row: Dict[str, Any], limit: int = 3) -> List[str]:
    """Drawing texts the extraction recorded for a row it could not tie to one place
    (SourceEvidenceJson), unique, in order. Shown to the reviewer as approximate evidence,
    never as the row's own."""
    try:
        cands = json.loads(_cell(row, "SourceEvidenceJson") or "[]")
    except (TypeError, ValueError):
        return []
    out: List[str] = []
    for c in cands if isinstance(cands, list) else []:
        text = str(c.get("text") or "").strip() if isinstance(c, dict) else ""
        if text and text not in out:
            out.append(text)
    return out[:limit]


def evidence_snapshot(item: Dict[str, Any], field: str) -> str:
    """What the reviewer was shown for ``field`` when deciding, kept on the decision row: the
    value and where it came from, the drawing's own statement, and the row's evidence. The
    job's files can be re-run later; this record of the original evidence cannot change."""
    dim = next((c for c in item.get("clearances") or [] if c.get("field") == field), {})
    ev = item.get("evidence") or {}
    snap = {k: dim.get(k) for k in ("value", "class", "source", "value_origin", "rule_id", "why",
                                    "verbatim", "source_ref", "printed") if dim.get(k) not in (None, "", [])}
    snap["row_evidence"] = {k: ev.get(k) for k in ("text", "bbox", "page", "approximate") if ev.get(k)}
    snap["estimated_length"] = item.get("estimated_length")
    return json.dumps(snap, sort_keys=True, default=str)


def row_patches(items: List[Dict[str, Any]]) -> Dict[int, Dict[str, str]]:
    """{row index: {column: value}} for every RELEASED row. A row that is not released
    is not in the result and stays exactly as the pipeline wrote it: withheld."""
    out: Dict[int, Dict[str, str]] = {}
    for it in items:
        if it.get("_patches") is not None:                 # a whole inlet (src/inlet_approval.py)
            if it["outcome"]["released"]:
                out.update(it["_patches"])
            continue
        if not it["outcome"]["released"] or it["row_idx"] is None:
            continue
        cut = it["outcome"]["cut_length"]
        reason = approved_reason(it["_reason"], it["_effective"], it.get("_structure"), it.get("_calc"))
        if it["family"] in FAMILIES:                       # straight bar: every length column restates the cut
            patch = {c: cut for c in _LENGTH_COLUMNS}
        else:                                              # bent / spiral: the legs are the engine's, recalculated
            patch = {c: cut for c in _LENGTH_COLUMNS if c != "DimB"}
            row = (it.get("_calc") or {}).get("row")
            if row is not None:
                for col, leg in (("DimA", "leg_a_in"), ("DimB", "leg_b_in"), ("DimC", "leg_c_in"), ("DimD", "leg_d_in"), ("DimG", "leg_g_in")):
                    patch[col] = _fmt(getattr(row, leg, None))
                if getattr(row, "notes", None):
                    patch["Description"] = str(row.notes)
        patch["NeedsReviewReason"] = reason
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
