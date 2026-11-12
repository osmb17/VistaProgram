"""One printed cage callout solved as two cages under two names is never cut-ready.

Found 2026-11-12 (offline replay, GPT-5.1 UCSB pole base r3): a whole-page schema read was
attached to a structure the model had named "Electrical Power Ground Box". Its bar groups
quote the pole cage's own printed callouts ("NO.6 BARS 4 PLACES", "(3) #3 REBAR TIES WITHIN
TOP 5\\" OF CONCRETE ..."), so it solved as a second cage beside "Detail B" and released
"4 #6 straight 3-6" with defaulted clearances, while Detail B, which also read the printed
"6'-6\\" LONG", withheld the same bars. Which name owns the callouts cannot be decided
from the bar reads; identity comes from an explicit detail identifier (as in
``associate_cage_views`` rule 1b): the unidentified twin is refused (facts kept, no rows, no
family listed twice) and every row of the identified cage is withheld (``cage_read_twice``).
With no identity basis both keep their rows, all withheld.

Inputs below are synthetic.
"""
from types import SimpleNamespace

from src import fabrication_gate as FG
from src.page_cage_pass import CAGE_READ_TWICE_TOKEN, flag_cage_read_twice, resolve_cage_read_twice

VERT = "8-#5 VERT EQ SPACED"
TIE = "#3 TIES @ 12\" O.C. TYPICAL"


def _cage(ref, verts, rings):
    return {"structure_ref": ref, "structure_label": ref, "parametric_plan": "CAGE_DRILLED_PIER",
            "cage_params": {"vertical_bars": [{"bar_size": "#5", "verbatim": v, "evidence_view": "SECTION"}
                                              for v in verts],
                            "rings": [{"bar_size": "#3", "verbatim": r, "evidence_view": "SECTION"} for r in rings]}}


def _rec(ref, cut="9-6", reason=""):
    return SimpleNamespace(structure_ref=ref, structure_label=ref, cut_length_final=cut,
                           needs_review=False, needs_review_reason=reason)


def test_token_is_in_the_one_restriction_list():
    assert CAGE_READ_TWICE_TOKEN in FG.RESTRICTION_TOKENS


def _run(solved, recs):
    pairs, refused = resolve_cage_read_twice(solved)
    flag_cage_read_twice(pairs, recs)
    return pairs, refused


def test_unidentified_twin_is_refused_and_the_detail_is_withheld():
    solved = [_cage("Detail B", [VERT], [TIE]), _cage("Electrical Power Ground Box", [VERT], [])]
    recs = [_rec("Detail B"), _rec("Detail B", reason="ring_lap_unconfirmed: x")]
    pairs, refused = _run(solved, recs)
    assert pairs == [("Detail B", "Electrical Power Ground Box")]
    assert list(refused) == ["Electrical Power Ground Box"] and "Detail B" in refused["Electrical Power Ground Box"]
    for r in recs:
        assert CAGE_READ_TWICE_TOKEN in r.needs_review_reason and r.needs_review
        assert FG.restriction(r.needs_review_reason)
        assert "Electrical Power Ground Box" in r.needs_review_reason
    assert recs[1].needs_review_reason.startswith("ring_lap_unconfirmed: x")


def test_no_identity_basis_keeps_both_and_withholds_both():
    solved = [_cage("Pier elevation and section", [VERT], [TIE]), _cage("Electrical Power Ground Box", [VERT], [])]
    recs = [_rec("Pier elevation and section"), _rec("Electrical Power Ground Box")]
    pairs, refused = _run(solved, recs)
    assert pairs and refused == {}
    assert all(CAGE_READ_TWICE_TOKEN in r.needs_review_reason for r in recs)


def test_two_cages_with_different_callouts_are_untouched():
    solved = [_cage("P1", [VERT], [TIE]), _cage("P2", ["12-#6 VERT EQ SPACED"], ["#4 HOOPS @ 6\" O.C."])]
    recs = [_rec("P1"), _rec("P2")]
    assert _run(solved, recs) == ([], {})
    assert all(r.needs_review_reason == "" for r in recs)


def test_short_generic_text_is_not_an_identity():
    solved = [_cage("P1", ["#5 VERT"], []), _cage("P2", ["#5 VERT"], [])]
    assert _run(solved, [_rec("P1"), _rec("P2")]) == ([], {})


def test_single_cage_is_untouched():
    recs = [_rec("Detail B")]
    assert _run([_cage("Detail B", [VERT], [TIE])], recs) == ([], {})
    assert recs[0].needs_review_reason == ""
