"""G inlets route to the Classic G Inlet calculator from a small input card (synthetic inputs).

Card: G1 / G3 / G5 need the type and H; their wall thickness is the 6" standard.
G4 / G6 are not routed yet: the barlist path does not carry their engine cut lengths exactly.
G4 keeps its existing alias until the G2 comparison report is reviewed.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.parametric_dispatcher import _normalize_plan_code, apply_parametric_solvers
from src.parametric_plans import match_standard_plan, solve_by_code

FIX = json.loads((Path(__file__).parent / "fixtures" / "g_inlet_parity.json").read_text())


def _solve(**dims):
    return solve_by_code("VISTA_G_INLET", dims)


def _struct(code, label="Drainage inlet", **params):
    return {"structure_label": label, "structure_ref": "DI-1", "element_type": "inlet", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [], "caltrans_params": {"plan_code": code, **params}}


def test_g1_with_type_and_height_gives_the_classic_rows():
    res = _solve(inlet_type="G1", H_ft=4.5)
    want = FIX["final_rows"]["G1|4.5|Type 24|1"]
    assert res is not None and len(res.bar_rows) == len(want)
    assert [(r["bar_size"], int(r["quantity"])) for r in res.bar_rows] == [(w["size"], w["qty"]) for w in want]
    assert all(r["bar_type"] == "fixed_qty" for r in res.bar_rows)
    # barlist.csv has no D column: a Classic type 17 bar is carried in A / B / G letters,
    # and the row remembers that Classic prints it as 17.
    assert {r.get("classic_bend_type") for r in res.bar_rows} >= {"17"}
    assert "17" not in {str(r.get("bend_chart_type") or "") for r in res.bar_rows}


@pytest.mark.parametrize("code", ["G1", "G3", "G5", "G6", "G_INLET"])
def test_plan_codes_normalize_to_the_g_inlet_solver(code):
    assert _normalize_plan_code(code) == "VISTA_G_INLET"


def test_g4_and_g2_keep_their_existing_route():
    assert _normalize_plan_code("G4") == "G2_INLET" and _normalize_plan_code("G2") == "G2_INLET"


def test_the_plan_code_supplies_the_inlet_type():
    ex = apply_parametric_solvers({"structures": [_struct("G3", H_ft=6.0)]}, None)
    s = ex["structures"][0]
    assert s.get("parametric_plan") == "VISTA_G_INLET" and not s.get("engine_refusal")
    assert len(s["rebar_callouts"]) == len(FIX["final_rows"]["G3|6.0|Type 18|1"])


def test_missing_height_solves_nothing():
    assert _solve(inlet_type="G1") is None
    ex = apply_parametric_solvers({"structures": [_struct("G1")]}, None)
    assert ex["structures"][0]["rebar_callouts"] == []


@pytest.mark.parametrize("bad", ["G7", "G2", "GT1", "", None])
def test_an_unknown_type_solves_nothing(bad):
    assert _solve(inlet_type=bad, H_ft=4.5) is None


@pytest.mark.parametrize("inlet_type", ["G4", "G6"])
def test_g4_and_g6_are_not_routed_yet(inlet_type):
    """Their L-bars come out 3/4" from the engine on the barlist path; no rows beats a cut that differs."""
    assert _solve(inlet_type=inlet_type, H_ft=6.0, T_in=9.0, L1_ft=4.0, grate_type="Type 24") is None


def test_g1_uses_the_standard_wall_when_not_given_and_the_given_one_when_printed():
    std, thick = _solve(inlet_type="G1", H_ft=4.5), _solve(inlet_type="G1", H_ft=4.5, T_in=8.0)
    assert std is not None and thick is not None and std.bar_rows != thick.bar_rows


def test_a_count_in_the_params_does_not_multiply_the_rows():
    one, three = _solve(inlet_type="G1", H_ft=4.5), _solve(inlet_type="G1", H_ft=4.5, num_structures=3)
    assert [r["quantity"] for r in one.bar_rows] == [r["quantity"] for r in three.bar_rows]


@pytest.mark.parametrize("label", ["Type G1 Inlet", "G2 Inlet", "GT1 Inlet", "Drainage inlet"])
def test_a_label_alone_never_fires_the_g_inlet_solver(label):
    res = match_standard_plan(label, {"H_ft": 4.5})
    assert res is None or res.plan_code != "VISTA_G_INLET"


# ── end to end: the barlist row equals the engine row ────────────────────

class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


def _inches(s):
    import re
    m = re.fullmatch(r"(\d+)-(\d+(?:\.\d+)?)", str(s or ""))
    return int(m.group(1)) * 12 + float(m.group(2)) if m else None


def _engine(**over):
    from vistadetail.engine.classic_parity import generate_barlist_classic
    from vistadetail.engine.templates.g_inlet import TEMPLATE
    raw = {f.name: f.default for f in TEMPLATE.inputs}
    raw.update(num_structures=1, **over)
    return generate_barlist_classic(TEMPLATE, raw, _Log())


def _records(code, **params):
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [_struct(code, **params)]}, None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(ex), "t", 1)]


@pytest.mark.parametrize("code", ["G1", "G3", "G5"])
@pytest.mark.parametrize("h", [3.0, 4.5, 6.0, 8.0, 10.5])
def test_barlist_rows_carry_the_engine_quantity_and_cut(code, h):
    recs, eng = _records(code, H_ft=h), _engine(inlet_type=code, y_dim_ft=h)
    assert len(recs) == len(eng) > 0
    for r, e in zip(recs, eng):
        cut = _inches(r.get("cut_length_final") or r.get("cut_length"))
        assert int(r["quantity"]) == e.qty and r["bar_size"] == e.size
        assert cut is not None and abs(cut - e.length_in) <= 0.25, (e.mark, cut, e.length_in)


def test_a_structure_read_with_only_a_height_keeps_its_engine_rows():
    assert len(_records("G1", H_ft=4.5)) == 7


def test_a_non_engine_counted_row_without_plan_dims_is_still_skipped():
    from src.rebar_calculator import generate_full_barlist
    s = {"structure_label": "Slab", "structure_ref": "S1", "element_type": "slab", "page_number": 1, "dimensions": {},
         "rebar_callouts": [{"bar_size": "#4", "quantity": 4, "bar_type": "fixed_qty", "dim_b": "3-0", "location": "mat"}]}
    assert generate_full_barlist({"structures": [s]}) == []
