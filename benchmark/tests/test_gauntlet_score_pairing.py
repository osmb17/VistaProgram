"""Gauntlet pairing must use the same notion of "length" as compare().

G03 (School Canyon SWBD) has two gold families that differ ONLY in length and
count: 12 x #5 U, B 9'-6", legs 1'-4" and 20 x #5 U, B 5'-6", legs 1'-4". The
gold prints the B segment as "length"; the barlist carries the cut length.
Pairing on cut length crossed the families, so two correct rows were each
scored against the other family's gold.
"""
from gauntlet.score import _gold_vals, compare, pair

LEGS = {"A": "1'-4\"", "C": "1'-4\""}
GOLDS = [_gold_vals({"mark": "", "size": "#5", "qty": 12, "spacing": 12.0, "shape": "U",
                     "length": "9'-6\"", "legs": LEGS}),
         _gold_vals({"mark": "", "size": "#5", "qty": 20, "spacing": 12.0, "shape": "U",
                     "length": "5'-6\"", "legs": LEGS})]


def _row(qty, b, cut):
    return {"mark": "", "size": "#5", "qty": qty, "spacing": 12.0, "mat": None, "direction": None,
            "shape": "u", "legs": {"A": 16.0, "B": b, "G": 16.0}, "length": cut, "text": ""}


# What G03 produced end to end on 2026-11-01, in barlist order.
CORRECT = [_row(12, 114.0, 143.0), _row(20, 66.0, 95.0)]


def test_families_differing_only_in_length_pair_to_their_own_rows():
    assert pair(GOLDS, CORRECT) == {0: 0, 1: 1}
    assert pair(GOLDS, list(reversed(CORRECT))) == {0: 1, 1: 0}   # order-independent


def test_correct_rows_score_correct():
    for g, p in zip(GOLDS, CORRECT):
        v = compare(g, p)
        assert (v["size"], v["qty"], v["shape"], v["legs"], v["length"]) == ("MATCH",) * 5


def test_a_genuinely_wrong_row_still_fails():
    """Not a loosening: a wrong B segment or count is still WRONG once paired."""
    bad = [_row(12, 120.0, 149.0), _row(19, 66.0, 95.0)]
    p = pair(GOLDS, bad)
    v0, v1 = compare(GOLDS[0], bad[p[0]]), compare(GOLDS[1], bad[p[1]])
    assert v0["length"] == "WRONG" and v1["qty"] == "WRONG"
