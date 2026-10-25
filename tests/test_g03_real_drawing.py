"""G03 (detail.school.canyon.swbd.pg1.pdf) traced end to end from the real
drawing's cached Vision structure: dispatcher -> bridge -> Classic Slab on
Grade engine -> calculator -> BarRecords.

The equipment_pad params are a reading of the drawing (Section A: #5 @ 12 EW
top and bottom, top turned down / bottom turned up at both ends, 2" CLR top,
3" CLR bottom, 3" CLR TYP; plan 10ft x 6ft, depth 1ft 10in). They stand in for
the live schema extraction, which needs an API key. Standees are not on the
drawing and stay withheld.
"""

import copy
import json
from pathlib import Path

import pytest

from src import parametric_dispatcher as PD
from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

pytest.importorskip("vistadetail")

STRUCT = json.loads((Path(__file__).parent / "fixtures/g03_swbd_pg1/vision_structure.json").read_text())

LAYER = {"layer": "top", "direction": "each_way", "bar_size": "#5", "spacing": "12",
         "end_condition": "turned_both_ends", "turn_direction": "down", "end_leg": "",
         "verbatim": "#5 @ 12 EW", "evidence_view": "SECTION A"}
READ = {
    "structure_label": "SWBD FOUNDATION PLAN",
    "pad_length": "10ft", "pad_width": "6ft", "pad_thickness": "1ft 10in",
    "mats": [{"bar_size": "#5", "spacing": "12", "distribution": "each way",
              "verbatim": "#5 @ 12 EW", "evidence_view": "SECTION A"}],
    "edge_condition": "flat", "footing_depth": "", "dowels": [],
    "cover_notes": ['2" CLR', '3" CLR', '3" CLR TYP'],
    "notes": ["3'-0\" TYP ALL SIDES (structural fill)", '4" above grade'],
    "mat_layers": [LAYER, dict(LAYER, layer="bottom", turn_direction="up")],
    "clear_cover": {"top": '2"', "bottom": '3"', "sides": '3"', "verbatim": ['2" CLR', '3" CLR', '3" CLR TYP']},
    "edge_depth_total": "",
}


def _run(params):
    def extractor(_s, archetype):
        assert archetype == "equipment_pad"
        return {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "G03", "structures": [copy.deepcopy(STRUCT)]}, None,
                                   param_extractor=extractor)
    calc = generate_full_barlist(copy.deepcopy(out))
    recs = [r.model_dump() for r in convert_barlist_to_records(calc, "G03", 1)]
    return out["structures"][0], recs


def test_g03_reading_matches_the_estimator_mats_and_flags_the_standees():
    s, recs = _run(READ)
    assert s["switchboard_pad_review"]["status"] == "SOLVED"
    # Estimator key: 12 #5 U 1-4/9-6/1-4 and 20 #5 U 1-4/5-6/1-4 (+ 5 standees, withheld here).
    got = sorted((r["quantity"], r["bar_size"], r["bar_shape"], r["dim_a"], r["dim_b"], r["dim_g"]) for r in recs)
    assert got == [("12", "#5", "u_bar", "1-4", "9-6", "1-4"), ("20", "#5", "u_bar", "1-4", "5-6", "1-4")]
    for r in recs:
        assert r["needs_review"] is True and PD.SWITCHBOARD_STANDEES_WITHHELD in r["needs_review_reason"]
        assert "markup" not in r["needs_review_reason"]
        assert "#5 @ 12 EW" in r["evidence_text"]
    assert "provisional_dims" not in s["switchboard_pad_review"]


def test_g03_markup_dims_run_provisional_and_say_so():
    mk = lambda v: {"verbatim": v, "authority": "MARKUP", "source_ref": "estimator overlay"}
    s, recs = _run(dict(READ, pad_length=mk("10ft"), pad_width=mk("6ft"), pad_thickness=mk("1ft 10in")))
    assert s["switchboard_pad_review"]["provisional_dims"] == ["L_ft", "T_in", "W_ft"]
    for r in recs:
        assert "Dims L_ft, T_in, W_ft are markup" in r["needs_review_reason"]


def test_g03_without_structured_layers_keeps_callouts_and_the_reason_reaches_the_records():
    s, recs = _run(dict(READ, mat_layers=[], clear_cover={"top": "", "bottom": "", "sides": "", "verbatim": []}))
    review = s["switchboard_pad_review"]
    assert review["status"] == "INPUT_UNRESOLVED"
    assert "bar_size not confirmed by the drawing (read, but withheld by the bridge: see bridge_review)" \
        in review["blocking"]
    assert any("conflicting clear-cover" in x for x in review["bridge_review"])
    assert recs and all(r["needs_review"] is True and PD.SWITCHBOARD_PAD_REVIEW in r["needs_review_reason"]
                        for r in recs)


def test_g03_unclear_ends_are_withheld():
    layers = [dict(l, end_condition="unknown", turn_direction="") for l in READ["mat_layers"]]
    s, recs = _run(dict(READ, mat_layers=layers))
    assert s["switchboard_pad_review"]["status"] == "INPUT_UNRESOLVED"
    assert "parametric_plan" not in s
    assert all(PD.SWITCHBOARD_PAD_REVIEW in r["needs_review_reason"] for r in recs)
