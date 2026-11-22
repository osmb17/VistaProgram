"""A second read of a PARTLY solved cage never becomes independent, cut-ready steel.

Integration review 2026-11-19 (#58 + #63): a cage whose review item says ``withholds_bars``
False (hoop size not printed, tie note unreadable, cage length open) keeps its own rows in
the barlist. ``reconcile_withheld_cages`` skipped such items entirely and the solved-cage
absorb only looks at fully solved cages, so a generic read of the same cage on the same page
went straight through: 5 #5 verticals listed twice, both with a cut length.

Rule (src/engine_review.py): for a row another pass produced that names the same structure
as a partly solved cage,
  * the same bar family quoting the same printed callout  -> one observation: the row moves
    onto the cage's review item (``cross_pass_rows``), not into the barlist;
  * the same bar family in other words, or an unnamed family of a cage bar size -> membership
    is not provable: the row stays visible, its cut is withheld (``possible_cage_duplicate``);
  * another member's steel (a mat, each-way bars, dowels) or anything in another structure
    -> untouched. Page number and bar size alone never associate a row with a cage.
"""
from __future__ import annotations

import copy

from src.fabrication_gate import gate_records, restriction
from tests.test_solved_cage_cross_view_rows import _run

TOKEN = "possible_cage_duplicate"

# 6 ft x 3 ft drilled pier: verticals solve, the hoop note prints no bar size (PR #58).
CAGE = {"structure_ref": "Detail 2", "structure_label": "Drilled pier cage", "element_type": "pier",
        "page_number": 1, "dimensions": {}, "rebar_callouts": [],
        "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "Drilled pier cage",
                        "cage_depth": "6ft", "hole_diameter": "3ft",
                        "vertical_bars": [{"bar_size": "#5", "verbatim": "5 #5 Verts"}],
                        "rings": [{"bar_size": None, "spacing": "12in", "verbatim": "Hoops placed every 12inches"}],
                        "lap": "3ft minimum Lap", "top_clear": '3" CLR', "bottom_clear": '3" CLR',
                        "cover_notes": ['3" CLR']}}


def _callout(size, qty, text, location, length="5-6", shape="straight", **extra):
    return {"bar_size": size, "quantity": qty, "bar_type": "fixed_qty", "bar_marks": [], "shape_type": shape,
            "dim_b": length, "location": location, "evidence_text": text, "evidence_source": "PRINTED", **extra}


def _generic(callouts, ref="Elevation", label="Drilled pier cage - elevation"):
    return {"structure_ref": ref, "structure_label": label, "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": callouts}


def _page(generic):
    bars, review, _ = _run([[copy.deepcopy(CAGE)], [copy.deepcopy(generic)]])
    gate_records(bars)                                   # src/pipeline.py runs the gate after reconcile
    cage = [b for b in bars if b.get("classic_engine_row")]
    other = [b for b in bars if not b.get("classic_engine_row")]
    item = next(it for it in review if it.get("status") == "TRANSVERSE_WITHHELD")
    return cage, other, item


def _verts(rows):
    return [(b["quantity"], b["bar_size"], b["cut_length_final"]) for b in rows
            if b["bar_size"] == "#5" and b["bar_shape"] == "straight"]


def test_the_partial_cage_alone_lists_its_verticals_once():
    bars, review, _ = _run([[copy.deepcopy(CAGE)]])
    assert _verts(bars) == [("5", "#5", "5-6")]
    assert [it.get("withholds_bars") for it in review] == [False]


def test_a_second_read_quoting_the_same_callout_is_one_observation_not_two_rows():
    cage, other, item = _page(_generic([_callout("#5", 5, "5 #5 Verts", "pier vertical bars")]))
    assert _verts(cage) == [("5", "#5", "5-6")] and other == []
    kept = item["cross_pass_rows"]
    assert [(r["quantity"], r["bar_size"], r["evidence_text"]) for r in kept] == [("5", "#5", "5 #5 Verts")]
    assert kept[0]["structure_ref"] == "Elevation" and kept[0]["duplicate_of"] == "vertical_bars[0]"


def test_the_same_family_in_other_words_stays_visible_without_a_cut():
    cage, other, item = _page(_generic([_callout("#5", 5, "#5 vertical bars (5)", "pier vertical bars")]))
    assert _verts(cage) == [("5", "#5", "5-6")], "the cage's own verticals are unaffected"
    assert [(b["quantity"], b["bar_size"], b["cut_length_final"]) for b in other] == [("5", "#5", None)]
    assert other[0]["needs_review"] and TOKEN in other[0]["needs_review_reason"]
    assert restriction(other[0]["needs_review_reason"])
    assert [r["evidence_text"] for r in item["unresolved_rows"]] == ["#5 vertical bars (5)"]
    assert not item.get("cross_pass_rows")


def test_a_generic_hoop_row_cannot_supply_the_size_the_cage_withheld():
    hoop = _callout("#3", 6, "#3 hoops at 12", "pier hoops", length="8-0", shape="circular_hoop")
    cage, other, _ = _page(_generic([hoop]))
    assert [b["bar_size"] for b in cage if b["bar_shape"] == "ring"] == [""], "the cage's hoop row still has no size"
    assert [(b["bar_size"], b["cut_length_final"]) for b in other] == [("#3", None)]
    assert TOKEN in other[0]["needs_review_reason"]


def test_the_cages_own_hoop_note_read_again_is_absorbed():
    hoop = _callout("#3", 6, "Hoops placed every 12inches", "pier hoops", length="8-0", shape="circular_hoop")
    cage, other, item = _page(_generic([hoop]))
    assert other == [] and [r["duplicate_of"] for r in item["cross_pass_rows"]] == ["rings[0]"]


def test_an_unnamed_family_of_a_cage_bar_size_is_held_for_review():
    cage, other, _ = _page(_generic([_callout("#5", 5, "(5) #5", "reinforcing")]))
    assert _verts(cage) == [("5", "#5", "5-6")]
    assert [b["cut_length_final"] for b in other] == [None] and TOKEN in other[0]["needs_review_reason"]


# ── false-positive association: independent steel is never touched ────────────────────────

def _untouched(generic):
    alone, _, _ = _run([[copy.deepcopy(generic)]])
    cage, other, item = _page(generic)
    assert _verts(cage) == [("5", "#5", "5-6")]
    assert not item.get("cross_pass_rows") and not item.get("unresolved_rows")
    key = lambda b: (b["quantity"], b["bar_size"], b["cut_length_final"], b["needs_review_reason"])  # noqa: E731
    assert sorted(map(key, other)) == sorted(map(key, alone)), "exactly the rows the read produces on its own"
    assert all(b["cut_length_final"] for b in other)
    return other


def test_a_footing_mat_under_the_same_cage_name_is_independent_steel():
    mat = _callout("#5", 3, "3 #5 each way bottom", "footing bottom mat", length="1-6")
    other = _untouched(_generic([mat], ref="Footing", label="Drilled pier cage footing"))
    assert [(b["quantity"], b["bar_size"]) for b in other] == [("3", "#5")]


def test_the_same_callout_words_in_another_structure_are_not_associated():
    other = _untouched(_generic([_callout("#5", 5, "5 #5 Verts", "pier vertical bars")],
                                ref="Detail 7", label="Light pole base"))
    assert [(b["quantity"], b["bar_size"], b["cut_length_final"]) for b in other] == [("5", "#5", "5-6")]


def test_an_unnamed_family_of_another_bar_size_is_not_associated():
    _untouched(_generic([_callout("#7", 2, "(2) #7", "reinforcing", length="4-0")]))


def test_dowels_of_the_cage_bar_size_are_another_member():
    _untouched(_generic([_callout("#5", 4, "(4) #5 dowels", "footing dowels", length="3-0")]))
