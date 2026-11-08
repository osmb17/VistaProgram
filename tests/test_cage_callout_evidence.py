"""Drawing text quoted only in a callout's evidence reaches the cage reader.

The model sometimes quotes a cage note only in ``rebar_callouts[].evidence_text``
/ ``source_evidence[].text`` and not in ``cage_params``. The bridge read only
``cage_params``, so the fact was lost and the engine ran its default:

  * G06 "prodclient" read: "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" is quoted
    only in the spiral callout's evidence -> the engine ran its company
    default of 2 finishing turns, labelled "not stated".

Callout evidence is drawing text (the model's ``notes`` narrative is not). It
now feeds the same readers as the notes and ring verbatims, clause by clause,
each reader taking only the clauses about its own bar: finishing turns and ring
laps from tie/ring/spiral clauses, printed vertical hooks from vertical
clauses. PR #19's spiral end-hook side channel becomes one case of this.

Recorded model reads (some with one fact moved, to isolate it); no model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

FIX = Path(__file__).parent / "fixtures"
PRODCLIENT = FIX / "g06_opus55_prodclient" / "bar_takeoff_response.json"
XEROX = FIX / "cage_xerox_1027" / "routed_bar_takeoff_response.json"
G06 = FIX / "g06_arrellanes" / "vision_structure.json"


def _records(extracted, param_extractor=None):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers(copy.deepcopy(extracted), None, param_extractor=param_extractor)
        return list(convert_barlist_to_records(generate_full_barlist(out), "t", 1))
    finally:
        logging.disable(logging.NOTSET)


def _by_shape(rows):
    return {(r.classic_engine_row or {}).get("row", {}).get("shape"): r for r in rows}


def _prov(row, field):
    return (row.classic_engine_row or {}).get("provenance", {}).get(field) or {}


def _xerox(mutate):
    r = copy.deepcopy(json.loads(XEROX.read_text()))
    mutate(r["structures"][0])
    return _by_shape(_records(r))


# ── finishing turns (the recorded case) ───────────────────────────────────

def test_prodclient_finishing_turns_come_from_the_spiral_callout():
    sp = _by_shape(_records(json.loads(PRODCLIENT.read_text())))["SPI"]
    pv = _prov(sp, "spiral_end_turns")
    assert (pv.get("class"), pv.get("value")) == ("OBSERVED", 1.5)          # was COMPANY_STANDARD 2.0
    assert "spiral finishing turns: 1.5 each end (OBSERVED)" in sp.needs_review_reason
    assert "not stated; engine default 2" not in sp.needs_review_reason


def test_callout_narrative_notes_are_not_a_source():
    """rebar_callouts[].notes is the model's restatement, not drawing text."""
    r = copy.deepcopy(json.loads(PRODCLIENT.read_text()))
    for c in r["structures"][0]["rebar_callouts"]:
        c["evidence_text"] = c["evidence_text"].replace("; 1 1/2 TURNS TOP AND BOTTOM OF SPIRAL", "")
        c["notes"] = "1 1/2 turns top and bottom of the spiral"
    sp = _by_shape(_records(r))["SPI"]
    assert _prov(sp, "spiral_end_turns").get("class") == "COMPANY_STANDARD"


def test_a_callout_turns_value_that_disagrees_with_the_notes_is_a_conflict():
    s = copy.deepcopy(json.loads(G06.read_text()))
    s["rebar_callouts"][1]["evidence_text"] += "; 2 FINISHING TURNS AT EACH END"
    sp = _by_shape(_records({"structures": [s]}))["SPI"]
    assert _prov(sp, "spiral_end_turns").get("class") != "OBSERVED"
    assert "different spiral finishing turns" in sp.needs_review_reason


# ── ring lap ──────────────────────────────────────────────────────────────

def _lap_only_in_callout(s):
    s["rebar_callouts"][2]["evidence_text"] += "; TIES LAP 12\""


def test_a_ring_lap_quoted_only_in_the_tie_callout_is_read():
    ring = _xerox(_lap_only_in_callout)["Rng"]
    assert (_prov(ring, "ring_lap_in").get("class"), _prov(ring, "ring_lap_in").get("value")) == ("OBSERVED", 12.0)
    assert ring.classic_engine_row["row"]["leg_k_in"] == 12.0
    assert (ring.classic_engine_row["fabrication_withheld"] or {}).get("token") != "ring_lap_unconfirmed"


def test_a_vertical_lap_in_a_vertical_callout_is_not_a_ring_lap():
    def vert_lap(s):
        s["rebar_callouts"][0]["evidence_text"] += "; VERTICALS LAP 30 DB"
    ring = _xerox(vert_lap)["Rng"]
    assert _prov(ring, "ring_lap_in").get("class") != "OBSERVED"
    assert ring.classic_engine_row["fabrication_withheld"]["token"] == "ring_lap_unconfirmed"


# ── printed hook on the verticals ─────────────────────────────────────────

def test_a_vertical_hook_quoted_only_in_the_callout_still_withholds_the_vertical():
    def hook_only_in_callout(s):
        s["cage_params"]["vertical_bars"][0]["verbatim"] = "#5 VERTICAL REBAR TYPICAL OF 4"
    v = _xerox(hook_only_in_callout)["Str"]
    assert v.classic_engine_row["fabrication_withheld"]["token"] == "printed_bend_not_modelled"
    assert "J-HOOK" in v.needs_review_reason


def test_a_tie_hook_clause_does_not_flag_the_verticals():
    def tie_hook(s):
        s["cage_params"]["vertical_bars"][0]["verbatim"] = "#5 VERTICAL REBAR TYPICAL OF 4"
        s["rebar_callouts"][0]["evidence_text"] = "#5 VERTICAL REBAR TYPICAL OF 4"
        s["rebar_callouts"][2]["evidence_text"] += "; TIES W/ 135° HOOKS EACH END"
    v = _xerox(tie_hook)["Str"]
    assert (v.classic_engine_row["fabrication_withheld"] or {}).get("token") != "printed_bend_not_modelled"


# ── the schema-extraction route gets the same text ────────────────────────

def test_schema_fallback_route_reads_callout_turns_too():
    s = copy.deepcopy(json.loads(PRODCLIENT.read_text()))["structures"][0]
    params = copy.deepcopy(s.pop("cage_params"))
    params.pop("archetype", None)
    s["structure_label"] = "Drilled pier cage"
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    sp = _by_shape(_records({"structures": [s]}, param_extractor=stub))["SPI"]
    assert (_prov(sp, "spiral_end_turns").get("class"), _prov(sp, "spiral_end_turns").get("value")) == ("OBSERVED", 1.5)
