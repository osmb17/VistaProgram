"""Shop shape rule VISTA-POLE-BASE-ROUND-001 (src/shop_shape_rules.py).

A member the drawing labels a pole base, drawn as an elevation only (one
printed width, no plan or section), used to go to the rectangular engine and
be refused for a missing section depth: zero rows. Under the registered rule
it is built as a round cage, every row carries the rule id, and while the rule
is not confirmed in writing no cut is released.

All readings here are synthetic. The last test replays a private recorded job
when it is present (nothing private is in Git).
"""
from __future__ import annotations

import copy
import dataclasses
import math
from pathlib import Path

import pytest

import src.shop_shape_rules as shape_rules
from src.cage_engine import CLASSIC_ROW_KEY, SHOP_RULE_UNCONFIRMED_TOKEN, solve_circular_cage
from src.parametric_dispatcher import _cage_params_to_dims

RULE_ID = "VISTA-POLE-BASE-ROUND-001"
_VERTS, _RINGS, _BRACES = "rule_cage_verticals", "rule_cage_hoops_standard", "rule_cage_rack_braces"


def _params(**kw):
    """A rectangular-cage read of an elevation-only pole base: one width, no depth."""
    view = "SIGN POLE BASE DETAIL 7"
    p = {"archetype": "rectangular_cage", "structure_label": "SIGN POLE BASE DETAIL 7",
         "section_width": {"verbatim": "2'-8\"", "authority": "DESIGN", "source_ref": f"{view}, width at the base",
                           "approval_ref": "", "candidates": []},
         "section_depth": "", "cage_length": "",
         "height_chain": [
             {"verbatim": "24\"", "measures": "pedestal_top_above_grade", "component": "pedestal",
              "qualifier": "exact", "evidence_view": view},
             {"verbatim": "4'-0\"", "measures": "footing_bottom_below_grade", "component": "pedestal",
              "qualifier": "exact", "evidence_view": view}],
         "longitudinal_bars": [{"bar_size": "#6", "spacing": "", "distribution": "",
                                "verbatim": "(6) #6 VERTICAL BARS", "evidence_view": view}],
         "ties": [{"bar_size": "#3", "spacing": "10\" O.C.", "distribution": "",
                   "verbatim": "#3 TIES @ 10\" O.C.", "evidence_view": view},
                  {"bar_size": "#3", "spacing": "", "distribution": "within 4\" of top",
                   "verbatim": "PROVIDE (2) #3 TIES WITHIN 4\" OF TOP OF FOOTING", "evidence_view": view}],
         "top_clear": "", "bottom_clear": "", "side_cover": "", "tie_ear": "", "cover_notes": [],
         "notes": ["(4) 3/4\" DIA. x 24\" LONG ANCHOR BOLTS", "3000 P.S.I. CONC."]}
    p.update(kw)
    return p


def _solve(params):
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(params))
    assert plan == "CAGE_DRILLED_PIER", info
    return {c[CLASSIC_ROW_KEY]["row"]["source_rule"]: c[CLASSIC_ROW_KEY] for c in solve_circular_cage(dims)}, info


# ── the rule ───────────────────────────────────────────────────────────────────

def test_registry_names_who_stated_the_rule_and_that_it_is_unconfirmed():
    rule = next(r for r in shape_rules.SHOP_SHAPE_RULES if r.rule_id == RULE_ID)
    assert rule.shape == "round" and rule.stated_by and rule.stated_on and rule.source
    assert rule.confirmed_in_writing is False and rule.open_questions
    with pytest.raises(ValueError):
        dataclasses.replace(rule, confirmed_in_writing=True)          # confirmed needs a name
    with pytest.raises(ValueError):
        dataclasses.replace(rule, source="")


def test_elevation_only_pole_base_is_a_round_cage_with_rows_and_no_cut():
    rows, info = _solve(_params())
    assert set(rows) == {_VERTS, _RINGS, _BRACES}
    assert info["shop_shape_rule"]["rule_id"] == RULE_ID and info["plan_hint"] == "CAGE_DRILLED_PIER"
    for payload in rows.values():
        held = payload["fabrication_withheld"]
        assert held["token"] == SHOP_RULE_UNCONFIRMED_TOKEN and held["rule_id"] == RULE_ID
        assert payload["review_reasons"][0].startswith(f"{SHOP_RULE_UNCONFIRMED_TOKEN}:")
        shape = payload["provenance"]["cage_shape"]
        assert (shape["class"], shape["rule_id"], shape["confirmed"]) == ("COMPANY_STANDARD", RULE_ID, False)
        assert payload["dimension_authority"]["approval_ready"] is False
    verts = rows[_VERTS]["row"]
    assert (verts["qty"], verts["size"], verts["shape"]) == (6, "#6", "Str")
    # 24" + 4'-0" = 72" overall (derived, UNRESOLVED) less the two default end clearances
    assert rows[_VERTS]["provenance"]["cage_depth_ft"]["class"] == "UNRESOLVED"
    assert verts["length_in"] == pytest.approx(72.0 - 6.0)


def test_ring_od_is_the_printed_width_less_the_rule_cover_each_side():
    rule = next(r for r in shape_rules.SHOP_SHAPE_RULES if r.rule_id == RULE_ID)
    rows, _ = _solve(_params())
    ring = rows[_RINGS]
    assert ring["row"]["leg_o_in"] == pytest.approx(32.0 - 2 * rule.cover_each_side_in, abs=0.01)
    cover = ring["provenance"]["cover_in"]
    assert (cover["class"], cover["rule_id"], cover["value"]) == ("COMPANY_STANDARD", RULE_ID, rule.cover_each_side_in)
    assert any(a["field"] == "cover_in" and RULE_ID in a["why"] for a in ring["assumptions"])


def test_ring_count_is_one_at_zero_then_the_printed_spacing_plus_the_printed_band_and_stays_withheld():
    rows, _ = _solve(_params())
    ring = rows[_RINGS]
    spaced = math.floor((72.0 - 6.0) / 10.0) + 1          # one ring at 0, then every 10"
    count = ring["provenance"]["ring_count"]
    assert (count["spaced"], count["banded"], count["value"]) == (spaced, 2, spaced + 2)
    assert ring["row"]["qty"] == spaced + 2
    assert count["class"] == "UNRESOLVED" and count["rule_id"] == RULE_ID
    why = ring["fabrication_withheld"]["why"]
    assert "one ring at 0" in why and "PROVIDE (2) #3 TIES WITHIN 4\" OF TOP OF FOOTING" in why
    assert "include the ring at 0" in why and "not confirmed" in why


def test_no_band_note_means_only_the_spaced_rings():
    p = _params()
    p["ties"] = p["ties"][:1]
    rows, _ = _solve(p)
    ring = rows[_RINGS]
    assert ring["row"]["qty"] == ring["provenance"]["ring_count"]["spaced"] == math.floor(66.0 / 10.0) + 1
    assert ring["provenance"]["ring_count"]["banded"] == 0


def test_the_rule_reaches_the_barlist_as_withheld_rows_with_estimates(monkeypatch):
    from src.bar_takeoff import convert_barlist_to_records
    from src.fabrication_gate import restriction
    from src.parametric_dispatcher import apply_parametric_solvers, prefetch_cage_params
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Sign Pole Base / Concrete Pedestal", "structure_ref": "Detail 7", "page_number": 1,
              "dimensions": {}, "rebar_callouts": [{"bar_size": "#6", "quantity": 6, "evidence_text": "(6) #6 VERTICAL BARS"}]}
    params = {k: v for k, v in _params().items() if k != "archetype"}
    seen = []

    def stub(_s, archetype):
        seen.append(archetype)
        return {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}

    data = prefetch_cage_params({"job_id": "t", "structures": [struct]}, None, stub)
    out = apply_parametric_solvers(data, None, param_extractor=stub)
    assert seen == ["rectangular_cage"]                       # the label still asks for the rectangular read; no new call
    s = out["structures"][0]
    assert not s.get("engine_refusal")
    recs = convert_barlist_to_records(copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)
    cage = [r for r in recs if r.classic_engine_row]
    assert sorted(r.bar_size for r in cage) == ["#3", "#4", "#6"]
    for r in cage:
        assert not r.cut_length and not r.cut_length_final
        assert r.estimated_cut_length
        assert r.needs_review and SHOP_RULE_UNCONFIRMED_TOKEN in r.needs_review_reason
        assert restriction(r.needs_review_reason)             # the fabrication gate knows the token


# ── where the rule does NOT apply ──────────────────────────────────────────────

def _routes_rectangular(params):
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(params))
    assert plan == "CAGE_RECTANGULAR" and "shop_shape_rule" not in info and "_shop_shape_rule" not in dims
    return dims


def test_a_printed_section_depth_keeps_the_rectangular_cage():
    depth = {"verbatim": "2'-8\"", "authority": "DESIGN", "source_ref": "", "approval_ref": "", "candidates": []}
    dims = _routes_rectangular(_params(section_depth=depth))
    assert dims["section_depth_in"] == 32.0
    rule, why = shape_rules.pole_base_round_rule(_params(section_depth=depth))
    assert rule is None and "section depth" in why


@pytest.mark.parametrize("change", [
    {"notes": ["2'-8\" SQUARE CONCRETE PEDESTAL"]},
    {"notes": ["PEDESTAL 32\" SQ. W/ 1\" CHAMFER"]},
    {"structure_label": "POLE BASE - RECTANGULAR PEDESTAL"},
    {"structure_label": "POLE BASE 2'-8\" x 2'-8\""},
])
def test_text_that_states_a_rectangular_section_keeps_the_rectangular_cage(change):
    _routes_rectangular(_params(**change))
    rule, why = shape_rules.pole_base_round_rule(_params(**change))
    assert rule is None and "rectangular section" in why


def test_a_reading_from_a_plan_or_section_view_keeps_the_rectangular_cage():
    p = _params()
    p["section_width"]["source_ref"] = "PLAN VIEW, width of pedestal"
    _routes_rectangular(p)
    p = _params()
    p["ties"][0]["evidence_view"] = "SECTION A-A"
    _routes_rectangular(p)


def test_an_anchor_bolt_size_note_is_not_a_section():
    assert shape_rules.pole_base_round_rule(_params())[0] is not None        # '3/4" DIA. x 24" LONG' in the notes


@pytest.mark.parametrize("label", ["CONCRETE PEDESTAL DETAIL 7", "SQUARE PIER", "EQUIPMENT PAD"])
def test_a_member_not_labelled_a_pole_base_is_untouched(label):
    _routes_rectangular(_params(structure_label=label))


def test_a_printed_cover_wins_over_the_rule_cover():
    cover = {"verbatim": "2\" CLR", "authority": "DESIGN", "source_ref": "", "approval_ref": "", "candidates": []}
    rows, _ = _solve(_params(side_cover=cover))
    ring = rows[_RINGS]
    assert ring["row"]["leg_o_in"] == pytest.approx(32.0 - 2 * 2.0, abs=0.01)   # (the bridge carries the width in feet)
    pv = ring["provenance"]["cover_in"]
    assert pv["class"] == "OBSERVED" and pv["value"] == 2.0 and not pv.get("rule_id")
    assert not any(a["field"] == "cover_in" for a in ring["assumptions"])
    assert ring["fabrication_withheld"]["token"] == SHOP_RULE_UNCONFIRMED_TOKEN     # the shape is still the rule's


def test_a_cover_the_drawing_addresses_but_does_not_give_is_not_replaced_by_the_rule():
    rows, _ = _solve(_params(side_cover="9\" CLR"))             # outside the engine's range: stated, unusable
    pv = rows[_RINGS]["provenance"]["cover_in"]
    assert pv["class"] == "UNRESOLVED" and not pv.get("rule_id")


def test_no_height_on_the_drawing_is_still_a_refusal_not_a_guess():
    dims, plan, _info = _cage_params_to_dims(_params(height_chain=[]))
    assert plan == "CAGE_DRILLED_PIER" and "cage_depth_ft" not in dims
    with pytest.raises(ValueError, match="cage_depth_ft"):
        solve_circular_cage(dims)


def test_confirming_the_rule_does_not_release_what_is_unverified_for_other_reasons(monkeypatch):
    rule = next(r for r in shape_rules.SHOP_SHAPE_RULES if r.rule_id == RULE_ID)
    confirmed = dataclasses.replace(rule, confirmed_in_writing=True, confirmed_by="the estimator")
    monkeypatch.setattr(shape_rules, "SHOP_SHAPE_RULES", (confirmed,))
    rows, _ = _solve(_params())
    tokens = {k: (v["fabrication_withheld"] or {}).get("token") for k, v in rows.items()}
    assert SHOP_RULE_UNCONFIRMED_TOKEN not in tokens.values()
    assert tokens[_VERTS] == "unverified_dimension"            # the height is still derived
    assert tokens[_RINGS] == "ring_lap_unconfirmed"            # no lap is printed, no lap rule covers this ring
    assert tokens[_BRACES] == "shop_default_not_on_drawing"


# ── the recorded example (private; skipped when absent) ────────────────────────

_EXAMPLE = Path("/Users/osmb/VistaSteel/_private_benchmark/cage_example_2026-11-18")


def test_recorded_elevation_only_pole_base_gives_withheld_rows_instead_of_a_refusal(tmp_path, monkeypatch):
    """On main this job gave one ENGINE_REFUSED item (section depth missing) and no rows."""
    import csv
    from tests.test_page_cage_pipeline_replay import _replay
    pdfs = sorted((_EXAMPLE / "sources").glob("drawing_*.pdf"))
    if not pdfs:
        pytest.skip("private recorded job not present")
    items, _rows = _replay(_EXAMPLE / "paid_run/case/vista_out", tmp_path, monkeypatch, pdf=pdfs[0])
    assert [it for it in items if str(it.get("plan_code") or "").startswith("CAGE")] == []
    rows = list(csv.DictReader((tmp_path / "out" / "barlist.csv").open()))
    assert {r["BarShape"] for r in rows} == {"straight", "ring", "u_bar"}
    assert len({r["StructureRef"] for r in rows}) == 1
    for r in rows:
        assert not r["CutLength"] and not r["CutLengthFinal"]
        assert r["EstimatedCutLength"]
        assert SHOP_RULE_UNCONFIRMED_TOKEN in r["NeedsReviewReason"] and RULE_ID in r["NeedsReviewReason"]
