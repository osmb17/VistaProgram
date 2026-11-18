"""
Shop-default cage rows are review items, not drawing bars.

Oct 27 light-pole pier: the printed drawing has no #4 and no brace, yet the
cage template adds 2 #4 U rack braces (brace_count/legs/shape all
COMPANY_STANDARD). They matched Dane's handwritten 2 #4 U-bars — agreement with
shop practice, not drawing evidence — and went out with a 3'-5" cut length.
They must stay visible but carry no cut length until an estimator accepts them.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import SHOP_DEFAULT_TOKEN, build_contract, classic_payload, run_classic_engine
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

ROUTED = json.loads((Path(__file__).parent / "fixtures" / "cage_xerox_1027"
                     / "routed_bar_takeoff_response.json").read_text())


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def test_oct27_braces_are_listed_but_not_cuttable():
    recs = _records(ROUTED)
    braces = [r for r in recs if r["bar_size"] == "#4"]
    assert len(braces) == 1
    b = braces[0]
    assert b["quantity"] in (2, "2") and b["bar_shape"] == "u_bar"       # still visible
    for key in ("cut_length", "cut_length_final", "fabricator_cut_length", "cut_length_raw", "length"):
        assert b[key] in (None, ""), key
    assert b["needs_review"] and SHOP_DEFAULT_TOKEN in b["needs_review_reason"]
    # a provisional estimate, labelled, and honest that a bent default's shape is assumed too
    assert b["estimated_cut_length"]
    assert f"ESTIMATE / NOT FOR FABRICATION: {b['estimated_cut_length']}" in b["needs_review_reason"]
    assert "developed (straight stock) length" in b["needs_review_reason"]
    assert "drawing-verified" in b["needs_review_reason"]


def test_drawing_bars_keep_their_cut_lengths():
    # The shop-default withholding must not spill onto bars the drawing calls
    # for. The #3 rings are the drawing bars on this sheet whose shape the
    # engine models end to end. (The #5 verticals are a drawing bar too, but
    # the sheet prints a 180 deg J-hook the Circular Cage engine does not
    # model, so their cut length is withheld under its own token — see
    # test_cage_unmodelled_bend_rows.py.) The sheet prints no ring lap, so as
    # printed the rings are withheld under their own token (ring lap unconfirmed,
    # tests/test_ring_lap_safety.py); with a lap stated they keep a cut length.
    lapped = copy.deepcopy(ROUTED)
    lapped["structures"][0]["cage_params"]["lap"] = '1\'-0"'      # synthetic: as if printed
    recs = _records(lapped)
    rings = [r for r in recs if r["bar_size"] == "#3"]
    assert rings
    for r in rings:
        assert r["cut_length"], r["bar_size"]
    for r in recs + _records(ROUTED):
        if r["bar_size"] != "#4":
            assert SHOP_DEFAULT_TOKEN not in (r["needs_review_reason"] or "")


def _brace_payload(prov_override=None):
    dims = {"cage_depth_ft": 6.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5", "vert_count": 4,
            "ring_bar_size": "#3", "ring_spacing_in": 12.0, "_provenance": {}}
    if prov_override:
        dims.update(prov_override["dims"])
        dims["_provenance"] = prov_override["prov"]
    c = build_contract(dims)
    rows, warnings = run_classic_engine(c["inputs"])
    brace = next(r for r in rows if r.source_rule == "rule_cage_rack_braces")
    return classic_payload(brace, c, warnings)


def test_default_braces_are_withheld_at_the_engine():
    p = _brace_payload()
    assert p["fabrication_withheld"]["field"] == "brace_count"
    assert p["review_reasons"][0].startswith(SHOP_DEFAULT_TOKEN)


def test_braces_the_drawing_specifies_are_not_withheld():
    p = _brace_payload({"dims": {"brace_count": 2.0, "brace_leg_in": 12.0, "brace_type": "U-bar"},
                        "prov": {"brace_count": "OBSERVED", "brace_leg_in": "OBSERVED", "brace_type": "OBSERVED"}})
    assert p["fabrication_withheld"] is None
    assert not any(r.startswith(SHOP_DEFAULT_TOKEN) for r in p["review_reasons"])


# Written before the rack-brace practice was confirmed (2026-11-18): these pin the brace row as a withheld
# shop default. The verified rule is covered in tests/test_cage_verified_brace_rule.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_brace_rule")
