"""
PRO rectangular cage contract → validated Classic Rectangular Cage engine.

Same architecture as src/cage_engine.py (circular):

    drawing facts → contract (OBSERVED / INFERRED / COMPANY_STANDARD / UNRESOLVED)
                  → re-vendored RebarGenerator "Rectangular Cage" template + rules
                    (vistadetail.engine.classic_parity, pinned in vistadetail/UPSTREAM_CAGE.json)
                  → classic_engine_row (lossless) → calculator passthrough → BarRecord

Rules for this contract:
  * The drawing never names the engine's T1/T2 tie charts. tie_bend_type is
    therefore never OBSERVED: a supplied value keeps the class it came with
    (capped at INFERRED) and every tie row is flagged; a missing value runs
    the engine default T1 as UNRESOLVED.
  * End clears (top_clear_in / bot_clear_in) are inputs (upstream d6d2c41);
    the old fixed 6" is only the labelled default (3" + 3").
  * The 2 extra ties within the top 5" are added only when the drawing says
    so; when the drawing is silent the engine default (add them) is labelled
    UNRESOLVED and flagged rather than run as fact.
  * Missing governing detail ("FOR ... COVER, SEE (1/S3.1)" with 1/S3.1 not in
    hand): the company-standard default still runs (values unchanged), but the
    field is UNRESOLVED, never a verified requirement. Its provenance keeps
    both facts apart:
        class            UNRESOLVED           (engineering status; what flags rows)
        value_origin     COMPANY_STANDARD     (where the number came from)
        resolution       UNRESOLVED
        governing_ref    "1/S3.1"             governing_status "MISSING"
    and the contract's dimension_authority lists it under
    missing_governing_details with approval_ready forced False.
    A G07-style note governs cover / end clears (cover), tie ears and vert end
    hooks (hooks), the T1/T2 tie chart (bends) and laps; laps have no engine
    input and are recorded as review metadata (lap_splice, value None) only.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from src.cage_engine import (
    CLASSIC_ROW_KEY, COMPANY_STANDARD, INFERRED, OBSERVED, PROVENANCE_CLASSES,
    SOURCE_TAG, UNRESOLVED, _SHAPE_MAP, classic_payload, run_classic_engine, withheld_clause,
)

PLAN_CODE = "CAGE_RECTANGULAR"
CONTRACT_VERSION = "rect_cage_contract.v1"
TEMPLATE_NAME, TEMPLATE_VERSION = "Rectangular Cage", "1.1"

REQUIRED_FIELDS = ("section_width_in", "section_depth_in", "cage_length_ft", "long_bar_size",
                   "long_count", "tie_bar_size", "tie_spacing_in")

TEMPLATE_FIELDS = (
    "section_width_in", "section_depth_in", "cage_length_ft", "long_bar_size", "long_count",
    "long_hook_in", "tie_bar_size", "tie_spacing_in", "cover_in", "top_clear_in", "bot_clear_in",
    "tie_ear_in", "tie_bend_type", "supporting_footing", "pedestal_top_above_grade_in",
    "footing_bottom_below_grade_in", "footing_top_below_grade_in", "footing_thickness_in",
    "footing_bottom_cover_in", "pedestal_top_cover_in", "footing_bottom_basis",
    "pedestal_link_source", "brace_count", "brace_type", "brace_step_factor", "has_confinement_zone",
)

DIMENSION_FIELDS = ("section_width_in", "section_depth_in", "cage_length_ft", "top_clear_in", "bot_clear_in",
                    "cover_in", "tie_spacing_in", "tie_ear_in")

_LONGS, _TIES, _BRACES = "rule_rect_cage_longs", "rule_rect_cage_ties", "rule_rect_cage_braces"
_ROLE_RULES = {"longs": _LONGS, "verts": _LONGS, "ties": _TIES, "braces": _BRACES}

# Dimensions each row's cut length is built from (Classic Rectangular Cage rules):
# longs = cage length less the end clears (+ an end hook leg); closed ties = the
# section less 2 x cover, the ear length and the T1/T2 chart. Counts and spacing
# are not here: they never withhold a row (they stay visible, flagged).
_CUT_GEOMETRY = {
    _LONGS: ("cage_length_ft", "top_clear_in", "bot_clear_in", "long_hook_in"),
    _TIES: ("section_width_in", "section_depth_in", "cover_in", "tie_ear_in", "tie_bend_type"),
}
UNVERIFIED_DIMENSION_TOKEN = "unverified_dimension"


def unverified_geometry(source_rule: str, provenance: Dict[str, Dict[str, Any]],
                        geometry: Any = None) -> Any:
    """
    Why this row's cut length must not be offered for fabrication, or None.

    A dimension the cut length is built from is unverified when
      * the drawing defers it to a referenced detail that is not in hand
        (governing_status MISSING), so the value running is a shop default;
      * no source governs it: dimension authority UNRESOLVED or CONFLICT
        (an unaccepted markup, an unverified revision, competing values); or
      * it is UNRESOLVED for any other reason (a stated value the bridge could
        not use, a value supplied as UNRESOLVED).
    The T1/T2 chart label is UNRESOLVED on every rectangular tie by design
    (the drawing never names the chart); on its own it only flags, and it
    withholds only when the drawing defers bends to a missing detail.
    A value the drawing simply does not state (COMPANY_STANDARD, no deferral)
    and legacy inputs without authority metadata are NOT unverified here: they
    stay flagged with their cut length, as before. Nothing is recomputed; only
    the reason is returned.

    ``geometry`` maps source_rule -> the fields its cut length is built from;
    the circular cage contract passes its own (cage_engine._cut_geometry).
    """
    hits: List[Tuple[str, str]] = []
    for f in (_CUT_GEOMETRY if geometry is None else geometry).get(source_rule, ()):
        pv = provenance.get(f) or {}
        if pv.get("governing_status") == "MISSING":
            hits.append((f, f"{f} deferred to detail {pv.get('governing_ref') or '(unnamed)'}, not in hand"))
        elif pv.get("authority") and pv.get("resolution") in (UNRESOLVED, "CONFLICT"):
            hits.append((f, f"{f} is a {pv['authority']} value nobody has accepted ({pv['resolution']})"))
        elif f != "tie_bend_type" and str(pv.get("class") or "").upper() == UNRESOLVED:
            hits.append((f, f"{f} is UNRESOLVED ({pv.get('evidence') or 'value not established'})"))
    if not hits:
        return None
    return {"token": UNVERIFIED_DIMENSION_TOKEN, "field": hits[0][0],
            "fields": [f for f, _ in hits],
            "why": "; ".join(w for _, w in hits) + " — cut length withheld until these dimensions are "
                   "verified; count, size, spacing, shape and legs stay for review"}

# Missing field → (engine default, class, rows affected, why). Labels only; the
# engine's own defaults (templates/rectangular_cage.py) are what run.
_ASSUMABLE: Dict[str, Tuple[Any, str, Tuple[str, ...], str]] = {
    "cover_in": (3.0, COMPANY_STANDARD, (_TIES, _BRACES), "cover not stated; engine default 3\""),
    "top_clear_in": (3.0, COMPANY_STANDARD, (_LONGS, _TIES), "top clear to longs not stated; engine default 3\""),
    "bot_clear_in": (3.0, COMPANY_STANDARD, (_LONGS, _TIES), "bottom clear to longs not stated; engine default 3\""),
    "tie_ear_in": (4.0, COMPANY_STANDARD, (_TIES,), "tie hook ears not stated; engine default 4\""),
    "long_hook_in": (0.0, COMPANY_STANDARD, (_LONGS,), "long bar end hooks not stated; run straight"),
    "tie_bend_type": ("T1", UNRESOLVED, (_TIES,), "closed-tie chart (T1/T2) not established by the drawing; engine default T1"),
    "has_confinement_zone": (1.0, UNRESOLVED, (_TIES,), "extra ties in the top 5\" not stated; engine default adds 2"),
    "brace_count": (2.0, COMPANY_STANDARD, (_BRACES,), "rack braces are a shop default, not a drawing item"),
    "brace_type": ("U-bar", COMPANY_STANDARD, (_BRACES,), "rack brace shape is a shop default"),
}


def build_rect_contract(dims: Dict[str, Any]) -> Dict[str, Any]:
    dims = dict(dims or {})
    prov_in = dict(dims.pop("_provenance", None) or {})
    evidence = dict(dims.pop("_evidence", None) or {})
    governing = dict(dims.pop("_governing", None) or {})   # field -> {"ref", "note"} (missing detail)
    # Dimension authority (DESIGN / MARKUP / APPROVED_REVISION / UNKNOWN): who
    # set each dimension, and whether it may govern. CONFLICT values are
    # dropped here (a required one refuses); provisional markups run flagged.
    from src.dimension_authority import apply_authority
    from src.cage_engine import accepted_end_clearances, apply_accepted_clearance
    accepted_clear = accepted_end_clearances(dims)
    dims, authority = apply_authority(dims, DIMENSION_FIELDS, REQUIRED_FIELDS)
    missing = [f for f in REQUIRED_FIELDS if dims.get(f) in (None, "")]
    if missing:
        raise ValueError(f"rect cage contract: required facts missing: {missing}")

    inputs: Dict[str, Any] = {}
    provenance: Dict[str, Dict[str, Any]] = {}
    assumptions: List[Dict[str, Any]] = []
    for f in TEMPLATE_FIELDS:
        if dims.get(f) not in (None, ""):
            inputs[f] = dims[f]
            cls = str(prov_in.get(f) or OBSERVED).upper()
            provenance[f] = {"class": cls if cls in PROVENANCE_CLASSES else OBSERVED,
                             "value": dims[f], "evidence": evidence.get(f)}

    def _assume(field, value, cls, affects, why):
        provenance[field] = {"class": cls, "value": value, "evidence": None, "assumed": True}
        assumptions.append({"field": field, "value": value, "class": cls, "affects": list(affects), "why": why})

    for field, (value, cls, affects, why) in _ASSUMABLE.items():
        if field in inputs and provenance[field]["class"] in (UNRESOLVED, COMPANY_STANDARD):
            # Supplied, but as an assumption (e.g. cover deferred to a missing
            # referenced detail): it runs, and the rows it drives are flagged.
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
                why, cls = f"{evidence.get(field) or 'stated value unusable'}; engine default used", UNRESOLVED
            _assume(field, value, cls, affects, why)

    # T1/T2 is an engine chart label, never a drawing fact.
    if "tie_bend_type" in inputs:
        pv = provenance["tie_bend_type"]
        if pv["class"] == OBSERVED:
            pv["class"] = INFERRED
        assumptions.append({"field": "tie_bend_type", "value": inputs["tie_bend_type"], "class": UNRESOLVED,
                            "affects": [_TIES],
                            "why": f"tie emitted as {inputs['tie_bend_type']} ({pv['class']}); mapping of the drawn "
                                   f"closed tie to the T1/T2 chart is unconfirmed"})

    for amb in dims.pop("_ambiguities", None) or []:
        cls = str(amb.get("class") or UNRESOLVED).upper()
        # Bridge role names ("longs", "ties") → rule names; rule names pass through.
        affects = [_ROLE_RULES.get(a, a) for a in (amb.get("affects") or [_TIES])]
        assumptions.append({"field": amb.get("field"), "value": inputs.get(amb.get("field")),
                            "class": cls if cls in PROVENANCE_CLASSES else UNRESOLVED,
                            "affects": affects, "why": amb.get("why")})

    # Missing governing detail: before the dimension-authority reasons, so each
    # row's engine reasons keep their order ahead of everything appended later.
    from src.cage_engine import gate_approval, mark_governing
    missing_details = mark_governing(governing, provenance, assumptions, (_LONGS, _TIES, _BRACES))

    from src.dimension_authority import RESOLVED as _AUTH_RESOLVED, provenance_extras, summarize
    for f, r in authority.items():
        pv = provenance.setdefault(f, {"class": UNRESOLVED, "value": None, "evidence": None})
        pv.update(provenance_extras(r))
        if r["resolution"] != _AUTH_RESOLVED:
            pv["class"] = UNRESOLVED if r["resolution"] == "CONFLICT" else pv["class"]
            assumptions.append({"field": f, "value": r["value"], "class": UNRESOLVED,
                                "affects": list((_LONGS, _TIES, _BRACES)),
                                "why": f"{r['resolution'].lower()} dimension ({r['authority']}"
                                       + (f", {r['source_ref']}" if r["source_ref"] else "")
                                       + f"): {r['why']}"})

    summary = gate_approval(summarize(authority), missing_details)
    contract = {"contract_version": CONTRACT_VERSION, "dimension_authority": summary, "plan_code": PLAN_CODE,
                "template": TEMPLATE_NAME, "template_version": TEMPLATE_VERSION,
                "inputs": inputs, "provenance": provenance, "assumptions": assumptions}
    from src.cage_engine import attach_dropped_families
    attach_dropped_families(contract, dims)
    return contract


def solve_rectangular_cage(dims: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Contract → Classic Rectangular Cage → one PRO callout per Classic BarRow."""
    from vistadetail.engine.templates.rectangular_cage import RectangularCageTemplate
    contract = build_rect_contract(dims)
    rows, warnings = run_classic_engine(contract["inputs"], RectangularCageTemplate())
    out: List[Dict[str, Any]] = []
    for row in rows:
        payload = classic_payload(row, contract, warnings)
        if not payload["fabrication_withheld"]:
            # Rectangular only: a cut length built on an unverified dimension is
            # review evidence, not fabrication data (G07: markup length, cover and
            # end clears deferred to the missing 1/S3.1).
            unverified = unverified_geometry(row.source_rule, contract["provenance"])
            if unverified:
                payload["fabrication_withheld"] = unverified
                payload["review_reasons"].insert(0, withheld_clause(unverified, row, contract["provenance"]))
                payload["needs_review"] = True
        legacy = _SHAPE_MAP.get(row.shape, {"shape_type": None})
        callout: Dict[str, Any] = {
            "quantity": int(row.qty), "bar_size": row.size, "bar_type": "fixed_qty",
            "bar_marks": [row.mark] if row.mark else [], "location": row.ref,
            "description": row.notes, "shape_type": legacy["shape_type"],
            "source": SOURCE_TAG, "confidence": 1.0, CLASSIC_ROW_KEY: payload,
        }
        if payload["needs_review"]:
            callout["needs_review"] = True
            callout["needs_review_reason"] = " | ".join(payload["review_reasons"])
        out.append(callout)
    from src.cage_engine import insert_dropped_families
    insert_dropped_families(out, contract, warnings, _ROLE_RULES)
    return out


class RectangularCageSolver:
    """CAGE_RECTANGULAR → validated Classic Rectangular Cage engine."""

    plan_code = PLAN_CODE
    plan_description = "Rectangular / square pier cage — Classic Rectangular Cage engine (RebarGenerator)"

    _LABEL_KEYWORDS = ["square pier", "rectangular pier", "square cage", "rectangular cage", "rect cage",
                       "square column", "rectangular column", "pedestal", "pilaster", "pier cage", "cage"]
    _RECT_WORDS = ("square", "rectangular", "rect ", "pedestal", "pilaster", "column")

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        label = (structure_label or "").lower()
        has_label = (any(kw in label for kw in self._LABEL_KEYWORDS)
                     or ("pier" in label and any(k in label for k in self._RECT_WORDS)))
        try:
            build_rect_contract(dimensions)
            has_dims = True
        except ValueError:
            has_dims = False
        if has_label and has_dims:
            return 0.93
        if has_label:
            # A square/rectangular label outranks the circular solver's label-only
            # 0.40 so the router asks for the rectangular schema; still < MID_CONF.
            return 0.45 if any(k in label for k in self._RECT_WORDS) else 0.30
        if has_dims:
            return 0.30
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        return solve_rectangular_cage(dimensions)

    def __repr__(self) -> str:
        return f"RectangularCageSolver({self.plan_code})"
