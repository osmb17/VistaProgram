"""Printed spiral finishing turns quoted only in the callout evidence still reach the spiral.

Saved production-model reads of one round drilled-pier family (2026-11-22 replay on main):
every read quoted the printed note "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" in the spiral's
``rebar_callouts[].evidence_text``. In two of eight reads the cage parameter reply left it
out of ``cage_params``, so the spiral ran on the engine default of 2 each end. Same drawing,
two different spiral estimates, and the one built on the default looked like a drawing fact
to anyone comparing totals.

The spiral end hook already has this fallback (``_spiral_hook_from_callouts``); the turns did
not. Rule: the callouts' quoted drawing text is a second source for the turns, never the
model's narrative (callout ``notes``, the spiral's ``distribution``). A value found only there
builds the estimate but the cut stays withheld: a sibling read that dropped the turns note had
dropped the printed 135 deg end hook too, and its spiral would otherwise have been released short.
Two different stated values are a conflict: no value, cut withheld.

Recorded model reads only; no model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

FIX = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"
TURNS = "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL"


def _rows(s, param_extractor=None):
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers({"structures": [s]}, None, param_extractor=param_extractor)
        return convert_barlist_to_records(generate_full_barlist(out), "t", 1)
    finally:
        logging.disable(logging.NOTSET)


def _spiral(rows):
    (sp,) = [r for r in rows if (r.classic_engine_row or {}).get("row", {}).get("shape") == "SPI"]
    return sp


def _read(mutate=None):
    s = copy.deepcopy(json.loads(FIX.read_text()))
    if mutate:
        mutate(s)
    return s


def _params_without_turns(s):
    """The cage parameter reply as the two lossy reads gave it: no turns in notes or verbatim."""
    cp = s["cage_params"]
    cp["notes"] = [n for n in cp["notes"] if "turn" not in n.lower()]
    for r in cp["rings"]:
        r["verbatim"] = r["verbatim"].replace("; " + TURNS, "")


def _turns_line(sp):
    return [ln for ln in sp.needs_review_reason.split(" | ") if "finishing turns" in ln.lower()]


def _est(sp):
    return sp.classic_engine_row["row"].get("length_display") or sp.estimated_cut_length


def test_the_full_read_keeps_the_printed_turns_as_evidence():
    # With the 2-turn convention (src/spiral_finish.py) the printed 1 1/2 is evidence, not the build value.
    sp = _spiral(_rows(_read()))
    assert "the drawing prints 1.5 finishing turns each end" in sp.needs_review_reason


def test_turns_quoted_only_in_the_callout_evidence_reach_the_spiral():
    full = _spiral(_rows(_read()))
    lossy = _read(_params_without_turns)
    assert TURNS in lossy["rebar_callouts"][1]["evidence_text"] and TURNS not in json.dumps(lossy["cage_params"])
    sp = _spiral(_rows(lossy))
    assert any("1.5 each end" in ln and "COMPANY_STANDARD" not in ln for ln in _turns_line(sp)), _turns_line(sp)
    assert _est(sp) == _est(full), "same drawing, same spiral estimate"
    assert "read from the spiral callout" in sp.needs_review_reason and TURNS in sp.needs_review_reason


def test_turns_recovered_from_the_callout_never_release_a_spiral_whose_hook_note_was_lost_too():
    def lossy_no_hook(s):
        _params_without_turns(s)
        s["cage_params"]["notes"] = [n for n in s["cage_params"]["notes"] if "hook" not in n.lower()]
        for c in s["rebar_callouts"]:
            c["evidence_text"] = c["evidence_text"].replace("; 135° SEISMIC HOOKS AT END OF SPIRAL", "")
            for e in c.get("source_evidence") or []:
                e["text"] = e["text"].replace("; 135° SEISMIC HOOKS AT END OF SPIRAL", "")
    s = _read(lossy_no_hook)
    quoted = [c["evidence_text"] for c in s["rebar_callouts"]] + [e["text"] for c in s["rebar_callouts"]
                                                                   for e in c.get("source_evidence") or []]
    assert not any("hook" in q.lower() for q in quoted) and TURNS in s["rebar_callouts"][2]["evidence_text"]
    sp = _spiral(_rows(s))
    assert not sp.cut_length_final, "estimate only: the read that lost the turns note may have lost the hook"
    assert sp.classic_engine_row["fabrication_withheld"]["field"] == "spiral_end_turns"


def test_no_turns_anywhere_runs_on_the_confirmed_convention():
    def strip_all(s):
        _params_without_turns(s)
        for c in s["rebar_callouts"]:
            c["evidence_text"] = c["evidence_text"].replace("; " + TURNS, "")
            for e in c.get("source_evidence") or []:
                e["text"] = e["text"].replace("; " + TURNS, "")
    sp = _spiral(_rows(_read(strip_all)))
    assert any("COMPANY_STANDARD" in ln for ln in _turns_line(sp))
    assert sp.classic_engine_row["provenance"]["spiral_end_turns"].get("rule_id") == "VISTA-SPIRAL-TURNS-001"
    assert "the drawing prints" not in sp.needs_review_reason          # nothing printed, nothing held for turns
    assert (sp.classic_engine_row.get("fabrication_withheld") or {}).get("field") != "spiral_end_turns"


def test_the_models_narrative_is_not_a_source():
    def narrative_only(s):
        strip = lambda t: t.replace("; " + TURNS, "")  # noqa: E731
        _params_without_turns(s)
        for c in s["rebar_callouts"]:
            c["evidence_text"] = strip(c["evidence_text"])
            for e in c.get("source_evidence") or []:
                e["text"] = strip(e["text"])
            c["notes"] = "continuous spiral, 1 1/2 extra turns top and bottom"
    sp = _spiral(_rows(_read(narrative_only)))
    assert any("COMPANY_STANDARD" in ln for ln in _turns_line(sp))


def test_callout_and_params_disagree_is_a_conflict_with_the_cut_withheld():
    def disagree(s):
        for c in s["rebar_callouts"]:
            c["evidence_text"] = c["evidence_text"].replace(TURNS, "2 TURNS TOP AND BOTTOM OF SPIRAL")
            for e in c.get("source_evidence") or []:
                e["text"] = e["text"].replace(TURNS, "2 TURNS TOP AND BOTTOM OF SPIRAL")
    sp = _spiral(_rows(_read(disagree)))
    assert not sp.cut_length_final
    assert "spiral_end_turns" in sp.needs_review_reason and "1.5, 2" in sp.needs_review_reason
    assert not any("(OBSERVED)" in ln for ln in _turns_line(sp)), "neither value is taken as the drawing's"


def test_schema_fallback_route_reads_the_callout_turns_too():
    s = _read()
    params = copy.deepcopy(s.pop("cage_params"))
    params.pop("archetype", None)
    params["notes"] = [n for n in params["notes"] if "turn" not in n.lower()]
    for r in params["rings"]:
        r["verbatim"] = r["verbatim"].replace("; " + TURNS, "")
    s["structure_label"] = "Drilled pier cage"
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}  # noqa: E731
    sp = _spiral(_rows(s, param_extractor=stub))
    assert any("1.5 each end" in ln and "COMPANY_STANDARD" not in ln for ln in _turns_line(sp)), _turns_line(sp)
    assert not sp.cut_length_final


def test_a_vertical_callout_mentioning_turns_is_not_a_spiral_fact():
    def vert_turns(s):
        _params_without_turns(s)
        for c in s["rebar_callouts"][1:]:
            c["evidence_text"] = c["evidence_text"].replace("; " + TURNS, "")
            for e in c.get("source_evidence") or []:
                e["text"] = e["text"].replace("; " + TURNS, "")
        s["rebar_callouts"][0]["evidence_text"] = "VERTICAL REBAR 18#4 (TYP.); 3 TURNS OF TIE WIRE AT EACH BAR"
    sp = _spiral(_rows(_read(vert_turns)))
    assert any("COMPANY_STANDARD" in ln for ln in _turns_line(sp))
