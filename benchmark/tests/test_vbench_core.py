from vbench import diff as D, normalize as N


def _r(size, qty, length, mark=""):
    return N.norm_row({"size": size, "qty": qty, "length": length, "mark": mark, "shape": "Str"}, "t")


def test_parse_len_forms():
    assert N.parse_len("20-4") == 244
    assert N.parse_len("31'-7 1/2\"") == 379.5
    assert N.parse_len(373.5) == 373.5


def test_rounding_is_reported_not_hidden():
    rows = D.diff([_r("#4", 14, "31-2")], [_r("#4", 14, 373.5)])
    assert rows[0]["fields"]["length"] == "LENGTH_ROUNDING"
    assert rows[0]["status"] == "MINOR"


def test_qty_mismatch_is_critical():
    rows = D.diff([_r("#4", 22, "20-4")], [_r("#4", 21, 244)])
    assert rows[0]["status"] == "FABRICATION_CRITICAL"


def test_missing_and_extra():
    rows = D.diff([_r("#5", 3, "9-8")], [_r("#4", 3, "9-8")])
    assert {r["status"] for r in rows} == {"MISSING", "EXTRA"}
