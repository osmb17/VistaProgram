"""Headwall / standard-plan baseline fixes (2026-10-28).

Uses only entry points that exist before and after the change (dispatcher,
calculator, records, export, validate), so this file also runs on bec7886
and shows the original behavior failing there.

Recorded inputs: tests/fixtures/headwall_baseline (live Opus 5.5 reads of the
D89A Schoolhouse Rd layout with the estimator's answers redacted, and of LA4531
detail 64). Every assertion is a rule — shape identity, legs carried, flags,
labels — never an estimator quantity or length.
"""
from __future__ import annotations

import copy
import csv
import json
import math
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.caltrans_headwall import solve_d89a_headwall
from src.export import export_all
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist
from src.validate import clean_raw

FIX = Path(__file__).parent / "fixtures" / "headwall_baseline"
_load = lambda n: json.loads((FIX / n).read_text())
D89A = _load("d89a_8ft_bar_takeoff.json")
LA4531 = [_load(f"la4531_bar_takeoff_{i}.json") for i in (1, 2, 3)]
LA4531_INVENTORY = _load("la4531_structures_page_1.json")


def _run(extracted, tmp_path):
    """dispatcher -> calculator -> records -> export. Returns (structs, csv rows, review rows)."""
    res = apply_parametric_solvers(copy.deepcopy(extracted), None)
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(res)), "T", 1)
    items = [dict(page_number=1, **s["engine_refusal"]) for s in res["structures"]
             if isinstance(s.get("engine_refusal"), dict)]
    export_all([], tmp_path, bar_records=recs, engine_review=items)
    rd = lambda n: list(csv.DictReader(open(tmp_path / n))) if (tmp_path / n).exists() else []
    return res["structures"], rd("barlist.csv"), rd("engine_review.csv")


def _job(structs):
    return {"job_id": "T", "structures": copy.deepcopy(structs)}


def _geo(row):
    return json.loads(row.get("EngineGeometryJson") or "{}")


def _prov(row):
    return json.loads(row.get("FieldProvenanceJson") or "{}")


def _inches(text):
    if not text:
        return None
    ft, _, inch = text.partition("-")
    return int(ft) * 12 + float(inch or 0)


# ── Fix 1: classification and unsupported standard plans ─────────────────────

@pytest.mark.parametrize("et", ["headwall", "wingwall", "box_culvert", "drainage_inlet"])
def test_detected_drainage_types_are_not_downgraded(et):
    raw = {"element_type": et, "element_label": "x", "evidence_text": "HEADWALL PER STD", "confidence": 0.9}
    assert clean_raw(raw)["element_type"] == et


def test_inventory_keeps_the_la4531_headwalls():
    kept = [clean_raw(s)["element_type"] for s in LA4531_INVENTORY["structures"]]
    assert kept.count("headwall") == 2 and "box_culvert" in kept


def test_made_up_types_still_become_unknown():
    assert clean_raw({"element_type": "spaceship", "evidence_text": "x", "confidence": 0.9})["element_type"] == "unknown"


def test_la4531_unsolvable_plans_become_explicit_review_items(tmp_path, monkeypatch):
    # The wingwall template must not be run for a D-85 headwall.
    from src import vista_engine_adapter as VA
    monkeypatch.setattr(VA.VistaTemplateSolver, "solve",
                        lambda *a, **k: pytest.fail("wingwall template forced onto a headwall"))
    structs, bars, review = _run(_job([s for x in LA4531 for s in x["structures"]]), tmp_path)
    assert bars == []                                                    # nothing speculative
    statuses = sorted(r["Status"] for r in review)
    assert statuses == ["STANDARD_PLAN_INCOMPATIBLE", "STANDARD_PLAN_INCOMPATIBLE", "STANDARD_PLAN_UNSUPPORTED"]
    for r in review:
        assert r["FabricationRows"] == "0" and r["ApprovalReady"] == "False" and r["ReviewRequired"] == "True"
    hw = [s["engine_refusal"] for s in structs if s["engine_refusal"]["status"] == "STANDARD_PLAN_INCOMPATIBLE"]
    for item in hw:
        assert item["structure_kind"] == "headwall" and item["plan_code"] == "VISTA_WINGWALL"
        assert "D85" in item["plan_reference"] and item["standard_plan_references"][0]["type"] == "D"
        assert item["extracted_params"]["dimensions"]["height"] == "6-0"      # parameters kept
        assert item["extracted_params"]["dimensions"]["length"] == "24-0"
        assert item["evidence"]["source_details"]                              # drawing evidence kept
    box = next(s["engine_refusal"] for s in structs if s["engine_refusal"]["status"] == "STANDARD_PLAN_UNSUPPORTED")
    assert "3053-0" in box["plan_reference"]


def _plain(label, details, et="headwall", **extra):
    return {"structure_ref": "D1", "structure_label": label, "element_type": et, "source_details": details,
            "dimensions": {}, "rebar_callouts": [], **extra}


@pytest.mark.parametrize("struct, status", [
    (_plain("Headwall", "Headwall per standard plan, see civil sheets"), "STANDARD_PLAN_REFERENCE_INCOMPLETE"),
    (_plain("Headwall", "HEADWALL PER CALTRANS STD PLAN D89A"), "STANDARD_PLAN_INPUTS_MISSING"),
    (_plain("Headwall D89A", "D89A headwall", caltrans_params={"plan_code": "D89A", "L_ft": 12, "D_in": 24, "H_in": 59}),
     "STANDARD_PLAN_SOLVER_REFUSED"),
    (_plain("Wingwall", "WINGWALL PER CALTRANS STD PLAN D85 TYPE D", et="wingwall"), "STANDARD_PLAN_INPUTS_MISSING"),
    (_plain("Inlet", "INLET PER APWA STD PLAN 300-2", et="drainage_inlet"), "STANDARD_PLAN_UNSUPPORTED"),
], ids=["no_plan_number", "supported_inputs_missing", "solver_refused", "wingwall_compatible", "unsupported"])
def test_standard_plan_review_statuses(struct, status, tmp_path):
    structs, bars, review = _run(_job([struct]), tmp_path)
    assert bars == [] and [r["Status"] for r in review] == [status]


def test_drawn_reinforcement_is_used_not_replaced_by_a_review_item(tmp_path):
    s = _plain("Headwall", "HEADWALL PER CALTRANS STD PLAN D85 TYPE D",
               dimensions={"length": "24-0", "width": "1-0", "thickness": "6-0"},
               rebar_callouts=[{"bar_size": "#4", "quantity": 8, "bar_type": "fixed_qty", "spacing": None,
                                "location": "wall horizontal", "dim_b": "23-8", "shape_type": "straight",
                                "bar_marks": [], "evidence_text": "8 #4 X 23-8"}])
    structs, bars, review = _run(_job([s]), tmp_path)
    assert review == [] and len(bars) == 1


# ── Fix 2: solver geometry survives to the exported barlist ───────────────────

@pytest.fixture
def d89a_rows(tmp_path):
    _, bars, _ = _run(_job(D89A["structures"]), tmp_path)
    by = {}
    for r in bars:
        by.setdefault((r["BarMark"], r["Location"]), r)
    return bars, by


def test_d89a_every_row_carries_its_solver_shape(d89a_rows):
    bars, _ = d89a_rows
    assert len(bars) == 11
    assert {_geo(r).get("shape") for r in bars} == {"straight", "u_bar", "ring", "c_bar", "standee"}
    assert not [r for r in bars if r["BarShape"] == "right_angle"]       # no bend invented from location words


def test_straight_bars_are_straight(d89a_rows):
    bars, _ = d89a_rows
    straight = [r for r in bars if _geo(r).get("shape") == "straight"]
    assert len(straight) == sum(1 for r in solve_d89a_headwall(8, 36, 71)
                                if (r.get("engine_geometry") or {"shape": "straight"})["shape"] == "straight"
                                and not r.get("shape_type"))
    for r in straight:
        assert (r["BarShape"], r["BendType"]) == ("straight", "0")
        assert r["DimA"] in ("", None) and r["DimG"] in ("", None)
        assert _inches(r["CutLength"]) == _geo(r)["length_in"] == _inches(r["DimB"])


def test_u_bar_legs_and_gut(d89a_rows):
    _, by = d89a_rows
    r = by[("401", "wall spreaders")]
    g = _geo(r)["legs_in"]
    assert (r["BarShape"], r["BendType"]) == ("u_bar", "2")
    assert (_inches(r["DimA"]), _inches(r["DimB"]), _inches(r["DimG"])) == (g["A"], g["B"], g["G"])
    # cut = A + B + G less the same bend-chart deduction every PRO U-bar uses
    assert _inches(r["EstimatedCutLength"]) == g["A"] + g["B"] + g["G"]
    assert _inches(r["CutLength"]) == g["A"] + g["B"] + g["G"] - _inches(r["JipDeduction"])


def test_circular_hoop_keeps_diameter_and_lap(d89a_rows):
    _, by = d89a_rows
    r = by[("600", "pipe hoops")]
    g = _geo(r)
    assert r["BarShape"] == "ring" and g["shape"] == "ring"
    assert g["hoop_od_in"] and g["lap_in"] is not None
    assert _inches(r["CutLength"]) == round(math.pi * g["hoop_od_in"] + g["lap_in"])


def test_c_bar_keeps_both_legs_and_radius_without_a_made_up_cut_length(d89a_rows):
    _, by = d89a_rows
    r = by[("500", "wall vertical")]
    g = _geo(r)
    assert r["BarShape"] == "c_bar"
    assert set(g["legs_in"]) == {"B", "C", "D"} and g["bend_radius_in"]
    assert _inches(r["DimB"]) == g["legs_in"]["B"] and _inches(r["DimC"]) == g["legs_in"]["C"]
    assert r["CutLength"] in ("", None) and "engine_cut_length_not_modelled" in r["NeedsReviewReason"]


def test_standee_is_kept_with_its_stated_legs_and_open_cut_length(d89a_rows):
    _, by = d89a_rows
    r = by[("400", "standees")]
    assert r["BarShape"] == "standee" and r["CutLength"] in ("", None)
    assert "engine_geometry_not_modelled_feet" in r["NeedsReviewReason"]
    assert _inches(r["DimB"]) == _geo(r)["legs_in"]["B"]


def test_review_flags_are_preserved(d89a_rows):
    bars, _ = d89a_rows
    assert all(r["NeedsReview"] == "True" for r in bars)
    assert any("engine_row_evidence" in r["NeedsReviewReason"] for r in bars)


@pytest.mark.parametrize("L, D, H", [(8, 36, 71), (10, 48, 90)])
def test_no_solver_row_is_dropped_downstream(L, D, H, tmp_path):
    rows = solve_d89a_headwall(L, D, H)
    job = _job([{"structure_ref": "HW", "structure_label": "Headwall D89A", "element_type": "headwall",
                 "dimensions": {}, "rebar_callouts": [],
                 "caltrans_params": {"plan_code": "D89A", "L_ft": L, "D_in": D, "H_in": H}}])
    _, bars, _ = _run(job, tmp_path)
    assert len(bars) == len(rows)                     # e.g. standees were silently dropped before


def test_routing_shape_key_follows_the_geometry():
    # The HTML barlist draws from shape_type: a U spreader must not draw as a
    # rectangular hoop, a pipe hoop draws as a circular hoop.
    res = apply_parametric_solvers(_job(D89A["structures"]), None)
    recs = convert_barlist_to_records(generate_full_barlist(res), "T", 1)
    by = {r.bar_mark: r for r in recs if r.bar_mark in ("401", "600", "500", "400")}
    assert {m: by[m].shape_type for m in by} == {"401": "u_bar", "600": "circular_hoop",
                                                 "500": "c_bar", "400": "standee"}


def test_the_geometry_lane_is_generic(tmp_path):
    callout = {"quantity": 4, "bar_size": "#5", "bar_marks": ["X1"], "location": "anything",
               "description": "test", "source": "test_solver", "parametric_plan": "TEST_PLAN", "bar_type": "fixed_qty",
               "engine_geometry": {"shape": "u_bar", "legs_in": {"A": 12.0, "B": 30.0, "G": 12.0}}}
    job = _job([{"structure_ref": "S", "structure_label": "footing", "element_type": "footing",
                 "dimensions": {"length": "3-0", "width": "3-0"}, "rebar_callouts": [callout]}])
    _, bars, _ = _run(job, tmp_path)
    (r,) = bars
    assert (r["BarShape"], r["DimA"], r["DimB"], r["DimG"]) == ("u_bar", "1-0", "2-6", "1-0")


# ── Fix 3: company standards labelled, drawing conflicts flagged, values kept ─

def test_company_values_are_labelled_and_need_estimator_signoff(d89a_rows):
    bars, _ = d89a_rows
    for r in bars:
        p = _prov(r)
        assert p["job_inputs"]["class"] == "DRAWING"
        appr = p["approval"]
        assert appr["estimator_signoff_required"] is bool(appr["company_standard_fields"])
        assert set(appr["company_standard_fields"]) <= {k for k, v in p.items()
                                                        if isinstance(v, dict) and v.get("class") == "COMPANY_STANDARD"}
    tow = next(r for r in bars if r["Location"] == "top of wall")
    assert _prov(tow)["quantity"]["class"] == "STANDARD_PLAN"            # "#5, Tot 3" is printed


def test_drawing_conflicts_are_flagged_and_solver_values_kept(d89a_rows):
    bars, by = d89a_rows
    cbar = by[("500", "wall vertical")]
    bottom = next(r for r in bars if r["Location"] == "footing bottom transverse")
    solver = {r["location"]: r for r in solve_d89a_headwall(8, 36, 71)}
    assert int(cbar["Quantity"]) == next(r for r in solve_d89a_headwall(8, 36, 71)
                                         if r.get("bar_marks") == ["500"])["quantity"]
    assert int(bottom["Quantity"]) == solver["footing bottom transverse"]["quantity"]
    assert [c["field"] for c in _prov(cbar)["conflicts"]] == ["quantity"]
    assert [c["field"] for c in _prov(bottom)["conflicts"]] == ["placement"]
    for r in (cbar, bottom):
        assert "drawing_conflict_" in r["NeedsReviewReason"]
        assert _prov(r)["approval"]["approval_ready"] is False
    # rows the drawing does not contradict and whose geometry is complete are
    # approval-ready, but still need the estimator's sign-off for company values
    spreader = by[("401", "wall spreaders")]
    assert _prov(spreader)["approval"] == {**_prov(spreader)["approval"], "approval_ready": True,
                                           "estimator_signoff_required": True}


def _d89a_with_c(spacing, size="#5"):
    s = copy.deepcopy(D89A["structures"][0])
    s["rebar_callouts"] = [c for c in s["rebar_callouts"] if c.get("table_family") != "c"] + [
        {"bar_size": size, "quantity": None, "spacing": spacing, "location": "wall vertical c-bars",
         "bar_type": "grid", "table_family": "c", "evidence_text": f"\"c\" BARS {size} @ {spacing}"}]
    return _job([s])


def test_matching_drawing_spacing_is_not_a_conflict(tmp_path):
    q = next(r for r in solve_d89a_headwall(8, 36, 71) if r.get("bar_marks") == ["500"])["quantity"]
    spacing = f"{(96 - 6) / (q - 1):.1f}in"
    _, bars, _ = _run(_d89a_with_c(spacing), tmp_path)
    cbar = next(r for r in bars if r["BarMark"] == "500")
    assert "conflicts" not in _prov(cbar)


def test_bar_size_disagreement_is_a_conflict(tmp_path):
    _, bars, _ = _run(_d89a_with_c("9in", size="#6"), tmp_path)
    cbar = next(r for r in bars if r["BarMark"] == "500")
    assert "bar_size" in [c["field"] for c in _prov(cbar)["conflicts"]]
    assert cbar["BarSize"] == "#5"                                         # solver value kept
