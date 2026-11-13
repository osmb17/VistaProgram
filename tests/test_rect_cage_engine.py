"""Phase B — rectangular cages route to the Classic Rectangular Cage engine (G07)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
G07_INPUTS = ROOT.parent / "blind_tests" / "G07" / "outputs" / "attempt_01" / "inputs.json"
_CMAP = {"DRAWING_OBSERVED": "OBSERVED", "DRAWING_INFERRED": "INFERRED", "UNRESOLVED": "UNRESOLVED"}

G07_PARAMS = {   # what a perfect reader of the G07 drawing would return (verbatim callouts)
    "structure_label": "PIER", "section_width": "2'-6\"", "section_depth": "2'-6\"", "cage_length": "5'-3\"",
    "longitudinal_bars": [{"bar_size": "#6", "verbatim": "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"}],
    "ties": [{"bar_size": "#4", "spacing": "12\"",
              "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN TOP 5\" OF PIER"}],
    "cover_notes": [], "notes": ["FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)"],
}


def _final(struct, param_extractor=None):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=param_extractor)
    return {r.bar_mark: r for r in convert_barlist_to_records(
        copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)}


def _routed(params, label="Square pier"):
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    return _final({"structure_label": label, "structure_ref": "P", "page_number": 1,
                   "dimensions": {}, "rebar_callouts": []}, stub)


def _locked(scenario):
    g = json.loads(G07_INPUTS.read_text())
    f = next(s for s in g["scenarios"] if s["id"] == scenario)["fields"]
    dims = {k: v["value"] for k, v in f.items() if v["class"] != "ENGINE_DEFAULT" and v["value"] is not None}
    dims["_provenance"] = {k: _CMAP.get(f[k]["class"], "OBSERVED") for k in dims}
    return _final({"structure_label": "Square pier cage", "structure_ref": "P", "page_number": 1,
                   "caltrans_params": {"plan_code": "CAGE_RECTANGULAR", **dims},
                   "dimensions": {}, "rebar_callouts": []})


def _vendored(inputs):
    import dataclasses
    from src.cage_engine import run_classic_engine
    from vistadetail.engine.templates.rectangular_cage import RectangularCageTemplate
    rows, _ = run_classic_engine(inputs, RectangularCageTemplate())
    return [dataclasses.asdict(r) for r in rows]


def test_rectangular_label_routes_to_the_rectangular_engine():
    from src.parametric_plans import best_label_match
    assert best_label_match("Square pier cage")[0] == "CAGE_RECTANGULAR"
    assert best_label_match("Anchor pier - square")[0] == "CAGE_RECTANGULAR"
    assert best_label_match("Drilled pier cage")[0] == "CAGE_DRILLED_PIER"     # circular unchanged


@pytest.mark.skipif(not G07_INPUTS.exists(), reason="G07 blind package not present")
@pytest.mark.parametrize("scenario,bend", [("S1", "T2"), ("S2", "T1")])
def test_g07_locked_inputs_reproduce_the_blind_rows_through_pro(scenario, bend):
    by = _locked(scenario)
    assert set(by) == {"S600", "400"}                                   # brace_count 0: nothing invented
    v, t = by["S600"], by["400"]
    assert (v.bar_size, v.quantity, v.cut_length_final, v.bar_shape) == ("#6", "12", "4-9", "straight")
    r = t.classic_engine_row["row"]
    assert (r["size"], r["qty"], r["length_in"], r["shape"], r["bend_type"], r["leg_a_in"], r["leg_b_in"]) == \
        ("#4", 7, 102.0, "Rect", bend, 24.0, 24.0)
    assert (t.dim_a, t.dim_b, t.bend_chart_type) == ("2-0", "2-0", bend)
    assert "unresolved: tie_bend_type" in t.needs_review_reason
    assert "cover_in" in t.needs_review_reason                         # cover supplied as UNRESOLVED → flagged
    assert [x.classic_engine_row["row"] for x in by.values()] == _vendored(t.classic_engine_row["inputs"])


def test_g07_routed_from_drawing_params_keeps_referenced_detail_unresolved():
    by = _routed(G07_PARAMS)
    t = by["400"]
    prov = {k: v["class"] for k, v in t.classic_engine_row["provenance"].items()}
    for k in ("cover_in", "tie_ear_in", "top_clear_in", "bot_clear_in", "tie_bend_type"):
        assert prov[k] == "UNRESOLVED", k
    assert prov["has_confinement_zone"] == "OBSERVED" and prov["long_count"] == "OBSERVED"
    assert by["S600"].classic_engine_row["row"]["length_in"] == 57.0 and t.quantity == "7"
    # end clears and cover deferred to the missing 1/S3.1: no cut length offered (2026-11-06)
    assert by["S600"].cut_length_final is None and t.cut_length_final is None


def test_explicit_end_clears_reach_the_engine():
    by = _routed(dict(G07_PARAMS, top_clear="2\"", bottom_clear="3\""))
    v = by["S600"]
    assert v.classic_engine_row["row"]["length_in"] == 58.0             # 63 - 2 - 3, not the fixed 6"
    assert v.classic_engine_row["provenance"]["top_clear_in"]["class"] == "OBSERVED"


def test_missing_end_clears_without_a_referenced_detail_are_company_standard():
    """The class is unchanged. The expected cut changed from "4-9" to withheld on 2026-11-12
    (owner-approved policy): a longitudinal cut built on a default end clearance is not released
    until a reviewer approves the clearance value; 4-9 stays as the estimate."""
    p = dict(G07_PARAMS, notes=[])
    v = _routed(p)["S600"]
    assert v.classic_engine_row["provenance"]["top_clear_in"]["class"] == "COMPANY_STANDARD"
    assert "company_standard: top_clear_in" in v.needs_review_reason
    assert not v.cut_length_final and v.estimated_cut_length == "4-9"
    assert "shop_default_not_on_drawing" in v.needs_review_reason


def test_unmodelled_top_band_is_unresolved_not_forced():
    p = copy.deepcopy(G07_PARAMS)
    p["ties"][0]["verbatim"] = "#4 CLOSED STIRRUPS @ 12\" O.C. & (3) WITHIN TOP 6\" OF PIER"
    t = _routed(p)["400"]
    assert t.classic_engine_row["provenance"]["has_confinement_zone"]["class"] == "UNRESOLVED"
    assert "not the engine's 2-in-top-5" in t.needs_review_reason


def test_bend_sketch_inputs_preserved():
    t = _routed(G07_PARAMS)["400"]
    p = t.classic_engine_row
    assert p["bend_dims_required"] == ["A", "B", "C", "D", "E", "G"]   # T1 chart; values pending the chart mapping
    assert p["fmt"]["legs"]["a"]["fmt"] == "2'-0\"" and p["fmt"]["legs"]["b"]["fmt"] == "2'-0\""


def test_circular_cages_still_route_to_the_circular_engine():
    from src.parametric_plans import solve_by_code
    r = solve_by_code("CAGE_DRILLED_PIER", dict(cage_depth_ft=10, hole_diameter_ft=2.5, vert_bar_size="#4",
                                                 vert_count=18, ring_bar_size="#4", ring_spacing_in=3,
                                                 transverse_type="Spiral", spiral_end_turns=1.5))
    assert [c["classic_engine_row"]["row"]["shape"] for c in r.bar_rows] == ["Str", "SPI", "U"]


UPSTREAM = ROOT.parent / "RebarGenerator"


@pytest.mark.skipif(not (UPSTREAM / "vistadetail" / "engine" / "templates" / "rectangular_cage.py").exists(),
                    reason="sibling RebarGenerator checkout not present")
def test_rect_rows_identical_to_upstream_classic():
    import os, random, subprocess, sys
    rnd = random.Random(9)
    cases = []
    for _ in range(30):
        c = dict(section_width_in=rnd.choice([10, 24, 30]), section_depth_in=rnd.choice([10, 24, 30]),
                 cage_length_ft=rnd.choice([3, 5.25, 12]), long_bar_size=rnd.choice(["#5", "#6"]),
                 long_count=rnd.choice([4, 12]), tie_bar_size=rnd.choice(["#3", "#4"]),
                 tie_spacing_in=rnd.choice([6, 12]), cover_in=rnd.choice([2, 3]), tie_ear_in=rnd.choice([0, 3, 4]),
                 tie_bend_type=rnd.choice(["T1", "T2"]), has_confinement_zone=rnd.choice([0, 1]),
                 brace_count=rnd.choice([0, 2]), brace_type=rnd.choice(["U-bar", "Z-bar"]),
                 long_hook_in=rnd.choice([0, 8]))
        if rnd.random() < 0.5:
            c.update(top_clear_in=rnd.choice([0, 2, 12]), bot_clear_in=rnd.choice([0, 4]))
        cases.append(c)
    script = (
        "import io,contextlib,dataclasses,json,sys\n"
        "from vistadetail.engine.calculator import generate_barlist\n"
        "from vistadetail.engine.reasoning_logger import ReasoningLogger\n"
        "from vistadetail.engine.templates.rectangular_cage import RectangularCageTemplate\n"
        "out=[]\n"
        "for p in json.load(sys.stdin):\n"
        "    with contextlib.redirect_stdout(io.StringIO()):\n"
        "        out.append([dataclasses.asdict(r) for r in generate_barlist(RectangularCageTemplate(),p,ReasoningLogger(None),call_ai=False)])\n"
        "print(json.dumps(out))\n")
    r = subprocess.run([sys.executable, "-c", script], input=json.dumps(cases), cwd=str(UPSTREAM),
                       capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(UPSTREAM)), timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    up = json.loads(r.stdout.strip().splitlines()[-1])
    for c, u in zip(cases, up):
        assert _vendored(c) == u, c
