"""Two views of ONE cage detail that state different bars: neither family may vanish, and
the row the engine builds from the primary view is not cut-ready.

Before (main 88e70e9): plan "(4) #6 VERT", section "(8) #8 VERT", same detail -> one cage,
4 #6 with a cut length, no #8 row, and only a "views of this detail disagree" note.
All inputs are synthetic.
"""
from __future__ import annotations

import copy

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.engine_review import reconcile_withheld_cages
from src.parametric_dispatcher import apply_parametric_solvers, associate_cage_views
from src.rebar_calculator import generate_full_barlist


def _circ(ref, verts="(4) #6 VERT", vsize="#6", rings="#3 RINGS @ 12\" O.C.", rsize="#3"):
    return {"structure_label": f"Drilled pier cage {ref}", "structure_ref": ref, "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [],
            "cage_params": {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": [],
                            "cage_depth": {"verbatim": "10'-0\"", "authority": "DESIGN"},
                            "hole_diameter": {"verbatim": "2'-0\"", "authority": "DESIGN"},
                            "top_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
                            "bottom_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
                            "side_cover": {"verbatim": "3\" CLR", "authority": "DESIGN"}, "lap": "LAP 1'-6\"",
                            "vertical_bars": [{"bar_size": vsize, "verbatim": verts, "evidence_view": ref}],
                            "rings": [{"bar_size": rsize, "spacing": "12\"", "verbatim": rings, "evidence_view": ref}]}}


def _rect(ref, longs="(12) #6 VERT", lsize="#6"):
    return {"structure_label": f"Pier cage {ref}", "structure_ref": ref, "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [],
            "cage_params": {"archetype": "rectangular_cage", "notes": [], "cover_notes": [], "section_width": "2'-6\"",
                            "section_depth": "2'-6\"", "cage_length": {"verbatim": "5'-3\"", "authority": "DESIGN"},
                            "top_clear": "3\"", "bottom_clear": "3\"", "side_cover": "3\"", "tie_ear": "4\"",
                            "longitudinal_bars": [{"bar_size": lsize, "verbatim": longs, "evidence_view": ref}],
                            "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": "#4 CLOSED TIES @ 12\" O.C.",
                                      "evidence_view": ref}]}}


def _run(structs):
    ex = apply_parametric_solvers({"structures": associate_cage_views(copy.deepcopy(structs))}, None)
    review = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    solved = [s for s in ex["structures"] if not s.get("view_of")]
    recs = convert_barlist_to_records(generate_full_barlist({**ex, "structures": solved}), "t", 1)
    bars, review = reconcile_withheld_cages(recs, review)
    rows = [{"ref": b.structure_ref, "qty": b.quantity, "size": b.bar_size, "shape": b.bar_shape,
             "cut": b.cut_length_final or "", "reason": b.needs_review_reason or "", "evidence": b.evidence_text or ""}
            for b in bars]
    return ex["structures"], rows, review


def _rows(rows, size):
    return [r for r in rows if r["size"] == size]


@pytest.mark.parametrize("other_verts,other_size,other_qty", [("(8) #8 VERT", "#8", 8), ("(8) #6 VERT", "#6", 8)])
def test_views_that_disagree_on_the_verticals_keep_both_and_release_neither(other_verts, other_size, other_qty):
    structs, rows, review = _run([_circ("Detail 4 - Plan"), _circ("Detail 4 - Section", other_verts, other_size)])
    assert review == [] and {r["ref"] for r in rows} == {"Detail 4 - Plan"}       # still one cage
    verts = [r for r in rows if r["size"] in ("#6", "#8") and r["shape"] != "ring"]
    assert sorted(str(r["qty"]) for r in verts) == ["4", str(other_qty)]           # both families are rows
    assert all(r["cut"] == "" for r in verts)                                      # before: 4 #6 cut 9-6
    assert all("family_not_modelled" in r["reason"] for r in verts)
    other = next(r for r in verts if str(r["qty"]) == str(other_qty))
    assert other_verts in other["reason"] + other["evidence"]                      # the other view's callout is kept
    primary = structs[0]
    assert primary["cage_views"]["families_kept"] == [
        {"role": "verts", "view": "Detail 4 - Section", "bar_size": other_size, "quantity": other_qty}]


def test_views_that_disagree_on_the_ring_size_keep_both_and_release_neither():
    _, rows, review = _run([_circ("Detail 4 - Plan"), _circ("Detail 4 - Section", rings="#4 RINGS @ 12\" O.C.", rsize="#4")])
    assert review == []
    rings = [r for r in rows if r["size"] in ("#3", "#4") and "family_not_modelled" in r["reason"]]
    assert {r["size"] for r in rings} == {"#3", "#4"} and all(r["cut"] == "" for r in rings)
    assert next(r for r in rows if r["size"] == "#6")["cut"] == "9-6"              # the verticals are not disputed


def test_rectangular_views_that_disagree_on_the_longitudinals_keep_both():
    _, rows, review = _run([_rect("Detail 7 - Plan"), _rect("Detail 7 - Elevation", "(8) #8 VERT", "#8")])
    assert review == []
    longs = [r for r in rows if r["size"] in ("#6", "#8")]
    assert sorted(str(r["qty"]) for r in longs) == ["12", "8"] and all(r["cut"] == "" for r in longs)


def test_views_that_agree_are_unchanged():
    structs, rows, review = _run([_circ("Detail 4 - Plan"), _circ("Detail 4 - Section")])
    assert review == [] and "families_kept" not in structs[0]["cage_views"]
    assert _rows(rows, "#6")[0]["cut"] == "9-6" and not any("family_not_modelled" in r["reason"] for r in rows)


def test_two_different_details_are_still_two_cages_with_their_own_bars():
    _, rows, review = _run([_circ("Detail A"), _circ("Detail B", "(8) #8 VERT", "#8")])
    assert review == [] and {(r["ref"], r["size"], str(r["qty"])) for r in rows if r["shape"] == "straight"} == {
        ("Detail A", "#6", "4"), ("Detail B", "#8", "8")}
    assert all(r["cut"] == "9-6" for r in rows if r["shape"] == "straight")
