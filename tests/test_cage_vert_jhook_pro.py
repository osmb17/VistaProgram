"""PRO consumption of the provisional circular-cage J-hook (cnstruct_v1 PR #11).

The Oct-27 light-pole pier ("Xerox Scan", UCSB) prints

    "#5 VERTICAL REBAR TYPICAL OF 4; STANDARD 180° J-HOOK AT BOTTOM OF VERTICAL REBAR"

The vendored Classic Circular Cage engine now has an opt-in ``vert_hook`` input
("180 J-hook bottom") that builds the vertical as a provisional single-ended
``Hook`` shape: straight body B kept, no bend type, no hook leg unless drawn, and
the cut length WITHHELD (stored 0.0). The bridge sets ``vert_hook`` only behind
``CNSTRUCT_CAGE_VERT_JHOOK`` and only for an unambiguous bottom 180° J-hook.

All replays use the committed cached model reads in tests/fixtures/cage_xerox_1027
and tests/fixtures/g06_*; no model is called.
"""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import (ENGINE_CUT_WITHHELD_TOKEN, build_contract, classic_payload,
                             engine_cut_withheld, run_classic_engine)
from src.param_solver_bridge import VERT_JHOOK_FLAG, VERT_JHOOK_VALUE, bottom_180_jhook_clause
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

FX = Path(__file__).parent / "fixtures"
XEROX = FX / "cage_xerox_1027"
ROUTED = json.loads((XEROX / "routed_bar_takeoff_response.json").read_text())
NON_ENGINE_READS = ["fallback", "original_scan", "original_scan_labelled"]
G06_READS = sorted(FX.glob("g06_*/bar_takeoff_response.json"))

_CUT_KEYS = ("length", "cut_length", "cut_length_final", "fabricator_cut_length",
             "estimated_cut_length", "cut_length_raw")
_BAR_FIELDS = ("bar_mark", "quantity", "bar_size", "bar_shape", "bend_type", "bend_chart_type",
               "hook_left", "hook_right", "dim_a", "dim_b", "dim_c", "dim_g", "needs_review",
               "needs_review_reason") + _CUT_KEYS


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "T", 1)]


@pytest.fixture()
def flag_on(monkeypatch):
    monkeypatch.setenv(VERT_JHOOK_FLAG, "1")


@pytest.fixture()
def flag_off(monkeypatch):
    monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)


def _vert(recs):
    (v,) = [r for r in recs if r["bar_size"] == "#5"]
    return v


# ── default: production behaviour unchanged ──────────────────────────────────

def test_flag_off_routed_vertical_is_still_the_straight_engine_row(flag_off):
    # Shape and engine inputs only: whether the straight vertical publishes a cut
    # length is owned by draft PR #3 (printed_bend_not_modelled), not by this change.
    v = _vert(_records(ROUTED))
    assert (v["bar_mark"], v["bar_shape"]) == ("S500", "straight")
    assert v["classic_engine_row"]["row"]["length_in"] == 66.0
    eng = v["classic_engine_row"]
    assert eng["row"]["shape"] == "Str" and "vert_hook" not in eng["inputs"]
    assert "vertical_end_hook" in v["needs_review_reason"]          # hook still flagged, as on main


# ── opt-in: the printed J-hook drives the provisional shape ──────────────────

def test_flag_on_hooked_vertical_keeps_identity_and_withholds_every_cut_length(flag_on):
    v = _vert(_records(ROUTED))
    assert (v["quantity"], v["bar_size"]) in (("4", "#5"), (4, "#5"))      # TYPICAL OF 4, unchanged
    assert (v["bar_shape"], v["bend_type"]) == ("j_hook", "j_hook")
    assert v["bend_chart_type"] is None                                    # Type 1 (two-hook) not claimed
    assert v["hook_right"] == "unresolved" and v["hook_left"] == "none"
    for k in _CUT_KEYS:
        assert v[k] in (None, ""), k                                       # no fabrication length
    assert v["jip_deduction"] is None                                      # no bend deduction claimed
    assert v["dim_a"] in (None, "")                                        # no hook leg invented
    assert v["dim_b"] == "5-6"                                             # the straight body B
    assert v["needs_review"]
    assert ENGINE_CUT_WITHHELD_TOKEN in v["needs_review_reason"]
    assert "vertical_end_hook" in v["needs_review_reason"]                 # PR #3's trigger still present


def test_flag_on_engine_row_is_pr11_hook_with_no_assumed_leg(flag_on):
    eng = _vert(_records(ROUTED))["classic_engine_row"]
    row = eng["row"]
    assert (row["shape"], row["bend_type"], row["length_in"]) == ("Hook", "", 0.0)
    assert row["leg_a_in"] is None and row["leg_b_in"] == 66.0 and row["qty"] == 4
    assert eng["inputs"]["vert_hook"] == VERT_JHOOK_VALUE
    assert "vert_hook_leg_in" not in eng["inputs"]                         # never passed: not drawn
    pv = eng["provenance"]["vert_hook"]
    assert pv["class"] == "OBSERVED" and "180" in pv["evidence"] and "BOTTOM" in pv["evidence"]
    assert eng["fmt"]["length"] is None and eng["weight_lb"] is None       # never 0'-0" or 0 lb
    assert eng["fabrication_withheld"]["token"] == ENGINE_CUT_WITHHELD_TOKEN


def test_flag_on_rings_and_braces_are_unchanged(flag_on, monkeypatch):
    on = {r["bar_mark"]: r for r in _records(ROUTED) if r["bar_size"] != "#5"}
    monkeypatch.delenv(VERT_JHOOK_FLAG)
    off = {r["bar_mark"]: r for r in _records(ROUTED) if r["bar_size"] != "#5"}
    assert set(on) == set(off) == {"300", "400"}
    for mark in ("300", "400"):
        for k in _BAR_FIELDS:
            assert on[mark][k] == off[mark][k], (mark, k)
        assert on[mark]["classic_engine_row"]["row"] == off[mark]["classic_engine_row"]["row"]
    assert int(on["300"]["quantity"]) == 8 and int(on["400"]["quantity"]) == 2


@pytest.mark.parametrize("name", NON_ENGINE_READS)
def test_flag_on_leaves_non_engine_lanes_unchanged(name, monkeypatch):
    data = json.loads((XEROX / f"{name}_bar_takeoff_response.json").read_text())
    monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    off = _records(data)
    monkeypatch.setenv(VERT_JHOOK_FLAG, "1")
    assert _records(data) == off


@pytest.mark.parametrize("path", G06_READS, ids=lambda p: p.parent.name)
def test_flag_on_leaves_g06_cached_reads_unchanged(path, monkeypatch):
    data = json.loads(path.read_text())
    monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    off = _records(data)
    monkeypatch.setenv(VERT_JHOOK_FLAG, "1")
    assert _records(data) == off


# ── exports: the withheld row never reads as a length ────────────────────────

def test_flag_on_exports_carry_no_zero_length_and_keep_the_bar(flag_on, tmp_path):
    from src.export import export_bar_takeoff, export_classic_barlist
    out = apply_parametric_solvers(copy.deepcopy(ROUTED), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    export_bar_takeoff(recs, tmp_path)
    with (tmp_path / "barlist.csv").open() as f:
        v = next(r for r in csv.DictReader(f) if r["BarSize"] == "#5")
    assert v["Quantity"] == "4" and v["BarShape"] == "j_hook"
    assert "J-HOOK" in v["EvidenceText"] and v["NeedsReview"] == "True"
    for col in ("Length", "CutLength", "CutLengthFinal", "CutLengthRaw",
                "EstimatedCutLength", "FabricatorCutLength", "DimA"):
        assert v[col] == "", col
    assert export_classic_barlist(recs, tmp_path)
    text = (tmp_path / "classic_barlist.json").read_text()
    assert "0'-0" not in text
    bar = next(b for b in json.loads(text)["structures"][0]["bars"] if b["row"]["shape"] == "Hook")
    assert bar["length"] is None and bar["weight_lb"] is None and bar["row"]["length_in"] == 0.0


# ── bridge recognizer: only an unambiguous single bottom 180° J-hook ─────────

@pytest.mark.parametrize("text", [
    "#5 VERTICAL REBAR TYPICAL OF 4; STANDARD 180° J-HOOK AT BOTTOM OF VERTICAL REBAR TYPICAL OF 4",
    "180 DEG HOOK AT BOTTOM OF VERTICALS",
    "#6 VERT W/ 180-DEGREE J-HOOK AT BOTTOM",
    "STD 180º HOOK AT BOTTOM; STD 180º HOOK AT BOTTOM",          # restated duplicate is fine
])
def test_recognizer_accepts_a_single_bottom_180_jhook(text):
    assert bottom_180_jhook_clause(text)


@pytest.mark.parametrize("text", [
    "#5 VERT TYP OF 4",                                         # no hook at all
    "STANDARD J-HOOK AT BOTTOM OF VERTICAL REBAR",              # angle not printed
    "90° HOOK AT BOTTOM OF VERTICALS",                          # wrong angle
    "180° HOOK BOTH ENDS",                                      # two-ended (Type 1 family)
    "180° HOOK EACH END",
    "180° HOOKS AT TOP AND BOTTOM",
    "180° J-HOOK AT TOP OF VERTICALS",                          # wrong end
    "180° J-HOOK AT BOTTOM; 90° HOOK AT TOP",                   # second hook on the same bars
    "#5 L-BARS; 180° HOOK AT BOTTOM",                           # conflicting bar shape wording
    "180° HOOK, SEE DETAIL 4",                                  # end not stated
])
def test_recognizer_refuses_anything_else(text):
    assert bottom_180_jhook_clause(text) is None


def test_ambiguous_hook_text_keeps_straight_verts_even_with_flag_on(flag_on):
    data = copy.deepcopy(ROUTED)
    for v in data["structures"][0]["cage_params"]["vertical_bars"]:
        v["verbatim"] = "#5 VERTICAL REBAR TYPICAL OF 4; 180° HOOK BOTH ENDS"
    v = _vert(_records(data))
    assert v["bar_shape"] == "straight" and "vert_hook" not in v["classic_engine_row"]["inputs"]
    assert "vertical_end_hook" in v["needs_review_reason"]


# ── engine-level: PR #11 invariants on the vendored copy ─────────────────────

_POLE = {"cage_depth_ft": 6.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5", "vert_count": 4,
         "ring_bar_size": "#3", "ring_spacing_in": 12.0, "_provenance": {}}


def _engine(**kw):
    c = build_contract({**_POLE, **kw})
    rows, warnings = run_classic_engine(c["inputs"])
    return {r.source_rule: r for r in rows}, c, warnings


def test_engine_default_is_straight_and_other_rows_identical():
    plain, _, _ = _engine()
    hooked, _, _ = _engine(vert_hook=VERT_JHOOK_VALUE)
    assert plain["rule_cage_verticals"].shape == "Str" and plain["rule_cage_verticals"].length_in == 66.0
    for rule in set(plain) - {"rule_cage_verticals"}:
        a, b = plain[rule], hooked[rule]
        assert (a.mark, a.size, a.qty, a.length_in, a.shape) == (b.mark, b.size, b.qty, b.length_in, b.shape)


def test_engine_jhook_without_drawn_leg_claims_nothing():
    rows, c, w = _engine(vert_hook=VERT_JHOOK_VALUE)
    v = rows["rule_cage_verticals"]
    assert (v.shape, v.bend_type, v.qty) == ("Hook", "", 4)
    assert v.leg_a_in is None and v.leg_b_in == 66.0 and v.length_in == 0.0
    assert "hook dimension not on the drawing" in v.review_flag
    assert classic_payload(v, c, w)["fabrication_withheld"]["token"] == ENGINE_CUT_WITHHELD_TOKEN


def test_engine_withholding_is_scoped_to_the_cage_jhook():
    from vistadetail.engine.schema import BarRow
    # upstream overloads "Hook" (Caltrans e-bars, junction standees): not this shape
    assert engine_cut_withheld(BarRow(mark="X", size="#6", qty=1, length_in=0.0, shape="Hook",
                                      source_rule="rule_ct_rw_e_bars")) is None
    # a cage vertical with a real length is never withheld by this rule
    assert engine_cut_withheld(BarRow(mark="V1", size="#5", qty=4, length_in=66.0, shape="Str",
                                      source_rule="rule_cage_verticals")) is None


# ── scorers: the single-hook class, never a two-ended hook ───────────────────

def test_gauntlet_canonicalizes_j_hook_to_single_hook_only():
    from benchmark.gauntlet.score import canon_shape
    assert canon_shape("j_hook") == "l" == canon_shape("L")
    assert canon_shape("hook") == "hook"          # overloaded upstream token: not mapped
    assert canon_shape("hooked") == "hooked"      # generic lane, ends undetermined: not mapped
    assert canon_shape("j_hook") not in (canon_shape("u"), canon_shape("hooked2"), canon_shape("1"))


def test_vbench_canonicalizes_only_the_cage_vertical_hook():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "benchmark"))
    from vbench.diff import _shape_key
    from vbench.normalize import classic_shape
    assert classic_shape("Hook", "rule_cage_verticals") == "j_hook"
    assert classic_shape("Hook", "rule_ct_rw_e_bars") == "Hook"      # Caltrans e-bar (bend 1)
    assert classic_shape("Hook", "rule_junc_standees") == "Hook"     # junction standees
    assert classic_shape("Str", "rule_cage_verticals") == "Str"
    assert _shape_key("j_hook") == "l" == _shape_key("hooked", {"a": 1, "b": 2})
    assert _shape_key("hook") == "hook"
    assert _shape_key("j_hook") != _shape_key("hooked", {"a": 1, "b": 2, "g": 3})   # not the 2-end class
