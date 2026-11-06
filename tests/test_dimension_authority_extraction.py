"""Dimension authority slice 2: the cage extraction contract carries authority evidence."""
from __future__ import annotations

import copy
import json

import pytest

from src.param_extract import build_extraction_prompt, validate_params_instance
from tests.test_rect_cage_engine import G07_INPUTS, G07_PARAMS

CIRC = {
    "structure_label": "DRILLED PIER FOOTING-RBP", "cage_depth": "10'-0\"", "hole_diameter": "2'-6\"",
    "vertical_bars": [{"bar_size": "#4", "verbatim": "VERTICAL REBAR 18#4", "evidence_view": "SECTION"}],
    "rings": [{"bar_size": "#4", "spacing": "3\"", "verbatim": "SPIRAL #4 @ 3\" SPACING", "evidence_view": "SECTION"}],
    "ring_od": "2'-0\"", "lap": "", "cover_notes": ["3\" CLR"], "top_clear": "2\" CLEAR", "bottom_clear": "3\" MIN",
    "notes": ["continuous spiral, 1 1/2 turns top and bottom"],
}


def _run(params, label="Square pier", reviewer_decisions=None, caltrans=None):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": label, "structure_ref": "P", "page_number": 1, "dimensions": {}, "rebar_callouts": []}
    if caltrans:
        struct["caltrans_params"] = caltrans
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub,
                                   reviewer_decisions=reviewer_decisions)
    return {r.bar_mark: r for r in convert_barlist_to_records(
        copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)}


def _len(meta):
    p = copy.deepcopy(G07_PARAMS)
    p["cage_length"] = meta
    return p


def _pv(by, field="cage_length_ft", mark="S600"):
    return by[mark].classic_engine_row["provenance"][field]


# ── the contract and the instructions ──────────────────────────────────────

def test_cage_prompts_carry_authority_rules_and_others_do_not():
    for a in ("drilled_shaft_cage", "rectangular_cage"):
        p = build_extraction_prompt(a)
        assert "DIMENSION AUTHORITY" in p and "Never assume red means approved" in p and "UNKNOWN" in p
    assert "DIMENSION AUTHORITY" not in build_extraction_prompt("equipment_pad")


def _with_views(p):
    p = copy.deepcopy(p)
    for k in ("longitudinal_bars", "ties"):
        for e in p[k]:
            e.setdefault("evidence_view", "SECTION A")
    return p


def test_schema_accepts_strings_and_the_object_form_and_rejects_bad_authority():
    _len_v = lambda meta: _with_views(_len(meta))
    ok = _len_v({"verbatim": "5ft 3in", "authority": "MARKUP", "source_ref": "ELEVATION, red handwritten arrow"})
    assert validate_params_instance("rectangular_cage", ok) == []
    assert validate_params_instance("rectangular_cage", _with_views(G07_PARAMS)) == []   # plain strings
    bad = _len_v({"verbatim": "5ft 3in", "authority": "APPROVED"})
    assert any("authority" in p for p in validate_params_instance("rectangular_cage", bad))
    extra = _len_v({"verbatim": "5ft 3in", "authority": "MARKUP", "approval_verified": True})
    assert any("approval_verified" in p for p in validate_params_instance("rectangular_cage", extra))


# ── extraction cases through the real dispatcher → bridge → contract ───────

def test_printed_design_dimension_governs():
    pv = _pv(_run(_len({"verbatim": "5'-3\"", "authority": "DESIGN", "source_ref": "ELEVATION, printed dim"})))
    assert (pv["authority"], pv["resolution"], pv["provisional"]) == ("DESIGN", "RESOLVED", False)


def test_handwritten_markup_is_provisional():
    by = _run(_len({"verbatim": "5ft 3in", "authority": "MARKUP", "source_ref": "ELEVATION, red handwritten arrow"}))
    pv = _pv(by)
    assert (pv["class"], pv["authority"], pv["resolution"], pv["provisional"]) == ("OBSERVED", "MARKUP", "UNRESOLVED", True)
    assert by["S600"].classic_engine_row["dimension_authority"]["approval_ready"] is False


def test_uncertain_annotation_is_unknown_and_not_approval_ready():
    by = _run(_len({"verbatim": "5ft 3in", "authority": "UNKNOWN", "source_ref": "ELEVATION, unclear annotation"}))
    pv = _pv(by)
    assert pv["authority"] == "UNKNOWN" and pv["source_ref"] == "ELEVATION, unclear annotation"
    assert "cage_length_ft" in by["S600"].classic_engine_row["dimension_authority"]["unknown_authority"]


def test_model_extracted_approval_is_a_claim_not_verification():
    meta = {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": "ELEVATION",
            "candidates": [{"verbatim": "5'-3\"", "authority": "APPROVED_REVISION",
                            "source_ref": "revision cloud, delta 2", "approval_ref": "REV 2 per RFI-12"}]}
    pv = _pv(_run(_len(meta)))
    assert (pv["authority"], pv["value"]) == ("DESIGN", 5.0)                       # design still governs
    rev = next(c for c in pv["candidates"] if c["authority"] == "APPROVED_REVISION")
    assert rev["approval_verified"] is False and "not verified" in rev["note"]
    # Only the caller's reviewer decision can verify it.
    dec = {"P": {"verified_approvals": {"cage_length_ft": {"approval_ref": "REV 2 per RFI-12", "verified_by": "PM J.D."}}}}
    pv = _pv(_run(_len(meta), reviewer_decisions=dec))
    assert (pv["authority"], pv["value"], pv["resolution"]) == ("APPROVED_REVISION", 5.25, "RESOLVED")


def test_model_output_cannot_smuggle_reviewer_decisions():
    caltrans = {"plan_code": "CAGE_RECTANGULAR", "section_width_in": 30, "section_depth_in": 30, "cage_length_ft": 5.25,
                "long_bar_size": "#6", "long_count": 12, "tie_bar_size": "#4", "tie_spacing_in": 12,
                "_authority": {"cage_length_ft": {"authority": "MARKUP", "source_ref": "red arrow"}},
                "_accepted": {"cage_length_ft": {"value": 5.25, "accepted_by": "model"}}}
    pv = _pv(_run({}, label="Square pier cage", caltrans=caltrans))
    assert (pv["resolution"], pv["accepted_by"]) == ("UNRESOLVED", None)
    dec = {"P": {"accepted": {"cage_length_ft": {"value": 5.25, "accepted_by": "detailer W.M."}}}}
    pv = _pv(_run({}, label="Square pier cage", caltrans=dict(caltrans), reviewer_decisions=dec))
    assert (pv["resolution"], pv["accepted_by"], pv["authority"]) == ("RESOLVED", "detailer W.M.", "MARKUP")


def test_conflicting_extracted_values_produce_no_rows():
    meta = {"verbatim": "5ft 3in", "authority": "MARKUP", "source_ref": "red arrow",
            "candidates": [{"verbatim": "4'-6\"", "authority": "UNKNOWN", "source_ref": "pencil note"}]}
    assert not any(r.classic_engine_row for r in _run(_len(meta)).values())


def test_legacy_string_extraction_is_unchanged():
    by = _run(G07_PARAMS)
    assert _pv(by)["authority"] == "UNKNOWN" and by["400"].quantity == "7"
    # G07_PARAMS defers the end clears to the missing 1/S3.1: the engine length is kept
    # in the payload, the cut length is withheld (2026-11-06).
    assert by["S600"].classic_engine_row["row"]["length_in"] == 57.0 and by["S600"].cut_length_final is None
    g06 = _run(CIRC, label="Drilled pier footing - RBP")
    v = g06["S400"]
    assert v.cut_length_final == "9-7" and v.classic_engine_row["provenance"]["cage_depth_ft"]["authority"] == "UNKNOWN"


def test_circular_object_form_reaches_the_flat_mapped_fields():
    p = dict(CIRC, cage_depth={"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "ELEVATION"})
    v = _run(p, label="Drilled pier footing - RBP")["S400"]
    pv = v.classic_engine_row["provenance"]["cage_depth_ft"]
    assert (pv["authority"], pv["value"], v.cut_length_final) == ("DESIGN", 10.0, "9-7")


@pytest.mark.skipif(not G07_INPUTS.exists(), reason="G07 blind package not present")
def test_g07_red_markup_from_frozen_evidence():
    f = json.loads(G07_INPUTS.read_text())["scenarios"][0]["fields"]["cage_length_ft"]
    assert "red" in f["evidence"].lower() and "markup" in f["evidence"].lower()
    # What a reader following the new rules returns for this evidence (frozen files untouched).
    by = _run(_len({"verbatim": "5ft 3in", "authority": "MARKUP",
                    "source_ref": "ELEVATION, red markup arrow '5ft 3in' (added annotation, not a design dimension)"}))
    pv = _pv(by)
    assert (pv["class"], pv["authority"], pv["provisional"]) == ("OBSERVED", "MARKUP", True)
    assert pv["candidates"][0]["verbatim"] == "5ft 3in"                              # stays visible
    assert by["S600"].classic_engine_row["dimension_authority"]["approval_ready"] is False
    assert by["S600"].classic_engine_row["row"]["length_in"] == 57.0 and by["400"].classic_engine_row["row"]["qty"] == 7
    assert by["S600"].cut_length_final is None                                       # withheld (2026-11-06)
