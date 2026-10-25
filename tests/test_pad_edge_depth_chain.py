"""Turned-down pad edges whose depth is drawn as a dimension STRING (1/S3:
4" MIN top of pad -> grade, 1'-0" grade -> bottom of edge). The bridge sums an
unbroken string to the total edge depth (MAT_HOOK_LEG_FROM_EDGE_DEPTH: leg =
total - 6"); anything broken, unidentified or conflicting stays withheld.

Fixtures: tests/fixtures/pad_1s3 holds the live baseline (Opus 5.5, 2026-10-24)
Vision structure and equipment_pad params for 1.s3.concrete.pad.plans.pdf. The
live params carry no chain (the field did not exist); the chain added here is
the drawing's own dimension string.
"""

import copy
import json
from pathlib import Path

import pytest

from src.param_solver_bridge import params_to_solver_dims

FIX = Path(__file__).parent / "fixtures/pad_1s3"
BASE = json.loads((FIX / "params_live_baseline.json").read_text())
for _k in ("name", "description"):          # schema metadata the model echoed
    BASE.pop(_k, None)
CHAIN = [{"dimension": '4" MIN', "from_ref": "top_of_pad", "to_ref": "grade"},
         {"dimension": "1'-0\"", "from_ref": "grade", "to_ref": "bottom_of_edge"}]


def _dims(**over):
    p = copy.deepcopy(BASE)
    p.update(over)
    return params_to_solver_dims("VISTA_EQUIPMENT_PAD", p, context={"labels": ["1/S3"]})


def test_live_baseline_without_a_chain_stays_withheld():
    d = _dims()
    assert "turned mat bars are shown" in d["_withhold"]
    assert d["_provenance"]["hooked_edge_depth_in"] == "UNRESOLVED"


def test_unbroken_chain_gives_the_total_edge_depth():
    d = _dims(edge_depth_chain=CHAIN)
    assert "_withhold" not in d
    assert d["hooked_edge_depth_in"] == 16 and d["_provenance"]["hooked_edge_depth_in"] == "OBSERVED"
    assert d["mat_ends"] == "hook both ends" and d["mats"] == "single"
    assert "= 16\"" in d["_evidence"]["hooked_edge_depth_in"]
    assert any("marked MIN/MAX" in r for r in d["_review"])          # MIN dims: confirm
    assert any("AT&T pad" in r for r in d["_review"])                # count rule still unconfirmed


def test_chain_without_qualifiers_has_no_min_note():
    d = _dims(edge_depth_chain=[dict(CHAIN[0], dimension='4"'), CHAIN[1]])
    assert d["hooked_edge_depth_in"] == 16
    assert not any("marked MIN/MAX" in r for r in d.get("_review") or [])


@pytest.mark.parametrize("chain,why", [
    ([CHAIN[1]], "does not start at the top of the pad"),
    ([CHAIN[0]], "does not reach the bottom of the edge"),
    ([CHAIN[0], dict(CHAIN[1], from_ref="slab_underside")], "do not join end to end"),
    ([CHAIN[0], dict(CHAIN[1], dimension="see plan")], "does not parse"),
    ([dict(CHAIN[0], to_ref="other"), dict(CHAIN[1], from_ref="other")], "end lines are not identified"),
])
def test_broken_or_unidentified_chains_are_not_summed(chain, why):
    d = _dims(edge_depth_chain=chain)
    assert "_withhold" in d and "hooked_edge_depth_in" not in d
    assert any(why in r for r in d["_review"]), d["_review"]


def test_total_and_chain_must_agree():
    assert _dims(edge_depth_chain=CHAIN, edge_depth_total="1'-4\"")["hooked_edge_depth_in"] == 16
    d = _dims(edge_depth_chain=CHAIN, edge_depth_total="1'-6\"")
    assert "disagrees with the edge dimension string" in d["_withhold"]


def test_chain_is_ignored_without_structured_layers():
    a = _dims(mat_layers=[])
    b = _dims(mat_layers=[], edge_depth_chain=CHAIN)
    assert a == b and "hooked_edge_depth_in" not in b


def test_1s3_solves_with_drawn_lengths_and_a_flagged_count():
    vistadetail = pytest.importorskip("vistadetail")    # noqa: F841
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records

    struct = json.loads((FIX / "vision_structure.json").read_text())
    params = dict(copy.deepcopy(BASE), edge_depth_chain=CHAIN)
    out = apply_parametric_solvers({"job_id": "S3", "structures": [struct]}, None,
                                   param_extractor=lambda s, a: {"params": copy.deepcopy(params)})
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "S3", 1)]
    # Estimator: 6 #4 0-10/8-0/0-10 and 10 #4 0-10/3-7/0-10 (counts pending Dane).
    got = sorted((r["bar_size"], r["bar_shape"], r["dim_a"], r["dim_b"], r["dim_g"]) for r in recs)
    assert got == [("#4", "u_bar", "0-10", "3-7", "0-10"), ("#4", "u_bar", "0-10", "8-0", "0-10")]
    for r in recs:
        why = r["needs_review_reason"]
        assert r["needs_review"] is True
        assert "Check the bar count" in why and "AT&T pad" in why and "edge bars" in why
    assert {r["quantity"] for r in recs} == {"4", "8"}      # legacy count, flagged; not the estimator's


def test_echoed_schema_header_is_dropped_but_other_unknowns_are_reported():
    from src.archetype_schemas import ARCHETYPE_PARAM_SCHEMAS
    from src.param_extract import extract_parameters

    schema = ARCHETYPE_PARAM_SCHEMAS["equipment_pad"]
    live = json.loads((FIX / "params_live_baseline.json").read_text())
    assert live["name"] == "equipment_pad"                  # what the model returned

    class Fake:
        def __init__(self, answer):
            self.answer = answer

        def _call(self, *a, **k):
            return copy.deepcopy(self.answer)

    r = extract_parameters(Fake(live), None, "equipment_pad")
    assert "name" not in r["params"] and "description" not in r["params"]
    assert not any("unknown field" in p for p in r["problems"])
    r = extract_parameters(Fake(dict(live, name="slab")), None, "equipment_pad")
    assert any("unknown field 'name'" in p for p in r["problems"])
    assert schema["description"] == live["description"]


def test_live_answer_with_the_new_field_reads_the_drawn_string():
    """Opus 5.5 live answer on 1.s3.concrete.pad.plans.pdf after edge_depth_chain was added."""
    live = json.loads((FIX / "params_live_chain.json").read_text())
    live.pop("name", None)
    live.pop("description", None)
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", live, context={"labels": ["1/S3"]})
    assert [(s["from_ref"], s["to_ref"]) for s in live["edge_depth_chain"]] == [
        ("top_of_pad", "grade"), ("grade", "bottom_of_edge")]
    assert live["edge_depth_total"] == "" and d["hooked_edge_depth_in"] == 16 and "_withhold" not in d
