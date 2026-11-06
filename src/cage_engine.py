"""
PRO cage contract → validated Classic Circular Cage engine.

Single source of truth for circular drilled-pier cages in Vista PRO:

    drawing → structured cage facts (this contract, with per-field provenance)
            → re-vendored RebarGenerator "Circular Cage" template + rules
              (vistadetail.engine.classic_parity, pinned in vistadetail/UPSTREAM_CAGE.json)
            → Classic BarRow rows, carried LOSSLESSLY as ``classic_engine_row``
            → rebar_calculator passthrough lane (no re-inference)
            → BarRecord.classic_engine_row → export (barlist.csv + classic_barlist.json)

This replaces the old divergent ``caltrans_cage.solve_cage`` arithmetic
(verts = depth + 6", hard-coded #4 hoops, H1 = floor(depth/spacing)+1).

Provenance classes (per field)
------------------------------
  OBSERVED          read from the drawing
  INFERRED          derived from drawing facts (e.g. "no tighter zone shown" → 0)
  COMPANY_STANDARD  engine / shop default used because the drawing is silent
  UNRESOLVED        needed but not determinable; a default was used and every
                    affected row is flagged for review

Unknowns are never silently filled: any COMPANY_STANDARD or UNRESOLVED value
that a bar depends on adds a review reason to that bar.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import logging
from typing import Any, Dict, List, Optional, Tuple

from src.ring_lap import RING_LAP_TOKEN  # a lapped ring whose lap nobody has stated or verified

logger = logging.getLogger(__name__)

PLAN_CODE = "CAGE_DRILLED_PIER"
CONTRACT_VERSION = "cage_contract.v1"
CLASSIC_ROW_KEY = "classic_engine_row"
SOURCE_TAG = "classic_cage_engine"

OBSERVED = "OBSERVED"
INFERRED = "INFERRED"
COMPANY_STANDARD = "COMPANY_STANDARD"
UNRESOLVED = "UNRESOLVED"
PROVENANCE_CLASSES = (OBSERVED, INFERRED, COMPANY_STANDARD, UNRESOLVED)

# Fields the engine cannot run without. Missing → the solver refuses (matches
# below MID_CONF) instead of inventing a value.
REQUIRED_FIELDS = ("cage_depth_ft", "hole_diameter_ft", "vert_bar_size", "vert_count", "ring_bar_size")
# Dimension-bearing fields that carry source authority (src/dimension_authority.py).
DIMENSION_FIELDS = ("cage_depth_ft", "hole_diameter_ft", "top_clear_in", "bot_clear_in", "cover_in",
                    "ring_spacing_in", "ring_lap_in")

# Template input names (vistadetail/engine/templates/cage.py, upstream v3.0).
TEMPLATE_FIELDS = (
    "description", "cage_depth_ft", "hole_diameter_ft", "vert_bar_size", "vert_count",
    "top_clear_in", "bot_clear_in", "cover_in", "transverse_type", "ring_bar_size",
    "ring_schedule", "ring_spacing_in", "spiral_end_turns", "top_zone_len_in",
    "top_zone_spacing_in", "brace_count", "brace_leg_in", "brace_type", "brace_step_factor",
    "ring_lap_in",
)

_VERTS, _RINGS, _BRACES = "rule_cage_verticals", "rule_cage_hoops_standard", "rule_cage_rack_braces"
# Validator warnings about the transverse spacing (vistadetail cage_rules.rule_validate_cage).
_SPACING_WARNINGS = ("Ring spacing", "Spiral pitch")

# Missing field → (engine default used, provenance class, rows it affects, why).
# Engine defaults are the template's own (cage.py); they are restated here only
# to label them, never to compute with.
_ASSUMABLE: Dict[str, Tuple[Any, str, Tuple[str, ...], str]] = {
    "top_clear_in": (3.0, COMPANY_STANDARD, (_VERTS, _RINGS), "top clearance not stated; engine default 3\""),
    "bot_clear_in": (3.0, COMPANY_STANDARD, (_VERTS, _RINGS), "bottom clearance not stated; engine default 3\""),
    "cover_in": (3.0, COMPANY_STANDARD, (_RINGS, _BRACES), "side cover not stated; engine default 3\""),
    "transverse_type": ("T3 Rings", COMPANY_STANDARD, (_RINGS,), "ring end type not stated; T3 plain lapped ring assumed"),
    "brace_count": (2.0, COMPANY_STANDARD, (_BRACES,), "rack braces are a shop default, not a drawing item"),
    "brace_leg_in": (12.0, COMPANY_STANDARD, (_BRACES,), "rack brace legs are a shop default"),
    "brace_type": ("U-bar", COMPANY_STANDARD, (_BRACES,), "rack brace shape is a shop default"),
}
_SPIRAL_TURNS = ("spiral_end_turns", 2.0, COMPANY_STANDARD, (_RINGS,), "spiral finishing turns not stated; engine default 2 each end")

# Bend-chart dims the Classic engine stores per leg column.
_LEGS = ("a", "b", "c", "d", "e", "f", "g", "o", "k", "j", "r")

# BarRecord / barlist.csv vocabulary for each Classic shape. Legacy fields only;
# the exact Classic values travel in the payload.
_SHAPE_MAP = {
    "Str": {"shape_type": "straight", "bar_shape": "straight", "bend_type": "straight"},
    "U": {"shape_type": "u_bar", "bar_shape": "u_bar", "bend_type": "u_bar"},
    "SPI": {"shape_type": "continuous_spiral", "bar_shape": "spiral", "bend_type": "spiral"},
    "Rng": {"shape_type": "circular_hoop", "bar_shape": "ring", "bend_type": "ring"},
    # A Classic "Rect" is a closed tie with hook ears (T1/T2 chart). PRO's
    # "rectangular_hoop" routing key means a LAPPED hoop (2(A+B)+lap), which this
    # is not, so no legacy routing key is claimed; the payload carries the truth.
    "Rect": {"shape_type": None, "bar_shape": "closed_tie", "bend_type": "closed_tie"},
    "Z": {"shape_type": "z_bar", "bar_shape": "z_bar", "bend_type": "z_bar"},
}


# ---------------------------------------------------------------------------
# Missing governing detail ("FOR BENDS, HOOKS, LAPS AND COVER, SEE (1/S3.1)")
# ---------------------------------------------------------------------------

# Requirements a deferral note can govern that have no engine input. They get
# review metadata only; no hook, lap or bend geometry is ever generated for them.
REQUIREMENT_ONLY = {
    "lap_splice": "lap / splice requirements are not modelled; no lap or splice geometry was generated",
    "bend_details": "bend requirements are not modelled beyond the engine's standard bend charts",
}


def mark_governing(governing: Dict[str, Dict[str, Any]], provenance: Dict[str, Dict[str, Any]],
                   assumptions: List[Dict[str, Any]], affects_all: Tuple[str, ...]) -> List[Dict[str, Any]]:
    """
    Apply missing-governing-detail deferrals (``_governing`` from the bridge:
    field -> {"ref", "note"}) to a cage contract, in place. Returns the
    missing_governing_details list for the approval record.

    * A field that ran on an engine/shop default keeps its value and gets
      class UNRESOLVED, value_origin COMPANY_STANDARD, resolution UNRESOLVED
      and the governing reference — never a verified requirement.
    * A requirement with no engine input (REQUIREMENT_ONLY) is recorded with
      value None (value_origin NOT_MODELLED); nothing is invented.
    * A value the drawing actually dimensioned is left alone.
    Every assumed value also gets value_origin COMPANY_STANDARD (its origin).
    """
    for pv in provenance.values():
        if pv.get("assumed"):
            pv.setdefault("value_origin", COMPANY_STANDARD)
    missing: List[Dict[str, Any]] = []
    for field, gov in (governing or {}).items():
        ref, note = gov.get("ref"), gov.get("note")
        where = f"detail {ref}" if ref else "an unnamed referenced detail"
        meta = {"resolution": UNRESOLVED, "governing_ref": ref, "governing_note": note, "governing_status": "MISSING"}
        pv = provenance.get(field)
        if pv is None and field in REQUIREMENT_ONLY:
            provenance[field] = {"class": UNRESOLVED, "value": None, "evidence": f"deferred to {where}: \"{note}\"",
                                 "value_origin": "NOT_MODELLED", **meta}
            assumptions.append({"field": field, "value": None, "class": UNRESOLVED, "affects": list(affects_all),
                                "why": f"governed by {where}, which is not in hand (\"{note}\"); "
                                       f"{REQUIREMENT_ONLY[field]} — confirm against the detail"})
        elif pv is not None and pv.get("assumed"):
            pv["class"] = UNRESOLVED
            pv.update(meta)
            pv["evidence"] = pv.get("evidence") or f"deferred to a referenced detail: \"{note}\""
            why = (f"governed by {where}, which is not in hand (\"{note}\"); company standard "
                   f"{pv.get('value')!r} used provisionally, not a verified design value")
            hit = False
            for a in assumptions:
                if a.get("field") == field:
                    # Replace the bare default / deferral text; keep any other
                    # reason the field was already unresolved (e.g. T1/T2 chart).
                    other = a.get("why") and note not in str(a["why"]) and a.get("class") == UNRESOLVED
                    a["class"], a["why"], hit = UNRESOLVED, (f"{a['why']}; also {why}" if other else why), True
            if not hit:
                assumptions.append({"field": field, "value": pv.get("value"), "class": UNRESOLVED,
                                    "affects": list(affects_all), "why": why})
        else:
            continue
        missing.append({"field": field, "governing_ref": ref, "value": provenance[field].get("value"),
                        "value_origin": provenance[field].get("value_origin")})
    return missing


def gate_approval(summary: Dict[str, Any], missing: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A requirement deferred to a detail nobody has seen blocks approval, whatever
    the dimensions say (e.g. after a detailer accepts a provisional markup)."""
    if missing:
        summary["approval_ready"] = False
        summary["missing_governing_details"] = missing
    return summary


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------

def _resolve_lap(inputs: Dict[str, Any], provenance: Dict[str, Dict[str, Any]],
                 reading: Optional[Dict[str, Any]], governing: Dict[str, Dict[str, Any]], assume: Any) -> None:
    """Decide the ring lap (src/ring_lap.py) and label it. Only a lap the drawing
    states (OBSERVED) or a verified shop rule (COMPANY_STANDARD + rule_id) reaches
    the engine as fact; anything else is UNRESOLVED and the ring's cut length is
    withheld (fabrication_withheld). The engine then runs on its own placeholder
    lap, so its number survives only as a labelled provisional estimate."""
    from src.ring_lap import LAP_FIELD, resolve_ring_lap
    od_in = float(inputs["hole_diameter_ft"]) * 12.0 - 2.0 * float(inputs.get("cover_in", _ASSUMABLE["cover_in"][0]))
    if LAP_FIELD in inputs:
        pv = provenance[LAP_FIELD]
        if pv["class"] == OBSERVED or (pv["class"] == COMPANY_STANDARD and pv.get("rule_id")):
            return
        # A lap supplied without drawing evidence or a verified rule: kept as the
        # engine input (it is what the provisional estimate shows) but never fact.
        evidence = pv.get("evidence")
        assume(LAP_FIELD, inputs[LAP_FIELD], UNRESOLVED, (_RINGS,),
               f"ring lap {float(inputs[LAP_FIELD]):g}\" supplied as {pv['class']}, without drawing "
               f"evidence or a verified shop rule")
        provenance[LAP_FIELD]["evidence"] = evidence
        return
    reading = reading or {}
    deferred = (governing.get("lap_splice") or {}).get("ref")
    res = resolve_ring_lap([tuple(s) for s in reading.get("stated") or []], str(inputs.get("ring_bar_size") or ""),
                           od_in, unvalued=reading.get("unvalued") or (), deferred_to=deferred)
    if res["class"] == UNRESOLVED:
        assume(LAP_FIELD, None, UNRESOLVED, (_RINGS,), res["why"])
        provenance[LAP_FIELD]["evidence"] = res["evidence"]
        return
    inputs[LAP_FIELD] = res["lap_in"]
    provenance[LAP_FIELD] = {"class": res["class"], "value": res["lap_in"], "evidence": res["evidence"],
                             "value_origin": res["origin"], "rule_id": res["rule_id"]}


def build_contract(dims: Dict[str, Any]) -> Dict[str, Any]:
    """
    Turn solver dims (+ optional ``_provenance`` / ``_evidence``) into the
    cage contract: engine inputs, per-field provenance, assumptions and the
    rows each assumption touches. Raises ValueError when a required fact is
    missing (the caller refuses rather than inventing it).
    """
    dims = dict(dims or {})
    prov_in = dict(dims.pop("_provenance", None) or {})
    evidence = dict(dims.pop("_evidence", None) or {})
    governing = dict(dims.pop("_governing", None) or {})   # field -> {"ref", "note"} (missing detail)
    # Dimension authority (DESIGN / MARKUP / APPROVED_REVISION / UNKNOWN): who
    # set each dimension, and whether it may govern. CONFLICT values are
    # dropped here (a required one refuses); provisional markups run flagged.
    from src.dimension_authority import apply_authority
    dims, authority = apply_authority(dims, DIMENSION_FIELDS, REQUIRED_FIELDS)
    has_conf = bool(dims.pop("has_confinement_zone", False))

    missing = [f for f in REQUIRED_FIELDS if dims.get(f) in (None, "")]
    if dims.get("ring_spacing_in") in (None, "") and not str(dims.get("ring_schedule") or "").strip():
        missing.append("ring_spacing_in|ring_schedule")
    if missing:
        raise ValueError(f"cage contract: required facts missing: {missing}")

    inputs: Dict[str, Any] = {}
    provenance: Dict[str, Dict[str, Any]] = {}
    assumptions: List[Dict[str, Any]] = []

    for f in TEMPLATE_FIELDS:
        if dims.get(f) not in (None, ""):
            inputs[f] = dims[f]
            cls = str(prov_in.get(f) or OBSERVED).upper()
            if cls not in PROVENANCE_CLASSES:
                cls = OBSERVED
            provenance[f] = {"class": cls, "value": dims[f], "evidence": evidence.get(f)}

    def _assume(field: str, value: Any, cls: str, affects: Tuple[str, ...], why: str) -> None:
        provenance[field] = {"class": cls, "value": value, "evidence": None, "assumed": True}
        assumptions.append({"field": field, "value": value, "class": cls, "affects": list(affects), "why": why})

    for field, (value, cls, affects, why) in _ASSUMABLE.items():
        if field in inputs and provenance[field]["class"] in (UNRESOLVED, COMPANY_STANDARD):
            pv = provenance[field]
            assumptions.append({"field": field, "value": pv["value"], "class": pv["class"],
                                "affects": list(affects),
                                "why": f"{field}={pv['value']!r} supplied as {pv['class']}"
                                       + (f" ({pv['evidence']})" if pv.get("evidence") else "")})
            continue
        if field not in inputs:
            if str(prov_in.get(field) or "").upper() == UNRESOLVED and field not in governing:
                # (a governing-detail deferral is labelled by mark_governing)
                # The drawing addressed it but no usable value reached the engine.
                why = f"{evidence.get(field) or 'stated value unusable'}; engine default used"
                cls = UNRESOLVED
            _assume(field, value, cls, affects, why)

    # Ambiguities the drawing reader could not settle (e.g. a tie note with no
    # spacing for the remainder): carried as review reasons on the rows they touch.
    for amb in dims.pop("_ambiguities", None) or []:
        cls = str(amb.get("class") or UNRESOLVED).upper()
        rules = {"verts": _VERTS, "rings": _RINGS, "braces": _BRACES}
        affects = [rules[a] for a in (amb.get("affects") or ["rings"]) if a in rules] or [_RINGS]
        assumptions.append({"field": amb.get("field"), "value": inputs.get(amb.get("field")),
                            "class": cls if cls in PROVENANCE_CLASSES else UNRESOLVED,
                            "affects": affects, "why": amb.get("why")})
        if amb.get("field") in provenance and cls == UNRESOLVED:
            provenance[amb["field"]]["class"] = UNRESOLVED

    is_spiral = str(inputs.get("transverse_type") or "").lower() == "spiral"
    if is_spiral and "spiral_end_turns" not in inputs:
        _assume(*_SPIRAL_TURNS)
    if not is_spiral:
        _resolve_lap(inputs, provenance, dims.pop("_ring_lap_reading", None), governing, _assume)

    if "top_zone_len_in" not in inputs and not str(inputs.get("ring_schedule") or "").strip():
        if has_conf:
            # A tighter zone is stated but not dimensioned: do not invent it.
            inputs["top_zone_len_in"] = 0.0
            _assume("top_zone_len_in", 0.0, UNRESOLVED, (_RINGS,),
                    "confinement / tight top zone indicated but not dimensioned; run without it")
        else:
            inputs["top_zone_len_in"] = 0.0
            provenance["top_zone_len_in"] = {"class": INFERRED, "value": 0.0,
                                             "evidence": "no tighter top zone stated"}

    if not is_spiral:
        _flag_schedule_overrun(inputs, provenance, assumptions)

    # Missing governing detail: before the dimension-authority reasons (see rect contract).
    missing_details = mark_governing(governing, provenance, assumptions, (_VERTS, _RINGS, _BRACES))

    # Values the contract assumed with a COMPANY_STANDARD default are left to
    # the engine's own default (not passed), so the engine stays the authority.
    from src.dimension_authority import RESOLVED as _AUTH_RESOLVED, provenance_extras, summarize
    for f, r in authority.items():
        pv = provenance.setdefault(f, {"class": UNRESOLVED, "value": None, "evidence": None})
        pv.update(provenance_extras(r))
        if r["resolution"] != _AUTH_RESOLVED:
            pv["class"] = UNRESOLVED if r["resolution"] == "CONFLICT" else pv["class"]
            assumptions.append({"field": f, "value": r["value"], "class": UNRESOLVED,
                                "affects": list((_VERTS, _RINGS, _BRACES)),
                                "why": f"{r['resolution'].lower()} dimension ({r['authority']}"
                                       + (f", {r['source_ref']}" if r["source_ref"] else "")
                                       + f"): {r['why']}"})

    return {
        "contract_version": CONTRACT_VERSION,
        "dimension_authority": gate_approval(summarize(authority), missing_details),
        "plan_code": PLAN_CODE,
        "inputs": inputs,
        "provenance": provenance,
        "assumptions": assumptions,
    }


def _flag_schedule_overrun(inputs: Dict[str, Any], provenance: Dict[str, Dict[str, Any]],
                           assumptions: List[Dict[str, Any]]) -> None:
    """Counted ring zones that run past the cage contradict the drawing.

    The engine places a counted zone's full count whatever the cage length
    (only the balance zone is fitted), so "(20) TIES @ 6\"" on a 5' pier would
    place rings below the cage without a word. The run is the one the engine
    uses: depth less the top and bottom clearances, stated or defaulted."""
    sched = str(inputs.get("ring_schedule") or "").strip()
    if not sched or inputs.get("cage_depth_ft") in (None, ""):
        return
    from vistadetail.engine.rules.cage_rules import RingScheduleError, _read_ring_schedule, ring_positions
    try:
        zones = _read_ring_schedule(sched).zones
    except RingScheduleError:
        return                                      # the engine reports an unreadable schedule itself

    def _clear(field: str) -> float:
        pv = provenance.get(field) or {}
        v = inputs.get(field, pv.get("value"))
        return float(v if v not in (None, "") else _ASSUMABLE[field][0])

    run = float(inputs["cage_depth_ft"]) * 12 - _clear("top_clear_in") - _clear("bot_clear_in")
    counted = [pos for pos, _, zi in ring_positions(zones, run) if zones[zi][0] is not None]
    if counted and max(counted) > run + 1e-6:
        why = (f"ring schedule \"{sched}\": the counted zones reach {max(counted):g}\" down, longer than the "
               f"{run:g}\" cage run — the count, the spacing or the cage length is wrong")
        assumptions.append({"field": "ring_schedule", "value": sched, "class": UNRESOLVED,
                            "affects": [_RINGS], "why": why})
        if "ring_schedule" in provenance:
            provenance["ring_schedule"]["class"] = UNRESOLVED


# ---------------------------------------------------------------------------
# Engine run
# ---------------------------------------------------------------------------

def run_classic_engine(inputs: Dict[str, Any], template: Any = None) -> Tuple[list, List[Dict[str, str]]]:
    """Run a re-vendored Classic cage template (Circular by default) through the
    upstream-parity pipeline."""
    from vistadetail.engine.classic_parity import generate_barlist_classic
    from vistadetail.engine.reasoning_logger import ReasoningLogger
    if template is None:
        from vistadetail.engine.templates.cage import CageTemplate
        template = CageTemplate()

    log = ReasoningLogger(None)
    with contextlib.redirect_stdout(io.StringIO()):
        rows = generate_barlist_classic(template, dict(inputs), log)
    warnings = [
        {"message": str(msg), "detail": str(detail or ""), "source": str(src or "")}
        for (_ts, tag, msg, detail, src) in log.get_lines()
        if "WARN" in str(tag).upper()
    ]
    return rows, warnings


# Rows that exist only because of a shop practice, keyed to the input that says
# whether the drawing asked for them. Both cage templates add rack braces by
# default; a drawing that never mentions braces has not specified them.
_SHOP_DEFAULT_ROWS = {
    "rule_cage_rack_braces": "brace_count",
    "rule_rect_cage_braces": "brace_count",
}
SHOP_DEFAULT_TOKEN = "shop_default_not_on_drawing"

# Ambiguity fields (see src/param_solver_bridge.py) that say the DRAWING prints
# a bend or hook on this bar which the engine's shape does not include. That is
# not a defaulted dimension: the engine's straight length is structurally short
# of the fabricated bar, so it is never offered as a cut length.
_UNMODELLED_SHAPE_FIELDS = {"vertical_end_hook"}
UNMODELLED_SHAPE_TOKEN = "printed_bend_not_modelled"


def _lap_why(pv: Dict[str, Any]) -> str:
    if pv.get("value") is not None:
        return f"{float(pv['value']):g}\" given without drawing evidence or a verified rule"
    return "not on the drawing, no verified shop rule"


def fabrication_withheld(row: Any, provenance: Dict[str, Any],
                         assumptions: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Why this engine row must not be fabricated from as generated, or None.

    Three cases, all of which keep the row and its shape visible so an estimator
    can act on it, and all of which withhold the cut length:

    * the drawing prints a bend/hook on this bar that the engine's shape does
      not model (``_UNMODELLED_SHAPE_FIELDS``) — the engine length is short of
      the real bar, so publishing it would under-cut the steel;
    * a lapped ring whose lap is UNRESOLVED (not on the drawing, no verified
      shop rule; src/ring_lap.py) — the engine's placeholder lap is a
      convention, not a fact, so its length is a provisional estimate only;
    * the row's existence rests on a COMPANY_STANDARD default (no drawing
      evidence, no approved rule) — it is a review item, not a drawing bar.

    ``assumptions`` is this row's own assumption list (``classic_payload``
    already filters ``contract["assumptions"]`` by ``source_rule``).
    """
    rule = str(getattr(row, "source_rule", "") or "")
    for a in assumptions or []:
        field = str(a.get("field") or "")
        if field in _UNMODELLED_SHAPE_FIELDS and rule in (a.get("affects") or [rule]):
            return {"token": UNMODELLED_SHAPE_TOKEN, "field": field,
                    "why": f"{field}: the drawing prints a bend on this bar that the engine's shape "
                           f"does not include, so the engine length is short of the fabricated bar — "
                           f"cut length withheld until the bend is detailed"}
    lap = provenance.get("ring_lap_in") or {}
    if rule == _RINGS and getattr(row, "shape", "") == "Rng" and lap.get("class") == UNRESOLVED:
        from src.ring_lap import provisional_note
        od = getattr(row, "leg_o_in", None) or getattr(row, "leg_c_in", None)
        return {"token": RING_LAP_TOKEN, "field": "ring_lap_in",
                "provisional_length_in": getattr(row, "length_in", None),
                "placeholder_lap_in": getattr(row, "leg_k_in", None),
                "why": f"ring lap not confirmed ({_lap_why(lap)}); cut length withheld until the lap is "
                       f"stated or a verified shop rule applies — "
                       f"{provisional_note(getattr(row, 'length_in', None), getattr(row, 'leg_k_in', None), od)}"}
    field = _SHOP_DEFAULT_ROWS.get(rule)
    if not field:
        return None
    pv = provenance.get(field) or {}
    if pv.get("class") != COMPANY_STANDARD and not pv.get("assumed"):
        return None                     # the drawing called for it
    return {"token": SHOP_DEFAULT_TOKEN, "field": field,
            "why": f"{field} is a shop default, not on the drawing — cut length withheld until "
                   f"an estimator accepts the shop practice for this job"}


def classic_payload(row: Any, contract: Dict[str, Any], warnings: List[Dict[str, str]]) -> Dict[str, Any]:
    """Lossless Classic row payload (+ Classic serializer-style formatted legs)."""
    from vistadetail.engine.bend_types import dims_for
    from vistadetail.engine.classic_parity import UPSTREAM_COMMIT
    from vistadetail.engine.hooks import BAR_WEIGHT_LB_FT
    from vistadetail.engine.schema import fmt_inches

    raw = dataclasses.asdict(row)
    legs = {L: {"in": raw[f"leg_{L}_in"],
                "fmt": fmt_inches(raw[f"leg_{L}_in"]) if raw[f"leg_{L}_in"] is not None else ""}
            for L in _LEGS}
    affected = [a for a in contract["assumptions"] if row.source_rule in a["affects"]]
    reasons: List[str] = []
    if row.review_flag:
        reasons.append(f"engine: {row.review_flag}")
    for a in affected:
        reasons.append(f"{a['class'].lower()}: {a['field']} — {a['why']}")
    if row.shape == "SPI" and "spiral_end_turns" in contract["provenance"]:
        # Name the finishing turns this spiral was built with and where that
        # value came from (OBSERVED drawing fact vs COMPANY_STANDARD default).
        pv = contract["provenance"]["spiral_end_turns"]
        reasons.append(f"spiral finishing turns: {float(pv['value']):g} each end ({pv['class']})")
    withheld = fabrication_withheld(row, contract["provenance"], affected)
    if withheld:
        reasons.insert(0, f"{withheld['token']}: {withheld['why']}")
    if row.source_rule == _RINGS:
        # The engine's spacing check now validates the spacing(s) that placed
        # these bars (transverse_spacings); a violation belongs on this row.
        for w in warnings:
            msg = w["message"].strip()
            if w["source"] == "Validator" and msg.startswith(_SPACING_WARNINGS):
                reasons.append(f"engine validator: {msg}")
    return {
        "row": raw,
        "fmt": {"length": fmt_inches(row.length_in), "legs": legs},
        "weight_lb": round(row.qty * (row.length_in / 12.0) * BAR_WEIGHT_LB_FT.get(row.size, 0.0), 2),
        "bend_dims_required": list(dims_for(row.bend_type)) if row.bend_type else [],
        "engine": {"template": contract.get("template", "Circular Cage"),
                   "template_version": contract.get("template_version", "3.0"),
                   "pipeline": "vistadetail.engine.classic_parity.generate_barlist_classic",
                   "upstream": "RebarGenerator", "upstream_commit": UPSTREAM_COMMIT},
        "contract_version": contract["contract_version"],
        "dimension_authority": contract.get("dimension_authority"),
        "inputs": dict(contract["inputs"]),
        "provenance": contract["provenance"],
        "assumptions": affected,
        "engine_warnings": warnings,
        "needs_review": bool(reasons),
        "review_reasons": reasons,
        "fabrication_withheld": withheld,
    }


def solve_circular_cage(dims: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Contract → Classic engine → one PRO callout per Classic BarRow."""
    contract = build_contract(dims)
    rows, warnings = run_classic_engine(contract["inputs"])
    out: List[Dict[str, Any]] = []
    for row in rows:
        payload = classic_payload(row, contract, warnings)
        legacy = _SHAPE_MAP.get(row.shape, {"shape_type": None, "bar_shape": row.shape.lower(), "bend_type": row.shape.lower()})
        callout: Dict[str, Any] = {
            "quantity": int(row.qty),
            "bar_size": row.size,
            "bar_type": "fixed_qty",
            "bar_marks": [row.mark] if row.mark else [],
            "location": row.ref,
            "description": row.notes,
            "shape_type": legacy["shape_type"],
            "source": SOURCE_TAG,
            "confidence": 1.0,
            CLASSIC_ROW_KEY: payload,
        }
        if payload["needs_review"]:
            callout["needs_review"] = True
            callout["needs_review_reason"] = " | ".join(payload["review_reasons"])
        out.append(callout)
    return out


# ---------------------------------------------------------------------------
# StandardPlanSolver
# ---------------------------------------------------------------------------

class CircularCageSolver:
    """CAGE_DRILLED_PIER → validated Classic Circular Cage engine."""

    plan_code = PLAN_CODE
    plan_description = "Circular drilled-pier cage — Classic Circular Cage engine (RebarGenerator)"

    _LABEL_KEYWORDS = [
        "cage", "drilled pier", "drilled shaft", "caisson", "drilled pile",
        "shaft cage", "pier cage", "caisson cage",
    ]

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        label_lower = (structure_label or "").lower()
        has_label = any(kw in label_lower for kw in self._LABEL_KEYWORDS)
        try:
            build_contract(dimensions)
            has_dims = True
        except ValueError:
            has_dims = False
        if has_label and has_dims:
            return 0.93
        if has_label:
            return 0.40   # right structure, required facts missing — never fired
        if has_dims:
            return 0.30
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        return solve_circular_cage(dimensions)

    def __repr__(self) -> str:
        return f"CircularCageSolver({self.plan_code})"
