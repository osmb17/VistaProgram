"""A vertical cut built on an end clearance the drawing does not state is not cut-ready.

Vertical length = depth - top clearance - bottom clearance. When the drawing is silent on a
clearance the engine runs its 3" default (COMPANY_STANDARD). Before: that only flagged, and the
cut length was released -- on recorded flat reads this printed 9-6 and 10-6 for a cage whose
verified vertical is 9-7, and 3-6 for a pole base whose drawing prints another length.
The estimate stays; the cut is withheld until the clearance is on the drawing or accepted.
All inputs are synthetic.
"""
from __future__ import annotations

import copy

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.engine_review import reconcile_withheld_cages
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

_D = lambda v: {"verbatim": v, "authority": "DESIGN", "source_ref": "SECTION"}   # noqa: E731


def _circ(**over):
    p = {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": [],
         "cage_depth": _D("10'-0\""), "hole_diameter": _D("2'-0\""),
         "top_clear": _D("3\" CLR"), "bottom_clear": _D("3\" CLR"), "side_cover": _D("3\" CLR"),
         "lap": "LAP 1'-6\"",
         "vertical_bars": [{"bar_size": "#6", "verbatim": "(6) #6 VERT", "evidence_view": "SECTION"}],
         "rings": [{"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 RINGS @ 12\" O.C.", "evidence_view": "SECTION"}]}
    p.update(over)
    return {"structure_label": "Drilled pier cage P1", "structure_ref": "P1", "element_type": "pier",
            "page_number": 1, "dimensions": {}, "rebar_callouts": [], "cage_params": p}


def _rect(**over):
    p = {"archetype": "rectangular_cage", "notes": [], "cover_notes": [], "section_width": "2'-6\"",
         "section_depth": "2'-6\"", "cage_length": _D("5'-3\""), "top_clear": "3\"", "bottom_clear": "3\"",
         "side_cover": "3\"", "tie_ear": "4\"",
         "longitudinal_bars": [{"bar_size": "#6", "verbatim": "(12) #6 VERT", "evidence_view": "ELEV"}],
         "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": "#4 CLOSED TIES @ 12\" O.C.",
                   "evidence_view": "ELEV"}]}
    p.update(over)
    return {"structure_label": "Pier cage P2", "structure_ref": "P2", "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [], "cage_params": p}


def _rows(struct):
    ex = apply_parametric_solvers({"structures": [copy.deepcopy(struct)]}, None)
    review = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    bars, review = reconcile_withheld_cages(convert_barlist_to_records(generate_full_barlist(ex), "t", 1), review)
    assert review == []
    return [{"qty": str(b.quantity), "size": b.bar_size, "shape": b.bar_shape, "cut": b.cut_length_final or "",
             "est": b.estimated_cut_length or "", "reason": b.needs_review_reason or ""} for b in bars]


def _vert(rows):
    return next(r for r in rows if r["size"] == "#6" and r["shape"] == "straight")


def test_stated_clearances_release_the_vertical_cut():
    assert _vert(_rows(_circ()))["cut"] == "9-6"


@pytest.mark.parametrize("silent", [("top_clear",), ("bottom_clear",), ("top_clear", "bottom_clear")])
def test_a_clearance_the_drawing_does_not_state_withholds_the_vertical_cut(silent):
    v = _vert(_rows(_circ(**{k: "" for k in silent})))
    assert v["cut"] == ""                                   # before: 9-6 released on the 3" default
    assert v["est"] == "9-6" and v["qty"] == "6"            # the row and its estimate stay
    assert "shop_default_not_on_drawing" in v["reason"] and "engine default 3\"" in v["reason"]


def test_the_pole_base_shape_of_the_problem():
    # depth printed, both clearances silent: 4'-0" - 3" - 3" was released as 3-6
    v = _vert(_rows(_circ(cage_depth=_D("4'-0\""), top_clear="", bottom_clear="")))
    assert (v["cut"], v["est"]) == ("", "3-6")


def test_rings_are_not_withheld_by_a_silent_end_clearance():
    rows = _rows(_circ(top_clear=""))
    ring = next(r for r in rows if r["shape"] == "ring")
    assert ring["cut"] and "shop_default_not_on_drawing" not in ring["reason"]   # its length is pi x OD + stated lap


def test_rectangular_longs_follow_the_same_rule():
    assert _vert(_rows(_rect()))["cut"] == "4-9"
    v = _vert(_rows(_rect(top_clear="")))
    assert (v["cut"], v["est"]) == ("", "4-9") and "shop_default_not_on_drawing" in v["reason"]
