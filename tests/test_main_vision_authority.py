"""Dimension authority through the MAIN Vision pass (stubbed model, no API).

Main Vision → extract_rebar_data_with_vision → apply_parametric_solvers →
cage solver → Classic → BarRecord. Cage facts arrive as ``cage_params`` (an
instance of the existing cage extraction schema) and go through the same
bridge and resolver as schema extraction.
"""
from __future__ import annotations

import copy

import pytest
from PIL import Image

from tests.test_dimension_authority_extraction import CIRC, _run as _schema_run
from tests.test_rect_cage_engine import G07_PARAMS


class _FakeVision:
    """Stands in for ClaudeExtractor: returns a canned main-Vision response."""

    def __init__(self, response):
        self.response, self.prompts = response, []

    def _call(self, prompt, image, **_kw):
        self.prompts.append(prompt)
        return copy.deepcopy(self.response)


def _no_fallback(_s, _a):
    raise AssertionError("schema fallback must not run when main Vision supplied cage_params")


def _views(p):
    p = copy.deepcopy(p)
    for k in ("longitudinal_bars", "ties", "vertical_bars", "rings"):
        for e in p.get(k) or []:
            e.setdefault("evidence_view", "SECTION A")
    return p


RECT = _views(G07_PARAMS)
CIRC_P = _views(CIRC)
CAGE_PAGE = {"page_type": "detail", "structures": [{"name": "pier cage", "governing_detail": "stirrup"}]}


def _vision_struct(cage_params, label="Square pier", archetype="rectangular_cage", dims=None):
    s = {"structure_ref": "P", "structure_label": label, "element_type": "pier", "page_number": 1,
         "dimensions": dims if dims is not None else {"width": "2'-6\"", "length": "5'-3\""},
         "rebar_callouts": [{"bar_size": "#6", "quantity": 12, "bar_type": "fixed_qty",
                             "location": "vertical cage bars", "evidence_text": "#6 VERT"}]}
    if cage_params is not None:
        s["cage_params"] = {"archetype": archetype, **copy.deepcopy(cage_params)}
    return s


def _main_vision(struct, reviewer_decisions=None):
    from src.bar_takeoff import convert_barlist_to_records, extract_rebar_data_with_vision
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    fx = _FakeVision({"structures": [struct]})
    data = extract_rebar_data_with_vision(Image.new("RGB", (64, 64)), fx, 1, page_map=CAGE_PAGE)
    data["job_id"] = "t"
    out = apply_parametric_solvers(data, CAGE_PAGE, param_extractor=_no_fallback,
                                   reviewer_decisions=reviewer_decisions)
    recs = convert_barlist_to_records(copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)
    return {r.bar_mark: r for r in recs}, out["structures"][0], fx.prompts[0]


def _with(params, field, meta):
    p = copy.deepcopy(params)
    p[field] = meta
    return p


def _pv(by, field="cage_length_ft", mark="S600"):
    return by[mark].classic_engine_row["provenance"][field]


def _rows(by):
    return {m: r.classic_engine_row["row"] for m, r in by.items()}


# ── prompt ─────────────────────────────────────────────────────────────────

def test_main_vision_cage_prompt_teaches_authority_and_forbids_reviewer_decisions():
    _, _, prompt = _main_vision(_vision_struct(RECT))
    for s in ("CAGE PARAMETERS AND DIMENSION AUTHORITY", "Red ink is NOT approval",
              "A revision cloud is NOT proof of approval", "NOT proof that anything was approved",
              "handwritten addition as MARKUP", "use UNKNOWN", "NEVER output reviewer decisions",
              "candidates", "cage_length"):
        assert s in prompt


def test_non_cage_archetype_prompts_carry_no_cage_authority_section():
    from src.prompts_bar_takeoff_archetypes import ARCHETYPE_PROMPTS
    for name, text in ARCHETYPE_PROMPTS.items():
        assert ("cage_params" in text) == (name == "cage"), name


# ── circular and rectangular through the main Vision path ──────────────────

def test_circular_main_vision_reaches_classic_with_authority():
    p = _with(CIRC_P, "cage_depth", {"verbatim": "10'-0\"", "authority": "DESIGN",
                                     "source_ref": "S2.1 DRILLED PIER DETAIL, printed"})
    by, struct, _ = _main_vision(_vision_struct(p, label="DRILLED PIER FOOTING-RBP",
                                                archetype="drilled_shaft_cage",
                                                dims={"depth": "10'-0\"", "diameter": "2'-6\""}))
    assert struct["parametric_plan"] == "CAGE_DRILLED_PIER"
    assert by and all(r.classic_engine_row for r in by.values())
    pv = next(iter(by.values())).classic_engine_row["provenance"]["cage_depth_ft"]
    assert (pv["authority"], pv["resolution"], pv["source_ref"]) == ("DESIGN", "RESOLVED",
                                                                     "S2.1 DRILLED PIER DETAIL, printed")
    # same instance through schema extraction → identical fabrication rows and authority
    sb = _schema_run(p, label="DRILLED PIER FOOTING-RBP cage")
    assert _rows(by) == _rows(sb)
    assert (next(iter(by.values())).classic_engine_row["dimension_authority"]
            == next(iter(sb.values())).classic_engine_row["dimension_authority"])


def test_rectangular_main_vision_reaches_classic_and_matches_schema_path():
    by, struct, _ = _main_vision(_vision_struct(RECT))
    assert struct["parametric_plan"] == "CAGE_RECTANGULAR"
    assert set(by) == {"S600", "400", "401"}
    assert _rows(by) == _rows(_schema_run(RECT))


def test_without_cage_params_main_vision_cage_is_unchanged_legacy_behavior():
    by, struct, _ = _main_vision(_vision_struct(None))
    assert "parametric_plan" not in struct
    assert not any(r.classic_engine_row for r in by.values())


# ── G07 red markup ─────────────────────────────────────────────────────────

def test_g07_red_markup_stays_provisional_and_visible():
    red = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "ELEVATION, red handwritten dimension"}
    by, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", red)))
    pv = _pv(by)
    assert (pv["class"], pv["authority"], pv["resolution"], pv["provisional"]) == (
        "OBSERVED", "MARKUP", "UNRESOLVED", True)
    assert pv["authority"] != "DESIGN" and pv["accepted_by"] is None
    assert [c["verbatim"] for c in pv["candidates"]] == ["5'-3\""]
    da = by["S600"].classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False and "cage_length_ft" in da["blocking"]
    assert by["S600"].classic_engine_row["needs_review"] is True
    # fabrication identical to the legacy plain-string G07 rows (blind-reproduction parity)
    assert _rows(by) == _rows(_schema_run(RECT))


# ── authority cases ────────────────────────────────────────────────────────

def test_printed_design_governs():
    d = {"verbatim": "5'-3\"", "authority": "DESIGN", "source_ref": "ELEVATION, printed dimension"}
    pv = _pv(_main_vision(_vision_struct(_with(RECT, "cage_length", d)))[0])
    assert (pv["authority"], pv["resolution"], pv["provisional"]) == ("DESIGN", "RESOLVED", False)


def test_conflicting_design_and_markup_are_both_preserved_design_governs():
    d = {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": "ELEVATION, printed",
         "candidates": [{"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "red handwritten"}]}
    by, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", d)))
    pv = _pv(by)
    assert (pv["authority"], pv["value"]) == ("DESIGN", 5.0)
    assert {(c["authority"], c["value"]) for c in pv["candidates"]} == {("DESIGN", 5.0), ("MARKUP", 5.25)}


def test_conflicting_ungoverned_values_block_approval():
    m = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "red handwritten",
         "candidates": [{"verbatim": "5'-6\"", "authority": "UNKNOWN", "source_ref": "pencil"}]}
    by, struct, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", m)))
    # required field in CONFLICT → the cage engine refuses; no value is chosen
    assert "parametric_plan" not in struct and not any(r.classic_engine_row for r in by.values())
    reason = struct["cage_params_extraction"]["solver_refused"]
    assert "cage_length_ft is in CONFLICT" in reason and "5.25" in reason and "5.5" in reason
    assert struct["needs_review"] is True
    assert all(r.needs_review for r in by.values())


def test_claimed_revision_without_reviewer_verification_does_not_supersede_design():
    d = {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": "ELEVATION, printed",
         "candidates": [{"verbatim": "5'-3\"", "authority": "APPROVED_REVISION",
                         "source_ref": "revision cloud", "approval_ref": "REV 2 / RFI-14"}]}
    by, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", d)))
    assert (_pv(by)["authority"], _pv(by)["value"]) == ("DESIGN", 5.0)
    rev = next(c for c in _pv(by)["candidates"] if c["authority"] == "APPROVED_REVISION")
    assert rev["approval_verified"] is False
    # only a reviewer decision (outside the model) verifies it
    dec = {"P": {"verified_approvals": {"cage_length_ft": {"approval_ref": "REV 2 / RFI-14",
                                                           "verified_by": "J. Detailer"}}}}
    by2, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", d)), reviewer_decisions=dec)
    assert (_pv(by2)["authority"], _pv(by2)["value"]) == ("APPROVED_REVISION", 5.25)


def test_claimed_revision_alone_is_provisional():
    r = {"verbatim": "5'-3\"", "authority": "APPROVED_REVISION", "source_ref": "revision cloud",
         "approval_ref": "REV 2"}
    pv = _pv(_main_vision(_vision_struct(_with(RECT, "cage_length", r)))[0])
    assert pv["resolution"] != "RESOLVED" and pv["provisional"] is True


def test_legacy_plain_strings_run_but_are_not_approval_ready():
    by, _, _ = _main_vision(_vision_struct(RECT))
    assert _pv(by)["authority"] == "UNKNOWN"
    da = by["S600"].classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False and "cage_length_ft" in da["unknown_authority"]


def test_model_generated_reviewer_decisions_are_rejected():
    red = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "red handwritten",
           "accepted_by": "Model", "approval_verified": True}
    p = _with(RECT, "cage_length", red)
    p["_accepted"] = {"cage_length_ft": {"value": 5.25, "accepted_by": "Model"}}
    p["_verified_approvals"] = {"cage_length_ft": {"approval_ref": "REV 9", "verified_by": "Model"}}
    by, struct, _ = _main_vision(_vision_struct(p))
    pv = _pv(by)
    assert (pv["authority"], pv["resolution"], pv["provisional"], pv["accepted_by"]) == (
        "MARKUP", "UNRESOLVED", True, None)
    info = struct["cage_params_extraction"]
    assert info["needs_review"] is True and len(info["rejected_reviewer_keys"]) == 4
    assert all(r.classic_engine_row["needs_review"] for r in by.values())
    assert by["S600"].classic_engine_row["dimension_authority"]["approval_ready"] is False


def test_bad_archetype_falls_back_to_previous_behavior():
    by, struct, _ = _main_vision(_vision_struct(RECT, archetype="wall"))
    assert struct["cage_params_extraction"]["needs_review"] is True
    assert "parametric_plan" not in struct


# ── export surface ─────────────────────────────────────────────────────────

def test_final_records_expose_authority_provisional_unresolved_and_approval_ready():
    red = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "ELEVATION, red handwritten dimension"}
    by, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", red)))
    for r in by.values():
        da = r.classic_engine_row["dimension_authority"]
        assert set(da) >= {"approval_ready", "blocking", "unknown_authority", "fields"}
        assert da["fields"]["cage_length_ft"]["provisional"] is True
        assert r.classic_engine_row["provenance"]["cage_length_ft"]["authority"] == "MARKUP"
