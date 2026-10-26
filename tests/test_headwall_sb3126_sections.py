"""SB3126 headwall sections (live Vision, page 2) through the calculator.

Sections B-B / C-C give the headwall cross-section only: no structure length,
a wall height that VARIES, and continuous bars written as expressions
('#8 CONT (L="L"-6")'). Before: 7 of 14 callouts silently skipped, the rest
given 2"/6" lengths from the section width or from '"L"-6in' read as 6".
Now every sized callout keeps a row; nothing the view does not give is
calculated; symbolic lengths stay as the expression; repeated callouts in two
section cuts are flagged, not merged.
Reference (shop barlist, page 1): #8 AT TOW 1 @ 21-6; 2#6 CURB HORIZ; #6@12 HORIZ/VERT
families; 3#8 OVER CULVERT 22-4 (mk 821).
"""

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.rebar_calculator import (_format_explicit_dimension_text, _is_symbolic_dimension,
                                  generate_full_barlist)

FIX = json.loads((Path(__file__).parent / "fixtures/sb3126/page2_sections_vision.json").read_text())


def _records():
    calc = generate_full_barlist({"job_id": "SB3126", "structures": copy.deepcopy(FIX["structures"])})
    return [r.model_dump() for r in convert_barlist_to_records(calc, "SB3126", 2)]


def _row(recs, ref, loc_start):
    return next(r for r in recs if r["structure_ref"] == ref and r["location"].startswith(loc_start))


def test_every_sized_callout_keeps_a_row():
    recs = _records()
    n_callouts = sum(len(s["rebar_callouts"]) for s in FIX["structures"])
    assert n_callouts == 14 and len(recs) == 14          # baseline: 7 rows, 7 callouts skipped
    assert all(r["needs_review"] is True for r in recs)


def test_no_length_is_calculated_from_a_dimension_the_view_does_not_give():
    for r in _records():
        prov = json.loads(r["field_provenance_json"])
        if prov["length"]["source"] == "drawn":
            continue
        assert r["dim_b"] is None and r["cut_length"] is None, r      # baseline: 0-2 / 0-6
    curb = _row(_records(), "SECTION B-B", "top of curb")
    prov = json.loads(curb["field_provenance_json"])["length"]
    assert prov["source"] == "not_on_view" and prov["unused_calculation"] == "0-2"
    assert "run_length_not_on_view" in curb["needs_review_reason"]
    assert curb["quantity"] == "2"                                     # printed "#6 CONT" pair kept


def test_symbolic_length_is_kept_as_the_expression():
    tow = _row(_records(), "SECTION B-B", "headwall top")
    prov = json.loads(tow["field_provenance_json"])["length"]
    assert prov == {"source": "symbolic_unresolved", "expression": '"L"-6in', "evidence": '#8 CONT (L="L"-6")'}
    assert tow["dim_b"] is None and "symbolic_length_unresolved" in tow["needs_review_reason"]
    assert tow["quantity"] == "1"                                      # reference: 1 #8 AT TOW (21-6)


@pytest.mark.parametrize("text,symbolic", [
    ('"L"-6in', True), ('"T"+2"', True), ("VARIES", True), ("H+1", True),
    ("1'-6\"", False), ("1-6", False), ("8in", False), ("3\" CLR", False), ("2-11 MIN", False),
])
def test_symbolic_dimension_detection(text, symbolic):
    assert _is_symbolic_dimension(text) is symbolic
    if symbolic:
        assert _format_explicit_dimension_text(text) is None          # never parsed as a number


def test_drawn_legs_survive_on_rows_the_geometry_pass_could_not_place():
    dowel = _row(_records(), "SECTION B-B", "slab bottom dowel")
    assert (dowel["bar_size"], dowel["quantity"], dowel["dim_a"], dowel["dim_b"]) == ("#6", None, "1-6", "1-5")
    assert "geometry_basis_missing" in dowel["needs_review_reason"]
    assert "quantity_not_on_view" in dowel["needs_review_reason"]     # "@ 18"" over an unknown length


def test_observed_u_bar_keeps_its_shape_with_open_legs():
    recs = _records()
    one_leg = _row(recs, "SECTION C-C", "slab top / headwall outside face U-bar")
    assert (one_leg["bar_shape"], one_leg["dim_a"], one_leg["cut_length"]) == ("u_bar", "1-6", None)
    assert "bend_leg_not_dimensioned" in one_leg["needs_review_reason"]
    no_leg = _row(recs, "SECTION C-C", "headwall bottom / lip U-bar")
    assert (no_leg["bar_shape"], no_leg["dim_a"]) == ("u_bar", None)


def test_spacing_count_needs_the_length_it_counts_over():
    vert = _row(_records(), "SECTION B-B", "wall vertical")
    prov = json.loads(vert["field_provenance_json"])["quantity"]
    assert vert["quantity"] is None and prov["source"] == "not_on_view"   # baseline: 1 bar
    assert "count_basis_not_on_view" in vert["needs_review_reason"]


def test_same_callout_in_two_section_cuts_is_flagged_not_merged():
    recs = _records()
    ew = [r for r in recs if r["evidence_text"] == '#6 @ 12" MAX EACH WAY']
    assert {r["structure_ref"] for r in ew} == {"SECTION B-B", "SECTION C-C"} and len(ew) == 4
    for r in ew:
        other = "SECTION C-C" if r["structure_ref"] == "SECTION B-B" else "SECTION B-B"
        assert f"same_callout_in_other_view: {other}" in r["needs_review_reason"]
    lip = _row(recs, "SECTION C-C", "headwall bottom lip")             # "#8 CONT (TOTAL 3)" only in C-C
    assert "same_callout_in_other_view" not in lip["needs_review_reason"]
