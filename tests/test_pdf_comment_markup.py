"""PDF comments reach the cage contract as MARKUP evidence, never as a cut.

UCSB pole base ("LIGHT STANDARD FDN. DET. B"): the callout prints "4-NO.6 BARS 66\\" LONG",
a sticky note on it says "Please make the Bars 48\\" long and NOT 66\\" long." and the pier
is 60" deep. The cage rows carry the engine length, so the existing row flag
(flag_rows_named_by_comments) never met them, and a refused cage has no rows at all.
"""
from __future__ import annotations

from src.cage_engine import UNRESOLVED, _compare_printed_vert_length
from src.engine_review import extracted_values
from src.page_cage_pass import markup_notes
from src.pdf_comments import describe, markup_bar_length

NOTE = {"page_number": 1, "text": 'Please make the Bars 48" long and NOT 66" long. Carlos Zavala',
        "author": "zavalac", "date": "D:20220816112907-07'00'"}
CONDUIT = {"page_number": 1, "text": '1 - 1" CONDUIT FOR POWER TO GROUND BOX', "author": "ParkerS",
           "date": "D:20160510091843-07'00'"}
VERB = '4-NO.6 BARS 66" LONG AT QUARTER POINTS'


def test_a_comment_that_rejects_the_printed_length_names_the_replacement():
    m = markup_bar_length([CONDUIT, NOTE], 66.0)
    assert m["value_in"] == 48.0 and m["author"] == "zavalac"
    assert markup_bar_length([{"text": "make bars 4'-0\" not 5'-6\""}], 66.0)["value_in"] == 48.0
    assert describe(NOTE) == ('PDF comment by zavalac (2022-08-16): '
                              '"Please make the Bars 48" long and NOT 66" long. Carlos Zavala"')


def test_vague_or_conflicting_comments_replace_nothing():
    assert markup_bar_length([{"text": 'bars should be 48" long'}], 66.0) == {}      # rejects nothing
    assert markup_bar_length([{"text": '48" not 60"'}], 66.0) == {}                   # rejects another value
    assert markup_bar_length([{"text": '48" not 66"'}, {"text": '50" not 66"'}], 66.0) == {}
    assert markup_bar_length([CONDUIT], 66.0) == {}


def _compare(printed, depth_ft=5.0, markup=None, verbatim=VERB):
    inputs = {"cage_depth_ft": depth_ft, "top_clear_in": 3.0, "bot_clear_in": 3.0}
    prov, assumptions = {}, []
    _compare_printed_vert_length(printed, verbatim, inputs, prov, assumptions, markup=markup)
    return prov.get("vert_length_in") or {}, " ".join(a["why"] for a in assumptions)


def test_the_comment_and_the_overlong_bar_are_said_and_the_cut_stays_withheld():
    pv, why = _compare(66.0, markup={"value": 48.0, "evidence": describe(NOTE)})
    assert pv["class"] == UNRESOLVED and pv["value"] == 54.0          # engine length shown, not 48"
    assert pv["markup_in"] == 48.0
    assert 'a straight 66" bar is longer than the 60" of concrete' in why
    assert "PDF comment by zavalac (2022-08-16)" in why and "not applied" in why


def test_a_comment_keeps_an_agreeing_printed_length_unverified():
    pv, why = _compare(54.0, markup={"value": 48.0, "evidence": describe(NOTE)})
    assert pv["class"] == UNRESOLVED and "markup, not design" in why
    pv, _ = _compare(54.0)
    assert pv["class"] != UNRESOLVED                                   # unchanged without a comment


def test_a_hooked_printed_length_is_not_called_overlong():
    _, why = _compare(66.0, verbatim='4-NO.6 BARS 66" LONG W/ 90° HOOK')
    assert "longer than the" not in why


def test_comments_ride_on_the_cage_and_show_on_a_refused_cage():
    notes = markup_notes([NOTE, CONDUIT, {"page_number": 1, "text": ""}])
    assert [n["authority"] for n in notes] == ["MARKUP", "MARKUP"]
    item = {"cage_params": {"hole_diameter": {"verbatim": "ddedit", "authority": "UNKNOWN"},
                            "_markup_notes": notes}}
    vals = {v["field"]: v for v in extracted_values(item)}
    assert vals["pdf_comment[0]"]["verbatim"].startswith("PDF comment by zavalac")
    assert vals["pdf_comment[0]"]["authority"] == "MARKUP"
