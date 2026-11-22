"""Circular cages: a cut length built on an unverified dimension is withheld.

Rectangular cages already do this (PR #18, rect_cage_engine.unverified_geometry):
a row whose cut length is built from a dimension that is UNRESOLVED, deferred to
a referenced detail that is not in hand, or an unaccepted markup / conflict keeps
its count, size, shape and engine length as a labelled estimate, and loses its
fabrication-ready cut length. A dimension the drawing simply does not state
(COMPANY_STANDARD, no deferral) only flags, as before.

Circular cages had no such rule. The recorded G06 "prodclient" read leaves the
top clear UNRESOLVED (its own cover note: "A 2\" CLEAR dimension appears near the
top ... its exact reference is unclear"), so the engine ran its 3" default and
main published the 18 #4 verticals as cut-ready at 9'-6". The drawing's 2" clear
gives 9'-7" (G06 gold). Same rule, circular cut geometry; nothing recomputed.

Recorded model reads only; no model calls.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"
G06 = FIX / "g06_arrellanes" / "vision_structure.json"
PRODCLIENT = FIX / "g06_opus55_prodclient" / "bar_takeoff_response.json"
TOKEN = "unverified_dimension"


def _records(extracted):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    logging.disable(logging.WARNING)
    try:
        out = apply_parametric_solvers(copy.deepcopy(extracted), None)
        return list(convert_barlist_to_records(generate_full_barlist(out), "t", 1))
    finally:
        logging.disable(logging.NOTSET)


def _by_shape(rows):
    return {(r.classic_engine_row or {}).get("row", {}).get("shape"): r for r in rows}


def _g06(mutate=None):
    s = copy.deepcopy(json.loads(G06.read_text()))
    if mutate:
        mutate(s["cage_params"])
    return _by_shape(_records({"structures": [s]}))


def _withheld(r):
    return (r.classic_engine_row or {}).get("fabrication_withheld") or {}


# ── the recorded read that published a wrong cut length ───────────────────

def test_prodclient_verticals_are_not_cut_ready_on_an_unresolved_top_clear():
    v = _by_shape(_records(json.loads(PRODCLIENT.read_text())))["Str"]
    w = _withheld(v)
    assert w.get("token") == TOKEN and "top_clear_in" in w["fields"]
    assert not v.cut_length_final                                   # was "9-6" (gold 9'-7")
    assert TOKEN in v.needs_review_reason and "top_clear_in" in v.needs_review_reason
    # count, size, shape and the engine's estimate stay visible
    assert (v.bar_size, v.quantity) == ("#4", "18")
    assert v.classic_engine_row["fmt"]["length"] == "9'-6\""


def test_prodclient_spiral_is_not_cut_ready_either():
    """The spiral's run uses the same unresolved top clear. (With PR #19 the
    printed 135-degree end hooks withhold it first; either rule keeps the cut.)"""
    sp = _by_shape(_records(json.loads(PRODCLIENT.read_text())))["SPI"]
    w = _withheld(sp)
    assert w.get("token") in (TOKEN, "printed_bend_not_modelled")
    if w["token"] == TOKEN:
        assert "top_clear_in" in w["fields"]
    assert "top_clear_in" in sp.needs_review_reason
    assert not sp.cut_length_final
    assert (sp.bar_size, sp.quantity) == ("#4", "1")


# ── what does not change ──────────────────────────────────────────────────

def test_fully_stated_g06_is_unchanged():
    rows = _g06()
    assert _withheld(rows["Str"]) == {} and rows["Str"].cut_length_final == "9-7"
    # The spiral's only hold is the printed 1 1/2 turns against the confirmed 2-turn convention
    # (tests/test_spiral_finish_geometry.py), never a clearance or diameter.
    assert _withheld(rows["SPI"]).get("token") != TOKEN or _withheld(rows["SPI"]).get("field") == "spiral_end_turns"


def test_an_unstated_clear_is_a_company_standard_and_withholds_the_vertical_cut():
    """Was `..._and_only_flags` (default, flagged, cut kept at 9-6).
    2026-11-12 policy (owner-approved): the default clearance is a direct term of the vertical's
    length and is neither a drawing fact nor a verified shop rule, so the cut is withheld under
    shop_default_not_on_drawing until a reviewer approves the clearance value. Same as rectangular."""
    def no_clears(cp):
        cp.pop("top_clear"); cp.pop("bottom_clear")
        cp["cover_notes"] = [n for n in cp.get("cover_notes") or [] if "clear" not in n.lower() and "min" not in n.lower()]
    v = _g06(no_clears)["Str"]
    assert _withheld(v)["token"] == "shop_default_not_on_drawing"
    assert not v.cut_length_final and v.estimated_cut_length == "9-6"  # 10'-0" - 3" - 3", estimate only
    assert "company_standard: top_clear_in" in v.needs_review_reason


def test_clears_deferred_to_a_missing_detail_withhold_the_verticals():
    def deferred(cp):
        cp.pop("top_clear"); cp.pop("bottom_clear")
        cp["cover_notes"] = [n for n in cp.get("cover_notes") or [] if "clear" not in n.lower() and "min" not in n.lower()]
        cp["notes"] = list(cp.get("notes") or []) + ["FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)"]
    v = _g06(deferred)["Str"]
    w = _withheld(v)
    assert w.get("token") == TOKEN and {"top_clear_in", "bot_clear_in"} <= set(w["fields"])
    assert "1/S3.1" in w["why"]
    assert not v.cut_length_final


def test_an_unusable_stated_cover_withholds_the_rings_not_the_verticals():
    """Ring OD = hole - 2 x cover; the verticals' length does not use the cover."""
    from src.cage_engine import solve_circular_cage
    dims = dict(cage_depth_ft=6.0, hole_diameter_ft=2.0, vert_bar_size="#5", vert_count=6, ring_bar_size="#3",
                ring_spacing_in=12.0, top_clear_in=3.0, bot_clear_in=3.0, ring_lap_in=12.0,
                _provenance={"cover_in": "UNRESOLVED", "ring_lap_in": "OBSERVED"})
    rows = {c["classic_engine_row"]["row"]["shape"]: c["classic_engine_row"] for c in solve_circular_cage(dims)}
    assert (rows["Rng"]["fabrication_withheld"] or {}).get("token") == TOKEN
    assert rows["Rng"]["fabrication_withheld"]["fields"] == ["cover_in"]
    assert rows["Str"]["fabrication_withheld"] is None


# ── downstream: revisions and estimates keep it restricted ────────────────

def test_a_revision_never_releases_the_withheld_vertical():
    from src import derived_recalc as D
    v = _by_shape(_records(json.loads(PRODCLIENT.read_text())))["Str"]
    row = {"NeedsReviewReason": v.needs_review_reason, "BarShape": v.bar_shape, "Length": "", "NeedsReview": "True"}
    assert D.fabrication_restricted(row)
    assert "CutLengthFinal" in D.withheld_override_fields(row)
