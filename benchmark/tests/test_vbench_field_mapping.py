"""0.2.4 field mapping: bent verticals on the leg, closed ties on their sides (+ ears)."""
from vbench import diff as D
from vbench.normalize import norm_row


def test_l_vertical_compared_on_leg_not_cut():
    """AGHS verts: estimator prints 2-2 on the vertical leg and 0-8 on the hook. A Vista
    cut of 29" (22 + 8 - 1) must be judged on its 22" leg, never cut-vs-leg."""
    e = norm_row({"size": "#4", "qty": 4, "length": "2-2", "shape": "L", "legs": {"a": "0-8"}}, "e")
    short = {"size": "#4", "qty": 4, "length_in": 29.0, "shape": "L", "legs": {"a": 8.0, "b": 22.0}}
    right = {"size": "#4", "qty": 4, "length_in": 33.0, "shape": "L", "legs": {"a": 8.0, "b": 26.0}}
    assert D.compare(e, short)["length"] == "WRONG_LENGTH"
    f = D.compare(e, right)
    assert (f["length"], f["legs"]) == ("MATCH", "MATCH")      # 33" cut is not compared to 26"


TIE = norm_row({"size": "#3", "qty": 3, "length": "0-6", "shape": "Rect",
                "legs": {"a": "0-6", "b": "0-6", "c": "0-6", "d": "0-6"}}, "e")


def _tie(a, b, ear=0.0):
    return {"size": "#3", "qty": 3, "length_in": 2 * (a + b) + 2 * ear, "shape": "Rect", "legs": {"a": a, "b": b}}


def test_plain_6x6_tie_matches_the_sketch():
    f = D.compare(TIE, _tie(6.0, 6.0))
    assert (f["legs"], f["length"]) == ("MATCH", "NOT_COMPARABLE")


def test_eared_tie_never_matches_a_plain_sketch():
    assert D.compare(TIE, _tie(6.0, 6.0, ear=4.0))["legs"] == "WRONG_LEGS"


def test_wrong_side_is_wrong_legs():
    assert D.compare(TIE, _tie(4.0, 4.0))["legs"] == "WRONG_LEGS"


def test_supplied_cut_length_is_compared():
    e = dict(TIE, cut_length="2-0")
    assert D.compare(e, _tie(6.0, 6.0))["length"] == "MATCH"
    assert D.compare(e, _tie(6.0, 6.0, ear=4.0))["length"] == "WRONG_LENGTH"
