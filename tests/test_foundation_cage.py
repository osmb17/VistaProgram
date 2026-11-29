"""Pile length into the cage depth, cage count onto the payload (synthetic inputs only)."""
from __future__ import annotations

import copy
import json

from src import foundation_read as fr
from src.export import export_classic_barlist
from tests.test_cage_dimension_referent import _circ, _run
from tests.test_foundation_read import _support, _v


def _pile(cage_depth=None, count=8, how="pile_symbols_counted_on_plan", length=None, cutoff=None, tip=None):
    s = _circ("P1")
    cp = s["cage_params"]
    cp["hole_diameter"] = {"verbatim": '2\'-0"', "authority": "DESIGN"}
    if cage_depth is None:
        cp.pop("cage_depth")
    else:
        cp["cage_depth"] = {"verbatim": cage_depth, "authority": "DESIGN"}
    sup = fr.classify_support(_support(
        location="PIER 1", pile_type='24" CIDH',
        pile_count={"value": count, "verbatim": f"{count} symbols", "how": how},
        pile_length_ft=_v(length, f"CIDH 24\"X{length}'") if length else None,
        cutoff_elev_ft=_v(cutoff, f"+{cutoff}") if cutoff else None,
        specified_tip_elev_ft=_v(tip, f"+{tip}") if tip else None))
    return fr.attach_foundation([s], [sup])[0]


def _verts(rows):
    return next(r for r in rows if r["shape"] == "straight")


def _contract(struct):
    """inputs / provenance as the engine rows carry them (classic_engine_row)."""
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [copy.deepcopy(struct)]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(ex), "t", 1)
    return next(r.classic_engine_row for r in recs if r.classic_engine_row)


def test_derived_length_fills_missing_depth_and_holds_the_verticals():
    s = _pile(cutoff=50.0, tip=20.0)
    _, rows, _ = _run([s])
    v = _verts(rows)
    assert v["cut"] == "" and v["withheld"] == "unverified_dimension"
    prov = _contract(s)["provenance"]["cage_depth_ft"]
    assert prov["class"] == "UNRESOLVED"
    assert "cut-off" in prov["evidence"] and "tip" in prov["evidence"] and "30'-0\"" in prov["evidence"]


def test_printed_pile_length_still_holds_the_verticals():
    """A pile length is not the cage length (the cage may run into the cap)."""
    s = _pile(length=30)
    _, rows, _ = _run([s])
    assert _verts(rows)["withheld"] == "unverified_dimension"
    ev = _contract(s)["provenance"]["cage_depth_ft"]["evidence"]
    assert "printed pile length" in ev


def test_no_pile_length_keeps_the_refusal():
    _, rows, review = _run([_pile(tip=20.0)])
    assert rows == [] and review


def test_printed_depth_that_differs_is_a_conflict():
    s = _pile(cage_depth="20'-0\"", cutoff=50.0, tip=20.0)
    _, rows, _ = _run([s])
    assert _verts(rows)["withheld"] == "unverified_dimension"
    ev = _contract(s)["provenance"]["cage_depth_ft"]["evidence"]
    assert "20'-0\"" in ev and "30'-0\"" in ev


def test_printed_depth_that_equals_the_pile_length_is_held():
    """A cage depth can be the pile length copied from the pile table's pile type, while the
    cage itself runs past it into the cap. Agreeing with the pile length is not
    evidence of the cage length."""
    s = _pile(cage_depth="30'-0\"", cutoff=50.0, tip=20.0)
    _, rows, _ = _run([s])
    assert _verts(rows)["withheld"] == "unverified_dimension"
    pv = _contract(s)["provenance"]["cage_depth_ft"]
    assert pv["class"] == "UNRESOLVED" and pv["source"] == "foundation_read" and "equals the pile length" in pv["evidence"]


def test_without_a_pile_length_a_printed_depth_stays_cut_ready():
    _, rows, _ = _run([_pile(cage_depth="30'-0\"", tip=20.0)])
    v = _verts(rows)
    assert v["withheld"] is None and v["cut"]


def test_extension_on_the_depth_reading_is_added_and_held():
    s = _pile(cage_depth="4'-0\" REBAR EXTENSION", cutoff=50.0, tip=22.0)
    _, rows, _ = _run([s])
    assert _contract(s)["inputs"]["cage_depth_ft"] == 32.0
    prov = _contract(s)["provenance"]["cage_depth_ft"]
    assert prov["class"] == "UNRESOLVED" and "extension" in prov["evidence"]
    assert _verts(rows)["withheld"] == "unverified_dimension"


def test_count_rides_the_payload_and_rows_are_unchanged(tmp_path):
    with_f = _pile(cage_depth="30'-0\"", tip=20.0)
    without = copy.deepcopy(with_f)
    without.pop("foundation")
    _, rows_f, _ = _run([with_f])
    _, rows_n, _ = _run([without])
    assert [(r["shape"], r["qty"], r["cut"]) for r in rows_f] == [(r["shape"], r["qty"], r["cut"]) for r in rows_n]


def test_classic_payload_carries_cage_count(tmp_path):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [_pile(cage_depth="30'-0\"", tip=20.0)]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(ex), "t", 1)
    path = export_classic_barlist(recs, tmp_path)
    s = json.loads(path.read_text())["structures"][0]
    assert s["cage_count"]["value"] == 8 and s["cage_count"]["class"] == "INFERRED"
    assert s["cage_count"]["supports"] == ["PIER 1"]


def test_classic_payload_without_foundation_has_no_cage_count(tmp_path):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [_circ("P1")]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(ex), "t", 1)
    s = json.loads(export_classic_barlist(recs, tmp_path).read_text())["structures"][0]
    assert "cage_count" not in s



def test_an_unresolved_depth_from_the_read_is_kept_not_replaced():
    s = _pile(cage_depth="20'-0\" + 2'-0\"", cutoff=50.0, tip=20.0)
    _, rows, _ = _run([s])
    pv = _contract(s)["provenance"]["cage_depth_ft"]
    assert pv["class"] == "UNRESOLVED" and pv.get("source") is None and pv["value"] == 22.0
    assert "pile" in pv["evidence"] and "20'-0" in pv["evidence"]
    assert _verts(rows)["withheld"] == "unverified_dimension"


def test_an_extension_only_depth_without_a_pile_length_is_held_but_not_offered():
    s = _pile(cage_depth="4'-0\" REBAR EXTENSION", tip=20.0)
    _, rows, _ = _run([s])
    pv = _contract(s)["provenance"]["cage_depth_ft"]
    assert pv["class"] == "UNRESOLVED" and pv.get("source") is None
    assert _verts(rows)["withheld"] == "unverified_dimension"


def test_a_failing_pile_step_leaves_the_cage_as_today(monkeypatch):
    from src import foundation_read
    s = _pile(cage_depth="30'-0\"", tip=20.0)
    plain = copy.deepcopy(s); plain.pop("foundation")
    monkeypatch.setattr(foundation_read, "apply_to_cage_dims", lambda *a: (_ for _ in ()).throw(TypeError("x")))
    _, rows, _ = _run([s])
    _, rows_plain, _ = _run([plain])
    assert rows and rows == rows_plain
