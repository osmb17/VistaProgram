"""Switchboard pads, Phase 2: structured hooked double mats (2026-10-24).

Synthetic fixtures modelled on G03 (School Canyon SWBD, Section A): 10'-0" x
6'-0" x 1'-10" pad, "#5 @ 12 EW" top and bottom, both mats turned at both pad
faces, 2" CLR top / 3" CLR bottom / 3" CLR TYP sides, flat full-depth edge.
The private drawing and estimator barlist are not used.

A switchboard pad is solved by the pinned Classic Slab on Grade engine only
when the structured extraction confirms every input; anything missing or
ambiguous keeps the drawing's callouts (with evidence) and flags the pad.
Standees are never generated.
"""
from __future__ import annotations

import copy

import pytest

from src import parametric_dispatcher as PD
from src.archetype_schemas import get_schema
from src.param_solver_bridge import params_to_solver_dims

LAYER = {"direction": "each_way", "bar_size": "#5", "spacing": "12", "end_condition": "turned_both_ends",
         "end_leg": "", "verbatim": "#5 @ 12 EW", "evidence_view": "SECTION A"}
G03 = {
    "structure_label": "SWBD FOUNDATION PLAN",
    "pad_length": "10'-0\"", "pad_width": "6'-0\"", "pad_thickness": "1'-10\"",
    "mats": [{"bar_size": "#5", "spacing": "12", "distribution": "top & bottom each way",
              "verbatim": "#5 @ 12 EW", "evidence_view": "SECTION A"}],
    "edge_condition": "flat", "footing_depth": "", "dowels": [], "notes": [],
    "cover_notes": ["2\" CLR", "3\" CLR", "3\" CLR TYP"],
    "mat_layers": [dict(LAYER, layer="top", turn_direction="down"),
                   dict(LAYER, layer="bottom", turn_direction="up")],
    "clear_cover": {"top": "2\"", "bottom": "3\"", "sides": "3\"",
                    "verbatim": ["2\" CLR", "3\" CLR", "3\" CLR TYP"]},
    "edge_depth_total": "",
}
CALLOUTS = [
    {"bar_size": "#5", "spacing": "12", "location": "top mat", "evidence_text": "#5 @ 12 EW", "source_page": 1},
    {"bar_size": "#5", "spacing": "12", "location": "bottom mat", "evidence_text": "#5 @ 12 EW", "source_page": 1},
]


def _params(**over):
    p = copy.deepcopy(G03)
    p.update(over)
    return p


def _layers(top=None, bottom=None):
    return [{**LAYER, "layer": "top", "turn_direction": "down", **(top or {})},
            {**LAYER, "layer": "bottom", "turn_direction": "up", **(bottom or {})}]


def _struct(params=None, label="SWBD FOUNDATION PLAN", ref="A"):
    s = {"structure_ref": ref, "structure_label": label, "element_type": "equipment_pad",
         "rebar_callouts": copy.deepcopy(CALLOUTS), "dimensions": {}}
    if params is not None:
        s["pad_params"] = params
    return s


def _dispatch(struct, extractor=None):
    return PD.apply_parametric_solvers({"structures": [struct]}, None, param_extractor=extractor)["structures"][0]


def _rows(out):
    return sorted(((r["quantity"], r.get("dim_b"), r.get("dim_a"), r.get("dim_g")) for r in out["rebar_callouts"]),
                  key=lambda t: tuple("" if v is None else str(v) for v in t))


# ── schema ──────────────────────────────────────────────────────────────────

def test_schema_adds_optional_structured_fields_only():
    s = get_schema("equipment_pad")
    assert {"mat_layers", "clear_cover", "edge_depth_total"} <= set(s["properties"])
    assert s["required"] == ["pad_length", "pad_width", "pad_thickness", "mats", "edge_condition"]
    layer = s["properties"]["mat_layers"]["items"]
    assert layer["properties"]["end_condition"]["enum"] == ["straight", "turned_both_ends", "turned_one_end", "unknown"]
    assert layer["properties"]["layer"]["enum"] == ["top", "bottom", "single", "unknown"]


# ── bridge ──────────────────────────────────────────────────────────────────

def test_bridge_reads_the_structured_double_mat():
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", _params(), context={"labels": ["SWBD FOUNDATION PLAN"]})
    prov, ev = d["_provenance"], d["_evidence"]
    assert (d["L_ft"], d["W_ft"], d["T_in"]) == (10.0, 6.0, 22.0)
    assert (d["bar_size"], d["spacing_in"], d["mats"], d["cover_in"]) == ("#5", 12.0, "double", 3.0)
    assert (d["mat_ends"], d["bottom_mat_ends"]) == ("hook both ends", "hook both ends")
    assert (d["hooked_edge_depth_in"], d["hooked_edge_depth_source"]) == (22.0, "from drawing")
    assert d["structure_family"] == "equipment_double_mat_pad"
    assert all(prov[k] == "OBSERVED" for k in ("bar_size", "mats", "cover_in", "mat_ends", "bottom_mat_ends",
                                               "hooked_edge_depth_in", "structure_family"))
    assert "flat full-depth edge" in ev["hooked_edge_depth_in"]
    assert ev["top_clear_in"].startswith("top clear 2\"") and ev["bottom_clear_in"].startswith("bottom clear 3\"")
    assert "SECTION A" in ev["mats"] and "_withhold" not in d
    assert not any(k.startswith("standee") for k in d)


def test_switchboard_siblings_name_the_family():
    d = params_to_solver_dims("VISTA_EQUIPMENT_PAD", _params(structure_label="SWBD2A"), context={"labels": ["SWBD2A"]})
    assert d["structure_family"] == "equipment_double_mat_pad"


def test_without_layers_the_legacy_reading_is_unchanged():
    legacy = {k: v for k, v in G03.items() if k not in ("mat_layers", "clear_cover", "edge_depth_total")}
    a = params_to_solver_dims("VISTA_EQUIPMENT_PAD", copy.deepcopy(legacy))
    b = params_to_solver_dims("VISTA_EQUIPMENT_PAD", dict(copy.deepcopy(legacy), mat_layers=[]))
    assert a == b
    assert "mat_ends" not in a                      # legacy: flat edge never turns bars


# ── solved switchboard pads ─────────────────────────────────────────────────

def test_g03_synthetic_is_solved_as_a_hooked_double_mat():
    out = _dispatch(_struct(_params()))
    review = out["switchboard_pad_review"]
    assert review["status"] == "SOLVED" and out["parametric_plan"] == "VISTA_EQUIPMENT_PAD"
    # Classic reference for these inputs: 12 / 20 U, B 9-6 / 5-6, legs 1-4.
    assert _rows(out) == [(12, "9-6", "1-4", "1-4"), (20, "5-6", "1-4", "1-4")]
    assert {r["description"].split("= ")[-1] for r in out["rebar_callouts"]} == {"11'-11\" cut", "7'-11\" cut"}
    for r in out["rebar_callouts"]:
        assert r["drawing_evidence"]["status"] == "MATCHED" and r["drawing_evidence"]["text"] == "#5 @ 12 EW"
        assert "standee" not in r["description"].lower()
    assert review["standees"] == PD.SWITCHBOARD_STANDEES_WITHHELD and out["needs_review"] is True
    assert review["structured_params"]["mat_layers"][0]["verbatim"] == "#5 @ 12 EW"


def test_explicit_total_edge_depth_on_a_thickened_edge():
    out = _dispatch(_struct(_params(edge_condition="thickened_edge", edge_depth_total="1'-6\"")))
    assert out["switchboard_pad_review"]["status"] == "SOLVED"
    assert {r["dim_a"] for r in out["rebar_callouts"]} == {"1-0"}      # 18" - 6"


def test_dimensioned_legs_without_an_edge_depth():
    lg = {"end_leg": "1'-4\""}
    out = _dispatch(_struct(_params(edge_condition="unknown", mat_layers=_layers(lg, lg))))
    assert out["switchboard_pad_review"]["status"] == "SOLVED"
    assert {r["dim_a"] for r in out["rebar_callouts"]} == {"1-4"}
    assert out["switchboard_pad_review"]["provenance"]["hook_leg_provenance"] == "OBSERVED"


def test_straight_double_mat():
    st = {"end_condition": "straight", "turn_direction": "not_applicable"}
    out = _dispatch(_struct(_params(mat_layers=_layers(st, st))))
    assert out["switchboard_pad_review"]["status"] == "SOLVED"
    assert _rows(out) == [(12, "9-6", None, None), (20, "5-6", None, None)]


def test_top_turned_bottom_straight():
    out = _dispatch(_struct(_params(mat_layers=_layers(None, {"end_condition": "straight"}))))
    assert out["switchboard_pad_review"]["status"] == "SOLVED"
    want = [(6, "9-6", "1-4", "1-4"), (6, "9-6", None, None), (10, "5-6", "1-4", "1-4"), (10, "5-6", None, None)]
    assert _rows(out) == sorted(want, key=lambda t: tuple("" if v is None else str(v) for v in t))


def test_extractor_supplies_the_structured_params():
    calls = []

    def extractor(struct, archetype):
        calls.append(archetype)
        return {"params": _params()}

    out = _dispatch(_struct(None), extractor)
    assert calls == ["equipment_pad"] and out["switchboard_pad_review"]["status"] == "SOLVED"


# ── withheld for estimator review ───────────────────────────────────────────

@pytest.mark.parametrize("over,why", [
    (dict(clear_cover={"top": "2\"", "bottom": "3\"", "sides": "", "verbatim": []}, cover_notes=[]),
     "cover_in not confirmed"),
    (dict(pad_thickness=""), "T_in not confirmed"),
    (dict(edge_condition="thickened_edge", footing_depth="1'-0\""), "total concrete depth at the edge"),
    (dict(mat_layers=_layers(None, {"end_condition": "unknown"})), "end treatment is not drawn clearly"),
    (dict(mat_layers=[dict(LAYER, layer="unknown"), dict(LAYER, layer="unknown")]), "mats not confirmed"),
    (dict(mat_layers=_layers(None, {"bar_size": "#4"})), "bar_size not confirmed"),
    (dict(mat_layers=_layers({"direction": "long_direction"}, {"direction": "long_direction"})),
     "bar_size not confirmed"),
    (dict(mat_layers=[dict(LAYER, layer="single")]), "switchboard pads are solved only as double mats"),
    (dict(clear_cover={"top": "", "bottom": "", "sides": "3\"", "verbatim": []}, cover_notes=["4\" CLR TYP"]),
     "cover_in not confirmed"),
    (dict(structure_label="AT&T / SWBD pad"), "structure_family not confirmed"),
])
def test_missing_or_ambiguous_inputs_keep_the_callouts(over, why):
    out = _dispatch(_struct(_params(**over)))
    review = out["switchboard_pad_review"]
    assert review["status"] == "INPUT_UNRESOLVED", review
    assert any(why in b for b in review["blocking"]), review["blocking"]
    assert "parametric_plan" not in out and out["needs_review"] is True
    for got, want in zip(out["rebar_callouts"], CALLOUTS):       # drawing callouts and evidence kept
        assert {k: v for k, v in got.items() if not k.startswith("needs_review")} == want
        assert PD.SWITCHBOARD_PAD_REVIEW in got["needs_review_reason"]
    assert review["structured_params"]["pad_length"] == "10'-0\""


def test_no_structured_params_keeps_phase1_behaviour():
    out = _dispatch(_struct(None))
    assert out["switchboard_pad_review"]["status"] == "NO_SOLVER"
    assert "parametric_plan" not in out


def test_extractor_failure_keeps_phase1_behaviour():
    def boom(struct, archetype):
        raise RuntimeError("model unavailable")

    out = _dispatch(_struct(None), boom)
    assert out["switchboard_pad_review"]["status"] == "NO_SOLVER"


def test_gate_lists_every_missing_input():
    problems = PD.switchboard_pad_gate({"_provenance": {}})
    for key in ("L_ft", "W_ft", "T_in", "bar_size", "spacing_in", "mats", "cover_in", "mat_ends", "structure_family"):
        assert any(p.startswith(key) for p in problems), key
