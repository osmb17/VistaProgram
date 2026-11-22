"""Circular cage whose hoop note gives the placement but not the bar size.

Real case (three 3 ft wide training cages, 2026-11-15): the drawing prints
"Hoops placed every 3in oc within first 6in" / "Hoops placed every 12inches"
and never a hoop size. Before: "required facts missing: ['ring_bar_size']",
the whole cage refused, ZERO rows, the printed "5 #5 Verts" included.

After: the vertical (and shop-default brace) rows still run; the hoop row is
emitted UNRESOLVED and withheld with no size, no count and no cut length, and
quotes the printed note. No hoop size is ever assumed.
"""
from __future__ import annotations

import copy

import pytest

import src.cage_engine as cage_engine
from src.cage_engine import build_contract
from src.param_solver_bridge import params_to_solver_dims

NOTES = ["Hoops placed every 3in oc within first 6in", "Hoops placed every 12inches"]


def _params(**kw):
    p = {"cage_depth": "6ft", "hole_diameter": "3ft",
         "vertical_bars": [{"bar_size": "#5", "verbatim": "5 #5 Verts"}],
         "rings": [{"bar_size": None, "spacing": "3in oc", "distribution": "within first 6in (top)", "verbatim": NOTES[0]},
                   {"bar_size": None, "spacing": "12in", "distribution": "remainder of cage", "verbatim": NOTES[1]}],
         "lap": "3ft minimum Lap", "cover_notes": ['3" CLR'], "top_clear": '3" CLR', "bottom_clear": '3" CLR'}
    p.update(kw)
    return p


def _routed(params):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Drilled pier cage", "structure_ref": "Cage", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    bl = generate_full_barlist(copy.deepcopy(out))
    return out["structures"][0], convert_barlist_to_records(copy.deepcopy(bl), "t", 1)


def _rule(rec):
    return rec.classic_engine_row["row"]["source_rule"]


def test_printed_verticals_survive_a_hoop_note_without_a_size():
    _struct, recs = _routed(_params())
    verts = [r for r in recs if r.classic_engine_row and _rule(r) == "rule_cage_verticals"]
    assert len(verts) == 1
    assert (verts[0].bar_size, verts[0].quantity) == ("#5", "5")
    assert verts[0].cut_length                                # 6 ft less the two stated 3" clearances


def test_hoop_row_has_no_size_count_or_length():
    _struct, recs = _routed(_params())
    hoops = [r for r in recs if r.classic_engine_row and _rule(r) == "rule_cage_hoops_standard"]
    assert len(hoops) == 1
    h = hoops[0]
    assert not h.bar_size                                     # never an assumed size
    assert h.quantity is None
    for f in ("cut_length", "estimated_cut_length", "cut_length_final"):
        assert getattr(h, f) is None, f
    reason = h.needs_review_reason or ""
    assert "ring_size_not_on_drawing" in reason
    for n in NOTES:
        assert n in reason                                    # the printed note, quoted
    w = h.classic_engine_row["fabrication_withheld"]
    assert w["token"] == "ring_size_not_on_drawing" and w["field"] == "ring_bar_size"
    assert h.classic_engine_row["weight_lb"] is None


def test_cage_is_flagged_not_withheld_wholesale():
    struct, _recs = _routed(_params())
    item = struct["engine_refusal"]
    assert item["status"] == cage_engine.TRANSVERSE_WITHHELD
    assert item["withholds_bars"] is False and item["approval_ready"] is False


def test_no_hoop_note_and_no_size_still_refuses():
    p = _params(rings=[])
    with pytest.raises(ValueError, match="required facts missing"):
        build_contract(params_to_solver_dims("CAGE_DRILLED_PIER", p))


def test_missing_size_and_unreadable_placement_still_refuses():
    p = _params(rings=[{"verbatim": "TIES PER DETAIL"}])
    with pytest.raises(ValueError, match="ring_bar_size"):
        build_contract(params_to_solver_dims("CAGE_DRILLED_PIER", p))
