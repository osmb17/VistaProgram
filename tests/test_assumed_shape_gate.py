"""A bar whose shape the read could not tell is not cut-ready.

When Vision reports shape_type "unknown" and no leg is dimensioned, the generic
calculator builds a straight bar from the structure dimension minus clearance.
That straight cut is the calculator's assumption, not a bar on the drawing. A
live standard-plan upload (2026-12-03) released two such curb/top bars as
cut-ready straights. Owner ruling 2026-12-03: hold them; the length stays as an
estimate only.

Synthetic callouts; no model calls.
"""
from __future__ import annotations

import copy

from src import fabrication_gate as FG
from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

CURB = {"bar_size": "#4", "quantity": 5, "spacing": None, "spacing_direction": None, "location": "curb",
        "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "unknown", "bend_chart_type": None, "dim_a": None,
        "dim_b": None, "dim_c": None, "dim_g": None, "hoop_od_in": None, "lap_length_in": None,
        "family_source": "section_callout", "notes": None, "evidence_text": "5 #4 CURB BARS",
        "evidence_source": "PRINTED"}
DIMS = {"length": "2-11 3/8", "width": None, "thickness": None, "footing_extension": None}


def _rows(callouts, dims=DIMS):
    s = {"structure_label": "Synthetic curb", "structure_ref": "C1", "dimensions": dims, "rebar_callouts": callouts}
    ex = apply_parametric_solvers({"job_id": "T", "structures": [s]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "T", 1)
    FG.gate_records(recs)
    return recs


def _cut(r):
    return [getattr(r, f) for f in FG.FABRICATION_ATTRS if getattr(r, f) not in (None, "")]


def test_the_two_assumed_shape_tokens_are_restrictions():
    for tok in ("shape_and_length_not_drawn", "shape_not_drawn_straight_assumed"):
        assert tok in FG.RESTRICTION_TOKENS, tok
        assert FG.restriction(f"{tok}") is not None, tok


def test_an_unknown_shape_with_nothing_drawn_is_held_with_its_estimate():
    (r,) = _rows([CURB])
    assert "shape_and_length_not_drawn" in r.needs_review_reason
    assert _cut(r) == []                                   # no field a shop could cut from
    assert r.estimated_cut_length                          # the number stays, labelled as an estimate
    assert r.bar_size == "#4" and str(r.quantity) == "5" and r.evidence_text


def test_an_unknown_shape_with_a_read_length_but_no_legs_is_held():
    (r,) = _rows([{**CURB, "dim_b": "2-5"}])
    assert "shape_not_drawn_straight_assumed" in r.needs_review_reason
    assert _cut(r) == []


def test_a_drawn_straight_bar_is_still_cut_ready():
    (r,) = _rows([{**CURB, "shape_type": "straight", "dim_b": "2-5"}])
    assert FG.restriction(r.needs_review_reason) is None and _cut(r)


# ── a count needs a printed spacing ─────────────────────────────────────────
# A grid callout with no structured spacing used to take a bare inch value from
# the read's notes ('a minimum of 6" above the joint' became a 6" spacing), or
# fall back to a 12" default. Either way the count is not on the drawing.

STRAIGHT = {**CURB, "shape_type": "straight", "bar_type": "grid", "quantity": None, "dim_b": "2-5"}
PLAN = {"length": "2-11 3/8", "width": "2-0", "thickness": None, "footing_extension": None}


def test_a_count_from_the_default_spacing_is_held():
    rows = _rows([{**STRAIGHT, "evidence_text": "#4 CURB BARS", "notes": None}], PLAN)
    assert rows
    for r in rows:
        assert "spacing_not_printed" in r.needs_review_reason and _cut(r) == []
        assert r.quantity not in (None, "")                # the count stays visible, for review


def test_a_bare_inch_value_in_a_note_is_not_a_spacing():
    rows = _rows([{**STRAIGHT, "evidence_text": "#4 CURB BARS",
                   "notes": 'The curb is a minimum of 6" above the joint.'}], PLAN)
    assert rows
    for r in rows:
        assert "spacing_not_printed" in r.needs_review_reason and _cut(r) == []


def test_a_marked_spacing_in_the_callout_text_still_counts():
    rows = _rows([{**STRAIGHT, "evidence_text": "#4 @ 6 CURB BARS", "notes": None}], PLAN)
    assert rows
    for r in rows:
        assert FG.restriction(r.needs_review_reason) is None and _cut(r)


def test_a_read_spacing_still_counts():
    rows = _rows([{**STRAIGHT, "spacing": "6in"}], PLAN)
    assert rows
    for r in rows:
        assert FG.restriction(r.needs_review_reason) is None and _cut(r)


def test_a_printed_count_needs_no_spacing():
    rows = _rows([{**STRAIGHT, "bar_type": "fixed_qty", "quantity": 4, "evidence_text": "(4) #4 CURB BARS"}], PLAN)
    assert rows
    for r in rows:
        assert "spacing_not_printed" not in r.needs_review_reason


def test_a_bare_inch_value_ahead_of_a_marked_spacing_is_still_held():
    # The count is built from the first spacing the text yields (the bare 6"),
    # not from the "@ 12" further on, so the count is not the printed one.
    rows = _rows([{**STRAIGHT, "evidence_text": "#4 CURB BARS",
                   "notes": 'min 6" above joint, #4 @ 12 each way'}], PLAN)
    assert rows
    for r in rows:
        assert "spacing_not_printed" in r.needs_review_reason and _cut(r) == []
