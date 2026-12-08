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
import re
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

# Partial refusal (2026-11-06). The drawing addresses the ring/tie steel but the
# note is unreadable or contradictory, so no ring placement (schedule or
# spacing) reaches the contract. Only the ring rule needs that fact: the
# verticals and braces still run, and the ring row is emitted UNRESOLVED and
# withheld -- no count, no spacing, no cut length -- quoting the note and the
# refusal. A cage whose drawing never states transverse steel still refuses.
TRANSVERSE_UNRESOLVED_TOKEN = "transverse_unresolved"
# The hoop note gives the placement but never a bar size (2026-11-15): same
# partial path, the hoop row is emitted with no size, count or cut length.
RING_SIZE_TOKEN = "ring_size_not_on_drawing"
_TRANSVERSE_PLACEMENT = "ring_spacing_in|ring_schedule"
# engine_review status for such a cage (see transverse_review_item).
TRANSVERSE_WITHHELD = "TRANSVERSE_WITHHELD"
# Validator warnings about the transverse spacing (vistadetail cage_rules.rule_validate_cage).
_SPACING_WARNINGS = ("Ring spacing", "Spiral pitch")

# A cage built under a shop rule nobody has confirmed in writing (src/shop_shape_rules.py):
# every row is shown with its estimate and none is released.
SHOP_RULE_UNCONFIRMED_TOKEN = "shop_rule_unconfirmed"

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

def _unresolved_tie_notes(dims: Dict[str, Any]) -> List[str]:
    """Why the drawing's own ring/tie note gave no placement, or [] when it gave
    none to read.

    These are the bridge's UNRESOLVED ``ring_schedule`` ambiguities
    (src/cage_tie_schedule.py), each of which quotes the printed note. An empty
    list means the drawing is silent about transverse steel, and that is still a
    full refusal: a ring row is only ever emitted for a note that exists.
    """
    if str(dims.get("transverse_type") or "").lower() == "spiral":
        return []          # a spiral with no pitch is a different refusal
    return [str(a["why"]) for a in dims.get("_ambiguities") or []
            if isinstance(a, dict) and a.get("field") == "ring_schedule" and a.get("why")
            and str(a.get("class") or UNRESOLVED).upper() == UNRESOLVED]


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

    One exception: when the ONLY missing fact is the ring placement and the
    drawing's ring/tie note is present but unreadable or contradictory, the
    contract carries ``transverse_withheld`` instead of raising, so the vertical
    rows are not lost with the ring row (see ``solve_circular_cage``).
    """
    dims = dict(dims or {})
    prov_in = dict(dims.pop("_provenance", None) or {})
    evidence = dict(dims.pop("_evidence", None) or {})
    governing = dict(dims.pop("_governing", None) or {})   # field -> {"ref", "note"} (missing detail)
    # Dimension authority (DESIGN / MARKUP / APPROVED_REVISION / UNKNOWN): who
    # set each dimension, and whether it may govern. CONFLICT values are
    # dropped here (a required one refuses); provisional markups run flagged.
    from src.dimension_authority import apply_authority
    accepted_clear = accepted_end_clearances(dims)
    dims, authority = apply_authority(dims, DIMENSION_FIELDS, REQUIRED_FIELDS)
    has_conf = bool(dims.pop("has_confinement_zone", False))
    shape_rule = dims.pop("_shop_shape_rule", None)   # src/shop_shape_rules.round_cage_dims

    missing = [f for f in REQUIRED_FIELDS if dims.get(f) in (None, "")]
    if dims.get("ring_spacing_in") in (None, "") and not str(dims.get("ring_schedule") or "").strip():
        missing.append(_TRANSVERSE_PLACEMENT)
    transverse_withheld: Optional[Dict[str, Any]] = None
    tie_notes = _unresolved_tie_notes(dims) if missing == [_TRANSVERSE_PLACEMENT] else []
    if tie_notes:
        transverse_withheld = {"status": UNRESOLVED, "missing": list(missing),
                               "refusal": f"cage contract: required facts missing: {missing}",
                               "evidence": tie_notes}
        missing = []
    printed_hoops = str(evidence.get("ring_schedule") or "").strip()
    if missing == ["ring_bar_size"] and printed_hoops:
        # The drawing calls for hoops and places them, but prints no hoop size.
        # No size is assumed: the hoop row is withheld, the verticals still run.
        transverse_withheld = {"status": UNRESOLVED, "missing": list(missing), "kind": "size",
                               "refusal": f"cage contract: required facts missing: {missing}",
                               "evidence": [x.strip() for x in printed_hoops.split(" | ") if x.strip()]}
        missing = []
    if missing:
        raise ValueError(f"cage contract: required facts missing: {missing}")

    inputs: Dict[str, Any] = {}
    provenance: Dict[str, Dict[str, Any]] = {}
    assumptions: List[Dict[str, Any]] = []
    if transverse_withheld:
        # Labelled before the ambiguity loop below, which attaches each quoted
        # note to the ring row as an UNRESOLVED assumption.
        if transverse_withheld.get("kind") == "size":
            provenance["ring_bar_size"] = {"class": UNRESOLVED, "value": None, "resolution": UNRESOLVED,
                                           "evidence": " | ".join(transverse_withheld["evidence"])}
        else:
            provenance["ring_schedule"] = {"class": UNRESOLVED, "value": None,
                                           "evidence": " | ".join(tie_notes), "resolution": UNRESOLVED}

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
        if field not in inputs and field in accepted_clear and field not in governing \
                and str(prov_in.get(field) or "").upper() != UNRESOLVED:
            apply_accepted_clearance(field, accepted_clear[field], inputs, provenance, assumptions, affects)
            continue
        if field not in inputs:
            if str(prov_in.get(field) or "").upper() == UNRESOLVED and field not in governing:
                # (a governing-detail deferral is labelled by mark_governing)
                # The drawing addressed it but no usable value reached the engine.
                why = f"{evidence.get(field) or 'stated value unusable'}; engine default used"
                cls = UNRESOLVED
            _assume(field, value, cls, affects, why)

    if isinstance(shape_rule, dict) and shape_rule.get("rule_id"):
        apply_shape_rule(shape_rule, inputs, provenance, assumptions)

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

    # A required dimension the drawing does not state as one printed value (a
    # depth summed from two dimensions, edited CAD text): it runs, UNRESOLVED,
    # and the rows built on it are withheld (fabrication_withheld). Named here
    # so each affected row carries the reason.
    for field, affects in _UNVERIFIED_DIMENSION_FLAGS.items():
        pv = provenance.get(field)
        if pv and pv.get("class") == UNRESOLVED and not pv.get("assumed"):
            assumptions.append({"field": field, "value": pv.get("value"), "class": UNRESOLVED,
                                "affects": list(affects),
                                "why": f"{pv.get('evidence') or 'not a verified drawing dimension'}"})

    printed = dims.pop("_printed_vert_length_in", None)
    if isinstance(printed, dict) and printed.get("value") and not transverse_withheld:
        _compare_printed_vert_length(float(printed["value"]), str(printed.get("verbatim") or ""),
                                     inputs, provenance, assumptions, markup=printed.get("markup"))

    is_spiral = str(inputs.get("transverse_type") or "").lower() == "spiral"
    if is_spiral:
        from src import spiral_finish as _sf
        if not _sf.apply_turns_convention(inputs, provenance, assumptions) and "spiral_end_turns" not in inputs:
            _assume(*_SPIRAL_TURNS)
        _sf.apply_spiral_brace_estimate(inputs, provenance, assumptions)
    if not is_spiral:
        _resolve_lap(inputs, provenance, dims.pop("_ring_lap_reading", None), governing, _assume)

    # (With the rings withheld nothing is placed, so "no tighter top zone" is not inferred.)
    if (not transverse_withheld and "top_zone_len_in" not in inputs
            and not str(inputs.get("ring_schedule") or "").strip()):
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
        if not transverse_withheld:
            _apply_bottom_ring_rule(inputs, provenance, assumptions)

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

    contract = {
        "contract_version": CONTRACT_VERSION,
        "dimension_authority": gate_approval(summarize(authority), missing_details),
        "plan_code": PLAN_CODE,
        "inputs": inputs,
        "provenance": provenance,
        "assumptions": assumptions,
    }
    if transverse_withheld:
        # Withheld steel blocks approval of the cage, whatever the dimensions say.
        contract["dimension_authority"]["approval_ready"] = False
        contract["transverse_withheld"] = transverse_withheld
    if SHAPE_FIELD in provenance:
        contract["shop_shape_rule"] = shape_rule
        if not provenance[SHAPE_FIELD].get("confirmed"):
            contract["dimension_authority"]["approval_ready"] = False
    attach_dropped_families(contract, dims)
    return contract


SHAPE_FIELD = "cage_shape"          # src/shop_shape_rules.SHAPE_FIELD
RING_COUNT_FIELD = "ring_count"     # src/shop_shape_rules.RING_COUNT_FIELD


def apply_shape_rule(rule: Dict[str, Any], inputs: Dict[str, Any], provenance: Dict[str, Dict[str, Any]],
                     assumptions: List[Dict[str, Any]]) -> None:
    """Label a cage that is round by a shop rule, not by the drawing.

    The shape goes on the provenance with the rule id (COMPANY_STANDARD, never
    OBSERVED), as a review reason on every row. The side cover is the rule's
    only when the drawing prints none: a printed cover is already in ``inputs``
    and is left exactly as read. While the rule is unconfirmed every row is
    withheld (``fabrication_withheld``)."""
    rid, label = str(rule["rule_id"]), str(rule.get("label") or rule["rule_id"])
    provenance[SHAPE_FIELD] = {
        "class": COMPANY_STANDARD, "value": rule.get("shape"), "rule_id": rid, "value_origin": "shop_rule",
        "confirmed": bool(rule.get("confirmed")), "stated_by": rule.get("stated_by"),
        "stated_on": rule.get("stated_on"), "evidence": rule.get("source"),
        "open_questions": list(rule.get("open_questions") or [])}
    assumptions.append({
        "field": SHAPE_FIELD, "value": rule.get("shape"), "class": COMPANY_STANDARD, "rule_id": rid,
        "affects": [_VERTS, _RINGS, _BRACES],
        "why": f"the drawing shows this pole base as an elevation only and does not state its section; "
               f"built as a {rule.get('shape')} cage by {label}, not from the drawing"})
    cover = rule.get("cover_each_side_in")
    pv = provenance.get("cover_in") or {}
    if cover is None or not pv.get("assumed") or pv.get("class") != COMPANY_STANDARD:
        return                          # a printed (or addressed) cover: the rule supplies nothing
    inputs["cover_in"] = float(cover)
    provenance["cover_in"] = {"class": COMPANY_STANDARD, "value": float(cover), "evidence": rule.get("source"),
                              "assumed": True, "rule_id": rid, "value_origin": "shop_rule",
                              "confirmed": bool(rule.get("confirmed"))}
    for a in assumptions:
        if a.get("field") == "cover_in":
            a.update({"value": float(cover), "rule_id": rid,
                      "why": f"side cover not printed; {float(cover):g}\" each side by {label}: ring OD = the "
                             f"printed width less {2 * float(cover):g}\""})


def attach_dropped_families(contract: Dict[str, Any], dims: Dict[str, Any]) -> None:
    """Carry the bridge's ``_dropped_families`` on the contract. A family the
    engine cannot build is open steel: the cage is not approval-ready."""
    families = [f for f in dims.pop("_dropped_families", None) or [] if isinstance(f, dict) and f.get("bar_size")]
    if families:
        contract["dropped_families"] = families
        contract["dimension_authority"]["approval_ready"] = False


def _engine_vert_length_in(inputs: Dict[str, Any], provenance: Dict[str, Dict[str, Any]]) -> Optional[float]:
    """The vertical length the Classic rule will compute: depth less the top and
    bottom clearances, stated or defaulted (never read back from the engine)."""
    if inputs.get("cage_depth_ft") in (None, ""):
        return None

    def _clear(field: str) -> float:
        pv = provenance.get(field) or {}
        v = inputs.get(field, pv.get("value"))
        return float(v if v not in (None, "") else _ASSUMABLE[field][0])

    return float(inputs["cage_depth_ft"]) * 12 - _clear("top_clear_in") - _clear("bot_clear_in")


def _compare_printed_vert_length(printed_in: float, verbatim: str, inputs: Dict[str, Any],
                                 provenance: Dict[str, Dict[str, Any]], assumptions: List[Dict[str, Any]],
                                 markup: Optional[Dict[str, Any]] = None) -> None:
    """A bar length printed on the vertical callout ("4-NO.6 BARS 66\" LONG") against
    the engine's depth-less-clearances length. Agreement is recorded as drawing
    evidence for the computed length. Disagreement is kept with both values: the
    engine value is NOT overwritten (the printed length may measure a different
    bar, e.g. before a hook), and the vertical row's cut is withheld until an
    engineer says which governs.

    Two more facts join the same reason (2026-11-08, UCSB pole base):
      * a printed straight length longer than the concrete it is cast in is a drawing
        conflict, said in those words;
      * a PDF comment replacing the printed length (``markup``, MARKUP authority) is
        shown with its author and date. It is never applied to the cut, and while it
        stands, agreement with the printed length does not verify the computed one."""
    computed = _engine_vert_length_in(inputs, provenance)
    if computed is None:
        return
    if abs(computed - printed_in) <= 0.5 and not markup:
        provenance["vert_length_in"] = {"class": OBSERVED, "value": computed,
                                        "evidence": f"printed on the vertical callout: \"{verbatim}\" ({printed_in:g}\") "
                                                    f"agrees with depth less clearances ({computed:g}\")"}
        return
    depth_in = float(inputs["cage_depth_ft"]) * 12
    parts = [f"the drawing prints the vertical bar length {printed_in:g}\" (\"{verbatim}\") "
             f"and depth less clearances gives {computed:g}\""]
    if printed_in > depth_in + 0.5 and not _HOOK_IN_TEXT_RE.search(verbatim):
        parts.append(f"a straight {printed_in:g}\" bar is longer than the {depth_in:g}\" of concrete it is cast in")
    if markup:
        parts.append(f"{markup['evidence']} — markup, not design: it replaces the printed length with "
                     f"{float(markup['value']):g}\" but is not applied until an engineer confirms it")
    why = "; ".join(parts) + "; which governs is not established — the engine length is shown, the cut is withheld"
    provenance["vert_length_in"] = {"class": UNRESOLVED, "value": computed, "printed_in": printed_in,
                                    **({"markup_in": float(markup["value"]), "markup_evidence": markup["evidence"]}
                                       if markup else {}),
                                    "evidence": f"printed \"{verbatim}\" = {printed_in:g}\" vs computed {computed:g}\""
                                                + (f" vs PDF comment {float(markup['value']):g}\"" if markup else "")}
    assumptions.append({"field": "vert_length_in", "value": computed, "class": UNRESOLVED,
                        "affects": [_VERTS], "why": why})


_HOOK_IN_TEXT_RE = re.compile(r"\bhook|\bbend|\bJ-?\s*BAR|\bL-?\s*BAR|\d+\s*°", re.I)


BOTTOM_RING_FIELD = "bottom_ring"


def _apply_bottom_ring_rule(inputs: Dict[str, Any], provenance: Dict[str, Dict[str, Any]],
                            assumptions: List[Dict[str, Any]]) -> None:
    """Close the cage with a ring at the bottom where a verified shop rule says so.

    PRO-only: the Classic engine and its schedule rule are not changed. The
    engine's own ``ring_positions`` says where the drawing's spacing puts the
    rings; when the last one stops short of the bottom of the vertical run and
    a verified rule (src/ring_lap.py) covers this ring, the schedule passed to
    the engine gets one closing zone: every ring the spacing placed stays where
    it was, plus one ring at the bottom. The schedule as read is kept in the
    provenance, and the row carries the rule as a review reason.

    It does not settle anything else: an unresolved schedule, depth or lap
    still withholds the ring cut exactly as before.
    """
    from src import ring_lap
    size = str(inputs.get("ring_bar_size") or "")
    if not size or inputs.get("cage_depth_ft") in (None, "") or inputs.get("hole_diameter_ft") in (None, ""):
        return
    if float(inputs.get("top_zone_len_in") or 0.0) > 0 and not str(inputs.get("ring_schedule") or "").strip():
        return                                      # legacy two-tier inputs: not a schedule this can extend

    def _val(field: str) -> float:
        pv = provenance.get(field) or {}
        v = inputs.get(field, pv.get("value"))
        return float(v if v not in (None, "") else _ASSUMABLE[field][0])

    od_in = float(inputs["hole_diameter_ft"]) * 12.0 - 2.0 * _val("cover_in")
    rule = ring_lap.verified_bottom_ring_rule(size, od_in)
    if rule is None:
        return
    from vistadetail.engine.rules.cage_rules import (RingScheduleError, _read_ring_schedule, ring_positions,
                                                     rings_from_schedule)
    sched = str(inputs.get("ring_schedule") or "").strip()
    try:
        if sched:
            spec = _read_ring_schedule(sched)
            if getattr(spec, "extras_each_end", 0) or getattr(spec, "size", None):
                return                              # shop lingo with its own extras / size: left exactly as typed
            zones = spec.zones
        elif inputs.get("ring_spacing_in") not in (None, ""):
            zones = [(None, float(inputs["ring_spacing_in"]))]
        else:
            return
    except RingScheduleError:
        return                                      # the engine reports an unreadable schedule itself
    run = float(inputs["cage_depth_ft"]) * 12.0 - _val("top_clear_in") - _val("bot_clear_in")
    placed = ring_positions(zones, run)
    if not placed or run <= 0:
        return
    last = max(pos for pos, _, _ in placed)
    gap = run - last
    if gap <= 0.01:
        return                                      # the spacing already ends on the bottom (or runs past it)
    counts = rings_from_schedule(zones, run)
    closed = ", ".join(f"{n}@{sp:g}" for n, sp in counts if n) + f", 1@{round(gap, 3):g}"
    as_read = sched or f"bal@{float(inputs['ring_spacing_in']):g}"
    inputs["ring_schedule"] = closed
    provenance[BOTTOM_RING_FIELD] = {
        "class": COMPANY_STANDARD, "value": round(gap, 3), "rule_id": rule.rule_id,
        "value_origin": "verified_shop_rule", "verified_by": rule.verified_by, "verified_on": rule.verified_on,
        "evidence": rule.source, "schedule_as_read": as_read, "schedule_run": closed}
    assumptions.append({
        "field": BOTTOM_RING_FIELD, "value": round(gap, 3), "class": COMPANY_STANDARD, "affects": [_RINGS],
        "rule_id": rule.rule_id,
        "why": f"one ring added at the bottom of the cage: the spaced rings stop {gap:.2f}\" above the bottom of "
               f"the verticals; verified shop rule {rule.rule_id} (confirmed by {rule.verified_by}, "
               f"{rule.verified_on}). Schedule as read: {as_read}"})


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

# Straight bars whose cut length is the extent less the two end clearances (circular
# verticals, rectangular longitudinals). A clearance the drawing does not state runs on
# the engine's 3" default (COMPANY_STANDARD): a direct term of the cut length that is
# neither a drawing fact nor a verified shop rule. Until 2026-11-12 it only flagged and
# the cut was released; recorded reads printed 9-6 and 10-6 where the verified bar is
# 9-7. Rings and ties are not here: no end clearance enters their length.
_END_CLEARANCE_ROWS = ("rule_cage_verticals", "rule_rect_cage_longs")
_END_CLEARANCES = ("top_clear_in", "bot_clear_in")
_END_CLEARANCE_NAMES = {"top_clear_in": "top clearance", "bot_clear_in": "bottom clearance"}


def accepted_end_clearances(dims: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Reviewer acceptances of an end clearance the drawing does not state.

    Read from ``dims["_accepted"]`` (a reviewer decision: the dispatcher strips the key
    from anything a model produced and injects it only from ``reviewer_decisions``).
    An acceptance counts only when it names the VALUE and WHO accepted it:
    ``{"top_clear_in": {"value": 3.0, "accepted_by": "...", "note": "...", "accepted_at": "..."}}``.
    Accepting the row in the review screen is not this; nothing here is inferred.
    Must be called before ``apply_authority`` (which consumes ``_accepted``).
    """
    out: Dict[str, Dict[str, Any]] = {}
    for f in _END_CLEARANCES:
        rec = (dims.get("_accepted") or {}).get(f)
        if dims.get(f) not in (None, "") or not isinstance(rec, dict):
            continue                    # a stated clearance goes through dimension authority, as before
        who, value = str(rec.get("accepted_by") or "").strip(), rec.get("value")
        if not who or isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            continue                    # no named value or no named person: not an approval
        out[f] = {"value": float(value), "accepted_by": who, "note": str(rec.get("note") or "").strip() or None,
                  "accepted_at": str(rec.get("accepted_at") or "").strip() or None}
    return out


def apply_accepted_clearance(field: str, rec: Dict[str, Any], inputs: Dict[str, Any],
                             provenance: Dict[str, Dict[str, Any]], assumptions: List[Dict[str, Any]],
                             affects: Tuple[str, ...]) -> None:
    """Run the accepted value and record who accepted what. The class stays
    COMPANY_STANDARD (it is still not a drawing fact) and the row stays flagged;
    only the cut-length withholding is lifted (``fabrication_withheld``)."""
    inputs[field] = rec["value"]
    provenance[field] = {"class": COMPANY_STANDARD, "value": rec["value"], "evidence": None, "assumed": False,
                         "accepted_by": rec["accepted_by"], "accepted_note": rec["note"],
                         "accepted_at": rec["accepted_at"], "acceptance": "explicit_value"}
    when = f" on {rec['accepted_at']}" if rec["accepted_at"] else ""
    note = f" ({rec['note']})" if rec["note"] else ""
    assumptions.append({"field": field, "value": rec["value"], "class": COMPANY_STANDARD, "affects": list(affects),
                        "why": f"{_END_CLEARANCE_NAMES[field]} not stated on the drawing; {rec['value']:g}\" "
                               f"accepted by {rec['accepted_by']}{when}{note}"})

# Ambiguity fields (see src/param_solver_bridge.py) that say the DRAWING prints
# a bend or hook on this bar which the engine's shape does not include. That is
# not a defaulted dimension: the engine's straight length is structurally short
# of the fabricated bar, so it is never offered as a cut length.
_UNMODELLED_SHAPE_FIELDS = {"vertical_end_hook", "spiral_end_hook"}
UNMODELLED_SHAPE_TOKEN = "printed_bend_not_modelled"

# Family completeness (src/param_solver_bridge._record_families). The engines
# carry one vertical group and one transverse family. A second family the
# drawing calls is emitted as its own row under this token (no length, count
# only when printed for it), and an engine row whose count / size / spacing was
# read from the mix is withheld under it too.
_UNMODELLED_FAMILY_FIELDS = {"vertical_family", "transverse_family"}
FAMILY_NOT_MODELLED_TOKEN = "family_not_modelled"


def _cut_geometry(row: Any) -> Dict[str, Tuple[str, ...]]:
    """Dimensions this circular row's cut length is built from (Classic Circular
    Cage rules): verticals = depth less the end clears; a ring = pi x OD
    (OD = hole - 2 x cover) plus the lap (its own rule, src/ring_lap.py); a
    spiral = J x pi x OD with J from the run (depth less clears), the pitch and
    the finishing turns. Counts and ring spacing are not here: they never
    withhold a row. Braces are shop-default rows, withheld by their own rule."""
    if getattr(row, "shape", "") == "SPI":
        ring = ("hole_diameter_ft", "cover_in", "cage_depth_ft", "top_clear_in", "bot_clear_in",
                "ring_spacing_in", "spiral_end_turns")
    else:
        # The end type sets the hooks a ring's length includes (T3 none, T13
        # two). It withholds only when UNRESOLVED (a cited note nobody read);
        # the shop default for a drawing that is silent only flags.
        ring = ("hole_diameter_ft", "cover_in", "transverse_type")
    return {_VERTS: ("cage_depth_ft", "top_clear_in", "bot_clear_in"), _RINGS: ring}


# Dimensions whose UNRESOLVED class withholds the cut lengths built on them
# (same token and consumer handling as the rectangular contract, PR #18):
# the depth drives the vertical CUT length (the ring count it also drives is a
# count, flagged, never a reason to withhold a correct ring length); the hole
# diameter drives the ring OD; vert_length_in is the printed-vs-computed check.
_UNVERIFIED_DIMENSION_ROWS = {"cage_depth_ft": (_VERTS,), "hole_diameter_ft": (_RINGS,),
                              "vert_length_in": (_VERTS,)}
# Rows that carry the review reason for an UNRESOLVED required dimension.
_UNVERIFIED_DIMENSION_FLAGS = {"cage_depth_ft": (_VERTS, _RINGS), "hole_diameter_ft": (_RINGS,)}
UNVERIFIED_DIMENSION_TOKEN = "unverified_dimension"


def _unverified_dimensions(rule: str, provenance: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    hits = [(f, (provenance.get(f) or {}).get("evidence") or "value not established")
            for f, rows in _UNVERIFIED_DIMENSION_ROWS.items()
            if rule in rows and (provenance.get(f) or {}).get("class") == UNRESOLVED]
    if not hits:
        return None
    return {"token": UNVERIFIED_DIMENSION_TOKEN, "field": hits[0][0], "fields": [f for f, _ in hits],
            "why": "; ".join(f"{f}: {w}" for f, w in hits) + " — cut length withheld until the dimension is "
                   "verified; count, size, spacing and shape stay for review"}


def _lap_why(pv: Dict[str, Any]) -> str:
    if pv.get("value") is not None:
        return f"{float(pv['value']):g}\" given without drawing evidence or a verified rule"
    return "not on the drawing, no verified shop rule"


def fabrication_withheld(row: Any, provenance: Dict[str, Any],
                         assumptions: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Why this engine row must not be fabricated from as generated, or None.

    Four cases, all of which keep the row and its shape visible so an estimator
    can act on it, and all of which withhold the cut length:

    * the drawing prints a bend/hook on this bar that the engine's shape does
      not model (``_UNMODELLED_SHAPE_FIELDS``) — the engine length is short of
      the real bar, so publishing it would under-cut the steel;
    * a lapped ring whose lap is UNRESOLVED (not on the drawing, no verified
      shop rule; src/ring_lap.py) — the engine's placeholder lap is a
      convention, not a fact, so its length is a provisional estimate only;
    * a dimension the cut length is built from (``_cut_geometry``) is
      UNRESOLVED, deferred to a missing detail, or an unaccepted markup —
      the same ``unverified_dimension`` rule as rectangular cages;
    * the row's existence rests on a COMPANY_STANDARD default (no drawing
      evidence, no approved rule) — it is a review item, not a drawing bar.

    ``assumptions`` is this row's own assumption list (``classic_payload``
    already filters ``contract["assumptions"]`` by ``source_rule``).
    """
    rule = str(getattr(row, "source_rule", "") or "")
    shape = provenance.get(SHAPE_FIELD) or {}
    if shape.get("rule_id") and not shape.get("confirmed"):
        # The whole cage exists in this shape because of a shop rule that is
        # stated but not confirmed in writing: rows for review, no cut released.
        why = (f"{SHAPE_FIELD}: built as a {shape.get('value')} cage by shop rule {shape['rule_id']} "
               f"(stated by {shape.get('stated_by')}, {shape.get('stated_on')}), which the estimator has not "
               f"confirmed in writing; the drawing does not state the section")
        count = provenance.get(RING_COUNT_FIELD) or {}
        if rule == _RINGS and count.get("why"):
            why += f"; {count['why']}"
        return {"token": SHOP_RULE_UNCONFIRMED_TOKEN, "field": SHAPE_FIELD, "rule_id": shape["rule_id"],
                "why": why + " — cut length withheld until the estimator confirms the rule; the length shown "
                             "is an estimate only"}
    for a in assumptions or []:
        field = str(a.get("field") or "")
        if field in _UNMODELLED_SHAPE_FIELDS and rule in (a.get("affects") or [rule]) and not a.get("modelled_by"):
            return {"token": UNMODELLED_SHAPE_TOKEN, "field": field,
                    "why": f"{field}: the drawing prints a bend on this bar that the engine's shape "
                           f"does not include, so the engine length is short of the fabricated bar — "
                           f"cut length withheld until the bend is detailed"}
    for a in assumptions or []:
        field = str(a.get("field") or "")
        if field in _UNMODELLED_FAMILY_FIELDS and rule in (a.get("affects") or [rule]):
            return {"token": FAMILY_NOT_MODELLED_TOKEN, "field": field,
                    "why": f"{field}: {a.get('why')} — cut length withheld until each family is detailed "
                           f"on its own"}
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
    # A verified shop rule settles the lap (and the closing ring); it does not
    # settle where the drawing's own rings go. While the ring placement is
    # UNRESOLVED the count is not established, so the row is not cut-ready just
    # because its lap is now a confirmed number. (Before the rule existed, the
    # unconfirmed lap withheld these rows; this keeps them withheld for the
    # reason that remains. A ring whose lap is printed on the drawing is not
    # touched: it ships with its count flagged, as it always did.)
    sched = provenance.get("ring_schedule") or {}
    by_rule = lap.get("rule_id")        # only rows the lap rule would newly release; a printed lap ships as before
    if rule == _RINGS and getattr(row, "shape", "") == "Rng" and by_rule and sched.get("class") == UNRESOLVED:
        return {"token": UNVERIFIED_DIMENSION_TOKEN, "field": "ring_schedule", "fields": ["ring_schedule"],
                "why": f"ring_schedule: {sched.get('evidence') or 'ring placement not established'} — the lap is "
                       f"the verified shop rule {by_rule}, but the ring count rests on an unresolved placement; "
                       f"cut length withheld until the placement is verified"}
    # Same rule as rectangular cages (PR #18): a cut length built on a dimension
    # that is UNRESOLVED, deferred to a referenced detail not in hand, or an
    # unaccepted markup / conflict is not fabrication-ready. A dimension the
    # drawing simply does not state (COMPANY_STANDARD) only flags.
    from src.rect_cage_engine import unverified_geometry
    unverified = unverified_geometry(rule, provenance, _cut_geometry(row))
    if not unverified:
        unverified = _unverified_dimensions(rule, provenance)   # PR #23: derived depth / edited diameter / printed length
    if unverified:
        return unverified
    if rule in _END_CLEARANCE_ROWS:
        if rule != _VERTS:              # rectangular longs: their own unverified-dimension rule speaks first
            stronger = unverified_geometry(rule, provenance)
            if stronger:
                return stronger
        defaulted = [f for f in _END_CLEARANCES
                     if (provenance.get(f) or {}).get("class") == COMPANY_STANDARD
                     and not (provenance.get(f) or {}).get("accepted_by")]
        if defaulted:
            names = " and ".join(_END_CLEARANCE_NAMES[f] for f in defaulted)
            return {"token": SHOP_DEFAULT_TOKEN, "field": defaulted[0], "fields": defaulted,
                    "why": f"{names} not stated on the drawing; the bar length (extent less the end "
                           f"clearances) runs on the engine default 3\" — cut length withheld until the "
                           f"clearance is read from the drawing or a reviewer approves the clearance value "
                           f"itself (value and name recorded); accepting the row does not release it"}
    # Finishing turns (owner, 2026-11-22): the spiral is built on Vista's confirmed convention
    # (src/spiral_finish.apply_turns_convention). A different count printed on the drawing is kept
    # on the provenance as evidence; until an authorized reviewer confirms the convention for the
    # job, the cut is withheld. Never silently overridden, never chosen by the model.
    leg = provenance.get("brace_leg_in") or {}
    if rule == _BRACES and leg.get("value_origin") == "spiral_estimate" and not leg.get("accepted_by"):
        return {"token": SHOP_DEFAULT_TOKEN, "field": "brace_leg_in",
                "why": f"brace_leg_in: {leg.get('evidence')} — cut length withheld until a reviewer confirms "
                       f"the leg for this job"}
    turns = provenance.get("spiral_end_turns") or {}
    if getattr(row, "shape", "") == "SPI" and turns.get("printed") and not turns.get("accepted_by"):
        pr = turns["printed"]
        shown = (f"prints {float(pr['value']):g}" if pr.get("value") is not None
                 else "states finishing turns that could not be settled")
        return {"token": UNVERIFIED_DIMENSION_TOKEN, "field": "spiral_end_turns", "fields": ["spiral_end_turns"],
                "rule_id": turns.get("rule_id"),
                "why": f"spiral_end_turns: the drawing {shown} finishing turns each end ({pr.get('class')}); the "
                       f"confirmed shop convention {turns.get('rule_id')} is {float(turns['value']):g} and builds the "
                       f"spiral — cut length withheld until an authorized reviewer confirms the convention governs "
                       f"on this job"}
    # Spiral finishing turns are a direct term of the cut length. The engine's
    # default (2 each end) is nobody's confirmed number: a read that misses the
    # printed turns would otherwise release a cut the drawing does not support
    # (a G06 sibling pier, 2026-11-15). A verified shop rule (rule_id) or the
    # printed turns (OBSERVED) release it; the default only shows as an estimate.
    turns = provenance.get("spiral_end_turns") or {}
    if getattr(row, "shape", "") == "SPI" and turns.get("class") == COMPANY_STANDARD \
            and not turns.get("rule_id") and not turns.get("accepted_by"):
        return {"token": SHOP_DEFAULT_TOKEN, "field": "spiral_end_turns",
                "why": f"spiral finishing turns are not stated on the drawing; the spiral length runs on the "
                       f"engine default {turns.get('value')} each end — cut length withheld until the turns are "
                       f"read from the drawing or a verified shop rule applies"}
    field = _SHOP_DEFAULT_ROWS.get(rule)
    if not field:
        return None
    pv = provenance.get(field) or {}
    if pv.get("class") != COMPANY_STANDARD and not pv.get("assumed"):
        return None                     # the drawing called for it
    if pv.get("accepted_by"):
        return None                     # an authorized reviewer accepted the shop practice for this job
    return {"token": SHOP_DEFAULT_TOKEN, "field": field,
            "why": f"{field} is a shop default, not on the drawing — cut length withheld until "
                   f"an estimator accepts the shop practice for this job"}


# Two fixed phrases of the vendored Classic engine's review flags (vistadetail is byte-pinned to
# Classic: its words are restated here, never edited there).
_ENGINE_BRACE_NOTE = 'rack brace top=OD-1"/legs=12" generalized from 3ft-hole golds — pending review'
_ENGINE_TURNS_PENDING = "; 1 1/2 vs 2 convention pending confirmation"


def turns_settled(provenance: Dict[str, Any]) -> bool:
    """True when this cage's spiral finishing turns are not an open convention question: the
    confirmed shop rule built them, or a reviewer decided the value for this job."""
    pv = (provenance or {}).get("spiral_end_turns") or {}
    return bool(pv.get("rule_id") or pv.get("accepted_by") or pv.get("shop_rule_not_applied"))


def pro_engine_note(flag: Any, rule: Any, leg_in: Any, provenance: Dict[str, Any]) -> str:
    """The vendored engine's review flag as PRO shows it.

    Two of its fixed phrases go stale in PRO: the brace note always says legs=12" (the ring-cage
    default) whatever leg the row was cut with, and the spiral note calls the finishing-turns
    convention pending although VISTA-SPIRAL-TURNS-001 is settled (owner, 2026-11-22). The leg
    the row was cut with is named instead, and the settled question is dropped. Everything else
    in the flag is kept word for word.
    """
    text = str(flag or "")
    if str(rule or "") == "rule_cage_rack_braces" and _ENGINE_BRACE_NOTE in text:
        try:
            leg: Optional[float] = float(leg_in)
        except (TypeError, ValueError):
            leg = None
        if leg is not None and abs(leg - 12.0) > 1e-9:
            text = text.replace(_ENGINE_BRACE_NOTE, 'rack brace top=OD-1" generalized from 3ft-hole golds — '
                                                    f'pending review; legs={leg:g}" as run')
    if _ENGINE_TURNS_PENDING in text and turns_settled(provenance):
        text = text.replace(_ENGINE_TURNS_PENDING, "")
    return text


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
        reasons.append("engine: " + pro_engine_note(row.review_flag, row.source_rule, row.leg_a_in,
                                                    contract["provenance"]))
    for a in affected:
        reasons.append(f"{a['class'].lower()}: {a['field']} — {a['why']}")
    if row.shape == "SPI" and "spiral_end_turns" in contract["provenance"]:
        # Name the finishing turns this spiral was built with and where that
        # value came from (OBSERVED drawing fact vs COMPANY_STANDARD default).
        pv = contract["provenance"]["spiral_end_turns"]
        reasons.append(f"spiral finishing turns: {float(pv['value']):g} each end ({pv['class']})")
    spiral_finish = None
    if row.shape == "SPI":
        # Finishing geometry as separate, sourced parameters (src/spiral_finish.py): turns,
        # hook tails from the scoped shop rule, and the printed-vs-shop difference. Read-only:
        # the engine's row and the withholding decision are not changed.
        from src import spiral_finish as _sf
        spiral_finish = _sf.describe(row, contract)
        if spiral_finish:
            reasons.append(_sf.summary_line(spiral_finish))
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
        **({"spiral_finish": spiral_finish} if spiral_finish else {}),
    }


def _template_without(rule: str) -> Any:
    """The vendored Circular Cage template with one rule left out (the vendored
    file itself is never edited; the template name, and so the parity gate, is
    unchanged)."""
    from vistadetail.engine.templates.cage import CageTemplate
    template = CageTemplate()
    template.rules = [r for r in template.rules if r != rule]
    return template


def withheld_transverse_callout(contract: Dict[str, Any], warnings: List[Dict[str, str]]) -> Dict[str, Any]:
    """The ring/tie row of a cage whose tie note could not be read safely.

    It exists because the drawing calls for ring/tie steel of the stated size,
    and says nothing else: no count, no spacing, no shape geometry, no cut
    length, no weight and no mark are generated. The refusal the engine would
    have raised and the drawing note (quoted in each reason) ride along so an
    estimator can see why the row is open.
    """
    from vistadetail.engine.calculator import _apply_refs
    from vistadetail.engine.classic_parity import UPSTREAM_COMMIT
    from vistadetail.engine.schema import BarRow

    withheld = contract["transverse_withheld"]
    no_size = withheld.get("kind") == "size"
    size = contract["inputs"].get("ring_bar_size") or ""
    probe = BarRow(mark="", size=size, qty=0, length_in=0.0, shape="Rng", source_rule=_RINGS)
    _apply_refs([probe])                                     # Classic's own ref text for ring rows
    raw = dataclasses.asdict(probe)
    raw.update(qty=None, length_in=None, rule_mark="H1",
               notes="Rings / ties — UNRESOLVED: tie note not read; count, spacing and cut length withheld")
    why = ("ring/tie steel UNRESOLVED — the drawing's tie note is unreadable or contradictory, so no ring "
           "count, spacing or cut length was generated; the vertical bars are unaffected. Engine refusal: "
           f"{withheld['refusal']}")
    # Only the tie-note reasons: clearance / ring-type defaults shape no number
    # on a row that carries none, and would bury the reason it is open.
    affected = [a for a in contract["assumptions"]
                if _RINGS in a["affects"] and a.get("field") == "ring_schedule"]
    token, field = TRANSVERSE_UNRESOLVED_TOKEN, "ring_schedule"
    if no_size:
        token, field = RING_SIZE_TOKEN, "ring_bar_size"
        quoted = "; ".join(f'"{n}"' for n in withheld["evidence"])
        raw["notes"] = "Hoops — bar size not on the drawing; size, count and cut length withheld"
        why = (f"hoop bar size is not on the drawing — the hoop note reads {quoted} and gives no size, so no "
               f"size, count or cut length was generated; the vertical bars are unaffected")
        affected = []
    reasons = [f"{token}: {why}"]
    reasons += [f"{a['class'].lower()}: {a['field']} — {a['why']}" for a in affected]
    payload = {
        "row": raw,
        "fmt": {"length": "", "legs": {L: {"in": None, "fmt": ""} for L in _LEGS}},
        "weight_lb": None,
        "bend_dims_required": [],
        "engine": {"template": contract.get("template", "Circular Cage"),
                   "template_version": contract.get("template_version", "3.0"),
                   "pipeline": "vistadetail.engine.classic_parity.generate_barlist_classic",
                   "upstream": "RebarGenerator", "upstream_commit": UPSTREAM_COMMIT,
                   "rule_not_run": _RINGS},
        "contract_version": contract["contract_version"],
        "dimension_authority": contract.get("dimension_authority"),
        "inputs": dict(contract["inputs"]),
        "provenance": contract["provenance"],
        "assumptions": affected,
        "engine_warnings": warnings,
        "needs_review": True,
        "review_reasons": reasons,
        "fabrication_withheld": {"token": token, "field": field, "why": why,
                                 "refusal": withheld["refusal"], "evidence": list(withheld["evidence"])},
    }
    return {
        "quantity": None,                     # open: never a count the drawing did not give
        "bar_size": size or None,             # open: never a size the drawing did not give
        "bar_type": "fixed_qty",
        "bar_marks": [],
        "location": raw["ref"],
        "description": raw["notes"],
        "shape_type": _SHAPE_MAP["Rng"]["shape_type"],
        "source": SOURCE_TAG,
        "confidence": 0.0,                    # the engine asserts nothing about this row
        "needs_review": True,
        "needs_review_reason": " | ".join(reasons),
        CLASSIC_ROW_KEY: payload,
    }


_FAMILY_SHAPES = {"spiral": "SPI", "ring": "Rng"}


def unmodelled_family_callout(contract: Dict[str, Any], family: Dict[str, Any], source_rule: str,
                              warnings: List[Dict[str, str]]) -> Dict[str, Any]:
    """A bar family the drawing calls that the engine cannot build.

    It carries the drawing's bar size, the count printed for THIS family (or
    none: open, never derived), the verbatim callout, and no length, legs,
    weight or mark. Same payload shape as ``withheld_transverse_callout`` so
    the calculator, exports and review consumers already handle it. A shape is
    named only when the drawing's own word gives it (spiral / ring).
    """
    from vistadetail.engine.classic_parity import UPSTREAM_COMMIT
    from vistadetail.engine.schema import BarRow

    shape = _FAMILY_SHAPES.get(str(family.get("kind") or ""), "")
    probe = BarRow(mark="", size=family["bar_size"], qty=0, length_in=0.0, shape=shape or "Str",
                   source_rule=source_rule)
    raw = dataclasses.asdict(probe)
    qty = family.get("quantity")
    label = {"verts": "Vertical bars", "longs": "Longitudinal bars", "rings": "Rings / spiral",
             "ties": "Ties"}.get(str(family.get("role")), "Bars")
    raw.update(qty=qty, length_in=None, shape=shape, rule_mark="",
               ref=f"{label} — second family, not modelled",
               notes=f"{label} — NOT MODELLED: \"{family.get('evidence')}\"; length withheld")
    why = (f"{family.get('why')}. The drawing's callout is kept as its own row: \"{family.get('evidence')}\". "
           f"Size {family['bar_size']}; count " + (f"{qty} as printed" if qty is not None else "open (not printed "
           "for this family)") + "; no shape geometry, length or weight was generated")
    reasons = [f"{FAMILY_NOT_MODELLED_TOKEN}: {why}"]
    payload = {
        "row": raw,
        "fmt": {"length": "", "legs": {L: {"in": None, "fmt": ""} for L in _LEGS}},
        "weight_lb": None,
        "bend_dims_required": [],
        "engine": {"template": contract.get("template", "Circular Cage"),
                   "template_version": contract.get("template_version", "3.0"),
                   "pipeline": "vistadetail.engine.classic_parity.generate_barlist_classic",
                   "upstream": "RebarGenerator", "upstream_commit": UPSTREAM_COMMIT,
                   "rule_not_run": source_rule},
        "contract_version": contract["contract_version"],
        "dimension_authority": contract.get("dimension_authority"),
        "inputs": dict(contract["inputs"]),
        "provenance": contract["provenance"],
        "assumptions": [],
        "engine_warnings": warnings,
        "needs_review": True,
        "review_reasons": reasons,
        "fabrication_withheld": {"token": FAMILY_NOT_MODELLED_TOKEN, "field": f"{family.get('role')}_family",
                                 "why": why, "evidence": family.get("evidence")},
    }
    return {
        "quantity": qty,                      # open unless printed for this family
        "bar_size": family["bar_size"],
        "bar_type": "fixed_qty",
        "bar_marks": [],
        "location": raw["ref"],
        "description": raw["notes"],
        "shape_type": _SHAPE_MAP.get(shape, {}).get("shape_type") if shape else None,
        "source": SOURCE_TAG,
        "confidence": 0.0,
        "needs_review": True,
        "needs_review_reason": " | ".join(reasons),
        CLASSIC_ROW_KEY: payload,
    }


def insert_dropped_families(out: List[Dict[str, Any]], contract: Dict[str, Any],
                            warnings: List[Dict[str, str]], rules: Dict[str, str]) -> None:
    """Each dropped family's row goes right after the engine rows of its role."""
    for fam in contract.get("dropped_families") or []:
        rule = rules.get(str(fam.get("role")), "")
        at = max((i + 1 for i, c in enumerate(out) if c[CLASSIC_ROW_KEY]["row"].get("source_rule") == rule),
                 default=len(out))
        out.insert(at, unmodelled_family_callout(contract, fam, rule, warnings))


def transverse_review_item(struct: Dict[str, Any], rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Cage-level review item for a cage whose ring row was withheld, or None.

    Same record shape as a withheld cage (``engine_refusal``), so the review
    panel, engine_review.json/.csv and the API list it as not approval-ready.
    ``withholds_bars`` is False: the vertical and brace rows came from the
    drawing's own facts and stay in the barlist, flagged as they are.
    """
    import copy as _copy
    ring = next((r for r in rows if isinstance(r, dict) and isinstance(r.get(CLASSIC_ROW_KEY), dict)
                 and ((r[CLASSIC_ROW_KEY].get("fabrication_withheld") or {}).get("token")
                      in (TRANSVERSE_UNRESOLVED_TOKEN, RING_SIZE_TOKEN))), None)
    if ring is None:
        return None
    w = ring[CLASSIC_ROW_KEY]["fabrication_withheld"]
    reason = (f"ring/tie steel withheld: the tie note is unreadable or contradictory, so no ring count, "
              f"spacing or cut length was generated ({w['refusal']}). The vertical and brace rows are "
              f"in the barlist; the {ring['bar_size']} ring row carries its size only")
    if w.get("token") == RING_SIZE_TOKEN:
        reason = (f"hoop steel withheld: the hoop note gives no bar size, so no size, count or cut length was "
                  f"generated ({w['refusal']}). The vertical and brace rows are in the barlist")
    return {
        "plan_code": PLAN_CODE,
        "status": TRANSVERSE_WITHHELD,
        "structure_ref": struct.get("structure_ref"),
        "structure_label": struct.get("structure_label") or struct.get("element_label"),
        "reason": reason,
        "problems": list(w.get("evidence") or []),
        "cage_params": _copy.deepcopy(struct.get("cage_params")),
        "param_extraction": _copy.deepcopy(struct.get("param_extraction")),
        "withheld_callouts": [],
        "withholds_bars": False,
        "fabrication_rows": 0,
        "approval_ready": False,
    }


def _ring_count_under_shape_rule(row: Any, contract: Dict[str, Any]) -> Any:
    """The ring count of a cage built under a shop shape rule, from the printed notes.

    The engine places one ring at 0 (the top of the vertical run) and then one
    per printed spacing; that is its own count and is not changed. Ties the
    drawing prints as a count in a band with no spacing ("(3) TIES WITHIN 6\" OF
    TOP OF FOOTING") have no zone in the engine, so their printed count is added
    here. Whether they include the ring at 0, and how they are spaced, is the
    estimator's to say: the basis is recorded and the row stays withheld
    (``fabrication_withheld`` quotes it)."""
    rule = contract["shop_shape_rule"]
    bands = rule.get("counted_tie_bands") or {}
    spaced, banded = int(row.qty), int(bands.get("count") or 0)
    sched = contract["inputs"].get("ring_schedule") or (
        f"@{float(contract['inputs']['ring_spacing_in']):g}" if contract["inputs"].get("ring_spacing_in") else "")
    why = f"ring count {spaced + banded} = {spaced} spaced (one ring at 0, then at the printed spacing: {sched})"
    if banded:
        why += (f" + {banded} printed as a count (" + " | ".join(f'"{n}"' for n in bands.get("notes") or [])
                + f"); whether those {banded} include the ring at 0, and their spacing, is not confirmed")
    contract["provenance"][RING_COUNT_FIELD] = {
        "class": UNRESOLVED, "value": spaced + banded, "rule_id": rule["rule_id"], "spaced": spaced,
        "banded": banded, "evidence": " | ".join(bands.get("notes") or []) or None, "why": why}
    if not banded:
        return row
    return dataclasses.replace(row, qty=spaced + banded,
                               notes=f"{row.notes} + {banded} printed by count (split not confirmed)")


def solve_circular_cage(dims: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Contract → Classic engine → one PRO callout per Classic BarRow.

    With ``transverse_withheld`` the ring rule is not run; its row is replaced
    by ``withheld_transverse_callout`` in the ring rule's place (after the
    verticals)."""
    contract = build_contract(dims)
    partial = bool(contract.get("transverse_withheld"))
    rows, warnings = run_classic_engine(contract["inputs"], _template_without(_RINGS) if partial else None)
    out: List[Dict[str, Any]] = []
    for row in rows:
        if contract.get("shop_shape_rule") and row.source_rule == _RINGS and row.shape == "Rng":
            row = _ring_count_under_shape_rule(row, contract)
        if row.shape == "SPI":
            from src import spiral_finish as _sf
            row = _sf.apply_hook_rule(row, contract)       # confirmed hook tails are part of the length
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
    if partial:
        at = sum(1 for c in out if c[CLASSIC_ROW_KEY]["row"]["source_rule"] == _VERTS)
        out.insert(at, withheld_transverse_callout(contract, warnings))
    insert_dropped_families(out, contract, warnings, {"verts": _VERTS, "rings": _RINGS})
    return out


# ---------------------------------------------------------------------------
# Template card: a refused circular cage handed to the Classic form
# ---------------------------------------------------------------------------

TEMPLATE_NAME = "Circular Cage"
CARD_MIN_REQUIRED = 3   # of the 5 REQUIRED_FIELDS; fewer = too little read to be worth a form


def template_card(dims: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Pre-fill for the Classic Circular Cage form when the engine refused a cage.

    Carries only values the read supplied, each with its provenance class; a
    missing required field is left blank and listed, never defaulted, and a
    dimension in authority CONFLICT is left blank with its candidates named.
    The card is a review aid: it produces no rows and is never approval-ready.
    Returns None when fewer than CARD_MIN_REQUIRED required facts were read.
    """
    from src.dimension_authority import CONFLICT, apply_authority
    dims = dict(dims or {})
    prov_in = dict(dims.pop("_provenance", None) or {})
    evidence = dict(dims.pop("_evidence", None) or {})
    try:
        dims, authority = apply_authority(dims, DIMENSION_FIELDS, ())
    except ValueError:
        return None
    conflicts = {f: r for f, r in authority.items() if r.get("resolution") == CONFLICT}

    def _present(f: str) -> bool:
        if f == "vert_count":   # the form derives the count from a spacing
            return any(dims.get(k) not in (None, "") for k in ("vert_count", "vert_spacing_in"))
        return dims.get(f) not in (None, "")

    missing = [f for f in REQUIRED_FIELDS if not _present(f)]
    if len(REQUIRED_FIELDS) - len(missing) < CARD_MIN_REQUIRED:
        return None
    fields: Dict[str, Dict[str, Any]] = {}
    for f in (*TEMPLATE_FIELDS, "vert_spacing_in"):
        if f in conflicts:
            fields[f] = {"value": None, "class": UNRESOLVED, "evidence": evidence.get(f),
                         "conflict": [c.get("value") for c in conflicts[f].get("candidates") or []]}
        elif dims.get(f) not in (None, ""):
            cls = str(prov_in.get(f) or OBSERVED).upper()
            fields[f] = {"value": dims[f], "class": cls if cls in PROVENANCE_CLASSES else OBSERVED,
                         "evidence": evidence.get(f)}
    return {
        "template": TEMPLATE_NAME,
        "fields": fields,
        "missing_required": missing,
        "conflicts": sorted(conflicts),
        "fabrication_rows": 0,
        "approval_ready": False,
    }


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
