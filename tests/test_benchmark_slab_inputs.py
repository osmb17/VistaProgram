"""Benchmark inputs for the Classic Slab on Grade engine must be explicit (2026-10-23).

VISTA_EQUIPMENT_PAD and VISTA_SLAB_ON_GRADE run the Classic Slab on Grade template,
whose adapter registration has a required-input contract (drawn bar size + spacing,
all geometry). The gauntlet harness used to pre-fill every template input with its
default and overlay the manifest, so retired names (pad_length_ft) were ignored and
the benchmark silently scored a 20' x 10' default slab. These tests fail if that can
happen again: unknown names, missing dimensions and default pre-fill all surface as
INPUT_MISSING, and every manifest input the harness uses is a real template input.
Offline, $0.
"""
from __future__ import annotations

import copy
import json

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from benchmark.gauntlet import downstream as DF  # noqa: E402
from benchmark.gauntlet import template_ceiling as TC  # noqa: E402
from benchmark.gauntlet.common import (  # noqa: E402
    GAUNTLET_DIR, INPUT_MISSING, contract_inputs, has_input_contract, manifest_path)
from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded  # noqa: E402

SLAB_PLANS = ("VISTA_EQUIPMENT_PAD", "VISTA_SLAB_ON_GRADE")
DEFAULT_SLAB = {"slab_length_ft": 20.0, "slab_width_ft": 10.0}


def _solver(plan):
    _ensure_solvers_loaded()
    return next(s for s in _REGISTRY if s.plan_code == plan)


def _manifests():
    paths = [GAUNTLET_DIR / "manifest.json"]
    if manifest_path() != paths[0]:
        paths.append(manifest_path())          # private local fixture, when present
    return [json.loads(p.read_text()) for p in paths]


def _case(cid):
    m = json.loads(manifest_path().read_text())
    return next(c for c in m["cases"] if c["case_id"] == cid)


def _df(cid):
    m = json.loads(manifest_path().read_text())
    return next(c for c in m["downstream_suite"] if c["case_id"] == cid)


# ── the contract itself ───────────────────────────────────────────────────────

def test_both_slab_plans_have_an_input_contract():
    for plan in SLAB_PLANS:
        assert has_input_contract(_solver(plan))


@pytest.mark.parametrize("inputs,missing", [
    ({}, {"bar_size", "slab_length_ft", "slab_width_ft", "slab_thickness_in", "spacing_in"}),
    ({"slab_length_ft": 8.5, "slab_width_ft": 4.0}, {"bar_size", "slab_thickness_in", "spacing_in"}),
    ({"slab_length_ft": 8.5, "slab_width_ft": 6.5, "slab_thickness_in": 8.0, "bar_size": "#4"}, {"spacing_in"}),
])
def test_missing_inputs_are_reported_never_defaulted(inputs, missing):
    ok, unknown, got = contract_inputs(_solver("VISTA_EQUIPMENT_PAD"), inputs)
    assert not ok and unknown == [] and set(got) == missing


def test_retired_pad_names_are_rejected_not_ignored():
    old = {"pad_length_ft": 8.5, "pad_width_ft": 6.5, "pad_thickness_in": 8.0, "has_vertical_dowels": 0.0}
    ok, unknown, _ = contract_inputs(_solver("VISTA_EQUIPMENT_PAD"), old)
    assert not ok and unknown == ["has_vertical_dowels", "pad_length_ft", "pad_thickness_in", "pad_width_ft"]


# ── every manifest input for the slab engine is a real, sufficient input ─────

def test_manifest_slab_inputs_use_real_template_names():
    for m in _manifests():
        for c in m["cases"]:
            tc = c.get("template_ceiling") or {}
            if tc.get("plan_code") not in SLAB_PLANS:
                continue
            for inst in tc.get("instances") or [tc]:
                _, unknown, _ = contract_inputs(_solver(tc["plan_code"]), inst.get("direct_inputs") or {})
                assert unknown == [], (c["case_id"], inst.get("name"), unknown)
        for c in m["downstream_suite"]:
            d = c.get("downstream") or {}
            if d.get("plan_code") in SLAB_PLANS:
                ok, unknown, missing = contract_inputs(_solver(d["plan_code"]), d.get("inputs") or {})
                assert ok, (c["case_id"], unknown, missing)


# ── G10 template ceiling: verified inputs only, pad B reported, no defaults ──

def test_g10_template_ceiling_uses_only_the_verified_inputs():
    res = TC.run_case(_case("G10_att_two_pads"))
    a, b = res["direct"]["instances"]
    assert a["inputs_used"] == {"slab_length_ft": 8.5, "slab_width_ft": 6.5, "slab_thickness_in": 8.0,
                                "bar_size": "#4", "spacing_in": 12.0}
    assert a["template"] == "SlabOnGradeTemplate" and a.get("status") != INPUT_MISSING
    # pad A's verified facts give 8'-0" and 6'-0" #4 mat bars, never the 20' x 10' default slab
    assert {(r["size"], r["length"]) for r in a["rows"]} == {("#4", "8'-0\""), ("#4", "6'-0\"")}
    # pad B: thickness and reinforcement are not on the drawing -> reported, not invented
    assert b["status"] == INPUT_MISSING and b["rows"] == []
    assert set(b["missing_inputs"]) == {"bar_size", "slab_thickness_in", "spacing_in"}
    assert res["direct"]["input_missing"][0]["instance"] == "pad B (generator)"
    assert res["status"] == "FAIL"   # gold unchanged: 7/9 U-bars need the unresolved family + edge depth


def test_g01_template_ceiling_runs_its_verified_drawing_inputs():
    """G01's direct inputs used to omit the drawn #4 @ 18" (the harness pre-filled #4 @ 12")."""
    res = TC.run_case(_case("G01_sog_20x31"))
    inst = res["direct"]["instances"][0]
    assert inst.get("status") != INPUT_MISSING
    assert (inst["inputs_used"]["bar_size"], inst["inputs_used"]["spacing_in"]) == ("#4", 18.0)
    assert res["status"] == "PASS"   # 22 x 20'-4" and 14 x 31'-2", the confirmed gold


def test_g10_expected_answer_untouched():
    c = _case("G10_att_two_pads")
    assert c["gold"] == "benchmark/expected/att_2slab.expected.json" and c["gold_quality"] == "C_PROVISIONAL"
    gold = json.loads((GAUNTLET_DIR.parents[1] / c["gold"]).read_text())
    assert [(r["qty"], r["length"], r["shape"]) for r in gold["rows"]][:4] == [
        (7, "8-0", "U"), (4, "8-0", "L"), (9, "6-0", "U"), (4, "6-0", "L")]


def test_template_ceiling_harness_never_prefills_defaults():
    spec = copy.deepcopy(_case("G10_att_two_pads")["template_ceiling"])
    spec["instances"][0]["direct_inputs"] = {"pad_length_ft": 8.5, "pad_width_ft": 6.5}   # retired names
    r = TC._direct_preds({**{k: v for k, v in spec.items() if k != "instances"}, **spec["instances"][0]})
    assert r["status"] == INPUT_MISSING and r["preds"] == []
    assert r["unknown_inputs"] == ["pad_length_ft", "pad_width_ft"]
    assert not any(r["inputs_used"].get(k) == v for k, v in DEFAULT_SLAB.items())


# ── downstream fixtures: explicit inputs, defaults impossible ────────────────

def test_equipment_pad_downstream_runs_its_explicit_inputs():
    res = DF.run_case(_df("DF_VISTA_EQUIPMENT_PAD"))
    assert res["status"] == "PASS" and res["inputs"]["slab_length_ft"] == 8.5
    truths = sorted((r["truth"]["qty"], r["truth"]["size"], r["truth"]["length_in"]) for r in res["rows"])
    assert truths == [(4, "#4", 96.0), (8, "#4", 42.0)]   # the rows this case exercised before 2026-10-23


def test_slab_on_grade_downstream_inputs_are_explicit():
    res = DF.run_case(_df("DF_VISTA_SLAB_ON_GRADE"))
    assert res["status"] == "PASS" and res["inputs"] == _df("DF_VISTA_SLAB_ON_GRADE")["downstream"]["inputs"]


@pytest.mark.parametrize("inputs", [None, {}, {"slab_length_ft": 8.5}, {"pad_length_ft": 8.5, "pad_width_ft": 4.0}])
def test_downstream_without_sufficient_inputs_reports_input_missing(inputs):
    case = copy.deepcopy(_df("DF_VISTA_EQUIPMENT_PAD"))
    if inputs is None:
        case["downstream"].pop("inputs")
    else:
        case["downstream"]["inputs"] = inputs
    res = DF.run_case(case)
    assert res["status"] == INPUT_MISSING and res["truth_rows"] == 0 and res["rows"] == []
