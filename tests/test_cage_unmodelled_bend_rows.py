"""A printed bend the cage engine does not model never ships as a cut length.

Oct-27 light-pole pier ("Xerox Scan", UCSB): the sheet prints

    "#5 VERTICAL REBAR TYPICAL OF 4; STANDARD 180 deg J-HOOK AT BOTTOM OF
     VERTICAL REBAR TYPICAL OF 4"

The Classic Circular Cage engine builds STRAIGHT verticals, so its length
(cage depth - top clear - bottom clear = 5'-6") is short of the bar as drawn.
The bridge already raises the `vertical_end_hook` ambiguity for it; before
this fix the row still went out with cut_length 5'-6", i.e. a bar that cannot
be cut as drawn and is short. The generic (unrouted) lane on the same drawing
already withheld it (`printed_hook_not_dimensioned`), so the two lanes also
disagreed.

The row stays visible with its engine shape and legs; only the cut length is
withheld, exactly as for a shop-default row.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import (
    UNMODELLED_SHAPE_TOKEN,
    build_contract,
    classic_payload,
    fabrication_withheld,
    run_classic_engine,
)
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

ROUTED = json.loads((Path(__file__).parent / "fixtures" / "cage_xerox_1027"
                     / "routed_bar_takeoff_response.json").read_text())

_CUT_KEYS = ("cut_length", "cut_length_final", "fabricator_cut_length",
             "estimated_cut_length", "cut_length_raw", "length")


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def _verticals(hook_text: str | None):
    """Contract + payload for the cage verticals, with or without the printed hook."""
    dims = {"cage_depth_ft": 6.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5",
            "vert_count": 4, "ring_bar_size": "#3", "ring_spacing_in": 12.0,
            "_provenance": {}}
    if hook_text:
        dims["_ambiguities"] = [{"field": "vertical_end_hook", "class": "UNRESOLVED",
                                 "affects": ["verts"], "why": hook_text}]
    c = build_contract(dims)
    rows, warnings = run_classic_engine(c["inputs"])
    vert = next(r for r in rows if r.source_rule == "rule_cage_verticals")
    return vert, c, classic_payload(vert, c, warnings)


def test_printed_vertical_hook_withholds_the_engine_cut_length():
    vert, c, p = _verticals('"STANDARD 180 deg J-HOOK AT BOTTOM OF VERTICAL REBAR"')
    assert p["fabrication_withheld"]["token"] == UNMODELLED_SHAPE_TOKEN
    assert p["fabrication_withheld"]["field"] == "vertical_end_hook"
    assert p["review_reasons"][0].startswith(UNMODELLED_SHAPE_TOKEN)
    # The engine geometry itself is untouched: only the published cut length goes.
    assert vert.length_in == 66.0 and p["row"]["length_in"] == 66.0


def test_verticals_without_a_printed_hook_keep_their_cut_length():
    vert, c, p = _verticals(None)
    assert p["fabrication_withheld"] is None
    assert not any(r.startswith(UNMODELLED_SHAPE_TOKEN) for r in p["review_reasons"])
    assert vert.length_in == 66.0


def test_an_unmodelled_bend_on_the_verticals_does_not_touch_the_rings():
    vert, c, _ = _verticals('"180 deg J-HOOK AT BOTTOM"')
    rows, warnings = run_classic_engine(c["inputs"])
    ring = next(r for r in rows if r.source_rule == "rule_cage_hoops_standard")
    assert fabrication_withheld(ring, c["provenance"],
                                [a for a in c["assumptions"] if ring.source_rule in a["affects"]]) is None


def test_oct27_vertical_is_listed_without_a_cut_length():
    recs = _records(ROUTED)
    verts = [r for r in recs if r["bar_size"] == "#5"]
    assert len(verts) == 1
    v = verts[0]
    assert v["quantity"] in (4, "4") and v["bar_shape"] == "straight"    # still visible
    for key in _CUT_KEYS:
        assert v[key] in (None, ""), key
    assert v["needs_review"] and UNMODELLED_SHAPE_TOKEN in v["needs_review_reason"]
    # the drawing text that caused it is still on the row
    assert "J-HOOK" in v["needs_review_reason"]
    # and the engine's own number is still auditable in the payload
    assert v["classic_engine_row"]["row"]["length_in"] == 66.0


def test_rings_on_the_same_cage_still_ship_a_cut_length():
    recs = _records(ROUTED)
    rings = [r for r in recs if r["bar_size"] == "#3"]
    assert rings and all(r["cut_length"] for r in rings)
    assert not any(UNMODELLED_SHAPE_TOKEN in (r["needs_review_reason"] or "") for r in rings)
