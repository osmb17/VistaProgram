"""Evidence-first calculator rows (G09 tank pad, live Vision fixtures).

What the drawing states, as Vision read it, is kept; what it does not state is
left open or flagged, never filled by a solver default:
  * a drawn body length (dim_b) is kept over the calculated span, with the
    calculated value recorded; standee/hairpin heights keep the field rule and
    record the printed alternative;
  * a printed count read for one family is kept over the spacing count;
  * an observed U / L bar without dimensioned legs stays bent, legs and cut
    length open (never straight, never a default leg);
  * no default 12 x db hook when Vision could not read the shape;
  * a printed size + length without a printed count keeps its row, count open.
Reference: benchmark/gauntlet/gold/G09_sb3153_p1_tank_pad.json (A_RECONCILED).
"""

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.rebar_calculator import generate_bar_list_entry, generate_full_barlist

FIX = Path(__file__).parent / "fixtures/g09_tank_pad"
RUN1 = json.loads((FIX / "vision_structure.json").read_text())
RUN2 = json.loads((FIX / "vision_structure_run2.json").read_text())
DIMS = RUN2["dimensions"]


def _callout(run, mark, layer="top"):
    return copy.deepcopy(next(c for c in run["rebar_callouts"]
                              if c.get("bar_marks") == [mark] and c["location"].startswith(layer)))


def _bar(callout):
    e = generate_bar_list_entry("PLAN VIEW", "Two-Tank Foundation Mat", DIMS, callout,
                                bar_marks=callout.get("bar_marks"))
    assert e and len(e["bars"]) == 1
    return e["bars"][0]


def _records(callouts):
    s = dict(copy.deepcopy(RUN2), rebar_callouts=callouts)
    return [r.model_dump() for r in convert_barlist_to_records(
        generate_full_barlist({"job_id": "G09", "structures": [s]}), "G09", 1)]


# ── explicit vs inferred lengths ────────────────────────────────────────────

def test_drawn_body_length_is_kept_with_the_calculated_alternative():
    c = dict(_callout(RUN2, "810"), bar_type="grid")          # grid path used to recompute 15-2
    b = _bar(c)
    assert b["length"] == "15-4"                               # gold F04 B
    assert b["length_calculated_alternative"] == "15-2"
    assert "drawn_length_kept_calculated_was_15-2" in b["evidence_review_tokens"]


def test_inferred_length_without_a_drawing_dimension_stays_flagged():
    b = _bar(_callout(RUN1, "810"))                            # run 1: no dim_b read
    assert b["length"] == "15-2" and "length_calculated_alternative" not in b
    recs = _records([_callout(RUN1, "810")])
    assert "shape_and_length_not_drawn" in recs[0]["needs_review_reason"]


def test_standee_height_rule_is_kept_and_the_printed_length_recorded():
    c = next(x for x in RUN1["rebar_callouts"] if x.get("bar_marks") == ["512"])   # "#5 X 15-4 ... STANDEES"
    b = _bar(copy.deepcopy(c))
    assert b["length"] != "15-4"
    assert any(t.startswith("drawn_length_15-4_differs_from_") for t in b["evidence_review_tokens"])


# ── printed vs calculated quantities ───────────────────────────────────────

def test_printed_count_is_kept_over_the_spacing_count():
    c = dict(_callout(RUN2, "810"), bar_type="grid", quantity=30, evidence_text="30 MK 810 @12 (T)")
    b = _bar(c)
    assert b["quantity"] == 30
    assert "printed_quantity_kept_calculated_was_34" in b["evidence_review_tokens"]


def test_an_uncorroborated_count_is_recorded_not_applied():
    c = dict(_callout(RUN2, "810"), bar_type="grid", quantity=30)       # evidence still says 34
    b = _bar(c)
    assert b["quantity"] == 34
    assert "observed_quantity_30_differs_from_calculated_34" in b["evidence_review_tokens"]


def test_printed_fixed_counts_from_the_live_run_are_untouched():
    recs = _records([_callout(RUN2, m, l) for m in ("810", "811") for l in ("top", "bottom")])
    assert sorted(r["quantity"] for r in recs) == ["16", "16", "34", "34"]          # gold 34/34/16/16


# ── U-bar shape ────────────────────────────────────────────────────────────

def test_observed_u_bar_without_legs_stays_a_u_bar_with_open_legs():
    b = _bar(dict(_callout(RUN2, "810"), shape_type="bent_type_2"))
    assert (b["bar_shape"], b["bend_chart_type"], b["hook_left"], b["dim_a"], b["cut_length"]) == (
        "u_bar", "2", "unresolved", None, None)
    assert b["length"] == "15-4" and "bend_legs_not_dimensioned" in b["evidence_review_tokens"]
    rec = _records([dict(_callout(RUN2, "810"), shape_type="bent_type_2")])[0]
    assert rec["bar_shape"] == "u_bar" and rec["needs_review"] is True
    assert "bend_legs_not_dimensioned" in rec["needs_review_reason"]


def test_bend_chart_2_from_vision_also_counts_as_an_observed_bend():
    b = _bar(dict(_callout(RUN2, "810"), bend_chart_type="2"))
    assert b["bar_shape"] == "u_bar" and b["cut_length"] is None


def test_dimensioned_u_bar_legs_are_used_as_drawn():
    b = _bar(dict(_callout(RUN2, "810"), shape_type="bent_type_2", dim_a="2-11", dim_g="2-11"))
    assert (b["bar_shape"], b["dim_a"], b["dim_b"], b["dim_g"]) == ("u_bar", "2-11", "15-4", "2-11")   # gold F04
    assert not b.get("evidence_review_tokens")


def test_unknown_shape_gets_no_default_hook():
    b = _bar(_callout(RUN1, "810"))                            # "top mat": legacy path hooked it 0-12
    assert (b["hook_left"], b["bar_shape"]) == ("none", "straight")
    assert "default_hook_removed" in b["evidence_review_tokens"]
    assert "shape_not_drawn_straight_assumed" in b["evidence_review_tokens"]


def test_callouts_without_shape_type_keep_the_legacy_geometry():
    c = {k: v for k, v in _callout(RUN1, "810").items() if k != "shape_type"}
    b = _bar(c)
    assert b["hook_left"] == "0-12" and not b.get("evidence_review_tokens")


# ── conflicting observations ───────────────────────────────────────────────

def test_conflicting_reads_of_one_callout_keep_both_values():
    from src import bar_takeoff as BT

    data = BT._seed_extracted_callout_audit({"job_id": "G09", "structures": [copy.deepcopy(RUN2)]})
    legend = json.loads((FIX / "legend_rows_run2.json").read_text())["legend_rows"]
    rows = [BT._normalize_recovered_legend_row(extracted_data=data, target_idx=0, raw_row=r,
                                               source="legend_row_recovery") for r in legend]
    data = BT._merge_recovered_legend_rows(data, [r for r in rows if r], 1)
    six = [c for c in data["structures"][0]["rebar_callouts"] if c["bar_size"] == "#6" and not c.get("bar_marks")]
    assert len(six) == 1
    assert {(c["existing_value"], c["candidate_value"]) for c in six[0]["conflicts"]} == {("32", "64")}


# ── missing fabrication dimensions ─────────────────────────────────────────

def test_printed_size_and_length_without_a_count_keeps_an_open_row():
    c = next(x for x in RUN2["rebar_callouts"] if x["evidence_text"] == "#5 X 15-4 TOP SUPPORT")
    rec = _records([copy.deepcopy(c)])
    assert len(rec) == 1                                        # used to be dropped
    assert (rec[0]["bar_size"], rec[0]["quantity"], rec[0]["dim_b"]) == ("#5", None, "15-4")   # gold F08
    assert "quantity_not_printed" in rec[0]["needs_review_reason"]


def test_mk_615_stays_unresolved():
    c = next(x for x in RUN2["rebar_callouts"] if x.get("bar_marks") == ["615"])
    rec = _records([copy.deepcopy(c)])
    assert rec[0]["quantity"] == "96" and rec[0]["needs_review"] is True
    assert "shape_and_length_not_drawn" in rec[0]["needs_review_reason"]   # S-04 not on the input


@pytest.mark.parametrize("mark", ["813", "814"])
def test_side_bar_geometry_stays_flagged(mark):
    recs = _records([_callout(RUN2, mark, "side")])
    assert recs and all(r["needs_review"] is True and "shape_and_length_not_drawn" in r["needs_review_reason"]
                        for r in recs)


# ── evidence references (field provenance) ─────────────────────────────────

def _prov(rec):
    return json.loads(rec["field_provenance_json"])


def test_provenance_names_the_drawn_length_and_the_unused_calculation():
    p = _bar(dict(_callout(RUN2, "810"), bar_type="grid"))["field_provenance"]
    assert p["length"]["source"] == "drawn" and p["length"]["value"] == "15-4"
    assert p["length"]["alternative"] == {"source": "calculated", "value": "15-2"}
    assert p["length"]["evidence"] == "34 MK 810 @12 (T)"


def test_provenance_for_printed_and_spacing_quantities():
    p = _bar(dict(_callout(RUN2, "810"), bar_type="grid", quantity=30,
                  evidence_text="30 MK 810 @12 (T)"))["field_provenance"]["quantity"]
    assert (p["source"], p["value"], p["alternative"]["value"]) == ("printed", 30, 34)
    p = _bar(dict(_callout(RUN2, "810"), bar_type="grid", quantity=None))["field_provenance"]["quantity"]
    assert p["source"] == "calculated_from_spacing"
    rec = _records([_callout(RUN2, "811")])[0]
    assert _prov(rec)["quantity"] == {"source": "printed", "value": 16, "evidence": "16 MK 811 @12 (T)"}


def test_provenance_for_shapes():
    assert _bar(_callout(RUN2, "810"))["field_provenance"]["shape"]["source"] == "assumed_straight"
    p = _bar(dict(_callout(RUN2, "810"), shape_type="bent_type_2"))["field_provenance"]["shape"]
    assert (p["source"], p["value"]) == ("observed_bent_legs_not_dimensioned", "u_bar")
    p = _bar(dict(_callout(RUN2, "810"), shape_type="bent_type_2", dim_a="2-11", dim_g="2-11"))
    assert p["field_provenance"]["shape"]["source"] == "drawn_legs"


def test_provenance_keeps_the_conflicting_reads_and_the_open_count():
    from src import bar_takeoff as BT

    data = BT._seed_extracted_callout_audit({"job_id": "G09", "structures": [copy.deepcopy(RUN2)]})
    legend = json.loads((FIX / "legend_rows_run2.json").read_text())["legend_rows"]
    rows = [BT._normalize_recovered_legend_row(extracted_data=data, target_idx=0, raw_row=r,
                                               source="legend_row_recovery") for r in legend]
    data = BT._merge_recovered_legend_rows(data, [r for r in rows if r], 1)
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(data), "G09", 1)]
    six = next(r for r in recs if r["bar_size"] == "#6" and r["bar_mark"] != "615")
    assert {(c["existing_value"], c["candidate_value"]) for c in _prov(six)["conflicts"]} == {("32", "64")}
    support = next(r for r in recs if r["quantity"] is None)
    assert _prov(support)["quantity"]["source"] == "not_printed"
    assert all(r["field_provenance_json"] for r in recs)
