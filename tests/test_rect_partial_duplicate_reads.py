"""A second read of a rectangular cage whose length is open never releases its bars.

Integration review 2026-11-19 (#58 + #63): the pedestal's hooked verticals were HELD (no
printed cage length), while a generic read of the same pedestal on the same page listed
"4 #4 straight 2'-2"" with a cut length. The generic row bypassed the cage's restriction.

The rule is the shared one in src/engine_review.py (``reconcile_withheld_cages``; the same
patch as PR #58): same family + same callout -> one observation on the review item; same
family in other words -> visible, cut withheld; another member's steel -> untouched.
"""
from __future__ import annotations

import copy

from src.fabrication_gate import gate_records, restriction
from tests.test_solved_cage_cross_view_rows import _run

TOKEN = "possible_cage_duplicate"

# A 10" square pedestal: verticals and ties are named, no cage length is printed (PR #63).
CAGE = {"structure_ref": "Detail 1", "structure_label": "Pedestal pier", "element_type": "pier", "page_number": 1,
        "dimensions": {}, "rebar_callouts": [],
        "cage_params": {"archetype": "rectangular_cage", "structure_label": "Pedestal pier",
                        "section_width": '10"', "section_depth": '10"', "cage_length": "",
                        "longitudinal_bars": [{"bar_size": "#4", "verbatim": "(4) #4 Vert. Bars"}],
                        "ties": [{"bar_size": "#3", "spacing": '12" o.c.', "verbatim": '#3 Ties 12" o.c.'}]}}

VERTS = {"bar_size": "#4", "quantity": 4, "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "straight",
         "dim_b": "2-2", "location": "pier vertical bars", "evidence_text": "(4) #4 Vert. Bars",
         "evidence_source": "PRINTED"}
TIES = {"bar_size": "#3", "quantity": 3, "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "rectangular_hoop",
        "dim_a": "0-6", "dim_b": "0-6", "location": "pier ties", "evidence_text": '#3 Ties 12" o.c.',
        "evidence_source": "PRINTED"}
MAT = {"bar_size": "#4", "quantity": 3, "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "straight",
       "dim_b": "1-6", "location": "footing bottom mat", "evidence_text": "(3) #4 each way",
       "evidence_source": "PRINTED"}


def _generic(callouts, ref="Section A", label="Pedestal pier - section view"):
    return {"structure_ref": ref, "structure_label": label, "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": copy.deepcopy(callouts)}


def _page(*generics, cage=CAGE):
    bars, review, _ = _run([[copy.deepcopy(cage)]] + [[g] for g in generics])
    gate_records(bars)                                   # src/pipeline.py runs the gate after reconcile
    own = [b for b in bars if b.get("classic_engine_row")]
    other = [b for b in bars if not b.get("classic_engine_row")]
    item = next(it for it in review if it.get("status") == "CAGE_LENGTH_WITHHELD")
    return own, other, item


def _ready(rows):
    return [(b["quantity"], b["bar_size"], b["cut_length_final"]) for b in rows if b["cut_length_final"]]


def test_the_cage_alone_holds_every_row():
    own, other, item = _page()
    assert own and _ready(own) == [] and other == [] and item["withholds_bars"] is False


def test_a_second_read_of_the_verticals_and_ties_does_not_release_them():
    own, other, item = _page(_generic([VERTS, TIES]))
    assert _ready(own) == [] and other == [], "no straight 4 #4 beside the held hooked verticals"
    assert sorted((r["quantity"], r["bar_size"], r["duplicate_of"]) for r in item["cross_pass_rows"]) == [
        ("3", "#3", "ties[0]"), ("4", "#4", "longitudinal_bars[0]")]


def test_the_verticals_in_other_words_stay_visible_without_a_cut():
    verts = {**VERTS, "evidence_text": "4 #4 verticals, 2-2 long"}
    own, other, item = _page(_generic([verts]))
    assert _ready(own) == [] and _ready(other) == []
    assert [(b["quantity"], b["bar_size"]) for b in other] == [("4", "#4")]
    assert TOKEN in other[0]["needs_review_reason"] and restriction(other[0]["needs_review_reason"])
    assert [r["possible_duplicate_of"] for r in item["unresolved_rows"]] == ["longitudinal"]


def test_a_footing_mat_of_the_same_bar_size_stays_as_the_read_produced_it():
    footing = _generic([MAT], ref="Footing", label="Pedestal pier footing")
    alone, _, _ = _run([[copy.deepcopy(footing)]])
    own, other, item = _page(footing)
    assert _ready(own) == [] and not item.get("cross_pass_rows") and not item.get("unresolved_rows")
    key = lambda b: (b["quantity"], b["bar_size"], b["cut_length_final"], b["needs_review_reason"])  # noqa: E731
    assert [key(b) for b in other] == [key(b) for b in alone] and _ready(other) == [("3", "#4", "1-6")]


def test_the_mat_survives_next_to_a_duplicate_read_of_the_verticals():
    own, other, item = _page(_generic([VERTS]), _generic([MAT], ref="Footing", label="Pedestal pier footing"))
    assert _ready(own) == [] and _ready(other) == [("3", "#4", "1-6")]
    assert [r["duplicate_of"] for r in item["cross_pass_rows"]] == ["longitudinal_bars[0]"]


def test_the_same_vertical_callout_in_another_structure_is_not_associated():
    own, other, item = _page(_generic([VERTS], ref="Detail 9", label="Gate post base"))
    assert _ready(other) == [("4", "#4", "2-2")]
    assert not item.get("cross_pass_rows") and not item.get("unresolved_rows")
