"""0.2.3 standee comparator: engine Type 27 'S' rows vs estimator 'Standee' rows."""
from vbench import diff as D
from vbench.normalize import norm_row

EXP = norm_row({"mark": "402", "size": "#4", "qty": 77, "length": "0-5", "shape": "Standee",
                "legs": {"a": "0-9", "c": "0-9", "d": "1-6", "e": "1-6"}}, "expected")


def _pred(top=5.0, leg=9.0, foot=18.0, qty=77, shape="S"):
    return {"origin": "vista", "mark": "ST", "size": "#4", "qty": qty, "length_in": 2 * foot + 2 * leg + top - 4,
            "shape": shape, "legs": {"b": foot, "c": leg, "d": top, "e": leg, "f": foot}}


def test_shape_keys_meet():
    assert D._shape_key("S") == D._shape_key("Standee") == "standee"


def test_supplied_standee_matches_every_field():
    f = D.compare(EXP, _pred())
    assert {k: f[k] for k in ("size", "qty", "length", "shape", "legs")} == \
        {"size": "MATCH", "qty": "MATCH", "length": "MATCH", "shape": "MATCH", "legs": "MATCH"}


def test_wrong_height_is_wrong_legs_not_a_length_match():
    assert D.compare(EXP, _pred(leg=8.5))["legs"] == "WRONG_LEGS"


def test_wrong_top_is_wrong_length():
    assert D.compare(EXP, _pred(top=6))["length"] == "WRONG_LENGTH"


def test_standee_pairs_on_its_top_among_same_size_mats():
    mat = {"origin": "vista", "mark": "400", "size": "#4", "qty": 51, "length_in": 291.0, "shape": "Str", "legs": {}}
    pairs, extras = D.pair_rows([EXP], [mat, _pred()])
    assert pairs == [(0, 1)] and extras == [0]


def test_non_standee_rows_unaffected():
    e = norm_row({"size": "#4", "qty": 4, "length": "8-0", "shape": "L", "legs": {"a": "2-0"}}, "expected")
    p = {"origin": "vista", "mark": "", "size": "#4", "qty": 4, "length_in": 96.0, "shape": "Str", "legs": {}}
    f = D.compare(e, p)
    assert f["shape"] == "WRONG_SHAPE" and f["legs"] == "WRONG_LEGS"
