"""G inlets route to the Classic G Inlet calculator from a small input card (synthetic inputs).

Card: G1 / G3 / G5 need the type and H; their wall thickness is the 6" standard. G4 / G6 also need
wall thickness, box length and grate type: their standards differ, so nothing is assumed.
Rows are Classic's own rows: length, bend type and legs (B, C, D for type 17) verbatim.
The plan code G4 keeps its existing alias until the G2 comparison report is reviewed.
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


def _struct(code, label="Drainage inlet", from_read=True, **params):
    s = {"structure_label": label, "structure_ref": "DI-1", "element_type": "inlet", "page_number": 1,
         "dimensions": {}, "rebar_callouts": [], "caltrans_params": {"plan_code": code, **params}}
    if from_read:                       # the marker only src/inlet_read.inlet_structures sets
        s["inlet_read"] = {"marks": ["DI-1"], "height": {"class": params.get("h_trust")}}
    return s


def test_g1_with_type_and_height_gives_the_classic_rows():
    res = _solve(inlet_type="G1", H_ft=4.5)
    want = FIX["final_rows"]["G1|4.5|Type 24|1"]
    assert res is not None and len(res.bar_rows) == len(want)
    assert [(r["bar_size"], int(r["quantity"])) for r in res.bar_rows] == [(w["size"], w["qty"]) for w in want]
    assert all(r["bar_type"] == "fixed_qty" for r in res.bar_rows)
    # The rows are Classic's own rows (same path as the cage engines), bend type 17 included.
    assert all(isinstance(r.get("classic_engine_row"), dict) for r in res.bar_rows)
    assert [r["classic_engine_row"]["row"]["bend_type"] for r in res.bar_rows] == [w["bend_type"] for w in want]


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
def test_g4_and_g6_need_wall_thickness_box_length_and_grate(inlet_type):
    assert _solve(inlet_type=inlet_type, H_ft=6.0) is None
    assert _solve(inlet_type=inlet_type, H_ft=6.0, T_in=9.0, L1_ft=4.0) is None
    assert _solve(inlet_type=inlet_type, H_ft=6.0, T_in=9.0, L1_ft=4.0, grate_type="Type 24") is not None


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


def _same(text, inches):
    return (inches is None and not text) or (inches is not None and _inches(text) is not None and abs(_inches(text) - inches) < 0.13)


def _check(recs, eng):
    assert len(recs) == len(eng) > 0
    for r, e in zip(recs, eng):
        assert int(r["quantity"]) == e.qty and r["bar_size"] == e.size and r["bar_mark"] == e.mark
        # The height is not yet verified against a quoted drawing value (the inlet read is the
        # next phase), so the engine length is a labelled estimate and no cut is released.
        assert not r.get("cut_length_final") and not r.get("cut_length")
        assert _same(r.get("estimated_cut_length"), e.length_in), (e.mark, r.get("estimated_cut_length"), e.length_in)
        assert "unverified_dimension" in (r.get("needs_review_reason") or "")
        assert (r.get("bend_chart_type") or "") == (e.bend_type or "")
        if e.shape != "Str":
            for leg in "abcdg":
                assert _same(r.get(f"dim_{leg}"), getattr(e, f"leg_{leg}_in")), (e.mark, leg)


@pytest.mark.parametrize("code", ["G1", "G3", "G5"])
@pytest.mark.parametrize("h", [3.0, 4.5, 6.0, 8.0, 10.5])
def test_barlist_rows_are_the_engine_rows(code, h):
    _check(_records(code, H_ft=h), _engine(inlet_type=code, y_dim_ft=h))


@pytest.mark.parametrize("inlet_type", ["G4", "G6"])
@pytest.mark.parametrize("grate", ["Type 24", "Type 18"])
def test_g4_and_g6_barlist_rows_are_the_engine_rows(inlet_type, grate):
    recs = _records("G_INLET", inlet_type=inlet_type, H_ft=6.0, T_in=9.0, L1_ft=4.0, grate_type=grate)
    _check(recs, _engine(inlet_type=inlet_type, y_dim_ft=6.0, wall_thick_in=9.0, x_dim_ft=4.0, grate_type=grate))


def test_a_type_17_u_bar_prints_b_c_d_and_no_a_or_g():
    u = next(r for r in _records("G1", H_ft=4.5) if r["bar_mark"] == "400")
    assert (u["bend_chart_type"], u["dim_a"], u["dim_g"]) == ("17", None, None)
    assert (u["dim_b"], u["dim_c"], u["dim_d"]) == ("1-0", "2-6", "1-0")


def test_barlist_csv_has_a_dim_d_column_next_to_dim_c(tmp_path):
    import csv
    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_bar_takeoff
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [_struct("G1", H_ft=4.5)]}, None)
    export_bar_takeoff(convert_barlist_to_records(generate_full_barlist(ex), "t", 1), tmp_path)
    rows = list(csv.DictReader(open(tmp_path / "barlist.csv")))
    cols = list(rows[0])
    assert cols[cols.index("DimC") + 1] == "DimD"
    u = next(r for r in rows if r["BarMark"] == "400")
    assert (u["BendChartType"], u["DimB"], u["DimC"], u["DimD"], u["DimA"], u["DimG"]) == ("17", "1-0", "2-6", "1-0", "", "")
    assert u["CutLengthFinal"] == "" and u["EstimatedCutLength"] == "4-4"
    assert "unverified_dimension" in u["NeedsReviewReason"] and "inlet height" in u["NeedsReviewReason"]


def test_inlet_rows_are_restricted_by_the_fabrication_gate():
    from src.fabrication_gate import restriction
    for r in _records("G1", H_ft=4.5):
        assert restriction(r.get("needs_review_reason") or "")


def test_a_structure_read_with_only_a_height_keeps_its_engine_rows():
    assert len(_records("G1", H_ft=4.5)) == 7


def test_a_non_engine_counted_row_without_plan_dims_is_still_skipped():
    from src.rebar_calculator import generate_full_barlist
    s = {"structure_label": "Slab", "structure_ref": "S1", "element_type": "slab", "page_number": 1, "dimensions": {},
         "rebar_callouts": [{"bar_size": "#4", "quantity": 4, "bar_type": "fixed_qty", "dim_b": "3-0", "location": "mat"}]}
    assert generate_full_barlist({"structures": [s]}) == []


# ── the inlet read's trust decides the hold ──────────────────────────────

def _read_struct(**height_kw):
    from src import inlet_read as ir
    inlet = {"mark": "DI-1", "inlet_type": {"value": "G1", "verbatim": "TYPE G1 INLET"},
             "height": {"value_text": "4'-6\"", "verbatim": "H = 4'-6\"", "how": "printed"}}
    inlet.update(height_kw)
    structs = ir.inlet_structures([ir.classify_inlet(inlet), ir.classify_inlet({**inlet, "mark": "DI-2"})], page=1)
    assert len(structs) == 1
    return structs[0]


def _recs_of(struct):
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [copy.deepcopy(struct)]}, None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(ex), "t", 1)]


def test_a_printed_height_releases_the_cuts():
    recs, eng = _recs_of(_read_struct()), _engine(inlet_type="G1", y_dim_ft=4.5)
    assert len(recs) == len(eng)
    for r, e in zip(recs, eng):
        assert _same(r.get("cut_length_final"), e.length_in), e.mark
        assert "unverified_dimension" not in (r.get("needs_review_reason") or "")
        assert int(r["quantity"]) == e.qty                      # one inlet's bars, not times the count


def test_a_height_from_elevations_stays_held_with_its_breakdown():
    s = _read_struct(height=None, top_elev_ft={"value": 105.5, "verbatim": "TG 105.50"},
                     flowline_elev_ft={"value": 101.0, "verbatim": "FL 101.00"})
    for r in _recs_of(s):
        assert not r.get("cut_length_final")
        assert "unverified_dimension" in r["needs_review_reason"] and "105.5" in r["needs_review_reason"]


def test_the_count_rides_the_payload_and_the_classic_file(tmp_path):
    import json as _json
    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_classic_barlist
    from src.rebar_calculator import generate_full_barlist
    ex = apply_parametric_solvers({"structures": [_read_struct()]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(ex), "t", 1)
    s = _json.loads(export_classic_barlist(recs, tmp_path).read_text())["structures"][0]
    assert s["structure_count"] == {"value": 2, "class": "INFERRED", "evidence": s["structure_count"]["evidence"]}
    assert "DI-1" in s["structure_count"]["evidence"]


def test_a_trust_label_alone_cannot_release_without_the_read_evidence():
    """Only OBSERVED with its quoted evidence releases; anything else is held."""
    for params in ({"h_trust": "OBSERVED"}, {"h_trust": "observed", "h_evidence": ""}, {"h_trust": "INFERRED", "h_evidence": "x"}):
        recs = _records("G1", H_ft=4.5, **params)
        assert recs and all(not r.get("cut_length_final") for r in recs)


@pytest.mark.parametrize("code", ["G1", "G3", "G5", "G6"])
def test_a_general_extraction_naming_a_g_inlet_is_not_routed(code):
    """With the inlet read off nothing changes: only structures the inlet read made reach the solver."""
    s = _struct(code, from_read=False, H_ft=4.5)
    s["rebar_callouts"] = [{"bar_size": "#4", "quantity": 6, "bar_type": "fixed_qty", "location": "wall", "evidence_text": "6-#4"}]
    out = apply_parametric_solvers({"structures": [s]}, None)["structures"][0]
    assert out.get("parametric_plan") != "VISTA_G_INLET" and len(out["rebar_callouts"]) == 1


def test_an_empty_inlet_read_marker_is_not_enough():
    s = _struct("G1", from_read=False, H_ft=4.5, h_trust="OBSERVED", h_evidence="H = 4'-6\"")
    s["inlet_read"] = {}
    out = apply_parametric_solvers({"structures": [s]}, None)["structures"][0]
    assert out.get("parametric_plan") != "VISTA_G_INLET"


def test_an_over_standard_height_is_held_with_the_reason():
    recs = _records("G1", H_ft=8.0, h_trust="REVIEW", h_evidence="printed H; over the 6'-6\" standard maximum for Type G1")
    assert recs and all(not r.get("cut_length_final") and "6'-6" in r["needs_review_reason"] for r in recs)
