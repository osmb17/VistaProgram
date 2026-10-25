"""G09 tank pad (live Vision answer) through the legacy calculator path.

1. Rebar placed AT anchor bolts ("ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B",
   "12 MK 615 ... TYP. 8 SPOTS") is rebar. It was dropped as anchor hardware.
   Real anchor-rod lines (no #N size, or the bolt is the subject) still drop.
2. When Vision reports shape_type "unknown" and reads no bar dimension, the
   generic span - clearance length (and any default hook) is not drawing data:
   the row is flagged instead of presented as definitive.
"""

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.rebar_calculator import _is_non_rebar_hardware_callout, generate_full_barlist

STRUCT = json.loads((Path(__file__).parent / "fixtures/g09_tank_pad/vision_structure.json").read_text())


def _records(struct=None):
    calc = generate_full_barlist({"job_id": "G09", "structures": [copy.deepcopy(struct or STRUCT)]})
    return [r.model_dump() for r in convert_barlist_to_records(calc, "G09", 1)]


def test_rebar_at_tank_anchor_bolts_is_kept():
    recs = _records()
    hold = [r for r in recs if r["bar_size"] == "#6" and r["quantity"] == "32"]
    assert [(r["dim_b"], r["bar_shape"]) for r in hold] == [("8-0", "straight")]      # gold F09: 32 #6 x 8-0
    assert [r["quantity"] for r in recs if r["bar_mark"] == "615"] == ["96"]          # gold F10: 96 MK 615


def test_rows_without_a_drawn_shape_or_length_are_flagged():
    recs = {(r["bar_mark"], r["location"]): r for r in _records()}
    for (mark, loc), r in recs.items():
        if mark in ("810", "811", "814", "615"):         # shape "unknown", no dims read
            assert r["needs_review"] is True and "shape_and_length_not_drawn" in r["needs_review_reason"], (mark, loc)
    hold = next(r for r in recs.values() if r["bar_size"] == "#6" and r["quantity"] == "32")
    assert "shape_and_length_not_drawn" not in (hold["needs_review_reason"] or "")   # 8-0 is printed
    # printed counts are untouched
    assert sorted(r["quantity"] for r in recs.values() if r["bar_mark"] in ("810", "811")) == ["16", "16", "34", "34"]


def test_a_drawn_dimension_clears_the_flag():
    s = copy.deepcopy(STRUCT)
    for c in s["rebar_callouts"]:
        if c.get("bar_marks") == ["810"]:
            c["dim_b"] = "15-4"
    flagged = [r for r in _records(s) if r["bar_mark"] == "810"
               and "shape_and_length_not_drawn" in (r["needs_review_reason"] or "")]
    assert flagged == []


@pytest.mark.parametrize("callout,hardware", [
    ({"bar_size": "#6", "location": "at tank anchor bolts", "notes": "12 per spot"}, False),
    ({"bar_size": "#6", "location": "double mat", "notes": "ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B"}, False),
    ({"bar_size": "#5", "location": "around anchor rods", "notes": ""}, False),
    ({"bar_size": "", "location": "at tank anchor bolts", "notes": "(8) 1in dia anchor bolts"}, True),
    ({"bar_size": "#6", "location": "anchor bolts", "notes": "1in dia anchor bolt with hex nut"}, True),
    ({"bar_size": "1\"", "location": "anchor rods", "notes": ""}, True),
])
def test_hardware_filter_reads_position_not_subject(callout, hardware):
    assert _is_non_rebar_hardware_callout(callout) is hardware


def test_hyphenated_anchor_bolt_position_is_still_position():
    c = {"bar_size": "#6", "location": "additional bars at tank anchor bolts",
         "notes": "likely stirrups or hairpins at the anchor-bolt bands"}
    assert _is_non_rebar_hardware_callout(c) is False


def test_legend_row_repeating_the_same_drawn_callout_merges_with_a_conflict():
    """Live run 2: Vision read "ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B" as 32 (location
    "double mat"); legend recovery read 64 ("... top & bottom"). One row, conflict kept."""
    from src import bar_takeoff as BT

    ev = "ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B ... TYP. 8 SPOTS"
    base = {"bar_size": "#6", "quantity": 32, "location": "double mat", "bar_type": "fixed_qty",
            "bar_marks": [], "dim_b": "8-0", "evidence_text": ev}
    other = {"bar_size": "#8", "quantity": 34, "location": "top mat", "bar_type": "fixed_qty",
             "bar_marks": ["810"], "evidence_text": "34 MK 810 @12 (T)"}
    data = BT._seed_extracted_callout_audit({"structures": [{"structure_label": "pad",
                                                             "rebar_callouts": [base, other]}]})
    row = dict(base, quantity=64, location="add'l rebar at tank anchor bolts - top & bottom",
               resolved_from_source="legend_row_recovery")
    out = BT._merge_recovered_legend_rows(data, [(0, row)], 1)
    six = [c for c in out["structures"][0]["rebar_callouts"] if c["bar_size"] == "#6"]
    assert len(six) == 1
    assert [(c["field"], c["existing_value"], c["candidate_value"]) for c in six[0]["conflicts"]] == [
        ("quantity", "32", "64")]
    # a different drawn text is still a new row
    out = BT._merge_recovered_legend_rows(data, [(0, dict(row, evidence_text="4#6 X 8-0 EACH SIDE"))], 1)
    assert len([c for c in out["structures"][0]["rebar_callouts"] if c["bar_size"] == "#6"]) == 2


def test_a_default_hook_on_an_unknown_shape_is_removed_and_flagged():
    """Live run 2 read B 15-4 for MK 810 but no legs; the generic path used to hook the
    "top mat" bar 12 x db while the same mark's bottom row stayed straight."""
    from src import bar_takeoff as BT

    fix = Path(__file__).parent / "fixtures/g09_tank_pad"
    data = BT._seed_extracted_callout_audit(
        {"job_id": "G09", "structures": [json.loads((fix / "vision_structure_run2.json").read_text())]})
    legend = json.loads((fix / "legend_rows_run2.json").read_text())["legend_rows"]
    rows = [BT._normalize_recovered_legend_row(extracted_data=data, target_idx=0, raw_row=r,
                                               source="legend_row_recovery") for r in legend]
    data = BT._merge_recovered_legend_rows(data, [r for r in rows if r], 1)
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(data), "G09", 1)]
    rows = [r for r in recs if r["bar_mark"] in ("810", "811")]
    # gold B 15-4 / 33-1; the #6 hold bars are one row with the 32-vs-64 count kept as a conflict
    six = [r for r in recs if r["bar_size"] == "#6" and r["bar_mark"] != "615"]
    assert len(six) == 1 and "source_conflict" in six[0]["needs_review_reason"]
    # No default 12 x db hook any more: same mark, same (assumed straight) shape, both flagged.
    assert {(r["bar_mark"], r["bar_shape"], r["dim_a"]) for r in rows} == {("810", "straight", None),
                                                                          ("811", "straight", None)}
    top810 = [r for r in rows if r["bar_mark"] == "810" and r["location"].startswith("top")]
    assert top810 and "default_hook_removed" in top810[0]["needs_review_reason"]
    assert all("shape_not_drawn_straight_assumed" in r["needs_review_reason"] for r in rows)
