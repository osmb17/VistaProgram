"""A tie, hoop, stirrup, ring or spiral whose shape was not drawn never gets a
straight cut length.

Multi-provider cage pilot, 2026-11-11 (UCSB pole base, Gemini 3.1 Pro read): the
callout "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1." came back with
location "top ties" and shape "unknown". "ties" alone also names straight tie
bars, so the closed-tie checks (note-governed ends, hooks, section band) did not
apply; the calculator assumed a straight bar and released a 9'-0" cut length on a
5'-0" structure. A closed tie cut as a 9'-0" straight bar is wrong steel.

Rule (general, no drawing-specific case): when the calculator assumed the shape
(``shape_not_drawn_straight_assumed``) and the callout itself names a transverse
member, the row keeps its size, quantity and evidence, and its cut length is
withheld (``transverse_shape_not_drawn``). "TIE BARS" (straight bars) and drawn
or read shapes are unaffected; nothing is invented.
"""
from __future__ import annotations

import copy

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

TOKEN = "transverse_shape_not_drawn"


def _records(callout, dims=None, label="Pole Foundation"):
    s = {"structure_label": label, "structure_type": None,
         "dimensions": dims or {"length": "5-0", "width": None, "thickness": None, "footing_extension": None},
         "rebar_callouts": [callout]}
    ex = apply_parametric_solvers({"job_id": "T", "structures": [s]}, None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "T", 1)]


def _callout(**kw):
    c = {"bar_size": "#3", "quantity": 3, "spacing": None, "spacing_direction": None, "location": "top ties",
         "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "unknown", "bend_chart_type": None,
         "dim_a": None, "dim_b": None, "dim_c": None, "dim_g": None, "hoop_od_in": None, "lap_length_in": None,
         "family_source": "section_callout", "notes": "Ties within top 5 inches",
         "evidence_text": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1.", "evidence_source": "PRINTED"}
    c.update(kw)
    return c


def _released(r):
    return any(str(r.get(k) or "").strip() for k in ("cut_length", "cut_length_final", "fabricator_cut_length"))


def test_the_recorded_pole_base_tie_is_not_released_as_a_straight_bar():
    (r,) = _records(_callout())
    assert not _released(r) and r["length"] in (None, "")
    assert TOKEN in r["needs_review_reason"]
    assert r["bar_size"] == "#3" and str(r["quantity"]) == "3"           # the count and size stay


@pytest.mark.parametrize("text", [
    "#4 HOOPS @ 6\" O.C.", "#3 STIRRUPS @ 12\"", "(4) #4 RINGS AT TOP", "#4 SPIRAL @ 3\" PITCH",
    "#3 TIES @ 12\" O.C. TYPICAL",
])
def test_any_transverse_member_without_a_drawn_shape_is_withheld(text):
    (r,) = _records(_callout(evidence_text=text, location="pier", notes=""))
    assert not _released(r) and TOKEN in r["needs_review_reason"]


def test_straight_tie_bars_keep_their_cut_length():
    # "#4 TIE BARS" across a joint are straight bars: unaffected
    (r,) = _records(_callout(evidence_text="(3) #4 TIE BARS x 4'-0\" LONG", location="slab joint",
                             notes="", bar_size="#4"))
    assert TOKEN not in (r["needs_review_reason"] or "")


def test_a_drawn_or_read_shape_is_not_touched():
    (r,) = _records(_callout(evidence_text="#4 VERTICALS 18 EQ SPA", location="pier verticals", notes="",
                             bar_size="#4", quantity=18))
    assert TOKEN not in (r["needs_review_reason"] or "")
