"""v0.2.0: bent-bar comparison, shape alias, rule-derived scoring, practical touch."""
from vbench import diff as D, metrics as Mx, normalize as N
from vbench.run import effective_scoring, resolve_rule


def _e(qty, length, shape="Str", legs=None, **kw):
    r = N.norm_row({"size": "#4", "qty": qty, "length": length, "shape": shape, "legs": legs or {}}, "e")
    r.update(kw)
    return r


def _p(qty, cut, shape="Str", legs=None, flag=""):
    return dict(N.norm_row({"size": "#4", "qty": qty, "length_in": cut, "shape": shape, "legs": legs or {}}, "v"),
                review_flag=flag)


def test_bent_bar_compared_on_main_segment_and_hooked_is_U():
    rows = D.diff([_e(4, "12-6", "Hooked", {"a": "0-4", "c": "0-4"})],
                  [_p(4, 156.0, "U", {"a": 4.0, "b": 150.0, "g": 4.0})])
    assert rows[0]["status"] == "ACCEPTED"


def test_pairing_prefers_same_shape_on_length_tie():
    exp = [_e(4, "12-6"), _e(4, "12-6", "Hooked", {"a": "0-4", "c": "0-4"})]
    pred = [_p(4, 150.0, "U", {"b": 150.0}), _p(4, 150.0)]
    pairs, _ = D.pair_rows(exp, pred)
    assert pairs == [(0, 1), (1, 0)]


def test_missing_legs_are_an_incomplete_row_for_practical_touch():
    exp = [_e(4, "12-6", "U", {"a": "0-4", "c": "0-4"}, scoring={"legs": "OBSERVED_ONLY"})]
    pred = [_p(4, 150.0, "U", {"b": 150.0}, flag="leg not supplied")]
    rows = D.diff(exp, pred)
    assert rows[0]["status"] == "OBSERVED_DIFF"            # official metric: gold not settled
    assert Mx.practical(rows, pred, exp)["fabrication_touch_rate_pct"] == 100.0   # estimator still fills the leg


RULES = {"OLD": {"affects": ["qty"], "status": "DEPRECATED", "resolved_by": "NEW"},
         "NEW": {"affects": ["qty"], "status": "FAMILY_CONFIRMED", "family": "att_hooked_pad"},
         "PEND": {"affects": ["qty"], "status": "GOLD_RULE_PENDING"}}


def test_scoring_promoted_only_for_confirmed_rule_in_declared_family():
    row = {"scoring": {"qty": "OBSERVED_ONLY"}, "derivation": {"rules": ["OLD"]}}
    assert effective_scoring(row, RULES, {"att_hooked_pad"})[0]["qty"] == "SCORABLE"
    assert effective_scoring(row, RULES, {"pad_rule_pending"})[0]["qty"] == "OBSERVED_ONLY"
    pend = {"scoring": {"qty": "OBSERVED_ONLY"}, "derivation": {"rules": ["OLD", "PEND"]}}
    assert effective_scoring(pend, RULES, {"att_hooked_pad"})[0]["qty"] == "OBSERVED_ONLY"
    assert resolve_rule("OLD", RULES)[0] == "NEW"


import pytest


@pytest.mark.parametrize("exp,vista,cls", [(53, 52, "NEAR"), (30, 29, "NEAR"), (10, 11, "NEAR"), (53, 51, "MATERIAL_MISS"),
                                           (5, 4, "NEAR"), (4, 3, "MATERIAL_MISS"), (2, 1, "MATERIAL_MISS"),
                                           (10, 8, "MATERIAL_MISS"), (7, 7, "EXACT")])
def test_qty_class(exp, vista, cls):
    q = Mx.qty_class(exp, vista)
    assert (q["practical"], q["delta"]) == (cls, vista - exp)


def test_near_qty_is_minor_touch_but_still_exact_mismatch():
    exp = [_e(53, "24-3")]
    pred = [_p(52, 291.0)]
    rows = D.diff(exp, pred)
    assert rows[0]["fields"]["qty"] == "WRONG_QTY"                      # exact view unchanged
    assert Mx.row_touch(rows[0], pred, exp)[0] == "MINOR_TOUCH"         # practical view
    assert Mx.practical(rows, pred, exp)["fabrication_touch_rate_pct"] == 0.0


def test_missing_family_is_fabrication_touch():
    exp = [_e(4, "12-6"), _e(8, "3-8")]
    pred = [_p(4, 150.0)]
    rows = D.diff(exp, pred)
    assert Mx.practical(rows, pred, exp)["fabrication_touch_rows"] == 1


# ── v0.2.2 PRACTICAL_CORRECT ────────────────────────────────────────────────
@pytest.mark.parametrize("exp,vista,res", [
    (30, 29, "WITHIN_TOLERANCE"), (30, 31, "WITHIN_TOLERANCE"), (53, 51, "WITHIN_TOLERANCE"),
    (4, 3, "OUT_OF_TOLERANCE"), (6, 5, "OUT_OF_TOLERANCE"), (8, 7, "OUT_OF_TOLERANCE"), (6, 4, "OUT_OF_TOLERANCE"),
    (10, 8, "OUT_OF_TOLERANCE"), (20, 17, "OUT_OF_TOLERANCE"), (10, 9, "WITHIN_TOLERANCE"), (7, 7, "EXACT")])
def test_practical_qty_tolerance(exp, vista, res):
    q = Mx.practical_qty(exp, vista)
    assert q["practical"] == res
    assert q["exact"] == ("PASS" if exp == vista else "FAIL")


def _one(exp_row, pred_row, gaps=None):
    rows = D.diff([exp_row], [pred_row])
    return Mx.row_correctness(rows[0], [pred_row], [exp_row], gaps)


def test_quantity_is_the_only_tolerant_field():
    ok = _one(_e(30, "20-4"), _p(29, 244.0))
    assert (ok["practical_row"], ok["exact_row"], ok["diagnostic"]) == ("PASS", "FAIL", "NONE")
    bad_size = _one(_e(30, "20-4"), dict(_p(30, 244.0), size="#5"))
    assert bad_size["practical_row"] == "FAIL"                      # different size -> never paired as correct
    short = _one(_e(30, "20-4"), _p(30, 243.25))
    assert short["practical_row"] == "FAIL" and short["diagnostic"] == "ROW_CORRECTION"   # 3/4" short is wrong
    wrong_shape = _one(_e(30, "20-4", "U", {"a": "1-0", "c": "1-0"}), _p(30, 244.0))
    assert wrong_shape["practical_row"] == "FAIL"


def test_wrong_hook_leg_is_row_correction():
    r = _one(_e(7, "8-0", "U", {"a": "1-0", "c": "1-0"}), _p(7, 116.0, "U", {"a": 10.0, "b": 96.0, "g": 10.0}))
    assert (r["practical_row"], r["diagnostic"]) == ("FAIL", "ROW_CORRECTION")


def test_missing_object_never_passes_through_tolerance():
    exp = [_e(4, "12-6"), _e(77, "0-5", "Standee")]
    pred = [_p(4, 150.0)]
    rows = D.diff(exp, pred)
    miss = [Mx.row_correctness(d, pred, exp) for d in rows if d["status"] == "MISSING"][0]
    assert (miss["practical_row"], miss["diagnostic"]) == ("FAIL", "MISSING_REINFORCEMENT")


def test_placeholder_for_unrepresented_object_is_missing_reinforcement():
    r = _one(_e(4, "8-0", "L", {"a": "2-0"}), _p(4, 96.0), gaps=[{"rows": [0], "gap": "L corner bars"}])
    assert r["diagnostic"] == "MISSING_REINFORCEMENT"
    rel = _one(_e(4, "2-2", "L", {"a": "0-8"}), _p(4, 22.0), gaps=[{"rows": [0], "kind": "relationship"}])
    assert rel["diagnostic"] == "ROW_CORRECTION"


def test_extra_row_is_unsupported():
    exp, pred = [_e(4, "12-6")], [_p(4, 150.0), _p(2, 21.0)]
    rows = D.diff(exp, pred)
    ex = [Mx.row_correctness(d, pred, exp) for d in rows if d["status"] == "EXTRA"][0]
    assert ex["diagnostic"] == "UNSUPPORTED_REINFORCEMENT"
