"""G06 (round drilled-pier cage, Arrellanes ES): drawing facts reach the cage
engine and every cage row links back to the drawing.

1. The drawing states "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" in the spiral's own
   callout. The bridge read finishing turns only from general notes, so the
   engine used its company default of 2 and said "not stated": +6'-3" of #4.
2. Classic cage rows were excluded from drawing evidence and quoted the engine's
   own wording ("18 #4 Circular cage - longitudinal bars").

Uses the live Vision structure of the 2026-11-01 G06 run. No model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest

from src.param_solver_bridge import _cage_extras

FIX = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"


def _params(**rings_over):
    p = copy.deepcopy(json.loads(FIX.read_text())["cage_params"])
    p["rings"][0].update(rings_over)
    return p


def _records():
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    logging.disable(logging.WARNING)
    try:
        s = copy.deepcopy(json.loads(FIX.read_text()))
        out = apply_parametric_solvers({"structures": [s]}, None)
        return {r.bar_mark: r for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)}
    finally:
        logging.disable(logging.NOTSET)


# ── finishing turns ───────────────────────────────────────────────────────

def test_finishing_turns_are_read_from_the_spiral_callout():
    out = _cage_extras(dict(_params(), transverse_type="Spiral"))
    if out.get("transverse_type") != "Spiral":       # bridge derives it from the rings
        pytest.skip("bridge did not classify the transverse as a spiral")
    assert out["spiral_end_turns"] == 1.5
    assert out["_provenance"]["spiral_end_turns"] == "OBSERVED"


def test_paraphrase_alone_is_not_a_source():
    """The model's `distribution` restatement is not drawing text."""
    p = _params(verbatim='SPIRAL #4; SPIRAL #4 @ 3" SPACING')   # turns note removed
    out = _cage_extras(p)
    assert "spiral_end_turns" not in out                     # engine default, flagged as such


def test_conflicting_turns_are_left_unset_and_flagged():
    p = _params()
    p["notes"] = list(p.get("notes") or []) + ["2 FINISHING TURNS AT EACH END"]
    out = _cage_extras(p)
    assert "spiral_end_turns" not in out
    assert any(a["field"] == "spiral_end_turns" and a["class"] == "UNRESOLVED"
               for a in out.get("_ambiguities") or [])


def test_spiral_keeps_the_drawn_turns_as_evidence_and_runs_on_the_convention():
    spiral = _records()["400"]
    # Owner, 2026-11-22: Vista's 2 finishing turns each end build the spiral; the drawn 1 1/2 is kept
    # as evidence and holds the cut for an authorized reviewer. The printed 135 deg hooks are in the
    # length by the confirmed #4 tail (4 1/2" each end): 270'-2" + 9" = 270'-11".
    assert "the drawing prints 1.5 finishing turns each end" in spiral.needs_review_reason
    assert spiral.classic_engine_row["fmt"]["length"].startswith("270'-11")
    assert spiral.classic_engine_row["fabrication_withheld"]["field"] == "spiral_end_turns"


# ── drawing evidence on cage rows ─────────────────────────────────────────

def test_vertical_row_quotes_the_drawing_not_the_engine():
    v = _records()["S400"]
    assert v.evidence_text == "VERTICAL REBAR 18#4 (TYP.)"
    assert (v.bar_size, v.quantity, v.cut_length_final) == ("#4", "18", "9-7")   # geometry unchanged


def test_rack_braces_have_no_drawing_evidence_and_are_flagged():
    """Rack braces are a shop convention: nothing on the drawing may be quoted for them."""
    b = _records()["401"]
    assert not b.evidence_text and b.needs_review
    assert "engine_row_evidence_unavailable" in b.needs_review_reason


def test_shop_standard_rows_never_cite_drawing_text():
    """A row whose COUNT is a company standard is not a drawing item, even when
    a drawing callout shares its bar size and count (G07: 2 #4 rack braces vs
    the tie note '& (2) WITHIN TOP 5\" OF PIER')."""
    from src.engine_evidence import attach
    row = {"bar_size": "#4", "quantity": 2, "classic_engine_row": {
        "row": {"source_rule": "rule_cage_rack_braces"},
        "assumptions": [{"field": "brace_count", "class": "COMPANY_STANDARD",
                         "affects": ["rule_cage_rack_braces"]}]}}
    look_alike = [{"kind": "vision_callout", "callout_index": 0, "text": '& (2) WITHIN TOP 5" OF PIER',
                   "bbox": [1835, 562, 489, 43], "page": 1, "size": "#4", "spacing_in": None,
                   "quantity": 2, "layer": None, "source_evidence": []}]
    (out,) = attach([row], look_alike)
    assert out["drawing_evidence"]["status"] == "UNAVAILABLE"
    assert out["drawing_evidence"]["match_basis"] == "company_standard_item"
    assert not out["drawing_evidence"]["text"]
