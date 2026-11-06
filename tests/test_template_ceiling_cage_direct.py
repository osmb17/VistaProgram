"""Template ceiling, direct lane, for the cage engines (2026-11-06). Offline, $0, synthetic.

The direct lane feeds verified numeric facts straight to the registered solver. Cage
solvers (circular CAGE_DRILLED_PIER, rectangular CAGE_RECTANGULAR) are reached through
the dispatcher's caltrans_params path, and before this fix the harness treated them
like the retired Caltrans solver:

* their input list came from the Python signature of `solve_cage(**dims)`, so the
  lane reported `template_inputs == inputs_defaulted == ['dims']`;
* when the engine's contract refused (e.g. no `ring_bar_size`) the dispatcher recorded
  the exact reason in `engine_refusal`, but the harness ignored it and scored the empty
  barlist as an accuracy FAIL (G06: 0/10 although the routed lane PASSes);
* unknown input names were dropped silently, so a misspelt optional fact would have
  run on the engine's shop default.

The lane now checks the inputs against the engine's own contract, exactly as the slab
contract check does: unknown names and the engine's refusal reason are named and the
case is INPUT_MISSING, never a silent 0/n.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from benchmark.gauntlet import template_ceiling as TC  # noqa: E402
from benchmark.gauntlet.common import INPUT_MISSING  # noqa: E402
from src import cage_engine, rect_cage_engine  # noqa: E402

# Synthetic 3'-0" x 12'-0" drilled pier: 12 #6 verticals, #4 spiral @ 6".
PIER = {"cage_depth_ft": 12.0, "hole_diameter_ft": 3.0, "vert_count": 12, "vert_bar_size": "#6",
        "ring_bar_size": "#4", "ring_spacing_in": 6.0, "transverse_type": "Spiral", "spiral_end_turns": 1.5,
        "top_clear_in": 3.0, "bot_clear_in": 3.0, "cover_in": 3.0, "has_confinement_zone": False}
PIER_DIMS = {"diameter": "3ft 0in", "depth": "12ft 0in"}      # keyed by diameter/depth, not length/width


def _spec(inputs, dims=PIER_DIMS, plan="CAGE_DRILLED_PIER"):
    return {"plan_code": plan, "label": "Drilled Pier Cage", "direct_inputs": dict(inputs), "direct_dims": dict(dims)}


def test_cage_lane_reports_the_engine_contract_not_the_python_signature():
    r = TC._direct_preds(_spec(PIER))
    assert r["template_inputs"] != ["dims"]
    assert set(cage_engine.TEMPLATE_FIELDS) <= set(r["template_inputs"])
    assert "ring_bar_size" not in r["inputs_defaulted"]
    # what the engine fills itself (shop-standard braces) is reported as defaulted
    assert "brace_count" in r["inputs_defaulted"]


def test_missing_required_fact_is_input_missing_with_the_engine_reason():
    r = TC._direct_preds(_spec({k: v for k, v in PIER.items() if k != "ring_bar_size"}))
    assert r["status"] == INPUT_MISSING and r["preds"] == []
    assert r["missing_inputs"] == ["ring_bar_size"]
    assert "ring_bar_size" in r["engine_refusal_reason"]


def test_unknown_input_name_is_never_silently_ignored():
    bad = dict(PIER, top_clr_in=2.0)               # misspelt top_clear_in
    r = TC._direct_preds(_spec(bad))
    assert r["status"] == INPUT_MISSING and r["preds"] == []
    assert r["unknown_inputs"] == ["top_clr_in"]


def test_refused_case_is_not_scored_as_an_accuracy_failure():
    case = {"case_id": "SYNTH_PIER", "gold": "does/not/exist.json"}
    spec = _spec({k: v for k, v in PIER.items() if k != "ring_bar_size"})
    d = TC._direct(case, spec)
    assert d["status"] == INPUT_MISSING
    assert d["input_missing"][0]["missing_inputs"] == ["ring_bar_size"]


def test_complete_diameter_depth_pier_produces_engine_rows():
    r = TC._direct_preds(_spec(PIER))
    assert r.get("status") != INPUT_MISSING
    rows = sorted((p["size"], p["qty"], p["shape"]) for p in r["preds"])
    assert ("#6", 12, "str") in rows                          # verticals: count is the drawing's
    assert ("#4", 1, "spiral") in rows                        # one continuous spiral
    vert = next(p for p in r["preds"] if p["size"] == "#6")
    assert vert["length"] == 138                              # 12'-0" less 3" top and 3" bottom clear


def test_rectangular_cage_uses_its_own_contract():
    rect = {"section_width_in": 24, "section_depth_in": 24, "cage_length_ft": 10.0, "long_bar_size": "#6",
            "long_count": 8, "tie_spacing_in": 12}                   # tie_bar_size missing
    r = TC._direct_preds(_spec(rect, dims={}, plan="CAGE_RECTANGULAR"))
    assert set(rect_cage_engine.TEMPLATE_FIELDS) <= set(r["template_inputs"])
    assert r["status"] == INPUT_MISSING and r["missing_inputs"] == ["tie_bar_size"]


# ── pairing: a gold direction the predictor cannot emit must not steer pairing ──

def _g(**kw):
    base = {"mark": "", "size": "#4", "qty": None, "spacing": None, "mat": None, "direction": None,
            "shape": "str", "legs": {}, "length": None}
    return {**base, **kw}


def test_vertical_gold_pairs_with_the_verticals_not_a_lengthless_brace():
    """G06 shape, synthetic values: gold says direction 'vertical' (dir_of only ever emits
    transverse/longitudinal), and the shop-default brace has its cut length withheld.
    Before the fix the brace (cost 4.6) beat the exact verticals row (cost 10)."""
    from benchmark.gauntlet import score as S
    gold = [_g(qty=18, length=115.0, direction="vertical")]
    verts = _g(mark="S400", qty=18, length=115.0, mat="both", direction="longitudinal")
    brace = _g(mark="401", qty=2, shape="u", length=None)
    assert S.pair(gold, [brace, verts]) == {0: 1}


def test_in_vocabulary_direction_still_separates_families():
    from benchmark.gauntlet import score as S
    gold = [_g(qty=10, length=120.0, direction="transverse"), _g(qty=10, length=120.0, direction="longitudinal")]
    preds = [_g(qty=10, length=120.0, direction="longitudinal"), _g(qty=10, length=120.0, direction="transverse")]
    assert S.pair(gold, preds) == {0: 1, 1: 0}


# ── downstream lane: a refused solver is INPUT_MISSING, never a vacuous PASS ──

def _df(kwargs, dims=PIER_DIMS):
    return {"case_id": "DF_SYNTH_PIER", "downstream": {"solver": "src.caltrans_cage.solve_cage", "plan_code": "CAGE_DRILLED_PIER",
                                                     "label": "Drilled Pier Cage", "kwargs": dict(kwargs), "dims": dict(dims)}}


def test_downstream_refused_cage_is_input_missing_not_pass():
    from benchmark.gauntlet import downstream as D
    r = D.run_solver_case(_df({k: v for k, v in PIER.items() if k != "ring_bar_size"}))
    assert r["status"] == INPUT_MISSING and r["dispatched_rows"] == 0
    assert r["missing_inputs"] == ["ring_bar_size"]


def test_downstream_complete_diameter_depth_pier_follows_every_engine_row():
    from benchmark.gauntlet import downstream as D
    r = D.run_solver_case(_df(PIER))
    assert r["dispatched_rows"] == 3 and r["truth_rows"] == 3   # verticals, spiral, braces
    assert r["status"] == "PASS"


def test_public_df_drilled_pier_case_runs_the_engine():
    """The committed DF_CAGE_DRILLED_PIER inputs reach the cage engine (it used to refuse
    them for want of ring_bar_size and the lane reported a vacuous PASS)."""
    import json
    from pathlib import Path
    from benchmark.gauntlet import downstream as D
    m = json.loads((Path(D.__file__).parent / "manifest.json").read_text())
    case = next(c for c in m["downstream_suite"] if c["case_id"] == "DF_CAGE_DRILLED_PIER")
    r = D.run_solver_case(case)
    assert r["dispatched_rows"] > 0 and r["status"] == "PASS"
