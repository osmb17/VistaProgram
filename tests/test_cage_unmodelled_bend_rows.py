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

# Fabrication keys: always blank on a withheld row. estimated_cut_length is not
# here — it carries the labelled ESTIMATE (owner decision, 2026-11-06).
_CUT_KEYS = ("cut_length", "cut_length_final", "fabricator_cut_length",
             "cut_length_raw", "length")


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def _with_stated_lap(extracted, lap='1\'-0"'):
    """The recorded read with a ring lap added as if the sheet printed one
    (synthetic). The real sheet prints no lap, so its rings are withheld under
    their own token (tests/test_ring_lap_safety.py); these tests are about the
    vertical's bend, so the rings' lap is taken out of the way here."""
    e = copy.deepcopy(extracted)
    e["structures"][0]["cage_params"]["lap"] = lap
    return e


ROUTED_LAP = _with_stated_lap(ROUTED)


def _verticals(hook_text: str | None):
    """Contract + payload for the cage verticals, with or without the printed hook."""
    dims = {"cage_depth_ft": 6.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5",
            "vert_count": 4, "ring_bar_size": "#3", "ring_spacing_in": 12.0,
            "ring_lap_in": 12.0, "_provenance": {"ring_lap_in": "OBSERVED"},
            # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
            "top_clear_in": 3.0, "bot_clear_in": 3.0}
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
    # the engine length is shown as an estimate, never a cut length, and says why
    assert v["estimated_cut_length"] == "5-6"
    assert "ESTIMATE / NOT FOR FABRICATION: 5-6" in v["needs_review_reason"]
    assert "excludes the unmodelled" in v["needs_review_reason"] and "SHORTER" in v["needs_review_reason"]


def test_rings_on_the_same_cage_still_ship_a_cut_length():
    recs = _records(ROUTED_LAP)
    rings = [r for r in recs if r["bar_size"] == "#3"]
    assert rings and all(r["cut_length"] for r in rings)
    assert not any(UNMODELLED_SHAPE_TOKEN in (r["needs_review_reason"] or "") for r in rings)
    # As printed (no lap on the sheet) the rings are withheld for their OWN reason,
    # never for the verticals' bend.
    for r in (x for x in _records(ROUTED) if x["bar_size"] == "#3"):
        assert UNMODELLED_SHAPE_TOKEN not in (r["needs_review_reason"] or "")
        assert r["classic_engine_row"]["fabrication_withheld"]["token"] == "ring_lap_unconfirmed"


# ── downstream consumers of length / cut_length ───────────────────────────────
# A withheld row must stay VISIBLE and COUNTED everywhere, must not hand the
# withheld number back through another column, and must not have its weight
# silently counted as settled steel.

def test_withheld_straight_row_does_not_leak_the_length_through_dim_b():
    # dim_b of a straight Classic row is the length restated, not a bend leg.
    # barlist.csv DimB, the PDF export and the HTML barlist all read it.
    recs = _records(ROUTED)
    v = next(r for r in recs if r["bar_size"] == "#5")
    assert v["dim_b"] in (None, "")
    # a U-bar's dim_b IS a real leg and still shows, withheld or not
    brace = next(r for r in recs if r["bar_size"] == "#4")
    assert brace["bar_shape"] == "u_bar" and brace["dim_b"]


def test_withheld_row_survives_barlist_csv_with_its_identity_and_evidence(tmp_path):
    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_bar_takeoff
    import csv
    out = apply_parametric_solvers(copy.deepcopy(ROUTED), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    export_bar_takeoff(recs, tmp_path)
    with (tmp_path / "barlist.csv").open() as f:
        rows = {r["BarSize"]: r for r in csv.DictReader(f)}
    v = rows["#5"]
    assert v["Quantity"] == "4" and v["BarShape"] == "straight"      # not dropped
    assert "J-HOOK" in v["EvidenceText"]                             # evidence kept
    assert v["NeedsReview"] == "True" and UNMODELLED_SHAPE_TOKEN in v["NeedsReviewReason"]
    for col in ("Length", "FabricatorCutLength",
                "CutLength", "CutLengthRaw", "CutLengthFinal", "DimB"):
        assert v[col] == "", col
    assert v["EstimatedCutLength"] == "5-6" and "NOT FOR FABRICATION" in v["NeedsReviewReason"]
    # barlist.csv carries no weight column, so nothing is silently under-weighed
    assert not [c for c in v if "weight" in c.lower()]


def test_withheld_row_is_still_counted_in_the_html_barlist_piece_count():
    from src.export_html_barlist import _to_int_qty
    recs = _records(ROUTED)
    assert sum(_to_int_qty(r["quantity"]) for r in recs) == 14          # 4 + 8 + 2
    v = next(r for r in recs if r["bar_size"] == "#5")
    assert _to_int_qty(v["quantity"]) == 4


def test_classic_barlist_splits_settled_weight_from_withheld_weight(tmp_path):
    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_classic_barlist
    # Lap stated so the #3 rings are the settled steel this split is about (the
    # unconfirmed-lap split is covered in tests/test_ring_lap_safety.py).
    out = apply_parametric_solvers(copy.deepcopy(ROUTED_LAP), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    assert export_classic_barlist(recs, tmp_path)
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    # v1.1 meaning preserved: the total still covers every engine row
    assert s["total_weight_lb"] == round(s["fabrication_ready_weight_lb"]
                                         + s["withheld_weight_lb"], 2)
    assert s["fabrication_ready_weight_lb"] > 0 and s["withheld_weight_lb"] > 0
    by_mark = {b["row"]["mark"]: b for b in s["bars"]}
    # the hooked vertical's weight is in the withheld bucket, and it says why
    assert by_mark["S500"]["fabrication_withheld"]["token"] == UNMODELLED_SHAPE_TOKEN
    assert by_mark["S500"]["weight_lb"] > 0          # a lower bound, never dropped
    assert by_mark["400"]["fabrication_withheld"]["token"] == "shop_default_not_on_drawing"
    assert by_mark["300"]["fabrication_withheld"] is None
    assert s["fabrication_ready_weight_lb"] == by_mark["300"]["weight_lb"]


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
