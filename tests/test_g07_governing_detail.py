"""Missing governing detail (G07, recorded Opus 5.5 read): company-standard values keep
running, but the fields are UNRESOLVED, name the detail they wait on, and block approval.

Root cause covered here: the deferral note "FOR REBAR BENDS, HOOKS, LAPS, AND COVER,
SEE (1/S3.1)" arrived in `cover_notes`; the scan only read `notes`, so cover / end clears
/ tie ears were labelled COMPANY_STANDARD as if the drawing were simply silent.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.cage_engine import build_contract, solve_circular_cage
from src.param_solver_bridge import _detail_ref
from src.parametric_dispatcher import _cage_params_to_dims
from src.rect_cage_engine import build_rect_contract, solve_rectangular_cage

FIX = Path(__file__).parent / "fixtures" / "g07_opus55" / "params_rectangular_cage.json"
NOTE = "FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)"
DEFERRED = {"cover_in": 3.0, "top_clear_in": 3.0, "bot_clear_in": 3.0, "tie_ear_in": 4.0}
# Everything the G07 note defers: the four above, plus hooks on the verts, the
# closed-tie bend chart, and laps (no engine input: review metadata only).
ALL_DEFERRED = {**{k: (v, "COMPANY_STANDARD") for k, v in DEFERRED.items()},
                "long_hook_in": (0.0, "COMPANY_STANDARD"), "tie_bend_type": ("T1", "COMPANY_STANDARD"),
                "lap_splice": (None, "NOT_MODELLED")}
G06 = Path(__file__).parent / "fixtures" / "g06_opus55_r2" / "bar_takeoff_response.json"


def _params(**over):
    p = json.loads(FIX.read_text())
    p.update(over)
    return {"archetype": "rectangular_cage", **p}


def _solve(params):
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(params))
    assert plan == "CAGE_RECTANGULAR" and info["blocking"] == []
    return {c["bar_marks"][0] if isinstance(c["bar_marks"], list) else c["bar_marks"]: c
            for c in solve_rectangular_cage(copy.deepcopy(dims))}, dims


def _cer(by):
    return next(iter(by.values()))["classic_engine_row"]


def test_recorded_opus_read_puts_the_deferral_in_cover_notes():
    p = json.loads(FIX.read_text())
    assert p["cover_notes"] == [NOTE] and all(p[k] == "" for k in ("top_clear", "bottom_clear", "side_cover", "tie_ear"))


def test_four_fields_keep_company_values_but_are_unresolved_pending_1_s3_1():
    by, _ = _solve(_params())
    prov = _cer(by)["provenance"]
    for k, val in DEFERRED.items():
        pv = prov[k]
        assert pv["value"] == val, k                                  # company standard number preserved
        assert pv["value_origin"] == "COMPANY_STANDARD", k            # ... and labelled as such
        assert pv["class"] == "UNRESOLVED" and pv["resolution"] == "UNRESOLVED", k
        assert (pv["governing_ref"], pv["governing_note"], pv["governing_status"]) == ("1/S3.1", NOTE, "MISSING"), k
    # shop items that no detail governs stay plain company standards
    assert prov["brace_count"]["class"] == "COMPANY_STANDARD" and "governing_ref" not in prov["brace_count"]


def test_missing_detail_is_listed_and_approval_stays_false():
    by, _ = _solve(_params())
    da = _cer(by)["dimension_authority"]
    assert da["approval_ready"] is False
    assert {d["field"]: (d["governing_ref"], d["value"], d["value_origin"]) for d in da["missing_governing_details"]} \
        == {k: ("1/S3.1", v, o) for k, (v, o) in ALL_DEFERRED.items()}
    reasons = by["400"]["needs_review_reason"]
    # one line names the missing detail once, with every field it holds (review-note cleanup 2026-11-14)
    line = next(c for c in reasons.split(" | ") if "governed by detail 1/S3.1" in c)
    assert line.startswith("unresolved: ") and "cover_in 3.0" in line
    assert "not a verified design value" in reasons and "company_standard: cover_in" not in reasons


def test_hooks_laps_and_bends_are_unresolved_never_verified_or_invented():
    by, _ = _solve(_params())
    prov = _cer(by)["provenance"]
    for k in ("long_hook_in", "tie_bend_type", "lap_splice"):
        pv = prov[k]
        assert (pv["class"], pv["resolution"], pv["governing_ref"], pv["governing_status"]) \
            == ("UNRESOLVED", "UNRESOLVED", "1/S3.1", "MISSING"), k
    # hooks: the verts still run straight (0") — a company standard, not a design fact
    assert prov["long_hook_in"]["value"] == 0.0 and prov["long_hook_in"]["value_origin"] == "COMPANY_STANDARD"
    # laps: recorded, no value, nothing generated
    assert prov["lap_splice"]["value"] is None and prov["lap_splice"]["value_origin"] == "NOT_MODELLED"
    assert not any("lap" in str(c["classic_engine_row"]["row"].get("shape", "")).lower() for c in by.values())
    # bends: the T1/T2 chart reason is kept, and the missing detail is added to it
    tie = by["400"]["needs_review_reason"]
    assert "closed-tie chart (T1/T2) not established" in tie
    tie_line = next(c for c in tie.split(" | ") if "governed by detail 1/S3.1" in c)
    assert "tie_bend_type 'T1'" in tie_line                       # ... and the chart also waits on 1/S3.1
    vert_line = next(c for c in by["S600"]["needs_review_reason"].split(" | ") if "governed by detail 1/S3.1" in c)
    assert "lap_splice: lap / splice requirements are not modelled" in vert_line
    assert "long_hook_in 0.0" in vert_line
    assert "long_hook_in" not in _cer(by)["inputs"] and "lap_splice" not in _cer(by)["inputs"]


def _g07_dims():
    dims, _, _ = _cage_params_to_dims(_params())
    return copy.deepcopy(dims)


def test_accepting_the_red_markup_alone_cannot_make_g07_approval_ready():
    dims = _g07_dims()
    # Detailer accepts the markup, and tie spacing is made DESIGN too, so the
    # missing governing detail is the only thing left standing.
    dims["_accepted"] = {"cage_length_ft": {"value": 5.25, "accepted_by": "detailer", "note": "accepted"}}
    dims.setdefault("_authority", {})["tie_spacing_in"] = {"authority": "DESIGN", "source_ref": "SECTION A"}
    da = build_rect_contract(copy.deepcopy(dims))["dimension_authority"]
    assert da["fields"]["cage_length_ft"]["resolution"] == "RESOLVED"
    assert da["blocking"] == [] and da["unknown_authority"] == []
    assert da["approval_ready"] is False and len(da["missing_governing_details"]) == len(ALL_DEFERRED)
    # control: same acceptance with no deferral → approvable (the gate is what blocks)
    for k in ("_governing",):
        dims.pop(k)
    dims["_provenance"] = {k: v for k, v in dims["_provenance"].items() if k not in ALL_DEFERRED}
    assert build_rect_contract(dims)["dimension_authority"]["approval_ready"] is True


def test_red_markup_stays_markup_unresolved_provisional():
    by, _ = _solve(_params())
    pv = _cer(by)["provenance"]["cage_length_ft"]
    assert (pv["authority"], pv["resolution"], pv["provisional"], pv["accepted_by"], pv["verbatim"]) \
        == ("MARKUP", "UNRESOLVED", True, None, "5ft 3in")


def test_classic_rows_are_unchanged_by_the_metadata_fix():
    """Same note in cover_notes (recorded) or in notes (old path): identical Classic rows."""
    fixed, dims_c = _solve(_params())
    via_notes, dims_n = _solve(_params(cover_notes=[], notes=[NOTE]))
    silent, _ = _solve(_params(cover_notes=[], notes=[]))          # pre-fix labelling, same numbers
    rows = lambda by: {m: c["classic_engine_row"]["row"] for m, c in by.items()}
    assert set(fixed) == {"S600", "400", "401"}
    assert rows(fixed) == rows(via_notes) == rows(silent)
    assert {m: (r["size"], r["qty"], r["shape"]) for m, r in rows(fixed).items()} == \
        {"S600": ("#6", 12, "Str"), "400": ("#4", 7, "Rect"), "401": ("#4", 2, "U")}
    assert dims_c["_governing"] == dims_n["_governing"]
    # with no deferral note the fields are just company standards — nothing invented
    assert _cer(silent)["provenance"]["cover_in"]["class"] == "COMPANY_STANDARD"
    assert "missing_governing_details" not in _cer(silent)["dimension_authority"]


def test_missing_detail_blocks_approval_even_when_every_dimension_is_design():
    design = {"authority": "DESIGN", "source_ref": "SECTION A"}
    dims = {"section_width_in": 30.0, "section_depth_in": 30.0, "cage_length_ft": 5.25, "long_bar_size": "#6",
            "long_count": 12, "tie_bar_size": "#4", "tie_spacing_in": 12.0,
            "_authority": {f: dict(design) for f in ("section_width_in", "section_depth_in", "cage_length_ft",
                                                    "tie_spacing_in")}}
    assert build_rect_contract(copy.deepcopy(dims))["dimension_authority"]["approval_ready"] is True
    gov = dict(dims, _provenance={k: "UNRESOLVED" for k in DEFERRED},
               _governing={k: {"ref": "1/S3.1", "note": NOTE} for k in DEFERRED})
    da = build_rect_contract(gov)["dimension_authority"]
    assert da["approval_ready"] is False and len(da["missing_governing_details"]) == 4


def test_a_dimensioned_value_is_not_overridden_by_the_deferral_note():
    by, _ = _solve(_params(side_cover="2\""))
    pv = _cer(by)["provenance"]["cover_in"]
    assert (pv["class"], pv["value"]) == ("OBSERVED", 2.0) and "governing_ref" not in pv


@pytest.mark.parametrize("note,ref", [
    (NOTE, "1/S3.1"), ("SEE 2/S-501 FOR HOOKS", "2/S-501"), ("SEE DETAIL ( 4 / s2 ) FOR COVER", "4/S2"),
    ("FOR COVER SEE GENERAL NOTES", None),
])
def test_detail_ref(note, ref):
    assert _detail_ref(note) == ref


# ── circular (drilled pier) cages ──────────────────────────────────────────────────

def _g06_params(extra_notes=(), drop=()):
    d = json.loads(G06.read_text())
    cp = copy.deepcopy(next(s["cage_params"] for s in d["structures"] if s.get("cage_params")))
    cp["notes"] = list(cp["notes"]) + list(extra_notes)
    for k in drop:
        cp.pop(k, None)
    return cp


def _circ(params):
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(params))
    assert plan == "CAGE_DRILLED_PIER" and info["blocking"] == []
    out = solve_circular_cage(copy.deepcopy(dims))
    return {c["bar_marks"][0]: c for c in out}, dims


def test_circular_cage_without_a_deferral_is_not_falsely_blocked():
    by, dims = _circ(_g06_params())
    da = _cer(by)["dimension_authority"]
    assert "_governing" not in dims and "missing_governing_details" not in da
    assert all("governing_ref" not in pv for pv in _cer(by)["provenance"].values())


def test_circular_cage_with_missing_detail_is_flagged_and_blocked_rows_unchanged():
    base, _ = _circ(_g06_params())
    by, _ = _circ(_g06_params([NOTE]))
    rows = lambda b: {m: c["classic_engine_row"]["row"] for m, c in b.items()}
    assert rows(by) == rows(base)                          # G06 geometry untouched
    prov, da = _cer(by)["provenance"], _cer(by)["dimension_authority"]
    # cover / clears are dimensioned on G06 and the spiral is drawn: the note cannot override them
    assert prov["cover_in"]["class"] != "UNRESOLVED" and "governing_ref" not in prov["cover_in"]
    assert prov["transverse_type"]["class"] == "OBSERVED"
    assert {d["field"] for d in da["missing_governing_details"]} == {"lap_splice", "bend_details"}
    assert da["approval_ready"] is False


def test_circular_cage_with_undimensioned_cover_keeps_company_values_but_unresolved():
    p = _g06_params([NOTE], drop=("top_clear", "bottom_clear", "side_cover", "ring_od", "cover_notes"))
    by, _ = _circ(p)
    prov = _cer(by)["provenance"]
    for k in ("cover_in", "top_clear_in", "bot_clear_in"):
        pv = prov[k]
        assert (pv["value"], pv["value_origin"], pv["class"], pv["governing_ref"]) \
            == (3.0, "COMPANY_STANDARD", "UNRESOLVED", "1/S3.1"), k


def test_circular_missing_detail_blocks_approval_even_when_every_dimension_is_design():
    design = {"authority": "DESIGN", "source_ref": "SECTION"}
    dims = {"cage_depth_ft": 10.0, "hole_diameter_ft": 2.5, "vert_bar_size": "#4", "vert_count": 18,
            "ring_bar_size": "#4", "ring_spacing_in": 3.0, "transverse_type": "Spiral", "spiral_end_turns": 1.5,
            "top_clear_in": 2.0, "bot_clear_in": 3.0, "cover_in": 3.0,
            "_authority": {f: dict(design) for f in ("cage_depth_ft", "hole_diameter_ft", "ring_spacing_in",
                                                    "top_clear_in", "bot_clear_in", "cover_in")}}
    assert build_contract(copy.deepcopy(dims))["dimension_authority"]["approval_ready"] is True
    gov = dict(dims, _provenance={"lap_splice": "UNRESOLVED"},
               _governing={"lap_splice": {"ref": "1/S3.1", "note": NOTE}})
    da = build_contract(gov)["dimension_authority"]
    assert da["approval_ready"] is False and da["missing_governing_details"][0]["field"] == "lap_splice"


def test_deferral_topics_map_only_what_the_note_names():
    from src.param_solver_bridge import _RECT_DEFERRED, _apply_deferrals
    out, prov = {}, {}
    _apply_deferrals({"notes": ["FOR COVER SEE 2/S4"]}, out, prov, _RECT_DEFERRED)
    assert set(out["_governing"]) == {"cover_in", "top_clear_in", "bot_clear_in"}
    out, prov = {}, {}
    _apply_deferrals({"notes": ["LAP SPLICES PER CODE"]}, out, prov, _RECT_DEFERRED)   # no "see": not a deferral
    assert out == {} and prov == {}
