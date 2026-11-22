"""A printed spiral end hook is never dropped from a cut-ready spiral.

G06 (Arrellanes ES drilled pier) prints "135° SEISMIC HOOKS AT END OF SPIRAL"
with a leader to the spiral. The Classic Circular Cage engine builds a spiral as
pitch turns + finishing turns only (no end-hook tail), so its length is short of
the fabricated bar by both hooks. Main published that length as cut-ready
(263'-10 3/4") and never mentioned the hook.

The rule is the one the cage contract already applies to a printed hook on a
vertical (``printed_bend_not_modelled``): keep the row, its size, quantity,
shape and the engine's provisional length visible, quote the drawing note, and
withhold the cut length until the hook is detailed. No hook length is invented.

Recorded model reads only; no model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest

from src.param_solver_bridge import _cage_extras

FIX = Path(__file__).parent / "fixtures"
G06 = FIX / "g06_arrellanes" / "vision_structure.json"
HOOK_NOTE = "135° SEISMIC HOOKS AT END OF SPIRAL"


def _records(extracted):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers(copy.deepcopy(extracted), None)
        return [r for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)]
    finally:
        logging.disable(logging.NOTSET)


def _g06(mutate=None):
    s = copy.deepcopy(json.loads(G06.read_text()))
    if mutate:
        mutate(s)
    return {r.bar_mark: r for r in _records({"structures": [s]})}


def _spiral(rows):
    (sp,) = [r for r in rows if (r.classic_engine_row or {}).get("row", {}).get("shape") == "SPI"]
    return sp


def _strip_hook_text(s):
    """The same G06 read with every mention of the spiral hook removed."""
    s["cage_params"]["notes"] = [n for n in s["cage_params"]["notes"] if "hook" not in n.lower()]
    for c in s["rebar_callouts"]:
        c["evidence_text"] = str(c.get("evidence_text") or "").replace("; " + HOOK_NOTE, "")
        for ev in c.get("source_evidence") or []:
            ev["text"] = str(ev.get("text") or "").replace("; " + HOOK_NOTE, "")


# ── the clause reader ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    HOOK_NOTE,
    "135 deg seismic hooks at the end of the spiral",
    'SPIRAL #4 @2\'-0", 1 1/2 TURNS TOP AND BOTTOM OF SPIRAL, 135° SEISMIC HOOKS AT END OF SPIRAL',
    "SPIRAL SHALL TERMINATE WITH A 135 DEGREE HOOK AT EACH END",
])
def test_printed_spiral_end_hook_is_read(text):
    from src.param_solver_bridge import spiral_end_hook_ambiguity
    amb = spiral_end_hook_ambiguity([text])
    assert amb and amb["field"] == "spiral_end_hook" and amb["class"] == "UNRESOLVED"
    assert amb["affects"] == ["rings"]
    assert "hook" in amb["why"].lower()


@pytest.mark.parametrize("text", [
    "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL",                       # turns, no hook
    "STANDARD 180° J-HOOK AT BOTTOM OF VERTICAL REBAR",           # a vertical's hook
    "Eight Ø1 1/4\" x 36\" anchor rods are not rebar - excluded",  # not a bar hook at all
    "1 1/2 EXTRA TURNS IN LIEU OF HOOKS AT SPIRAL ENDS",          # hooks explicitly not used
    "NO HOOKS REQUIRED AT ENDS OF SPIRAL",
    "",
])
def test_other_text_is_not_a_spiral_end_hook(text):
    from src.param_solver_bridge import spiral_end_hook_ambiguity
    assert spiral_end_hook_ambiguity([text]) is None


# ── G06: the bridge, then the barlist row ─────────────────────────────────

def test_g06_bridge_flags_the_printed_hook():
    p = json.loads(G06.read_text())["cage_params"]
    out = _cage_extras(copy.deepcopy(p))
    assert out["transverse_type"] == "Spiral"
    (amb,) = [a for a in out.get("_ambiguities") or [] if a["field"] == "spiral_end_hook"]
    assert "135° seismic hooks at end of spiral" in amb["why"]


def test_g06_spiral_cut_length_is_withheld_with_the_note_quoted():
    sp = _g06()["400"]
    cer = sp.classic_engine_row
    assert cer["fabrication_withheld"]["token"] == "printed_bend_not_modelled"
    assert cer["fabrication_withheld"]["field"] == "spiral_end_hook"
    assert not sp.cut_length_final                                   # no cut-ready length
    assert "printed_bend_not_modelled" in sp.needs_review_reason
    assert "135° seismic hooks at end of spiral" in sp.needs_review_reason
    # Everything the drawing does state is unchanged and still visible.
    assert (sp.bar_size, sp.quantity) == ("#4", "1")
    assert cer["row"]["shape"] == "SPI"
    assert cer["fmt"]["length"].startswith("263'-10")               # engine length kept as provisional
    assert "spiral finishing turns: 1.5 each end (OBSERVED)" in sp.needs_review_reason


def test_g06_verticals_and_braces_are_untouched():
    rows = _g06()
    v = rows["S400"]
    assert (v.bar_size, v.quantity, v.cut_length_final) == ("#4", "18", "9-7")
    assert v.classic_engine_row["fabrication_withheld"] is None
    assert rows["401"].classic_engine_row["fabrication_withheld"]["token"] == "shop_default_not_on_drawing"


def test_spiral_without_a_printed_hook_stays_cut_ready():
    sp = _g06(_strip_hook_text)["400"]
    assert sp.classic_engine_row["fabrication_withheld"] is None
    assert sp.cut_length_final.startswith("263-10")


def test_hook_quoted_only_in_the_callout_evidence_is_still_caught():
    """prodclient-style read: the hook is in rebar_callouts[].evidence_text only."""
    def only_in_callout(s):
        s["cage_params"]["notes"] = [n for n in s["cage_params"]["notes"] if "hook" not in n.lower()]
    sp = _g06(only_in_callout)["400"]
    assert sp.classic_engine_row["fabrication_withheld"]["field"] == "spiral_end_hook"
    assert HOOK_NOTE in sp.needs_review_reason


def test_paraphrase_alone_is_not_a_source():
    """The model's `distribution` restatement is not drawing text."""
    def paraphrase_only(s):
        _strip_hook_text(s)
        assert "hook" in s["cage_params"]["rings"][0]["distribution"]
    sp = _g06(paraphrase_only)["400"]
    assert sp.classic_engine_row["fabrication_withheld"] is None


# ── every recorded G06 read that reaches the spiral row ───────────────────

@pytest.mark.parametrize("fixture", ["g06_opus55_r2", "g06_opus55_prodclient"])
def test_recorded_g06_reads_withhold_the_spiral(fixture):
    extracted = json.loads((FIX / fixture / "bar_takeoff_response.json").read_text())
    sp = _spiral(_records(extracted))
    assert sp.classic_engine_row["fabrication_withheld"]["field"] == "spiral_end_hook"
    assert not sp.cut_length_final


# ── nothing else moves ────────────────────────────────────────────────────

def test_hooked_ring_ties_still_run_as_t13_not_as_a_spiral_hook():
    p = copy.deepcopy(json.loads(G06.read_text())["cage_params"])
    p["rings"] = [{"bar_size": "#3", "spacing": "12in", "distribution": "",
                   "verbatim": "#3 TIES @ 12\" O.C. W/ 135° HOOKS", "evidence_view": "SECTION"}]
    p["notes"] = []
    out = _cage_extras(p)
    assert out["transverse_type"] == "T13 Rings"
    assert not [a for a in out.get("_ambiguities") or [] if a["field"] == "spiral_end_hook"]


def test_rectangular_cages_are_untouched():
    from src.param_solver_bridge import _rect_cage_extras
    params = {"structure_label": "PIER", "section_width": "2'-6\"", "section_depth": "2'-6\"",
              "cage_length": "5'-3\"",
              "longitudinal_bars": [{"bar_size": "#6", "verbatim": "#6 VERT, TYP OF (12)"}],
              "ties": [{"bar_size": "#4", "spacing": "12\"", "verbatim": "#4 CLOSED STIRRUPS @ 12\" O.C. W/ 135° HOOKS"}],
              "notes": [HOOK_NOTE]}
    out = _rect_cage_extras(params)
    assert not [a for a in out.get("_ambiguities") or [] if a.get("field") == "spiral_end_hook"]


# ── review findings on PR #19 ─────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    '#4 SPIRAL @ 3" PITCH, 135° HOOKS EACH END',                  # comma before the hook clause
    'NO.4 SPIRAL @ 3" W/ 135° HOOKS AT ENDS',                     # "NO." is a bar-size abbreviation
    "NO SPLICES IN SPIRAL - PROVIDE 135° HOOKS AT EACH END",      # the "NO" governs splices, not hooks
    "SPIRAL WITHOUT LAP SPLICES, 135 DEG HOOK EACH END OF SPIRAL",
])
def test_hook_tied_to_the_spiral_is_read(text):
    from src.param_solver_bridge import spiral_end_hook_ambiguity
    assert spiral_end_hook_ambiguity([text])


@pytest.mark.parametrize("text", [
    '#5 VERT W/ STD 90° HOOK AT BOTTOM, TIED INSIDE SPIRAL',      # the verticals' hook
    "ANCHOR RODS W/ 90° HOOK, CENTERED IN SPIRAL",                # hardware, not rebar
    "SPIRAL #4 @ 3\", NO 135° HOOKS",
])
def test_hook_on_another_bar_or_negated_is_not_the_spirals(text):
    from src.param_solver_bridge import spiral_end_hook_ambiguity
    assert spiral_end_hook_ambiguity([text]) is None


def test_spirals_own_callout_needs_no_spiral_word():
    """The ring entry of a spiral cage IS the spiral: its hook clause counts."""
    p = copy.deepcopy(json.loads(G06.read_text())["cage_params"])
    p["rings"][0]["verbatim"] = '#4 @ 3" PITCH; 135° HOOKS EACH END'
    p["notes"] = ["SPIRAL REINFORCEMENT"]
    out = _cage_extras(p)
    assert out["transverse_type"] == "Spiral"
    assert [a for a in out.get("_ambiguities") or [] if a["field"] == "spiral_end_hook"]


def test_vertical_hook_callout_does_not_withhold_the_spiral():
    def vertical_hook(s):
        _strip_hook_text(s)
        s["rebar_callouts"][0]["evidence_text"] = "#4 VERT W/ STD 90° HOOK AT BOTTOM, TIED INSIDE SPIRAL"
    sp = _g06(vertical_hook)["400"]
    assert sp.classic_engine_row["fabrication_withheld"] is None


def test_schema_fallback_route_reads_the_callout_evidence_too():
    """Same read reaching the engine through the opt-in schema extraction."""
    s = copy.deepcopy(json.loads(G06.read_text()))
    params = copy.deepcopy(s.pop("cage_params"))
    params.pop("archetype", None)
    params["notes"] = [n for n in params["notes"] if "hook" not in n.lower()]
    s["structure_label"] = "Drilled pier cage"
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers({"structures": [s]}, None, param_extractor=stub)
        rows = convert_barlist_to_records(generate_full_barlist(out), "t", 1)
    finally:
        logging.disable(logging.NOTSET)
    sp = _spiral(rows)
    assert HOOK_NOTE in s["rebar_callouts"][1]["evidence_text"]
    assert sp.classic_engine_row["fabrication_withheld"]["field"] == "spiral_end_hook"


# Written before the finishing-turns convention was recorded (2026-11-19): these pin a spiral with printed
# turns and no hook as cut-ready. The convention is covered in tests/test_spiral_finish_geometry.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("no_spiral_turns_convention")


# Written before the spiral hook tails and the 2-turn convention were applied (2026-11-22): these pin the
# mechanisms that still apply when no confirmed rule covers a spiral (an unmodelled printed hook, a default
# turn count). The rules are covered in tests/test_spiral_finish_geometry.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("no_spiral_shop_rules")
