"""Two guards from the 2026-11-30 fresh-read test (synthetic inputs only).

1. A clearance the reader describes instead of quoting (a sentence about where the cage top sits), or says
   is not printed, is never OBSERVED: the cut built on it is held.
2. A depth reading whose own note states the overall it is part of ("overall 16'-0" incl. 1'-0"
   recess") does not conflict with that overall: the cage is built on the reading, not refused.
"""
from __future__ import annotations

import pytest

from tests.test_cage_dimension_referent import _circ, _row, _run


def _top(verbatim, authority="DESIGN", source_ref="Section"):
    return {"verbatim": verbatim, "authority": authority, "source_ref": source_ref}


# ── clearance trust ──────────────────────────────────────────────────────

def test_a_described_top_clearance_the_reader_says_is_not_printed_is_held():
    s = _circ("P1", top_clear=_top("cage top level with the plate (2'-0\" below grade)",
                                   "UNKNOWN", "Section; no explicit top clear is printed"))
    _, rows, _ = _run([s])
    v = _row(rows, "straight")
    assert v["cut"] == "" and v["withheld"] is not None


def test_a_described_top_clearance_without_clearance_words_is_held():
    s = _circ("P1", top_clear=_top("top of cage at underside of cap (1'-0\" below grade)"))
    _, rows, _ = _run([s])
    assert _row(rows, "straight")["cut"] == ""


@pytest.mark.parametrize("text", ["2\" CLEAR", "2\" CLR", "3\" CLR.", "2\" COVER", "2\"", "2 1/2\" CLR", "3\" (TYP)", "3\" TYP."])
def test_a_quoted_clearance_stays_observed(text):
    s = _circ("P1", top_clear=_top(text))
    _, rows, _ = _run([s])
    v = _row(rows, "straight")
    assert v["cut"] and v["withheld"] is None


def test_a_plain_string_clearance_stays_observed():
    _, rows, _ = _run([_circ("P1", top_clear="3\" CLR")])
    assert _row(rows, "straight")["cut"] == "19-6"


# ── overall that includes a stated offset ────────────────────────────────

def _depth(primary_ref, cand_verbatim="16'-0\"", cand_ref="overall depth from finished surface to bottom of pier"):
    return {"verbatim": "15'-0\"", "authority": "DESIGN", "source_ref": primary_ref,
            "candidates": [{"verbatim": cand_verbatim, "authority": "DESIGN", "source_ref": cand_ref}]}


def test_overall_stated_on_the_reading_is_not_a_conflict():
    s = _circ("P1", cage_depth=_depth("Section, base plate to bottom of pier (overall 16'-0\" incl. 1'-0\" recess)"))
    _, rows, review = _run([s])
    assert _row(rows, "straight")["cut"] == "14-6"         # 15'-0" - 3" - 3"
    assert not review


def test_overall_with_incl_abbreviation_on_the_candidate_is_not_a_conflict():
    s = _circ("P1", cage_depth=_depth("Section, base plate to bottom of pier",
                                      cand_ref="overall from finished surface, incl. 1'-0\" recess"))
    _, rows, review = _run([s])
    assert _row(rows, "straight")["cut"] == "14-6" and not review


def test_an_overall_that_does_not_add_up_still_conflicts():
    s = _circ("P1", cage_depth=_depth("Section (overall 17'-0\" incl. 1'-0\" recess)"))
    _, rows, review = _run([s])
    assert rows == [] and review and "CONFLICT" in review[0]["reason"]


def test_two_depths_with_no_stated_relation_still_conflict():
    s = _circ("P1", cage_depth=_depth("Section, base plate to bottom of pier"))
    _, rows, review = _run([s])
    assert rows == [] and review
