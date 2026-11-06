"""Phase A — real-world cage tie notes → Classic ring_schedule (CAGE_LINGO_REAL_CALLOUT_MISS)."""
from __future__ import annotations

import copy

import pytest

from src.cage_tie_schedule import normalize_tie_callouts
from src.param_solver_bridge import params_to_solver_dims

CARLOS = '(8) #5 VERT. REINF., #3 CLOSED TIES SPACED @ 6" O.C., 2 1/2" CLR.'
CRS = '(20) # 5 VERTICAL REBAR, (3)-#3 REBAR HOOPS IN TOP 5", #3 REBAR HOOPS 6" OC, 3" CLR TYP'
HERITAGE = ('(4) #5 VERT. BARS EQUALLY SPACED AROUND FOOTING PERIMETER, (3)#3 CIRCULAR TIES AT FIRST 5", '
            '#3 CIRCULAR TIES @ 12" O.C. MAX, 3" MIN.')


def _p(rings, **kw):
    p = {"cage_depth": "10'-0\"", "hole_diameter": "2'-0\"",
         "vertical_bars": [{"bar_size": "#5", "verbatim": "(8) #5 VERT. REINF."}],
         "rings": [{"bar_size": "#3", "verbatim": r} for r in rings]}
    p.update(kw)
    return p


def _tie(*rings, **kw):
    return normalize_tie_callouts(_p(list(rings), **kw))


# ── the three real notes, verbatim ──────────────────────────────────────────

def test_carlos_exact_note_in_one_vertical_callout():
    p = _p([], vertical_bars=[{"bar_size": "#5", "verbatim": CARLOS}], cover_notes=['2 1/2" CLR.'])
    t = normalize_tie_callouts(p)
    assert t["ring_schedule"] == "bal@6" and t["ring_bar_size"] == "#3" and not t["ambiguities"]
    assert t["sources"] == [CARLOS]                     # original callout kept verbatim
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert dims["ring_schedule"] == "bal@6" and dims["ring_bar_size"] == "#3"
    assert dims["cover_in"] == 2.5                      # 2 1/2" no longer truncated to 2"
    assert "ring_spacing_in" not in dims
    assert dims["_provenance"]["ring_schedule"] == "OBSERVED"
    assert dims["_evidence"]["ring_schedule"] == CARLOS


def test_crs_and_heritage_notes():
    assert _tie(CRS)["ring_schedule"] == "3@1.66667, bal@6"
    h = _tie(HERITAGE)
    assert h["ring_schedule"] == "3@1.66667, bal@12"
    assert h["notes"] == ["tie spacing is stated as a maximum; ties placed at that maximum"]


# ── wording, ordering, zones ───────────────────────────────────────────────

@pytest.mark.parametrize("rings,expected", [
    (['3 #3 TIES IN TOP 5 IN', '#3 TIES @ 6 IN O.C.'], "3@1.66667, bal@6"),
    (['#3 TIES @ 6 IN O.C.', '3 #3 TIES IN TOP 5 IN'], "3@1.66667, bal@6"),     # alternate order
    (['(3)-#3 HOOPS IN TOP 5"', '#3 HOOPS 6" OC'], "3@1.66667, bal@6"),
    (['#3 TIES @ 6" O.C.'], "bal@6"),
    (['#4 rings @3in oc for top 2ft, #4 rings @12oc'], "9@3, bal@12"),          # spacing over a depth
    (['4 @3 then 6 @6 then rings @12oc'], "4@3, 6@6, bal@12"),                   # multiple zones
])
def test_equivalent_wordings(rings, expected):
    t = _tie(*rings)
    # A count within a top length ("3 TIES IN TOP 5 IN") followed by another zone
    # keeps its reading but carries the unverified L/N spacing flag
    # (cage_tie_schedule.RING_COUNT_WITHIN_LENGTH_RULE); nothing else is flagged.
    assert t["ring_schedule"] == expected and all("L/N" in a for a in t["ambiguities"])


# ── ambiguity is carried, never resolved ───────────────────────────────────

def test_count_without_zone_is_flagged():
    t = _tie('3 TIES TOP, REMAINDER @ 6 IN')
    assert t["ring_schedule"] == "bal@6"
    assert any('"3 TIES TOP"' in a for a in t["ambiguities"])


def test_additional_ties_without_count_is_unresolved():
    t = _tie('ADDITIONAL TIES AT TOP')
    assert t["ring_schedule"] is None and t["ambiguities"]


def test_missing_spacing_for_the_rest_is_flagged():
    t = _tie('3 #3 TIES IN TOP 5 IN')
    assert t["ring_schedule"] == "3@1.66667"
    assert any("no spacing for the rest" in a for a in t["ambiguities"])


def test_conflicting_notes_pass_no_schedule_and_no_spacing():
    p = _p(['#3 TIES @ 6" O.C.', '#3 TIES @ 12" O.C.'])
    p["rings"][0]["spacing"] = '6"'
    t = normalize_tie_callouts(p)
    assert t["ring_schedule"] is None and t["ambiguities"]
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert "ring_schedule" not in dims and "ring_spacing_in" not in dims   # first entry does not win
    assert dims["_ambiguities"][0]["class"] == "UNRESOLVED"


def test_run_on_clause_is_not_misread():
    t = _tie('#3 TIES @ 6" O.C. 3 #3 TIES IN TOP 5"')     # the reader alone would say "1@6"
    assert t["ring_schedule"] is None
    assert any("run-on" in a for a in t["ambiguities"])


def test_spiral_notes_keep_their_own_path():
    assert _tie('SPIRAL #4 @ 3" SPACING') is None


# ── through the engine ────────────────────────────────────────────────────

def _routed(params):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Light pole pier cage", "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    bl = generate_full_barlist(copy.deepcopy(out))
    return convert_barlist_to_records(copy.deepcopy(bl), "t", 1)


def test_ambiguity_reaches_the_final_ring_row():
    recs = _routed(_p(['3 TIES TOP, REMAINDER @ 6 IN'], cover_notes=['3" CLR']))
    ring = [r for r in recs if r.classic_engine_row["row"]["source_rule"] == "rule_cage_hoops_standard"][0]
    assert ring.needs_review and "unresolved: ring_schedule" in ring.needs_review_reason
    assert ring.classic_engine_row["provenance"]["ring_schedule"]["class"] == "UNRESOLVED"
