"""D89B headwall rows on the shared solver-geometry contract (2026-10-28).

Uses only entry points that exist before and after the migration (solver,
dispatcher, calculator, records, export), so it runs on 632dc2f too and shows
the old losses there. Expectations come from the solver's own output and the
Classic bend-chart deduction, never from a reference barlist.
"""
from __future__ import annotations

import copy
import csv
import json
import math
from collections import Counter

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.caltrans_d89b_headwall import solve_d89b_headwall
from src.export import export_all
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

CASES = [
    dict(L_ft=8, D_in=36, H_in=71),
    dict(L_ft=8, D_in=36, H_in=71, ftg_thk_in=14),
    dict(L_ft=15, D_in=36, H_in=71, ftg_w_in=39),
    dict(L_ft=10, D_in=48, H_in=77, ftg_thk_in=16),
    dict(L_ft=8, D_in=0, H_in=35, pipe_qty=0),
]
IDS = ["8ft36", "8ft36_ftg14", "15ft36_w39", "10ft48", "nopipe"]


def _inches(text):
    if not text:
        return None
    ft, _, inch = str(text).partition("-")
    return int(ft) * 12 + float(inch or 0)


def _export(case, tmp_path):
    cp = {"plan_code": "D89B", **case}
    job = {"job_id": "T", "structures": [{"structure_ref": "HW", "structure_label": "Headwall D89B",
                                          "element_type": "headwall", "dimensions": {},
                                          "rebar_callouts": [], "caltrans_params": cp}]}
    res = apply_parametric_solvers(copy.deepcopy(job), None)
    recs = convert_barlist_to_records(generate_full_barlist(res), "T", 1)
    export_all([], tmp_path, bar_records=recs, engine_review=[])
    return list(csv.DictReader(open(tmp_path / "barlist.csv"))), recs


def _solver(case):
    kw = dict(case)
    return solve_d89b_headwall(**kw)


def _geo(row):
    return json.loads(row.get("EngineGeometryJson") or "{}")


def _deduction(size, chart):
    from vistadetail.engine.hooks import bend_reduce        # Classic's own chart, unchanged
    return bend_reduce({"2": "shape_2", "4": "shape_4"}[chart], size)


@pytest.fixture(params=list(zip(CASES, IDS)), ids=IDS)
def run(request, tmp_path):
    case, _ = request.param
    rows, recs = _export(case, tmp_path)
    return case, _solver(case), rows, recs


def test_every_solver_row_reaches_the_barlist_with_its_quantity_and_size(run):
    case, solver, rows, _ = run
    sig = lambda q, s, loc: (int(q), s, loc)
    assert Counter(sig(r["Quantity"], r["BarSize"], r["Location"]) for r in rows) == \
        Counter(sig(r["quantity"], r["bar_size"], r["location"]) for r in solver)


def test_no_bend_is_invented(run):
    _, _, rows, _ = run
    assert not [r for r in rows if r["BarShape"] == "right_angle"]
    for r in (r for r in rows if r["Location"] in ("footing bottom transverse", "footing top invert",
                                                    "footing longitudinal", "pipe opening",
                                                    "wall horizontal", "top of wall")):
        assert (r["BarShape"], r["BendType"]) == ("straight", "0")
        assert _inches(r["CutLength"]) == _inches(r["Length"]) == _inches(r["DimB"])


def test_spreaders_stay_u_bars_with_both_legs(run):
    _, solver, rows, _ = run
    (s,) = [r for r in solver if r["location"] == "wall spreaders"]
    (r,) = [r for r in rows if r["Location"] == "wall spreaders"]
    leg, gut = _inches(s["dim_a"]), _inches(s["dim_b"])
    assert (r["BarShape"], r["BendType"]) == ("u_bar", "2")
    assert (_inches(r["DimA"]), _inches(r["DimB"]), _inches(r["DimG"])) == (leg, gut, leg)
    assert _inches(r["CutLength"]) == 2 * leg + gut - _deduction("#4", "2")


def test_hoops_stay_rings_with_diameter_and_lap(run):
    case, solver, rows, _ = run
    hoops = [r for r in rows if r["Location"] == "pipe hoops"]
    if not case["D_in"]:
        assert hoops == []
        return
    (s,) = [r for r in solver if r["location"] == "pipe hoops"]
    (r,) = hoops
    g = _geo(r)
    assert r["BarShape"] == "ring" and g["shape"] == "ring"
    assert (g["hoop_od_in"], g["lap_in"]) == (s["hoop_od_in"], s["lap_length_in"])
    assert _inches(r["CutLength"]) == round(math.pi * s["hoop_od_in"] + s["lap_length_in"])


def test_c_bars_keep_body_both_legs_bend_type_and_radius(run):
    _, solver, rows, _ = run
    (s,) = [r for r in solver if r.get("shape_type") == "c_bar"]
    (r,) = [r for r in rows if r["BarShape"] == "c_bar"]
    g = _geo(r)
    assert r["BendType"] == "11" and g["bend_radius_in"]
    body, inner = _inches(s["dim_a"]), _inches(s["dim_b"])
    assert (_inches(r["Length"]), _inches(r["DimB"])) == (body, inner)
    outer = _inches(r["DimC"])
    assert outer and g["legs_in"]["C"] == outer                     # was only in the description text
    assert _inches(r["CutLength"]) == body + inner + outer - _deduction(s["bar_size"], "2")


def test_standees_keep_their_geometry_and_flag_what_is_missing(run):
    _, solver, rows, _ = run
    st = [r for r in solver if r["location"] == "standees"]
    got = [r for r in rows if r["Location"] == "standees"]
    assert len(got) == len(st)                                      # no longer dropped downstream
    for s, r in zip(st, got):
        assert r["BarShape"] == "standee" and r["BendType"] == "27"
        # the solver's own value (its legacy "F-I" string rounds 6.5" to "0-6")
        assert "engine_geometry" in s and _inches(r["DimC"]) == s["engine_geometry"]["legs_in"]["C"]
        assert abs(_inches(r["DimC"]) - _inches(s["dim_b"])) <= 0.5
        assert _inches(r["Length"]) == _inches(s["dim_a"])
        assert r["CutLength"] in ("", None)
        assert "engine_geometry_not_modelled_outer_legs" in r["NeedsReviewReason"]
        assert r["NeedsReview"] == "True"


def test_solver_review_reasons_survive_export(run):
    _, solver, rows, _ = run
    flagged = [s for s in solver if s.get("review_reason")]
    assert flagged
    for s in flagged:
        (r,) = [r for r in rows if r["Location"] == s["location"]]
        assert s["review_reason"] in r["NeedsReviewReason"] and r["NeedsReview"] == "True"


def test_html_shape_key_follows_geometry(run):
    case, _, _, recs = run
    by_loc = {r.location: r.shape_type for r in recs}
    assert by_loc["wall spreaders"] == "u_bar"
    if case["D_in"]:
        assert by_loc["pipe hoops"] == "circular_hoop"
