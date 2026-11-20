"""A length built on a dimension the read says was edited over the original is not cut-ready.

Real case (footing bottom mat on a development drawing, 2026-11-19): the mat's cut length is
the footing width less the end covers. The read's own note on that row says the width label
"appears hand-edited over the original dimension". The row was released at that length,
flagged only for a placeholder mark.

The existing rule (tests/test_markup_evidence.py): a row whose values rest on markup stays
visible, keeps its estimate, and is withheld (markup_not_drawing_evidence). Its backstop reads
the reader's own words, and did not know "hand-edited" / "edited over the original".

What this is NOT:
  * a different font or lettering style alone is not evidence of an edit, and withholds nothing;
  * the read's claim is not an approval either way. It does not prove the dimension wrong.
    The cut waits for someone to say whether the edit is an authorized revision.
"""
from __future__ import annotations

import copy

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import MARKUP_TOKEN, generate_full_barlist

CUTS = ("cut_length", "cut_length_final", "cut_length_raw", "fabricator_cut_length")
BASE_NOTE = "#4 @12 o.c. each way, 3 bars each way minimum. Bars run full width less 3in cover each end."


def _footing(note):
    callout = {"bar_size": "#4", "quantity": 3, "spacing": "12in", "spacing_direction": "longitudinal",
               "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "straight", "bend_chart_type": "0",
               "family_source": "section_callout", "notes": note,
               "evidence_text": '#4 @ 12" o.c. E.W. (3 Bars E.W. Min.)', "evidence_source": "PRINTED"}
    return {"structures": [{
        "structure_ref": "Detail 9", "structure_label": "Spread footing pad", "element_type": "footing",
        "dimensions": {"length": "2-0", "width": "2-0", "thickness": "1-0", "footing_extension": None},
        "rebar_callouts": [dict(callout, location="bottom mat - direction 1"),
                           dict(callout, location="bottom mat - direction 2")]}]}


def _records(note):
    out = apply_parametric_solvers(copy.deepcopy(_footing(note)), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def test_control_a_printed_footing_width_releases_the_mat():
    recs = _records(BASE_NOTE)
    assert [(r["quantity"], r["cut_length_final"]) for r in recs] == [("3", "1-6"), ("3", "1-6")]
    assert not any(MARKUP_TOKEN in (r["needs_review_reason"] or "") for r in recs)


@pytest.mark.parametrize("said", [
    "The '2ft' width label appears hand-edited over the original dimension.",
    "The width dimension looks hand edited.",
    "The 2ft label is typed over the original dimension.",
    "The footing width was written over the original value.",
])
def test_a_dimension_the_read_says_was_edited_over_the_original_withholds_the_cut(said):
    recs = _records(f"{BASE_NOTE} {said}")
    assert len(recs) == 2 and all(r["quantity"] == "3" and r["bar_size"] == "#4" for r in recs)   # six #4 stay
    for r in recs:
        assert all(r[k] in (None, "") for k in CUTS), r                    # nothing to cut from
        assert r["estimated_cut_length"] == "1-6"                          # the calculated length stays, as an estimate
        reason = r["needs_review_reason"] or ""
        assert MARKUP_TOKEN in reason
        assert "edited" in reason and "authorized revision" in reason      # says what is unresolved
        assert "handwriting on the sheet, not the issued drawing" not in reason   # does not claim more than is known


@pytest.mark.parametrize("said", [
    "The '2ft' label is in a different font from the detail text.",
    "The width dimension uses a larger lettering style than the notes.",
    "Dimension text appears bolder than the callouts.",
])
def test_typography_alone_withholds_nothing(said):
    recs = _records(f"{BASE_NOTE} {said}")
    assert [r["cut_length_final"] for r in recs] == ["1-6", "1-6"]
    assert not any(MARKUP_TOKEN in (r["needs_review_reason"] or "") for r in recs)


def test_a_read_that_calls_the_dimension_original_is_not_withheld():
    recs = _records(f"{BASE_NOTE} The 2ft width is the original printed dimension; nothing is edited over it.")
    assert [r["cut_length_final"] for r in recs] == ["1-6", "1-6"]


# ── the report is about the member's dimension, so it covers every row built on it ───────────
# The read wrote the sentence once, on the first mat direction; the second direction's note only
# says "same as direction 1". Both lengths are the same footing width less the covers.

def _records_first_row_only(extra_second=None):
    data = _footing(BASE_NOTE)
    c0, c1 = data["structures"][0]["rebar_callouts"]
    c0["notes"] += " The '2ft' width label appears hand-edited over the original dimension."
    c1["notes"] = "This is the other direction of the each-way bottom mat. Same as direction 1."
    c1.update(extra_second or {})
    out = apply_parametric_solvers(copy.deepcopy(data), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def test_a_sibling_row_built_on_the_same_member_dimension_is_withheld_too():
    recs = _records_first_row_only()
    assert len(recs) == 2
    for r in recs:
        assert all(r[k] in (None, "") for k in CUTS) and r["estimated_cut_length"] == "1-6"
        assert MARKUP_TOKEN in r["needs_review_reason"]
    assert "reported on another row of this member" in recs[1]["needs_review_reason"]


def test_a_sibling_row_with_its_own_printed_length_is_not_withheld():
    recs = _records_first_row_only({"dim_b": "1-6", "notes": "Bar length 1-6 is printed on the schedule."})
    printed = [r for r in recs if MARKUP_TOKEN not in (r["needs_review_reason"] or "")]
    assert len(printed) == 1 and printed[0]["cut_length_final"] == "1-6"
