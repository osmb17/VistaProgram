"""Real-world circular cage failure (Dane, 2026-10-27: light-pole base, "Xerox Scan").

Recorded Opus 5.5 responses for the PRINTED drawing only (Dane's handwritten
answers were masked out of the model input):
  fallback_bar_takeoff_response.json  the read as the page was routed before the fix
                                      (pad archetype, no cage_params) -> generic calculator
  routed_bar_takeoff_response.json    the read with the cage archetype -> cage_params
  page_map_response.json              the page-map pre-pass for the same page

Nothing here encodes Dane's handwritten quantities or lengths. The checks are
the general rules: route round piers to the cage engine, never drop printed
rebar, never drop a printed hook, never cut a hooked tie on a default lap, and
never present a closed-tie length that cannot wrap the section.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src import rebar_calculator as RC
from src.bar_takeoff import convert_barlist_to_records
from src.bar_takeoff_strategy import build_prompt_plan
from src.parametric_dispatcher import _cage_input_problems, _resolve_dimension_chains, apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist
from src.retrieval_memory import guess_archetype

FIX = Path(__file__).parent / "fixtures" / "cage_xerox_1027"
FALLBACK = json.loads((FIX / "fallback_bar_takeoff_response.json").read_text())
ROUTED = json.loads((FIX / "routed_bar_takeoff_response.json").read_text())
PAGE_MAP = json.loads((FIX / "page_map_response.json").read_text())
PAGE_MAP_FALLBACK = json.loads((FIX / "page_map_fallback_response.json").read_text())


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return out, [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "T", 1)]


# ── 1. structure classification ───────────────────────────────────────────────

@pytest.mark.parametrize("page_map", [PAGE_MAP_FALLBACK, PAGE_MAP], ids=["first_run", "second_run"])
def test_light_pole_pier_page_gets_the_cage_prompt(page_map):
    # Two independent page-map reads of the same page (different wording).
    plan = build_prompt_plan(page_map=page_map)
    assert plan.archetypes[0] == "cage"
    assert "drilled_shaft_cage" in plan.prompt


@pytest.mark.parametrize("text, expect", [
    ("Light Pole Concrete Base (Pier Foundation) round concrete light pole pier", "cage"),
    ("24in circular pier footing", "cage"),
    ("Drilled shaft foundation", "cage"),
    ("Equipment pad concrete base", "pad"),
    ("Bridge pier cap", "general"),          # "pier" alone is not a round cage
    ("Ground floor slab", "pad"),            # "round" must be a word
])
def test_guess_archetype_round_piers(text, expect):
    assert guess_archetype(text) == expect


# ── 2. hardware filter: commentary about anchor bolts never drops rebar ─────────

def test_tie_callout_mentioning_excluded_anchor_bolts_is_kept():
    tie = FALLBACK["structures"][0]["rebar_callouts"][2]
    assert "anchor bolts" in tie["notes"].lower()
    assert not RC._is_non_rebar_hardware_callout(tie)


def test_real_anchor_bolt_callout_is_still_hardware():
    ab = {"bar_size": None, "quantity": 4, "location": "anchor bolts",
          "evidence_text": "GALVANIZED ANCHOR BOLT 3/4\" MIN DIAMETER, AT 24\" EMBEDMENT. TYPICAL OF 4"}
    assert RC._is_non_rebar_hardware_callout(ab)
    sized_but_printed_bolt = {"bar_size": "#6", "location": "anchor bolt", "evidence_text": "#6 ANCHOR BOLT"}
    assert RC._is_non_rebar_hardware_callout(sized_but_printed_bolt)


# ── 3. generic calculator on the original (unrouted) read ──────────────────────

def test_fallback_read_keeps_every_family_and_withholds_unsafe_geometry():
    _, recs = _records(FALLBACK)
    assert len(recs) == 3                                    # the 12" o.c. ties are no longer dropped
    vert = next(r for r in recs if r["bar_size"] == "#5")
    assert vert["bar_shape"] == "hooked" and vert["hook_right"] == "unresolved"
    assert vert["cut_length"] in (None, "")                  # hook leg not dimensioned -> no cut length
    assert "printed_hook_not_dimensioned" in vert["needs_review_reason"]
    assert "shape_not_drawn_straight_assumed" not in vert["needs_review_reason"]
    ties = [r for r in recs if r["bar_size"] == "#3"]
    assert len(ties) == 2
    for t in ties:
        assert t["bar_shape"] == "ring"                      # never a U-bar or a straight bar
        assert t["length"] in (None, "") and t["cut_length"] in (None, "")
        assert "tie_end_hooks_not_detailed" in t["needs_review_reason"]
    assert all(r["needs_review"] for r in recs)


def test_original_14ft_tie_cannot_reappear():
    # Dane's run: "pier ties - below top zone", no shape read, height stored in `length`.
    s = copy.deepcopy(FALLBACK["structures"][0])
    tie = dict(s["rebar_callouts"][2], location="pier ties - below top zone", shape_type="unknown",
               bend_chart_type=None, hoop_od_in=None, bar_type="fixed_qty", quantity=7,
               notes="Ties at 12in o.c.")
    s["structure_label"] = "Light pole base"
    s["rebar_callouts"] = [tie]
    _, recs = _records({"job_id": "T", "structures": [s]})
    assert len(recs) == 1
    r = recs[0]
    length_in = RC._length_text_to_inches(r["length"]) if r["length"] else None
    assert length_in is None or length_in < 168                 # the old 2 x (18 + 66) = 14'-0"
    assert r["needs_review"]


# ── 4. section / end-allowance sanity check ────────────────────────────────────

def _tie_entry(length, **callout):
    c = {"bar_size": "#3", "location": "pier ties", "spacing_direction": "vertical",
         "bar_type": "fixed_qty", "quantity": 7, "evidence_text": "#3 TIES @ 12\" O.C.", **callout}
    bar = RC._normalize_bar_row({"quantity": 7, "bar_size": "#3", "length": length, "hook_left": "none",
                                 "hook_right": "none", "location": c["location"], "description": "pier ties"})
    return {"bars": [bar]}, c


@pytest.mark.parametrize("length, dims, label, withheld", [
    ("14-0", {"length": "6-0", "width": "2-0", "thickness": "2-0"}, "round pier", True),
    ("6-3", {"length": "6-0", "width": "2-0", "thickness": "2-0"}, "round pier", False),
    ("1-6", {"length": "6-0", "width": "2-0", "thickness": "2-0"}, "round pier", True),     # shorter than any tie
    ("7-4", {"length": "2-0", "width": "2-0", "thickness": "6-0"}, "square pier", False),
    ("20-0", {"length": "2-0", "width": "2-0", "thickness": "6-0"}, "square pier", True),
])
def test_closed_tie_length_must_fit_the_section(length, dims, label, withheld):
    entry, c = _tie_entry(length)
    out = RC._check_bend_and_tie_geometry(entry, c, dims, label)
    bar = out["bars"][0]
    tokens = bar.get("evidence_review_tokens") or []
    assert ("tie_length_inconsistent_with_section" in tokens) is withheld
    if withheld:
        assert bar["length"] == "" and bar["field_provenance"]["length"]["unused_calculation"]


def test_hooked_tie_is_not_cut_on_a_default_lap():
    entry, c = _tie_entry("6-3", shape_type="circular_hoop", hoop_od_in=18,
                          notes="Per Note 3, each end has a 135-degree hook")
    bar = RC._check_bend_and_tie_geometry(entry, c, {"width": "2-0"}, "")["bars"][0]
    assert bar["bar_shape"] == "ring" and bar["length"] == ""
    assert "tie_end_hooks_not_detailed" in bar["evidence_review_tokens"]
    # with the lap stated, the length stands (and is still range-checked)
    entry, c = _tie_entry("6-3", shape_type="circular_hoop", hoop_od_in=18, lap_length_in=18,
                          notes="135-degree hook each end")
    bar = RC._check_bend_and_tie_geometry(entry, c, {"width": "2-0"}, "")["bars"][0]
    assert bar["length"] == "6-3"


@pytest.mark.parametrize("L, W, T, rnd, expect", [
    (72, 24, 24, True, (72, 24, 24)),      # height in `length`
    (24, 24, 72, False, (72, 24, 24)),     # documented convention
    (72, 24, 0, True, (72, 24, 24)),       # round, two dims
    (72, 24, 0, False, None),              # rectangular, axis unknown
    (30, 24, 72, False, None),             # no equal pair: keep the caller's convention
])
def test_cage_section_axes(L, W, T, rnd, expect):
    assert RC._cage_section_axes(L, W, T, rnd) == expect


def test_grid_circular_hoop_uses_pi_od_not_structure_perimeter():
    s = copy.deepcopy(FALLBACK["structures"][0])
    # No hook text and no note governing the ends: the length stands, so the formula
    # is visible. (A tie that cites "SEE NOTE 3" with no stated lap is withheld --
    # tests/test_markup_evidence.py::test_printed_ring_whose_ends_a_note_governs_...)
    # A stated lap too: with no lap the calculator's 48 db default is a placeholder
    # and the cage ring is withheld (tests/test_ring_lap_safety.py).
    grid = dict(s["rebar_callouts"][2], notes="Ties at 12in o.c.", lap_length_in=12,
                evidence_text='#3 REBAR TIES AT 12" ON CENTER VERTICALLY-TYP')
    entry = RC.generate_bar_list_entry(s["structure_ref"], s["structure_label"], s["dimensions"], grid)
    bar = entry["bars"][0]
    assert bar["bar_shape"] == "ring"
    assert RC._length_text_to_inches(bar["length"]) == RC._compute_circular_hoop_length_inches(grid)


# ── 5. routed: the validated Classic circular cage engine ──────────────────────

def test_routed_read_runs_the_cage_engine_with_every_assumption_flagged():
    out, recs = _records(ROUTED)
    st = out["structures"][0]
    assert "engine_refusal" not in st
    ext = st["cage_params_extraction"]
    assert ext["blocking"] == []
    assert any("sum of printed segments" in p for p in ext["problems"])      # 2' + 4'-0" summed in code
    rows = {r["bar_mark"]: r for r in recs}
    assert set(rows) == {"S500", "300", "400"}
    verts, rings, braces = rows["S500"], rows["300"], rows["400"]
    assert (verts["quantity"], verts["bar_size"]) == ("4", "#5")              # "TYPICAL OF 4"
    assert "vertical_end_hook" in verts["needs_review_reason"]                 # J-hook never silently dropped
    ring = rings["classic_engine_row"]["row"]
    assert ring["bend_type"] == "T13" and ring["leg_c_in"] == 18.0            # hooked ring per Note 3, OD = 24 - 2x3
    prov = rings["classic_engine_row"]["provenance"]
    assert prov["transverse_type"]["class"] == "OBSERVED"                       # "SEE NOTE 3" -> note 3
    assert prov["ring_schedule"]["value"] == "3@1.66667, bal@12"
    assert "company_standard: brace_count" in braces["needs_review_reason"]   # shop default, not drawn
    for r in recs:
        assert r["needs_review"]
        assert r["classic_engine_row"]["dimension_authority"]["approval_ready"] is False


def test_bridge_reads_typ_of_count_only_in_the_sized_clause():
    from src.param_solver_bridge import _stated_count
    assert _stated_count({"verbatim": "#5 VERTICAL REBAR TYPICAL OF 4"}) == 4
    assert _stated_count({"verbatim": "#6 VERT, TYP OF (12)"}) == 12
    assert _stated_count({"verbatim": "#5 VERT; ANCHOR BOLTS TYPICAL OF 4"}) is None
    assert _stated_count({"verbatim": "#5 VERT @ 12\" TYP"}) is None


def test_tie_schedule_reads_on_center_wording_and_skips_hook_notes():
    from src.cage_tie_schedule import normalize_tie_callouts
    p = ROUTED["structures"][0]["cage_params"]
    res = normalize_tie_callouts(p)
    assert res["ring_schedule"] == "3@1.66667, bal@12"
    # read as before; the only flag is the unverified L/N spacing of "3 within top 5"
    assert res["ambiguities"] and all("L/N" in a for a in res["ambiguities"])
    # the model's restatement ("distribution") is not read as a second zone,
    # and the end-hook note is kept as a source but is not a zone
    assert not any(e["distribution"] in res["sources"] for e in p["rings"])
    assert any("135" in t for t in res["sources"])


def test_dimension_chain_is_summed_in_code_and_never_governs():
    params = {"cage_depth": {"verbatim": "2' + 4'-0\"", "authority": "DESIGN", "source_ref": "section"}}
    problems = _resolve_dimension_chains(params)
    assert params["cage_depth"]["verbatim"] == "6'-0\"" and params["cage_depth"]["authority"] == "UNKNOWN"
    assert problems and _cage_input_problems(params, {}) == []
    # a value the model already added up is not a chain; it is a derived dimension
    # (2026-11-08: no longer a blocking problem that withholds the whole cage — it
    # runs UNRESOLVED and withholds the cuts built on it; test_pole_base_partial_facts)
    from src.parametric_dispatcher import _cage_unverified_dimensions
    added = {"cage_depth": {"verbatim": "12'-0\"", "authority": "DESIGN", "source_ref": "1'-0\" + 10'-0\" + 1'-0\""}}
    assert _resolve_dimension_chains(added) == []
    assert _cage_input_problems(added, {}) == []
    assert [k for k, _ in _cage_unverified_dimensions(added, "CAGE_DRILLED_PIER")] == ["cage_depth_ft"]
    # and so is the chain the resolver summed: UNKNOWN authority never meant cut-ready
    assert [k for k, _ in _cage_unverified_dimensions(params, "CAGE_DRILLED_PIER")] == ["cage_depth_ft"]
