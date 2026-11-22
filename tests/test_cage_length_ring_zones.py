"""
Length-defined cage ring zones (Cage Task 2) — reproduced failures first.

Failure 1 (reproduced 2026-11-06 on 88af30b): a balance clause worded
"REMAINING ... @ 12\" O.C." is not read. The reader knows "rest" /
"remainder" / "balance" but not "remaining", so the whole tie note is
unreadable, the contract has neither a schedule nor a spacing, the Circular
Cage solver refuses, and the cage leaves the barlist with ZERO rows — the
drawn verticals included.

Expected values are the reader's OWN reading of the same facts in wording it
already supports ("... #3 TIES @ 12\" O.C." -> "4@3, bal@12"), so no new
spacing or boundary convention is introduced by these tests.

Also reproduced on 88af30b and covered here: "FIRST 9\"" / "TOP 9\"" with no
"within", "PLACED EVERY", count words ("FOUR (4)"), explicit FROM/TO zones
(all refused or dropped), and three SILENT miscounts — "TOP 1'-6\"" read as
12", "@ 1' O.C." read as 1", and "(4) ... @ 3\" WITHIN TOP 12\"" recounted to 5.

The full-chain test uses the recorded Oct-27 routed read with only its two tie
notes replaced (synthetic wording). No model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.cage_tie_schedule import normalize_tie_callouts
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

ROUTED = json.loads((Path(__file__).parent / "fixtures" / "cage_xerox_1027"
                     / "routed_bar_takeoff_response.json").read_text())


def _only_convention(ambiguities):
    """True when every ambiguity is the unverified L/N spacing flag (or there are none)."""
    return all("L/N" in a for a in ambiguities)


def _schedule(*verbatims):
    return normalize_tie_callouts({"rings": [{"verbatim": v} for v in verbatims]})


def _records(rings):
    e = copy.deepcopy(ROUTED)
    e["structures"][0]["cage_params"]["rings"] = rings
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers(e, None)
        return out["structures"][0], [r.model_dump() for r in
                                      convert_barlist_to_records(generate_full_barlist(out), "T", 1)]
    finally:
        logging.disable(logging.NOTSET)


# ── failure 1: "REMAINING" balance clause ─────────────────────────────────────

def test_remaining_reads_as_the_balance_zone():
    supported = _schedule('(4) #3 TIES WITHIN TOP 12"', '#3 TIES @ 12" O.C.')
    assert supported["ring_schedule"] == "4@3, bal@12"          # today's reading of the same facts
    r = _schedule('(4) #3 TIES WITHIN TOP 12"', 'REMAINING #3 TIES @ 12" O.C.')
    assert r["ring_schedule"] == supported["ring_schedule"], r["ambiguities"]
    assert r["ambiguities"] and _only_convention(r["ambiguities"])   # only the L/N convention is flagged


def test_remaining_wording_keeps_the_cage_on_the_barlist():
    struct, recs = _records([
        {"bar_size": "#3", "spacing": None, "verbatim": '(4) #3 TIES WITHIN TOP 12"'},
        {"bar_size": "#3", "spacing": '12"', "verbatim": 'REMAINING #3 TIES @ 12" O.C.'},
    ])
    assert "engine_refusal" not in struct, struct.get("engine_refusal")
    by = {r["bar_size"]: r for r in recs}
    assert str(by["#5"]["quantity"]) == "4"                     # the drawn verticals survive
    ring = by["#3"]["classic_engine_row"]
    assert ring["inputs"]["ring_schedule"] == "4@3, bal@12"
    # read, but the 4 rings' L/N spacing is an unverified convention: UNRESOLVED, not OBSERVED
    assert ring["provenance"]["ring_schedule"]["class"] == "UNRESOLVED"


# ── failure 2: zone wordings the reader refuses (whole cage lost) ─────────────
# Each expected value is the reader's own reading of the same facts written in
# wording it already supports, so no convention is added.

@pytest.mark.parametrize("drawn, supported", [
    # "FIRST 9\"" with no "in/within" in front of it
    (['#4 TIES @ 3" O.C. FIRST 9"', '#4 TIES @ 12" O.C. FOR REMAINDER'],
     ['#4 TIES @ 3" O.C. WITHIN FIRST 9"', '#4 TIES @ 12" O.C.']),
    # "TOP 9\", THEN 12\" OC" (one run-on note)
    (['#4 TIES @ 3" OC TOP 9", THEN 12" OC'],
     ['#4 TIES @ 3" OC WITHIN TOP 9"', '#4 TIES @ 12" OC']),
    # "PLACED EVERY 3IN OC"
    (['#3 HOOPS PLACED EVERY 3IN OC WITHIN FIRST 6IN', '#3 HOOPS @ 12" OC'],
     ['#3 HOOPS @ 3IN OC WITHIN FIRST 6IN', '#3 HOOPS @ 12" OC']),
    # a count written as a word, and a word with its figure
    (['FOUR #3 RINGS WITHIN THE TOP 12"', 'REMAINING #3 RINGS @ 12" O.C.'],
     ['(4) #3 RINGS WITHIN THE TOP 12"', '#3 RINGS @ 12" O.C.']),
    (['FOUR (4) #3 TIES WITHIN TOP 12"', '#3 TIES @ 12" O.C.'],
     ['(4) #3 TIES WITHIN TOP 12"', '#3 TIES @ 12" O.C.']),
])
def test_length_zone_wordings_read_like_their_supported_form(drawn, supported):
    want = _schedule(*supported)
    assert want["ring_schedule"] and _only_convention(want["ambiguities"]), want
    got = _schedule(*drawn)
    assert got["ring_schedule"] == want["ring_schedule"], got["ambiguities"]
    assert got["ambiguities"] == want["ambiguities"] or _only_convention(got["ambiguities"])


# ── failure 3: silent miscounts (a schedule passed with no flag) ──────────────

def test_feet_inch_zone_length_keeps_its_inches():
    # 1'-6" was read as 1' (12"): 5@3 instead of the 7 rings 18" @3" holds.
    got = _schedule('#4 TIES @ 3" O.C. WITHIN TOP 1\'-6"', '#4 TIES @ 12" O.C.')
    assert got["ring_schedule"] == _schedule('#4 TIES @ 3" O.C. WITHIN TOP 18"',
                                             '#4 TIES @ 12" O.C.')["ring_schedule"] == "7@3, bal@12"
    assert got["ambiguities"] == []


def test_spacing_in_feet_is_not_read_as_inches():
    # "@ 1' O.C." was read as bal@1 — a ring every inch.
    assert _schedule("#4 TIES @ 1' O.C.")["ring_schedule"] == _schedule('#4 TIES @ 12" O.C.')["ring_schedule"] == "bal@12"


def test_extras_written_as_a_word_are_read_and_not_flagged():
    got = _schedule("TWO EXTRA RINGS TOP AND BOTTOM", '#4 RINGS @ 12" O.C.')
    assert got["ring_schedule"] == "2 extra rings top and bottom, bal@12"
    assert got["ambiguities"] == []


def test_explicit_count_with_spacing_and_length_keeps_the_count():
    # "(4) ... @ 3\" WITHIN TOP 12\"": the drawing counts 4; the reader made it 5.
    got = _schedule('(4) #3 TIES @ 3" WITHIN TOP 12"', '#3 TIES @ 12" O.C.')
    assert got["ring_schedule"] == "4@3, bal@12", got["ambiguities"]
    assert got["ambiguities"] == []


def test_count_that_cannot_fit_its_length_is_flagged_not_recounted():
    # 5 ties @ 3" span 12"; the note says they sit within the top 6".
    got = _schedule('(5) #3 TIES @ 3" WITHIN TOP 6"', '#3 TIES @ 12" O.C.')
    assert got["ring_schedule"] is None
    assert any("contradict" in a for a in got["ambiguities"]), got["ambiguities"]


def test_word_count_disagreeing_with_its_figure_is_flagged():
    got = _schedule('FIVE (4) #3 TIES WITHIN TOP 12"', '#3 TIES @ 12" O.C.')
    assert got["ring_schedule"] is None
    assert any("FIVE" in a and "(4)" in a for a in got["ambiguities"]), got["ambiguities"]


# ── explicit start / end positions ────────────────────────────────────────────

FROM_TO = ['#4 TIES @ 3" O.C. FROM 0\'-0" TO 2\'-0"',
           '#4 TIES @ 6" O.C. FROM 2\'-0" TO 6\'-0"',
           '#4 TIES @ 12" O.C. FROM 6\'-0" TO BOTTOM']


def test_contiguous_from_to_zones_become_counted_zones():
    # 0..24 @3 = rings at 0,3,..,24 (9, the "@3 within top 24" reading);
    # 24..72 @6 = 30,..,72 (8: the ring at 24 is the first zone's, not counted
    # twice); then the balance @12.
    got = _schedule(*FROM_TO)
    assert got["ring_schedule"] == "9@3, 8@6, bal@12", got["ambiguities"]
    # The datum is not stated, and no published standard fixes it, so the read
    # from the top ring is passed but flagged UNRESOLVED (2026-11-06 sprint).
    assert len(got["ambiguities"]) == 1 and "datum not stated" in got["ambiguities"][0], got["ambiguities"]


def test_from_to_counts_place_rings_at_the_stated_positions():
    from vistadetail.engine.rules.cage_rules import parse_ring_schedule, ring_positions
    placed = ring_positions(parse_ring_schedule("9@3, 8@6, bal@12"), 120.0)
    pos = [p for p, _, _ in placed]
    assert pos[:9] == [0, 3, 6, 9, 12, 15, 18, 21, 24]
    assert pos[9:17] == [30, 36, 42, 48, 54, 60, 66, 72]
    assert pos[17] == 84 and len(pos) == len(set(pos))


def test_from_to_then_a_plain_remainder_clause():
    got = _schedule(*FROM_TO[:2], '#4 TIES @ 12" O.C. REMAINDER')
    assert got["ring_schedule"] == "9@3, 8@6, bal@12", got["ambiguities"]


def test_from_to_zones_with_a_descriptive_tie_clause_still_read():
    got = _schedule(*FROM_TO, "#4 TIES SHALL BE CLOSED TIES")
    assert got["ring_schedule"] == "9@3, 8@6, bal@12"


def test_run_on_note_block_is_unchanged():
    # the pre-existing run-on block keeps both of its reasons
    got = _schedule('(6) #5 VERT BARS 5\'-0" LONG W/ #3 TIES @ 12" O.C.')
    assert got["ring_schedule"] is None
    assert any("run-on" in a for a in got["ambiguities"])


@pytest.mark.parametrize("zones, why", [
    ([FROM_TO[0], '#4 TIES @ 6" O.C. FROM 3\'-0" TO 6\'-0"', FROM_TO[2]], "gap"),
    ([FROM_TO[0], '#4 TIES @ 6" O.C. FROM 1\'-0" TO 6\'-0"', FROM_TO[2]], "overlap"),
    (['#4 TIES @ 3" O.C. FROM 1\'-0" TO 2\'-0"', '#4 TIES @ 12" O.C.'], "start"),
    (['#4 TIES @ 5" O.C. FROM 0\'-0" TO 2\'-0"', FROM_TO[1], FROM_TO[2]], "whole number"),
    (['#4 TIES @ 3" O.C. FROM 2\'-0" TO 1\'-0"', '#4 TIES @ 12" O.C.'], "end"),
    (['(3) #4 TIES WITHIN TOP 5"', FROM_TO[1], FROM_TO[2]], "mix"),
])
def test_inconsistent_from_to_zones_are_flagged_not_counted(zones, why):
    got = _schedule(*zones)
    assert got["ring_schedule"] is None
    assert any(why in a for a in got["ambiguities"]), got["ambiguities"]


def test_from_to_measured_from_top_of_concrete_is_flagged():
    # The engine's first ring sits at the top clearance, not the top of the
    # concrete; a schedule dimensioned from the concrete is passed but flagged.
    got = _schedule('#4 TIES @ 3" O.C. FROM TOP OF CONCRETE 0\'-0" TO 2\'-0"', '#4 TIES @ 12" O.C.')
    assert got["ring_schedule"] == "9@3, bal@12"
    assert any("top of concrete" in a.lower() for a in got["ambiguities"]), got["ambiguities"]


# ── counted zones longer than the cage ────────────────────────────────────────

def test_counted_zones_longer_than_the_cage_flag_the_rings():
    from src.cage_engine import build_contract
    dims = {"cage_depth_ft": 5.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5", "vert_count": 4,
            "ring_bar_size": "#3", "ring_schedule": "20@6, bal@12", "_provenance": {}}
    c = build_contract(dims)            # run = 60 - 3 - 3 = 54"; 20 @ 6" span 114"
    assert c["provenance"]["ring_schedule"]["class"] == "UNRESOLVED"
    assert any("longer than" in str(a["why"]) for a in c["assumptions"]), c["assumptions"]
    ok = build_contract({**dims, "ring_schedule": "4@3, bal@12"})
    assert ok["provenance"]["ring_schedule"]["class"] == "OBSERVED"


# ── guards: schedules the reader already gets right must not move ─────────────

@pytest.mark.parametrize("verbatims, expect", [
    (['#3 CLOSED TIES SPACED @ 6" O.C.'], "bal@6"),                                         # SR01
    (['(3)-#3 REBAR HOOPS IN TOP 5"', '#3 REBAR HOOPS 6" OC'], "3@1.66667, bal@6"),           # SR02
    (['(3)#3 CIRCULAR TIES AT FIRST 5"', '#3 CIRCULAR TIES @ 12" O.C. MAX'], "3@1.66667, bal@12"),  # SR03
    (['(3)#3 TIES WITHIN TOP 5"', '#3 TIES AT 12" O.C.'], "3@1.66667, bal@12"),               # Xerox
    (['(3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE, SEE NOTE 1.', '#3 REBAR TIES AT 12" O.C. TYPICAL'],
     "3@1.66667, bal@12"),                                                                  # UCSB
    (['#5 RINGS @ 2" O.C. WITHIN TOP 6", THEN @ 12" O.C.'], "4@2, bal@12"),                 # spacing over a length
])
def test_recorded_and_supported_tie_notes_keep_their_schedule(verbatims, expect):
    assert _schedule(*verbatims)["ring_schedule"] == expect


def test_recorded_routed_read_is_unchanged():
    struct, recs = _records(ROUTED["structures"][0]["cage_params"]["rings"])
    assert "engine_refusal" not in struct
    ring = next(r for r in recs if r["bar_size"] == "#3")
    assert ring["classic_engine_row"]["inputs"]["ring_schedule"] == "3@1.66667, bal@12"
    assert str(ring["quantity"]) == "8"


# ── Unverified conventions stay flagged (standards-based unblock, 2026-11-06) ──
# No published detailing standard (ACI 315 / ACI 318 / CRSI MSP) fixes where
# "N rings within the top L" sit, or the datum of FROM/TO positions. The reader's
# conventions still run (counts unchanged), but every case where the convention
# moves a later zone is passed UNRESOLVED instead of silently.

def test_count_within_length_followed_by_a_zone_is_flagged():
    got = _schedule('FOUR #4 TIES WITHIN TOP 12", REMAINING @ 12"')
    assert got["ring_schedule"] == "4@3, bal@12"                  # count and reading unchanged
    assert any("L/N" in a for a in got["ambiguities"]), got["ambiguities"]


def test_stated_spacing_within_length_is_not_flagged():
    got = _schedule('#4 TIES @ 3" WITHIN TOP 9", BAL @ 12"')
    assert got["ring_schedule"] == "4@3, bal@12" and got["ambiguities"] == []


def test_dropped_count_and_length_clause_is_named():
    got = _schedule('#4 TIES, (4) WITHIN TOP 12", BAL @ 12" O.C.')
    assert got["ring_schedule"] == "bal@12"                       # unchanged (pre-existing reader behaviour)
    assert any("(4) WITHIN TOP 12" in a and "not in the schedule" in a for a in got["ambiguities"]), \
        got["ambiguities"]


def test_confirmed_spacing_rule_clears_the_convention_flag(monkeypatch):
    import src.cage_tie_schedule as CTS
    monkeypatch.setattr(CTS, "RING_COUNT_WITHIN_LENGTH_RULE", "L/N")
    got = _schedule('FOUR #4 TIES WITHIN TOP 12", REMAINING @ 12"')
    assert got["ring_schedule"] == "4@3, bal@12" and got["ambiguities"] == []


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
