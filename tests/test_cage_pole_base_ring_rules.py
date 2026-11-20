"""#3 rings on small pole-base cages: verified lap and a ring at the bottom.

Vista's estimator confirmed on two pole-base cages (#3 ring, 1'-6" OD),
answers returned 2026-11-18:
  * the ring lap is 2'-0" when the drawing gives none;
  * there is always a ring at the bottom of the cage;
  * a ring end hook is added to the lap, never instead of it.

Before: the engine ran a 3'-0" placeholder lap and stopped the spaced rings
short of the bottom (7 rings on a 4'-6" run, 8 on a 5'-6" run; the
estimator's sheets have 8 and 9).

Both rules live in a registry with who / when / source, scoped to what was
confirmed: #3 rings up to 2'-0" OD. Nothing here generalises to other bar
sizes, to spirals or to rectangular ties. The Classic engine is not changed:
PRO passes it the confirmed lap and a schedule with the closing ring.
"""
from __future__ import annotations

import math

import pytest

import src.ring_lap as ring_lap
from src.cage_engine import CLASSIC_ROW_KEY, build_contract, solve_circular_cage
from src.param_solver_bridge import params_to_solver_dims

HOOK_NOTE = ("TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND WITH A SIX-BAR DIAMETER "
             "BUT NOT LESS THAN 3 INCH EXTENSION")


def _pole_base(depth, **kw):
    p = {"cage_depth": depth, "hole_diameter": "2'-0\"",
         "vertical_bars": [{"bar_size": "#6", "verbatim": "4-NO.6 BARS"}],
         "rings": [{"bar_size": "#3", "verbatim": '(3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE'},
                   {"bar_size": "#3", "spacing": '12"', "verbatim": '#3 REBAR TIES AT 12" O.C.'}],
         "cover_notes": ['3" CLR'], "top_clear": '3" CLR', "bottom_clear": '3" CLR', "notes": [HOOK_NOTE]}
    p.update(kw)
    return p


def _ring(params):
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", params))
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_hoops_standard")


# ── the registry ────────────────────────────────────────────────────────────

def test_rules_record_who_when_source_and_a_narrow_scope():
    lap = next(r for r in ring_lap.VERIFIED_SHOP_LAP_RULES if r.applies("#3", 18.0))
    bottom = ring_lap.verified_bottom_ring_rule("#3", 18.0)
    for rule in (lap, bottom):
        assert rule.rule_id and rule.verified_by and rule.verified_on and rule.source
        assert rule.bar_sizes == ("#3",) and rule.max_od_in == 24.0
    assert lap.lap_in == 24.0
    assert not lap.applies("#4", 18.0) and not lap.applies("#5", 30.0) and not lap.applies("#3", 30.0)
    assert ring_lap.verified_bottom_ring_rule("#5", 30.0) is None


# ── count: a ring at the bottom ───────────────────────────────────────────────

@pytest.mark.parametrize("depth,qty", [("5'-0\"", 8), ("6'-0\"", 9)])
def test_bottom_ring_closes_the_cage(depth, qty):
    payload = _ring(_pole_base(depth))
    assert payload["row"]["qty"] == qty
    pv = payload["provenance"]["bottom_ring"]
    assert pv["rule_id"] == ring_lap.verified_bottom_ring_rule("#3", 18.0).rule_id
    assert any("bottom" in r and pv["rule_id"] in r for r in payload["review_reasons"])


def test_spacing_zones_above_the_closing_ring_are_unchanged():
    payload = _ring(_pole_base("5'-0\""))
    assert '3@1.66667" oc, 4@12" oc' in payload["row"]["notes"]          # exactly what was placed before
    assert payload["provenance"]["bottom_ring"]["schedule_as_read"] == "3@1.66667, bal@12"


def test_no_extra_ring_when_the_last_spaced_ring_already_sits_at_the_bottom():
    p = _pole_base("4'-6\"")
    p["rings"] = [{"bar_size": "#3", "spacing": '12"', "verbatim": '#3 REBAR TIES AT 12" O.C.'}]   # 48" run: 0,12,..48
    payload = _ring(p)
    assert payload["row"]["qty"] == 5
    assert "bottom_ring" not in payload["provenance"]


# ── length: the confirmed lap, the hook as its own component ───────────────────────

def test_lap_is_the_confirmed_two_feet_and_the_hooks_are_separate_legs():
    row = _ring(_pole_base("5'-0\""))["row"]
    assert row["leg_k_in"] == 24.0                                       # K = lap
    assert row["leg_a_in"] == row["leg_g_in"] == 3.0                     # the drawing's 6 db / 3" min hook
    assert row["length_in"] == pytest.approx(math.pi * 18.0 + 24.0 + 2 * 3.0)


def test_lap_provenance_names_the_rule():
    pv = _ring(_pole_base("5'-0\""))["provenance"]["ring_lap_in"]
    assert pv["class"] == "COMPANY_STANDARD" and pv["value_origin"] == "verified_shop_rule" and pv["rule_id"]


def test_a_lap_printed_on_the_drawing_wins():
    row = _ring(_pole_base("5'-0\"", lap='TIE LAP 12"'))["row"]
    assert row["leg_k_in"] == 12.0


# ── out of scope: unchanged ─────────────────────────────────────────────────────

def test_number_five_rings_keep_their_count_and_their_drawn_lap():
    p = {"cage_depth": "5ft", "hole_diameter": "3ft", "vertical_bars": [{"bar_size": "#5", "verbatim": "4 #5 Verts"}],
         "rings": [{"bar_size": "#5", "spacing": "16in", "verbatim": "4 #5 Rings at 16in OC"}],
         "lap": "3ft minimum Lap", "cover_notes": ['3" CLR'], "top_clear": '3" CLR', "bottom_clear": '3" CLR'}
    payload = _ring(p)
    assert (payload["row"]["qty"], payload["row"]["leg_k_in"]) == (4, 36.0)   # 6" short of the bottom: no ring added
    assert "bottom_ring" not in payload["provenance"]


def test_without_the_rules_the_engine_behaves_as_before(monkeypatch):
    monkeypatch.setattr(ring_lap, "VERIFIED_SHOP_LAP_RULES", ())
    monkeypatch.setattr(ring_lap, "VERIFIED_BOTTOM_RING_RULES", ())
    payload = _ring(_pole_base("5'-0\""))
    assert payload["row"]["qty"] == 7
    assert payload["fabrication_withheld"]["token"] == ring_lap.RING_LAP_TOKEN


def test_the_classic_engine_itself_still_counts_seven():
    """PRO feeds the engine a closing zone; the engine's own schedule rule is untouched."""
    from vistadetail.engine.rules.cage_rules import parse_ring_schedule, rings_from_schedule
    placed = rings_from_schedule(parse_ring_schedule("3@1.66667, bal@12"), 54.0)
    assert sum(n for n, _ in placed) == 7


# ── safety: a matching length never releases the cut by itself ─────────────────────

def test_ring_cut_stays_withheld_while_the_top_zone_convention_is_unresolved():
    payload = _ring(_pole_base("5'-0\""))
    assert payload["provenance"]["ring_schedule"]["class"] == "UNRESOLVED"   # "(3) within top 5\"": spacing not printed
    assert payload["fabrication_withheld"], "a ring whose placement is unresolved must not be cut-ready"


# ── the real pipeline on a saved production read, with the rules in force ───────
# Private gate, skipped when the saved production job is absent (nothing private is in Git).

def test_saved_production_read_gets_eight_rings_and_stays_withheld(tmp_path, monkeypatch):
    from tests.test_page_cage_pipeline_replay import _JOBS, _replay
    _items, rows = _replay(_JOBS["upload_211409"], tmp_path, monkeypatch)
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "8"), ("#4", "2"), ("#6", "4")]
    ring = next(r for r in rows if r["BarSize"] == "#3")
    assert not ring["CutLengthFinal"]                             # count and lap confirmed; placement and depth are not
    assert ring["EstimatedCutLength"] == "7-2.5"                  # pi x 18 + 2'-0" lap + two 3" hooks
    reason = ring["NeedsReviewReason"]
    assert "VISTA-LAP-001" in reason and "VISTA-RING-BOTTOM-001" in reason
    for size in ("#4", "#6"):                                    # verticals and braces: untouched
        assert not next(r for r in rows if r["BarSize"] == size)["CutLengthFinal"]
