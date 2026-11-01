"""Pads on the Classic Slab on Grade engine: drawn reinforcement, pad type and
turned-down edges (2026-10-23). Offline, $0, no model calls.

Two kinds of test, kept apart on purpose:
* ENGINE (ideal inputs): confirmed drawing facts go straight into the pinned
  Classic engine — proves the engineering and PRO's row mapping, not the AI.
* ROUTED: a Vision structure + a stubbed schema-extraction answer (no model
  call) through the real dispatcher, bridge, adapter, calculator and records —
  proves routing, classification, withholding, evidence and review.
Neither is an end-to-end AI result (G10 and the 1/S3 pad have no cached AI answers).

The two AT&T pads used here have turned-down edges, the same callout and the
same edge width but different confirmed counts and hook legs (one total depth
1'-6", one 4" + 1'-0" = 16"). Nothing in the extracted parameters tells them
apart, so both must be withheld for estimator review, never calculated.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

import src.parametric_dispatcher as PD  # noqa: E402
from src.bar_takeoff import convert_barlist_to_records  # noqa: E402
from src.engine_review import describe  # noqa: E402
from src.param_solver_bridge import params_to_solver_dims  # noqa: E402
from src.parametric_plans import solve_by_code  # noqa: E402
from src.rebar_calculator import generate_full_barlist  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
G10_NOTE = '#4 REINFORCING BAR @ 12" O.C. EACH WAY'
G10_BBOX = [600, 740, 250, 40]

# G10 pad A (page 1 plan + section)
G10_A = {
    "structure_label": "NEW AT&T WALK-UP-CABINET (W.U.C.) ON CONCRETE PAD",
    "pad_length": "8'-6\"", "pad_width": "6'-6\"", "pad_thickness": "8\"",
    "mats": [{"bar_size": "#4", "spacing": "12\"", "distribution": "EACH WAY",
              "verbatim": G10_NOTE, "evidence_view": "SECTION"}],
    "edge_condition": "thickened_edge", "footing_depth": "1'-6\"",
    "dowels": [], "cover_notes": [], "notes": [],
}
# G10 pad B (page 2 plan only, no reinforcement shown)
G10_B = {
    "structure_label": "NEW CONCRETE PAD", "pad_length": "8'-6\"", "pad_width": "4'-0\"",
    "pad_thickness": "", "mats": [], "edge_condition": "unknown", "footing_depth": "",
    "dowels": [], "cover_notes": [], "notes": [],
}
# 1/S3 AT&T pad: the existing gold params instance (read from its drawing, 2026-07-25)
S3 = json.loads((REPO / "data/gold/params/1.s3.concrete.pad.equipment_pad.json").read_text())


def _struct(ref, label, note, bbox=None, dims=None, size="#4", spacing="12in"):
    c = {"bar_type": "grid", "bar_size": size, "spacing": spacing, "spacing_direction": "each way",
         "location": "pad mat", "evidence_text": note}
    if bbox:
        c["row_bbox"] = list(bbox)
        c["_coordinate_provenance"] = [{"pointer": "/structures/0/rebar_callouts/0/row_bbox",
                                        "target_frame": "page_1:raster"}]
    return {"structure_ref": ref, "structure_label": label, "element_type": "equipment_pad",
            "dimensions": dims or {"length": "8-6", "width": "6-6"}, "rebar_callouts": [c] if note else []}


def g10_a_struct():
    return _struct("Pad A", "New AT&T walk-up-cabinet (W.U.C.) on concrete pad", G10_NOTE, G10_BBOX)


def s3_struct():
    return _struct("Pad 1/S3", "New AT&T 102\" x 72\" x 60\" W.U.C. on new concrete pad",
                   S3["mats"][0]["verbatim"], [560, 1150, 240, 60], {"length": "8-6", "width": "4-1"})


def g10_b_struct():
    return _struct("Pad B", "New AT&T 30 kW AC Generac generator on concrete pad", None,
                   dims={"length": "8-6", "width": "4-0"})


def _route(structs, params_by_ref, page=1):
    calls = []

    def stub(struct, archetype):
        calls.append((struct.get("structure_ref"), archetype))
        return {"params": copy.deepcopy(params_by_ref[struct["structure_ref"]]),
                "problems": [], "conflicts": [], "needs_review": False}

    out = PD.apply_parametric_solvers({"structures": copy.deepcopy(structs)}, None, param_extractor=stub)
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "T", page)]
    return out, recs, calls


def _flat(params):
    return dict(copy.deepcopy(params), edge_condition="flat", footing_depth="")


# ── ENGINE: confirmed inputs ──────────────────────────────────────────────────

def _engine_records(dims):
    r = solve_by_code("VISTA_EQUIPMENT_PAD", dims)
    st = {"structure_ref": "X", "structure_label": "pad", "dimensions": {"length": "8-6", "width": "6-6"},
          "rebar_callouts": [dict(c, parametric_plan="VISTA_EQUIPMENT_PAD") for c in r.bar_rows]}
    return [x.model_dump() for x in convert_barlist_to_records(generate_full_barlist({"structures": [st]}), "T", 1)]


def test_engine_g10_confirmed_inputs_give_7_and_9_u_bars_with_1_0_legs():
    recs = _engine_records(dict(L_ft=8.5, W_ft=6.5, T_in=8.0, bar_size="#4", spacing_in=12.0,
                                structure_family="att_hooked_pad", mat_ends="hook both ends",
                                hooked_edge_depth_in=18.0, hooked_edge_depth_source="from drawing"))
    got = sorted((int(r["quantity"]), r["bar_shape"], r["dim_a"], r["dim_b"], r["dim_g"], r["cut_length"])
                 for r in recs)
    # B is the main segment and the cut equals Classic's own total (legs counted once)
    assert got == [(7, "u_bar", "1-0", "8-0", "1-0", "9-10"), (9, "u_bar", "1-0", "6-0", "1-0", "7-10")]


def test_engine_hook_rule_from_total_depth_is_general():
    """MAT_HOOK_LEG_FROM_EDGE_DEPTH (leg = total depth - 6"): 16" total -> 0'-10" legs.
    Only the hook geometry is asserted; this pad's count rule is still pending."""
    recs = _engine_records(dict(L_ft=8.5, W_ft=49 / 12, T_in=6.0, bar_size="#4", spacing_in=12.0,
                                mat_ends="hook both ends", hooked_edge_depth_in=16.0,
                                hooked_edge_depth_source="from drawing"))
    assert {(r["dim_a"], r["dim_g"]) for r in recs} == {("0-10", "0-10")}


# ── AT&T is context only; turned-down edges without total depth are withheld ──

@pytest.mark.parametrize("name,struct,params", [
    ("G10 pad A", g10_a_struct, G10_A),
    ("1/S3 pad", s3_struct, S3),
])
def test_att_turned_down_pads_are_withheld_for_estimator_review(name, struct, params):
    st = struct()
    out, recs, calls = _route([st], {st["structure_ref"]: params})
    s = out["structures"][0]
    assert recs == [], f"{name}: no calculated barlist"
    assert not s.get("parametric_plan") and s["rebar_callouts"] == []
    refusal = s["engine_refusal"]
    assert refusal["status"] == PD.INPUT_BLOCKED and refusal["plan_code"] == "VISTA_EQUIPMENT_PAD"
    assert "total concrete depth at the edge is not established" in refusal["reason"]
    problems = " | ".join(refusal["problems"])
    assert "depth below the slab" in problems and "estimator to supply the total edge depth" in problems
    assert "AT&T pad: the drawing does not establish which AT&T pad count rule applies" in problems
    # nothing selected a count rule or a hook depth
    px = s["param_extraction"]
    assert px["provenance"]["structure_family"] == "UNRESOLVED"
    assert px["provenance"]["hooked_edge_depth_in"] == "UNRESOLVED"
    assert px["evidence"]["structure_context"].startswith("AT&T named:")
    # the drawing callout is preserved as evidence on the review item
    assert refusal["withheld_callouts"][0]["evidence_text"] == st["rebar_callouts"][0]["evidence_text"]
    assert refusal["withheld_callouts"][0]["row_bbox"] == st["rebar_callouts"][0]["row_bbox"]


def test_both_att_pads_get_identical_treatment():
    a = params_to_solver_dims("VISTA_EQUIPMENT_PAD", G10_A, context={"labels": ["New AT&T pad"]})
    b = params_to_solver_dims("VISTA_EQUIPMENT_PAD", S3, context={"labels": ["New AT&T pad"]})
    for d in (a, b):
        assert "structure_family" not in d and "hooked_edge_depth_in" not in d and d["_withhold"]
        assert d["mat_ends"] == "hook both ends"      # drawn: bars turn down at the edge
        assert (d["bar_size"], d["spacing_in"]) == ("#4", 12.0)


@pytest.mark.parametrize("depth", ["", "1'-6\"", "1'-0\"", "16\"", "SEE DETAIL"])
def test_no_edge_depth_ever_reaches_the_engine(depth):
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", dict(G10_A, footing_depth=depth))
    assert "hooked_edge_depth_in" not in d and "hooked_edge_depth_source" not in d and d["_withhold"]
    st = g10_a_struct()
    _, recs, _ = _route([st], {"Pad A": dict(G10_A, footing_depth=depth)})
    assert recs == []


def test_withheld_pad_message_says_structures_and_cage_wording_is_unchanged():
    st = g10_a_struct()
    out, _, _ = _route([st], {"Pad A": G10_A})
    pad_item = out["structures"][0]["engine_refusal"]
    assert "1 structure(s) withheld" in describe([pad_item])
    cage_item = {"plan_code": "CAGE_DRILLED_PIER", "structure_ref": "P1", "status": "ENGINE_REFUSED",
                 "reason": "x", "problems": []}
    assert "1 cage(s) withheld" in describe([cage_item])


# ── drawn reinforcement is never replaced (flat-edge pads do get engine rows) ──

def test_flat_edge_pad_keeps_drawn_5_at_10():
    p = _flat(G10_A)
    p["mats"][0].update(bar_size="#5", spacing='10"', verbatim='#5 @ 10" O.C. EACH WAY')
    st = _struct("Pad A", "New concrete pad", '#5 @ 10" O.C. EACH WAY', G10_BBOX, size="#5", spacing="10in")
    out, recs, _ = _route([st], {"Pad A": p})
    assert out["structures"][0]["parametric_plan"] == "VISTA_EQUIPMENT_PAD"
    assert recs and {r["bar_size"] for r in recs} == {"#5"}
    assert all("@10oc" in r["description"] and "@12" not in r["description"] for r in recs)
    assert all(r["evidence_text"] == '#5 @ 10" O.C. EACH WAY' and list(r["bbox_xywh"]) == G10_BBOX for r in recs)


def test_turned_down_pad_drawn_5_at_10_is_withheld_never_4_at_12():
    p = copy.deepcopy(G10_A)
    p["mats"][0].update(bar_size="#5", spacing='10"', verbatim='#5 @ 10" O.C. EACH WAY')
    out, recs, _ = _route([g10_a_struct()], {"Pad A": p})
    assert recs == [] and out["structures"][0]["engine_refusal"]


def test_geometry_without_drawn_reinforcement_never_runs_the_engine():
    assert solve_by_code("VISTA_EQUIPMENT_PAD", dict(L_ft=8.5, W_ft=6.5, T_in=8.0)) is None
    p = _flat(G10_A)
    p["mats"] = []
    out, recs, _ = _route([_struct("Pad A", "New concrete pad", None)], {"Pad A": p})
    s = out["structures"][0]
    assert recs == [] and not s.get("parametric_plan")
    assert s["needs_review"] and any("no mat bar size/spacing" in r for r in s["param_extraction"]["review"])


def test_conflicting_drawn_reinforcement_refuses():
    p = _flat(G10_A)
    p["mats"].append({"bar_size": "#5", "spacing": '10"', "distribution": "EACH WAY",
                      "verbatim": '#5 @ 10" O.C. EACH WAY', "evidence_view": "PLAN"})
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", p)
    assert "bar_size" not in d and any("disagree" in r for r in d["_review"])


# ── mat count ─────────────────────────────────────────────────────────────────

def test_unstated_mat_count_is_flagged_on_the_rows():
    _, recs, _ = _route([_struct("Pad A", "New concrete pad", G10_NOTE, G10_BBOX)], {"Pad A": _flat(G10_A)})
    assert recs and all(r["needs_review"] and "mat count not stated" in r["needs_review_reason"] for r in recs)


def test_contradictory_mat_count_refuses():
    p = _flat(G10_A)
    p["mats"][0]["verbatim"] = '#4 @ 12" EACH WAY, SINGLE MAT, T&B'
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", p)
    assert "bar_size" not in d and any("both single and double" in r for r in d["_review"])


# ── pad B does not inherit pad A ──────────────────────────────────────────────

def test_pad_b_alone_gets_no_reinforcement_and_is_flagged():
    out, recs, _ = _route([g10_b_struct()], {"Pad B": G10_B}, page=2)
    s = out["structures"][0]
    assert recs == [] and not s.get("parametric_plan")
    assert s["needs_review"] and any("no mat bar size/spacing" in r for r in s["param_extraction"]["review"])
    # It is now also one explicit review item in the channel the PRO app reads
    # (GET /engine-review), carrying the extraction's own reason; it owns no bars.
    item = s["engine_refusal"]
    assert item["status"] == "REINFORCEMENT_NOT_SHOWN" and item["withholds_bars"] is False
    assert item["fabrication_rows"] == 0
    assert any("no mat bar size/spacing" in p for p in item["problems"])


def test_pad_b_next_to_a_resolvable_pad_still_inherits_nothing():
    a = _struct("Pad A", "New concrete pad", G10_NOTE, G10_BBOX)
    out, recs, calls = _route([a, g10_b_struct()], {"Pad A": _flat(G10_A), "Pad B": G10_B})
    pa, pb = out["structures"]
    assert sorted(calls) == [("Pad A", "equipment_pad"), ("Pad B", "equipment_pad")]
    assert pa["parametric_plan"] == "VISTA_EQUIPMENT_PAD" and not pb.get("parametric_plan")
    assert pb["rebar_callouts"] == [] and {r["structure_ref"] for r in recs} == {"Pad A"}


# ── evidence on engine rows ───────────────────────────────────────────────────

def test_engine_rows_keep_the_drawing_note_bbox_and_review_reasons():
    _, recs, _ = _route([_struct("Pad A", "New concrete pad", G10_NOTE, G10_BBOX)], {"Pad A": _flat(G10_A)})
    for r in recs:
        assert r["evidence_text"] == G10_NOTE and list(r["bbox_xywh"]) == G10_BBOX
        assert "@12oc" in r["description"] and "@12oc" not in r["evidence_text"]
        assert "structure type not set" in r["needs_review_reason"]          # Classic count note


def test_engine_rows_never_take_an_unrelated_callout_as_evidence():
    p = _flat(G10_A)
    p["mats"][0].update(bar_size="#5", spacing='10"', verbatim='#5 @ 10" O.C. EACH WAY')
    _, recs, _ = _route([_struct("Pad A", "New concrete pad", G10_NOTE, G10_BBOX)], {"Pad A": p})
    for r in recs:
        assert r["bar_size"] == "#5" and r["evidence_text"] == '#5 @ 10" O.C. EACH WAY' and r["bbox_xywh"] is None
        assert "engine_row_evidence_location_unavailable" in r["needs_review_reason"]


# ── pad-type classification rules ─────────────────────────────────────────────

def _family(params, labels=()):
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", params, context={"labels": list(labels)})
    return d.get("structure_family"), d.get("_review", [])


def _swbd(verbatim, label="SWBD FOUNDATION PLAN"):
    return {"structure_label": label, "pad_length": "10'-0\"", "pad_width": "6'-0\"", "pad_thickness": "1'-10\"",
            "mats": [{"bar_size": "#5", "spacing": "12\"", "distribution": "EW", "verbatim": verbatim,
                      "evidence_view": "SECTION A"}],
            "edge_condition": "unknown", "footing_depth": "", "dowels": [], "cover_notes": [], "notes": []}


def test_switchboard_needs_an_explicit_double_mat():
    assert _family(_swbd("#5 @ 12 EW T&B"))[0] == "equipment_double_mat_pad"
    assert _family(_swbd("#5 @ 12 EW TOP AND BOTTOM", label="TRANSFORMER PAD"))[0] == "equipment_double_mat_pad"
    fam, review = _family(_swbd("#5 @ 12 EW"))
    assert fam is None and any("no explicit double mat" in r for r in review)


@pytest.mark.parametrize("edge", ["thickened_edge", "footing", "flat", "unknown"])
def test_att_never_selects_a_count_rule(edge):
    fam, review = _family(dict(G10_A, edge_condition=edge), ["New AT&T walk-up cabinet"])
    assert fam is None and any("AT&T pad: the drawing does not establish" in r for r in review)


@pytest.mark.parametrize("labels", [["SWBD pad"], ["slab on grade"]])
def test_conflicting_cues_stay_unknown(labels):
    fam, review = _family(_flat(G10_A), labels)
    assert fam is None and any("structure type left unknown" in r for r in review)


def test_g01_slab_on_grade_unchanged():
    from tests.test_slab_classic_parity import G01_PARAMS
    for plan in ("VISTA_SLAB_ON_GRADE", "VISTA_EQUIPMENT_PAD"):
        d = params_to_solver_dims(plan, G01_PARAMS)
        assert d["structure_family"] == "slab_on_grade" and "_withhold" not in d and "mat_ends" not in d


def test_routing_code_names_no_benchmark_structure():
    """No slab/pad benchmark identity in routing code. (Pre-existing cage comments cite
    G06/G07 as provenance and "1/S3.1"-style detail references; neither is pad routing.)"""
    import re
    names = re.compile(r"\bG(?:0[1-3]|0[89]|10)\b|\b1/S3\b(?!\.\d)|2slab|att_2slab|pad_1s3|swbd_pg1|"
                       r"swbd2a|sog_20x31|equipment_floor")
    for f in ("src/param_solver_bridge.py", "src/parametric_dispatcher.py", "src/vista_engine_adapter.py",
              "src/engine_evidence.py"):
        assert not names.search((REPO / f).read_text()), f


# ── opt-in extra extraction (default OFF) ─────────────────────────────────────

def _parsed_dims_struct():
    return _struct("Pad A", "New concrete pad", G10_NOTE, G10_BBOX,
                   dims={"length": "8'-6\"", "width": "6'-6\"", "thickness": "8\""})


def test_extra_extraction_is_off_by_default(monkeypatch):
    monkeypatch.delenv(PD.SLAB_PAD_FALLBACK_ENV, raising=False)
    out, _, calls = _route([_parsed_dims_struct()], {"Pad A": _flat(G10_A)})
    assert calls == [] and not out["structures"][0].get("parametric_plan")


def test_extra_extraction_runs_only_when_enabled(monkeypatch):
    monkeypatch.setenv(PD.SLAB_PAD_FALLBACK_ENV, "1")
    out, recs, calls = _route([_parsed_dims_struct()], {"Pad A": _flat(G10_A)})
    s = out["structures"][0]
    assert calls == [("Pad A", "equipment_pad")] and s["slab_pad_fallback"]
    assert s["parametric_plan"] == "VISTA_EQUIPMENT_PAD" and recs
