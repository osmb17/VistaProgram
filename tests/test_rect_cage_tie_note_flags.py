"""Rectangular cage tie notes the engine cannot model are flagged, never silently dropped.

The Classic Rectangular Cage engine counts ties as floor(run / spacing) + 1, plus
2 when the drawing says "(2) WITHIN TOP 5"". Anything else a tie note says (a
stated count, a second spacing, another band, a second tie callout) used to be
read as a plain spacing and the tie row was flagged only for the T1/T2 chart.
These tests pin the flag; the count itself is unchanged (flag only, no geometry).
"""
from __future__ import annotations

import copy

import pytest

G07_TIE = "#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN TOP 5\" OF PIER"
STATED = {   # every other fact stated, so the only possible tie reasons are tie reasons
    "structure_label": "PIER", "section_width": "2'-6\"", "section_depth": "2'-6\"", "cage_length": "5'-3\"",
    "longitudinal_bars": [{"bar_size": "#6", "verbatim": "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"}],
    "ties": [{"bar_size": "#4", "spacing": "12\"", "verbatim": G07_TIE}],
    "top_clear": "3\"", "bottom_clear": "3\"", "side_cover": "3\"", "tie_ear": "4\"",
    "cover_notes": [], "notes": [],
}


def _tie_row(params):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    struct = {"structure_label": "Square pier", "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    recs = convert_barlist_to_records(copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)
    return next(r for r in recs if r.classic_engine_row["row"]["shape"] == "Rect")


def _with_ties(*ties):
    p = copy.deepcopy(STATED)
    p["ties"] = [dict({"bar_size": "#4"}, **t) for t in ties]
    return p


# (tie callouts, text the reason must contain, engine qty that stays unchanged)
UNMODELLED = {
    "stated count": ([{"spacing": "12\"", "verbatim": "(8) #4 CLOSED STIRRUPS @ 12\" O.C."}], "states 8", 5),
    "zone, spacing 12": ([{"spacing": "12\"", "verbatim": "#4 TIES @ 6\" O.C. WITHIN TOP 2'-0\", @ 12\" O.C. REMAINDER"}],
                         "more than one spacing", 5),
    "zone, spacing 6": ([{"spacing": "6\"", "verbatim": "#4 TIES @ 6\" O.C. WITHIN TOP 2'-0\", @ 12\" O.C. REMAINDER"}],
                        "more than one spacing", 10),
    "top band in words": ([{"spacing": "12\"", "verbatim": "#4 TIES @ 12\" O.C. & FOUR WITHIN TOP 12\""}],
                          "WITHIN TOP", 5),
    "bottom band": ([{"spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN BOTTOM 5\""}],
                    "WITHIN BOTTOM", 5),
    "second tie callout": ([{"spacing": "6\"", "verbatim": "#4 TIES @ 6\" O.C. TOP 2'-0\""},
                            {"spacing": "12\"", "verbatim": "#4 TIES @ 12\" O.C. BALANCE"}],
                           "2 tie callouts", 10),
}


@pytest.mark.parametrize("name", list(UNMODELLED))
def test_unmodelled_tie_note_is_flagged_on_the_tie_row(name):
    ties, must_say, qty = UNMODELLED[name]
    t = _tie_row(_with_ties(*ties))
    assert "unresolved: tie_count" in t.needs_review_reason, t.needs_review_reason
    assert must_say in t.needs_review_reason
    assert int(t.quantity) == qty                       # flag only: the engine count is unchanged


@pytest.mark.parametrize("name", ["top band in words", "bottom band", "zone, spacing 12"])
def test_unmodelled_band_never_recorded_as_no_band_stated(name):
    t = _tie_row(_with_ties(*UNMODELLED[name][0]))
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "UNRESOLVED"


def test_g07_note_is_modelled_and_not_flagged():
    t = _tie_row(STATED)
    assert int(t.quantity) == 7
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "OBSERVED"
    assert "tie_count" not in t.needs_review_reason


def test_g07_note_repeated_in_distribution_is_not_flagged():
    # Vision often copies the band into `distribution` as well as `verbatim`.
    t = _tie_row(_with_ties({"spacing": "12\" O.C.", "distribution": "& (2) WITHIN TOP 5\" OF PIER",
                             "verbatim": G07_TIE}))
    assert int(t.quantity) == 7 and "tie_count" not in t.needs_review_reason


def test_plain_spacing_is_not_flagged():
    t = _tie_row(_with_ties({"spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C."}))
    assert int(t.quantity) == 5 and "tie_count" not in t.needs_review_reason
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "INFERRED"


def test_other_top_band_keeps_its_existing_reason_only():
    t = _tie_row(_with_ties({"spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C. & (3) WITHIN TOP 6\""}))
    assert "not the engine's 2-in-top-5" in t.needs_review_reason
    assert "tie_count" not in t.needs_review_reason      # already flagged once; no duplicate reason


def test_braces_and_verticals_are_not_flagged_by_a_tie_note():
    from src.param_solver_bridge import params_to_solver_dims
    from src.rect_cage_engine import solve_rectangular_cage
    p = _with_ties(*UNMODELLED["stated count"][0])
    rows = solve_rectangular_cage(params_to_solver_dims("CAGE_RECTANGULAR", p))
    for r in rows:
        if r["classic_engine_row"]["row"]["shape"] != "Rect":
            assert "tie_count" not in (r.get("needs_review_reason") or "")


# ── verbatim is the evidence; Vision's `distribution` paraphrase only warns ──

def test_zone_only_in_paraphrase_is_a_secondary_warning():
    t = _tie_row(_with_ties({"spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C.",
                             "distribution": "@6 within top 2'-0\""}))
    r = t.needs_review_reason
    assert "secondary warning from Vision's paraphrase, not the drawing text" in r
    assert "confirm against the drawing" in r
    assert int(t.quantity) == 5                                   # nothing taken from the paraphrase
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "UNRESOLVED"


def test_same_requirement_in_both_fields_is_flagged_once():
    note = "#4 TIES @ 6\" O.C. WITHIN TOP 2'-0\", @ 12\" O.C. REMAINDER"
    t = _tie_row(_with_ties({"spacing": "12\"", "verbatim": note,
                             "distribution": "@6 within top 2'-0\", @12 remainder"}))
    r = t.needs_review_reason
    assert r.count("more than one spacing") == 1 and r.count("tie zone") == 1
    assert "secondary warning" not in r                           # verbatim already raised both kinds


def test_spacing_field_that_contradicts_the_note_is_flagged():
    t = _tie_row(_with_ties({"spacing": "6\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C."}))
    assert "tie spacing field 6\" is not a spacing the tie note gives" in t.needs_review_reason
    assert int(t.quantity) == 10                                  # the engine still runs the field; only flagged


def test_modelled_band_only_in_paraphrase_keeps_the_row_but_warns():
    t = _tie_row(_with_ties({"spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C.",
                             "distribution": "& (2) WITHIN TOP 5\" OF PIER"}))
    assert int(t.quantity) == 7                                   # existing calculation unchanged
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "OBSERVED"   # provenance kept
    assert "come only from Vision's paraphrase" in t.needs_review_reason


def test_reason_quotes_the_drawing_note():
    t = _tie_row(_with_ties(*UNMODELLED["stated count"][0]))
    assert "\"(8) #4\"" in t.needs_review_reason
