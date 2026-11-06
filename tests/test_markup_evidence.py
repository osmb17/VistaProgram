"""
Handwriting on the sheet is estimator evidence, not drawing evidence.

Oct 27 light-pole pier, ORIGINAL scan (Dane's handwritten schedule visible).
original_scan_bar_takeoff_response.json is the recorded Opus 5.5 read from the
PRO app (2026-11-01). It produced:
  * 2 #4 "pier top (handwritten add, not called out in detail)" cut 2'-4"
  * 9 #3 rings whose count came from Dane's "9 #3 ... @12oc & 3 in top"
  * 4 #5 cut 6'-3.5" from Dane's "5-7.5 / 0-9 hook"
all flagged only for a placeholder mark — handwriting presented as drawing.

The rule: a callout whose values rest on MARKUP (or MIXED printed+markup)
stays visible but carries no length or cut length and is flagged
markup_not_drawing_evidence. Printed callouts are untouched.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from src.bar_takeoff import _merge_callout_with_candidate, convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import MARKUP_TOKEN, generate_full_barlist

FIX = Path(__file__).parent / "fixtures" / "cage_xerox_1027"
ORIGINAL = json.loads((FIX / "original_scan_bar_takeoff_response.json").read_text())
PRINTED_ONLY = json.loads((FIX / "fallback_bar_takeoff_response.json").read_text())   # handwriting masked
# Fabrication keys only. estimated_cut_length carries the labelled ESTIMATE
# (owner decision, 2026-11-06) and is asserted in test_markup_rows_keep_a_labelled_estimate.
CUTS = ("cut_length", "cut_length_final", "cut_length_raw", "fabricator_cut_length")


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def _labelled(sources):
    """The recorded read with evidence_source set as the updated prompt requires."""
    d = copy.deepcopy(ORIGINAL)
    for c in d["structures"][0]["rebar_callouts"]:
        c["evidence_source"] = sources[c["bar_size"]]
    return d


def _by_size(recs):
    return {r["bar_size"]: r for r in recs}


def _withheld(r):
    return all(r[k] in (None, "") for k in CUTS) and r["length"] in (None, "") \
        and MARKUP_TOKEN in (r["needs_review_reason"] or "")


def test_recorded_read_is_withheld_by_the_reader_s_own_words():
    # This read predates evidence_source, but the reader said where each value came
    # from: "handwritten add" (#4), "The handwritten takeoff gives a 5-7.5 body and
    # a 0-9 hook" (#5), "The handwritten count is 9 ties" (#3).
    recs = _by_size(_records(ORIGINAL))
    assert recs["#4"]["quantity"] in (2, "2") and recs["#3"]["quantity"] in (9, "9")  # still visible
    for size in ("#5", "#3", "#4"):
        assert _withheld(recs[size]), size


def test_labelled_markup_and_mixed_rows_are_withheld():
    recs = _by_size(_records(_labelled({"#5": "MIXED", "#3": "MIXED", "#4": "MARKUP"})))
    for size in ("#5", "#3", "#4"):
        assert _withheld(recs[size]), size
        assert recs[size]["needs_review"]


def test_a_printed_label_does_not_hide_notes_that_admit_handwriting():
    # Label and notes disagree: the safe reading wins.
    recs = _by_size(_records(_labelled({"#5": "PRINTED", "#3": "PRINTED", "#4": "PRINTED"})))
    for size in ("#5", "#3", "#4"):
        assert _withheld(recs[size]), size


def test_printed_rows_are_untouched():
    # The printed-only read (handwriting masked): labelling it PRINTED changes nothing.
    labelled = copy.deepcopy(PRINTED_ONLY)
    for st in labelled["structures"]:
        for c in st.get("rebar_callouts") or []:
            c["evidence_source"] = "PRINTED"
    a, b = _records(PRINTED_ONLY), _records(labelled)
    assert len(a) == len(b) == 3
    for ra, rb in zip(a, b):
        assert MARKUP_TOKEN not in (rb["needs_review_reason"] or "")
        for k in CUTS + ("length", "quantity", "bar_shape", "needs_review_reason"):
            assert ra[k] == rb[k], k


def test_merging_handwriting_into_a_printed_callout_makes_it_mixed():
    printed = {"bar_size": "#5", "quantity": 4, "evidence_text": "#5 VERTICAL REBAR TYPICAL OF 4",
               "evidence_source": "PRINTED", "resolved_from_source": "primary_extraction"}
    note = {"bar_size": "#5", "quantity": 4, "dim_b": "5-7.5", "evidence_text": "4 #5 5-7.5 / 0-9 hook",
            "evidence_source": "MARKUP", "resolved_from_source": "legend_row_recovery"}
    merged, changed, _ = _merge_callout_with_candidate(copy.deepcopy(printed), note)
    assert changed and merged["evidence_source"] == "MIXED"


def test_merging_two_printed_callouts_stays_printed():
    a = {"bar_size": "#5", "quantity": 4, "evidence_text": "#5 VERT", "evidence_source": "PRINTED"}
    b = {"bar_size": "#5", "quantity": 4, "dim_b": "5-6", "evidence_text": "#5 VERT TYP", "evidence_source": "PRINTED"}
    merged, _, _ = _merge_callout_with_candidate(copy.deepcopy(a), b)
    assert merged["evidence_source"] == "PRINTED"


def test_ordinary_printed_words_do_not_trip_the_backstop():
    from src.rebar_calculator import _markup_source
    for text in ("#5 MARK 500 TYP", "BARS MARKED 401", "HAND HOLE AT POLE BASE", "SEE ESTIMATE NOTE 3"):
        assert _markup_source({"evidence_text": text, "location": "wall"}) is None, text
    for text in ("handwritten add", "hand-written note", "pencilled length", "estimator's takeoff"):
        assert _markup_source({"notes": text}) == "MARKUP", text


# ── the live read under the evidence_source prompt (Opus 5.5, 2026-11-01) ─────
LABELLED = json.loads((FIX / "original_scan_labelled_bar_takeoff_response.json").read_text())


def test_live_labelled_read_separates_print_from_dane_s_takeoff():
    recs = _records(LABELLED)
    markup = [r for r in recs if MARKUP_TOKEN in (r["needs_review_reason"] or "")]
    printed = [r for r in recs if MARKUP_TOKEN not in (r["needs_review_reason"] or "")]
    assert sorted((r["bar_size"], str(r["quantity"])) for r in markup) == [("#3", "9"), ("#4", "2"), ("#5", "4")]
    assert all(_withheld(r) for r in markup)
    assert {r["bar_size"] for r in printed} == {"#3", "#5"}


def test_printed_ring_whose_ends_a_note_governs_is_not_cut_on_a_default_lap():
    # "(3)#3 REBAR TIES WITHIN TOP 5" ... SEE NOTE 3", notes "Note 3 hooks apply", no lap:
    # the calculator would give pi x 18 + 48 db = 6'-3" -- a lap the drawing never calls for.
    recs = _records(LABELLED)
    top = next(r for r in recs if r["bar_size"] == "#3" and str(r["quantity"]) == "3")
    assert top["bar_shape"] == "ring"
    assert all(top[k] in (None, "") for k in CUTS)
    assert "tie_end_treatment_in_note" in top["needs_review_reason"]
    # nothing printed in this read is cut-ready except where the drawing gives the length
    for r in recs:
        if r["bar_size"] == "#3":
            assert all(r[k] in (None, "") for k in CUTS), r["location"]


def test_a_tie_with_a_stated_lap_is_not_withheld_for_its_note():
    from src.rebar_calculator import generate_bar_list_entry
    call = {"bar_size": "#3", "quantity": 3, "shape_type": "circular_hoop", "bend_chart_type": "circular_hoop",
            "hoop_od_in": 18, "lap_length_in": 12, "spacing_direction": "vertical", "bar_type": "fixed_qty",
            "location": "top ties", "evidence_text": "(3)#3 TIES, 12in LAP, SEE NOTE 3", "evidence_source": "PRINTED"}
    entry = generate_bar_list_entry("D4", "Round pier", {"length": "2-0", "width": "2-0", "thickness": "6-0"}, call)
    bar = entry["bars"][0]
    assert "tie_end_treatment_in_note" not in (bar.get("evidence_review_tokens") or [])


def test_markup_rows_keep_a_labelled_estimate():
    """Owner decision 2026-11-06: a markup row shows its best supported estimate,
    with its assumptions, and stays withheld from fabrication."""
    recs = _records(ORIGINAL)
    marked = [r for r in recs if MARKUP_TOKEN in (r["needs_review_reason"] or "")]
    assert marked
    for r in marked:
        assert all(r[k] in (None, "") for k in CUTS), r["bar_size"]
        if r["estimated_cut_length"]:
            assert f"ESTIMATE / NOT FOR FABRICATION: {r['estimated_cut_length']}" in r["needs_review_reason"]
            assert "assumes read from handwriting" in r["needs_review_reason"]
        else:
            assert "no estimate could be made" in r["needs_review_reason"]


def test_markup_questions_name_what_is_missing():
    from src.rebar_calculator import _markup_questions

    bare = _markup_questions({"bar_size": "", "quantity": None, "field_provenance": {}},
                             {"evidence_text": "add #5 w/ 90 deg hook", "location": ""})
    text = " ".join(bare)
    for ask in ("bar size", "How many bars", "bar length", "hook or bend", "Where on the structure",
                "approved change"):
        assert ask in text, ask
    full = _markup_questions({"bar_size": "#5", "quantity": 4, "dim_a": "0-9",
                              "field_provenance": {"length": {"unused_calculation": "6-0"}}},
                             {"evidence_text": "4 #5 W/ 90 DEG HOOK", "location": "pier"})
    assert full == ["Is this markup an approved change to the issued drawing "
                    "(who approved it, under which revision)?"]   # only the authority question
