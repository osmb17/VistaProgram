"""Cage family completeness: printed bar families and bends never vanish.

Both Classic cage engines carry ONE vertical group and ONE transverse type.
Before this guard, a second family the drawing calls (a second vertical size,
a second ring size, a spiral plus hoops, rectangular cross-ties) was dropped
without a word while the remaining rows shipped cut-ready -- in the worst
probe a spiral disappeared and 59 hoops @ 4" over the full cage went out
ready to cut. And a printed hook on rectangular verticals (G08 AGHS,
"(4) #4 Vert. Bars w/ 8\" Hooks") ran straight, cut-ready, with the false
reason "long bar end hooks not stated".

The rules checked here:
  * a family the engine cannot carry stays in the barlist as its own row,
    with the drawing's size, the stated count (or an open count), the
    verbatim callout, and NO cut length (token ``family_not_modelled``);
  * an engine row whose count / size / spacing was read from a mix of
    families is withheld too; a row whose own callout is unambiguous keeps
    its cut length;
  * a printed rectangular vertical hook is built when its length is
    printed, and withheld until what the printed length measures is
    confirmed (Dane Q9); a hook with no printed length withholds the straight row.
No count, size or length is invented for the dropped family.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.cage_engine import solve_circular_cage
from src.param_solver_bridge import _cage_extras, params_to_solver_dims
from src.rect_cage_engine import solve_rectangular_cage

FAMILY = "family_not_modelled"
CIRC_BASE = dict(cage_depth_ft=20.0, hole_diameter_ft=3.0)


def _circ(params):
    return solve_circular_cage({**CIRC_BASE, **_cage_extras(copy.deepcopy(params))})


def _rect(params):
    return solve_rectangular_cage(params_to_solver_dims("CAGE_RECTANGULAR", copy.deepcopy(params)))


def _token(c):
    return ((c["classic_engine_row"].get("fabrication_withheld") or {}).get("token"))


def _rows(out, size):
    return [c for c in out if c["bar_size"] == size]


# ── G08 AGHS pedestal (real drawing; verbatims from benchmark/gold/aghs_cage.evidence.json) ──
AGHS = {
    "structure_label": "PEDESTAL (detail 1)",
    "section_width": "10\"", "section_depth": "10\"", "cage_length": "2'-8\"",
    "longitudinal_bars": [{"bar_size": "#4", "verbatim": "(4) #4 Vert. Bars w/ 8\" Hooks", "evidence_view": "DETAIL"}],
    "ties": [{"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 Ties 12\" o.c.", "evidence_view": "DETAIL"}],
    "cover_notes": ["3\" Cover"], "notes": [],
}


def test_aghs_printed_hook_is_built_and_withheld():
    out = _rect(AGHS)
    vert = _rows(out, "#4")[0]
    row = vert["classic_engine_row"]["row"]
    assert vert["quantity"] == 4
    assert row["shape"] != "Str", "the printed 8\" hook must not be built straight"
    assert 8.0 in {row.get(f"leg_{k}_in") for k in "abcdefg"}
    assert _token(vert) == "unverified_dimension"
    reasons = vert["needs_review_reason"]
    assert "Vert. Bars w/ 8\" Hooks" in reasons
    assert "long bar end hooks not stated" not in reasons


def test_rect_printed_hook_without_a_length_withholds_the_straight_row():
    p = copy.deepcopy(AGHS)
    p["longitudinal_bars"][0]["verbatim"] = "(4) #4 VERT. BARS W/ STD. HOOK"
    vert = _rows(_rect(p), "#4")[0]
    assert vert["classic_engine_row"]["row"]["shape"] == "Str"
    assert _token(vert) == "printed_bend_not_modelled"


@pytest.mark.parametrize("verbatim", ["(4) #4 VERT. BARS, NO HOOKS", "(4) #4 VERT. BARS (STRAIGHT, WITHOUT HOOKS)"])
def test_rect_negated_hook_runs_straight_as_before(verbatim):
    p = copy.deepcopy(AGHS)
    p["longitudinal_bars"][0]["verbatim"] = verbatim
    # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
    p["top_clear"], p["bottom_clear"] = "3\"", "3\""
    vert = _rows(_rect(p), "#4")[0]
    assert vert["classic_engine_row"]["row"]["shape"] == "Str"
    assert _token(vert) is None


# ── rectangular: second vertical size, cross-ties ────────────────────────────
COLUMN = {
    "structure_label": "COLUMN C1 24x36",
    "section_width": "2'-0\"", "section_depth": "3'-0\"", "cage_length": "10'-0\"",
    "longitudinal_bars": [
        {"bar_size": "#8", "verbatim": "(4) #8 CORNER BARS", "evidence_view": "SECTION"},
        {"bar_size": "#6", "verbatim": "(6) #6 FACE BARS", "evidence_view": "SECTION"},
    ],
    "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": "#4 CLOSED TIES @ 12\" O.C.", "evidence_view": "SECTION"}],
    "top_clear": "3\"", "bottom_clear": "3\"", "side_cover": "2\"", "tie_ear": "4\"",
    "cover_notes": [], "notes": [],
}


def test_rect_second_vertical_size_is_kept_and_withheld():
    out = _rect(COLUMN)
    face = _rows(out, "#6")
    assert len(face) == 1, "the 6 #6 face bars must not vanish"
    assert face[0]["quantity"] == 6
    assert _token(face[0]) == FAMILY
    assert face[0]["classic_engine_row"]["row"]["length_in"] is None
    assert "(6) #6 FACE BARS" in face[0]["needs_review_reason"]
    corner = _rows(out, "#8")[0]
    assert corner["quantity"] == 4 and _token(corner) is None   # its own callout is unambiguous
    assert not corner["classic_engine_row"]["dimension_authority"]["approval_ready"]


def test_rect_both_sizes_in_one_callout():
    p = copy.deepcopy(COLUMN)
    p["longitudinal_bars"] = [{"bar_size": "#8", "verbatim": "(4) #8 CORNER + (6) #6 FACE BARS"}]
    out = _rect(p)
    assert [c["quantity"] for c in _rows(out, "#6")] == [6]
    assert _token(_rows(out, "#8")[0]) is None                  # each count sits before its own size


def test_rect_shared_count_withholds_the_modelled_row():
    p = copy.deepcopy(COLUMN)
    p["longitudinal_bars"] = [{"bar_size": "#8", "verbatim": "(10) #8 & #6 VERT BARS"}]
    out = _rect(p)
    assert _rows(out, "#6")[0]["quantity"] is None              # no count of its own: open
    assert _token(_rows(out, "#8")[0]) == FAMILY                # 10 may not all be #8


@pytest.mark.parametrize("where", ["ties", "notes"])
def test_rect_cross_ties_are_kept_and_the_closed_ties_stand(where):
    p = copy.deepcopy(COLUMN)
    text = "#4 CROSS TIE EACH WAY @ 12\" O.C."
    if where == "ties":
        p["ties"].append({"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": text})
    else:
        p["notes"].append(text)
    out = _rect(p)
    ties = [c for c in out if c["bar_size"] == "#4" and c["classic_engine_row"]["row"]["shape"] == "Rect"]
    cross = [c for c in out if _token(c) == FAMILY and "CROSS TIE" in c["needs_review_reason"]]
    assert len(cross) == 1 and cross[0]["quantity"] is None
    assert ties and _token(ties[0]) is None                     # closed ties are unaffected


# ── circular: two ring sizes, spiral + hoops, two vertical sizes ────────────
VERTS = [{"bar_size": "#6", "verbatim": "(12) #6 VERT"}]


def test_circular_two_ring_sizes():
    out = _circ({"vertical_bars": VERTS, "lap": "LAP 1'-6\"", "notes": [], "rings": [
        {"bar_size": "#4", "spacing": "3in", "verbatim": "#4 TIES @ 3\" O.C. WITHIN TOP 2'-0\""},
        {"bar_size": "#3", "spacing": "12in", "verbatim": "#3 TIES @ 12\" O.C. REMAINDER"}]})
    engine_ring = _rows(out, "#4")[0]
    assert _token(engine_ring) == FAMILY, "26 #4 rings read across two sizes must not be cut-ready"
    dropped = _rows(out, "#3")
    assert len(dropped) == 1 and dropped[0]["quantity"] is None and _token(dropped[0]) == FAMILY


@pytest.mark.parametrize("order", ["hoops_first", "spiral_first"])
def test_circular_spiral_plus_hoops(order):
    hoops = {"bar_size": "#5", "spacing": "4in", "verbatim": "(3) #5 HOOPS @ 4\" O.C. AT TOP"}
    spiral = {"bar_size": "#4", "spacing": "3in", "verbatim": "#4 SPIRAL @ 3\" PITCH"}
    rings = [hoops, spiral] if order == "hoops_first" else [spiral, hoops]
    out = _circ({"vertical_bars": VERTS, "lap": "LAP 1'-6\"", "notes": [], "rings": rings})
    transverse = [c for c in out if c["classic_engine_row"]["row"]["source_rule"] == "rule_cage_hoops_standard"]
    assert {c["bar_size"] for c in transverse} == {"#4", "#5"}, "both families stay in the barlist"
    assert all(_token(c) == FAMILY for c in transverse), "no transverse row is cut-ready"
    if order == "hoops_first":
        assert [c["quantity"] for c in _rows(transverse, "#4")] == [None]    # the spiral: open
    else:
        assert [c["quantity"] for c in _rows(transverse, "#5")] == [3]       # the hoops: stated (3)


def test_circular_second_vertical_size():
    params = {"vertical_bars": [{"bar_size": "#8", "verbatim": "(8) #8 VERT"},
                                {"bar_size": "#6", "verbatim": "(8) #6 VERT ALTERNATE"}],
              "rings": [{"bar_size": "#4", "spacing": "12in", "verbatim": "#4 TIES @ 12\" O.C."}],
              "lap": "LAP 1'-6\"", "notes": []}
    # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
    out = solve_circular_cage({**CIRC_BASE, "top_clear_in": 3.0, "bot_clear_in": 3.0,
                               **_cage_extras(copy.deepcopy(params))})
    alt = _rows(out, "#6")
    assert len(alt) == 1 and alt[0]["quantity"] == 8 and _token(alt[0]) == FAMILY
    assert _token(_rows(out, "#8")[0]) is None


# ── the guard stays silent on one-family cages written the usual ways ────────
@pytest.mark.parametrize("verts, rings", [
    # SR01 Carlos: verticals and ties in one callout
    ([{"bar_size": "#5", "verbatim": "(8) #5 VERT. REINF., #3 CLOSED TIES SPACED @ 6\""}],
     [{"bar_size": "#3", "spacing": "6in", "verbatim": "#3 CLOSED TIES SPACED @ 6\""}]),
    # UCSB-style: a counted top band and a spacing, same size, two entries
    ([{"bar_size": "#6", "verbatim": "4-#6 BARS 66\" LONG AT QUARTER POINTS"}],
     [{"bar_size": "#3", "verbatim": "(3) #3 REBAR TIES WITHIN TOP 5\""},
      {"bar_size": "#3", "spacing": "12in", "verbatim": "#3 TIES AT 12\" O.C."}]),
    # SR02 CRS: hoops band written inside the vertical callout
    ([{"bar_size": "#5", "verbatim": "(20) # 5 VERTICAL REBAR, (3)-#3 REBAR HOOPS IN TOP 5\""}],
     [{"bar_size": "#3", "spacing": "6in", "verbatim": "#3 REBAR HOOPS 6\" O.C."}]),
])
def test_one_family_cages_are_unchanged(verts, rings):
    out = _circ({"vertical_bars": verts, "rings": rings, "lap": "LAP 1'-0\"", "notes": []})
    assert not any(_token(c) == FAMILY for c in out)
    assert len(out) == 3                                        # verts, rings, braces


def test_full_chain_keeps_the_dropped_family_in_the_records():
    """Read → dispatcher → calculator → BarRecord: the row survives, with no cut length."""
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    s = json.loads((Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json").read_text())
    s["structure_label"] = "Drilled Pier Footing"
    s["dimensions"] = {"length": "20-0", "width": "3-0", "thickness": None, "footing_extension": None}
    s["cage_params"] = {
        "archetype": "drilled_shaft_cage", "structure_label": "Drilled pier",
        "cage_depth": {"verbatim": "20'-0\"", "authority": "DESIGN"},
        "hole_diameter": {"verbatim": "3'-0\"", "authority": "DESIGN"},
        "top_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
        "bottom_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
        "side_cover": {"verbatim": "3\" CLR", "authority": "DESIGN"}, "notes": [], "cover_notes": [],
        "vertical_bars": [{"bar_size": "#6", "verbatim": "(12) #6 VERT", "evidence_view": "SECTION"}],
        "rings": [{"bar_size": "#5", "spacing": "4in", "verbatim": "(3) #5 HOOPS @ 4\" O.C. AT TOP"},
                  {"bar_size": "#4", "spacing": "3in", "verbatim": "#4 SPIRAL @ 3\" PITCH"}],
        "lap": "LAP 1'-6\"",
    }
    s["rebar_callouts"] = [{"bar_size": "#6", "quantity": 12, "bar_type": "fixed_qty", "location": "vertical"}]
    out = apply_parametric_solvers({"structures": [s]}, None)
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)]
    spiral = [r for r in recs if r["bar_size"] == "#4" and FAMILY in (r["needs_review_reason"] or "")]
    assert len(spiral) == 1
    assert spiral[0]["cut_length_final"] in (None, "")
    for r in recs:
        if r["bar_size"] in ("#4", "#5"):
            assert r["cut_length_final"] in (None, ""), r["bar_size"]


# Written before the rack-brace practice was confirmed (2026-11-18): these pin the brace row as a withheld
# shop default. The verified rule is covered in tests/test_cage_verified_brace_rule.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_brace_rule")
