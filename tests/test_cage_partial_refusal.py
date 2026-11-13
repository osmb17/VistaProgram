"""Circular cage with an unreadable / contradictory ring-tie note: partial refusal.

Before: the bridge passes no ring_schedule and no spacing, build_contract raises
"required facts missing", the dispatcher withholds the whole cage, and the
barlist gets ZERO rows for it -- the drawn verticals included.

After: the vertical (and shop-default brace) rows still come from the Classic
engine; the ring/tie row is emitted UNRESOLVED and withheld -- no count, no
spacing, no cut length -- with the refusal reason and the drawing note quoted.
A cage that never mentions transverse steel, or that is missing a vertical
fact, still refuses as before.
"""
from __future__ import annotations

import copy

import pytest

import src.cage_engine as cage_engine
from src.cage_engine import CircularCageSolver, build_contract, solve_circular_cage
from src.param_solver_bridge import params_to_solver_dims

# getattr keeps the failing-before run about behaviour, not a missing name.
TRANSVERSE_UNRESOLVED_TOKEN = getattr(cage_engine, "TRANSVERSE_UNRESOLVED_TOKEN", "transverse_unresolved")

CONTRADICTORY = ['#3 TIES @ 6" O.C.', '#3 TIES @ 12" O.C.']
UNREADABLE = ['#3 TIES PER DETAIL']


def _p(rings, **kw):
    p = {"cage_depth": "10'-0\"", "hole_diameter": "2'-0\"",
         "vertical_bars": [{"bar_size": "#5", "verbatim": "(8) #5 VERT. REINF."}],
         "rings": [{"bar_size": "#3", "verbatim": r} for r in rings],
         "cover_notes": ['3" CLR'],
         # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
         "top_clear": '3" CLR', "bottom_clear": '3" CLR'}
    p.update(kw)
    return p


def _contradictory():
    p = _p(CONTRADICTORY)
    p["rings"][0]["spacing"] = '6"'          # the first entry's spacing must not win
    return p


def _routed(params):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Light pole pier cage", "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    bl = generate_full_barlist(copy.deepcopy(out))
    return out["structures"][0], convert_barlist_to_records(copy.deepcopy(bl), "t", 1)


def _cer(rec) -> dict:
    assert rec.classic_engine_row is not None
    return rec.classic_engine_row


def _rule(rec):
    return _cer(rec)["row"]["source_rule"]


CASES = [pytest.param(_contradictory, CONTRADICTORY, id="contradictory"),
         pytest.param(lambda: _p(UNREADABLE), UNREADABLE, id="unreadable")]


# ── end to end: the cage is no longer dropped ─────────────────────────────

@pytest.mark.parametrize("make,notes", CASES)
def test_vertical_row_survives_a_bad_tie_note(make, notes):
    struct, recs = _routed(make())
    item = struct["engine_refusal"]                           # a cage-level review item, but ...
    assert item["status"] == cage_engine.TRANSVERSE_WITHHELD
    assert item["withholds_bars"] is False                    # ... the cage is not withheld wholesale
    assert item["approval_ready"] is False
    assert all(n in " ".join(item["problems"]) for n in notes)
    verts = [r for r in recs if _rule(r) == "rule_cage_verticals"]
    assert len(verts) == 1
    v = verts[0]
    assert (v.bar_size, v.quantity) == ("#5", "8")
    assert v.cut_length                                       # verticals keep their engine length


@pytest.mark.parametrize("make,notes", CASES)
def test_ring_row_is_unresolved_and_withheld(make, notes):
    _struct, recs = _routed(make())
    rings = [r for r in recs if _rule(r) == "rule_cage_hoops_standard"]
    assert len(rings) == 1
    ring = rings[0]
    assert ring.bar_size == "#3"                              # the size the drawing prints
    assert ring.quantity is None                              # no invented count
    for f in ("length", "cut_length", "estimated_cut_length", "fabricator_cut_length",
              "cut_length_raw", "cut_length_final"):
        assert getattr(ring, f) is None, f                    # no invented cut length
    assert ring.needs_review
    reason = ring.needs_review_reason or ""
    assert TRANSVERSE_UNRESOLVED_TOKEN in reason
    assert "UNRESOLVED" in reason
    for n in notes:
        assert n in reason                                    # the drawing note, quoted
    payload = _cer(ring)
    assert payload["row"]["qty"] is None and payload["row"]["length_in"] is None
    assert payload["weight_lb"] is None
    assert payload["fabrication_withheld"]["token"] == TRANSVERSE_UNRESOLVED_TOKEN
    assert payload["fabrication_withheld"]["refusal"].startswith("cage contract: required facts missing")
    assert payload["provenance"]["ring_schedule"]["class"] == "UNRESOLVED"
    assert "ring_spacing_in" not in payload["inputs"] and "ring_schedule" not in payload["inputs"]


def test_contradictory_note_quotes_both_spacings():
    _struct, recs = _routed(_contradictory())
    ring = [r for r in recs if _rule(r) == "rule_cage_hoops_standard"][0]
    reason = ring.needs_review_reason or ""
    assert '6" O.C.' in reason and '12" O.C.' in reason


# ── contract / solver level ───────────────────────────────────────────────

def test_contract_records_the_withheld_transverse_steel():
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", _p(UNREADABLE))
    c = build_contract(dims)
    w = c["transverse_withheld"]
    assert w["status"] == "UNRESOLVED"
    assert w["missing"] == ["ring_spacing_in|ring_schedule"]
    assert any("#3 TIES PER DETAIL" in s for s in w["evidence"])
    assert "ring_spacing_in" not in c["inputs"] and "ring_schedule" not in c["inputs"]
    assert CircularCageSolver().matches("pier cage", dims) == pytest.approx(0.93)


def test_vertical_row_matches_a_clean_run_exactly():
    """The vertical bar does not depend on the tie note: same row as a cage whose
    note reads cleanly."""
    bad = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _p(UNREADABLE)))
    good = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _p(['#3 TIES @ 6" O.C.'])))
    pick = lambda rows, rule: [r for r in rows if r["classic_engine_row"]["row"]["source_rule"] == rule]
    for rule in ("rule_cage_verticals", "rule_cage_rack_braces"):
        b, g = pick(bad, rule), pick(good, rule)
        assert len(b) == len(g) == 1
        assert b[0]["classic_engine_row"]["row"] == g[0]["classic_engine_row"]["row"]
        assert b[0]["quantity"] == g[0]["quantity"]


def test_ring_row_carries_no_engine_numbers():
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _p(UNREADABLE)))
    ring = [r for r in rows if r["classic_engine_row"]["row"]["source_rule"] == "rule_cage_hoops_standard"][0]
    assert ring["quantity"] is None and ring["bar_marks"] == []
    row = ring["classic_engine_row"]["row"]
    assert all(row[f"leg_{L}_in"] is None for L in "abcdefgokjr")
    assert ring["needs_review"] and ring["confidence"] < 1.0
    # its reasons are the refusal and the quoted tie note, not moot clearance defaults
    reasons = ring["classic_engine_row"]["review_reasons"]
    assert reasons[0].startswith(TRANSVERSE_UNRESOLVED_TOKEN + ":")
    assert all(r.startswith((TRANSVERSE_UNRESOLVED_TOKEN, "unresolved: ring_schedule")) for r in reasons)
    assert '"#3 TIES PER DETAIL"' in " ".join(reasons)


# ── still refuses when it should ──────────────────────────────────────────

def test_no_transverse_note_at_all_still_refuses():
    p = _p([])
    p["rings"] = [{"bar_size": "#3"}]                         # a size, but no note and no spacing
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    with pytest.raises(ValueError, match="required facts missing"):
        build_contract(dims)


def test_missing_vertical_count_still_refuses_with_a_bad_note():
    p = _p(UNREADABLE, vertical_bars=[{"bar_size": "#5", "verbatim": "#5 VERT. REINF."}])
    with pytest.raises(ValueError, match="vert_count"):
        build_contract(params_to_solver_dims("CAGE_DRILLED_PIER", p))


def test_missing_ring_size_still_refuses():
    p = _p(['TIES PER DETAIL'])
    p["rings"][0].pop("bar_size")
    with pytest.raises(ValueError, match="ring_bar_size"):
        build_contract(params_to_solver_dims("CAGE_DRILLED_PIER", p))
