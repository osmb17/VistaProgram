"""source_details at the model-output -> BarRecord boundary.

Opus 5.5 returned ``source_details`` as a list of view references on G06; BarRecord
requires a string, so record construction raised and the page produced no bars.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import (SOURCE_DETAILS_UNSUPPORTED, _normalize_source_details,
                             convert_barlist_to_records)

FIX = Path(__file__).parent / "fixtures" / "g06_opus55_r2"


@pytest.mark.parametrize("value, text", [
    (None, None),
    ("TOP VIEW", "TOP VIEW"),
    ("  kept as written  ", "  kept as written  "),
    (["TOP VIEW", "DRILLED PIER FOOTING-RBP section"], "TOP VIEW; DRILLED PIER FOOTING-RBP section"),
    (("SECTION A", "DETAIL 3/S2"), "SECTION A; DETAIL 3/S2"),
    (["TOP VIEW", None, "  ", " SECTION "], "TOP VIEW; SECTION"),
    ([], None),
])
def test_supported_shapes_are_normalized_without_a_flag(value, text):
    assert _normalize_source_details(value) == (text, None)


@pytest.mark.parametrize("value, must_contain", [
    ({"view": "TOP VIEW"}, ['"view": "TOP VIEW"']),
    (["TOP VIEW", {"sheet": "S2"}], ["TOP VIEW", '"sheet": "S2"']),
    (7, ["7"]),
])
def test_unsupported_shapes_keep_evidence_and_are_flagged(value, must_contain):
    text, problem = _normalize_source_details(value)
    assert problem == SOURCE_DETAILS_UNSUPPORTED
    for piece in must_contain:
        assert piece in text


def _bar(source_details):
    return {"structure_ref": "P", "structure_label": "Pier", "source_details": source_details,
            "bars": [{"bar_mark": "A1", "bar_size": "#4", "quantity": 4, "length": "5-0", "spacing": "12in",
                      "location": "verts", "description": "verts", "bar_shape": "straight", "bend_type": "0",
                      "cut_length": "5-0", "source_details": source_details}]}


def test_list_reaches_the_record_as_one_string():
    rec = convert_barlist_to_records([_bar(["TOP VIEW", "SECTION"])], "t", 1)[0]
    assert rec.source_details == "TOP VIEW; SECTION"
    assert SOURCE_DETAILS_UNSUPPORTED not in (rec.needs_review_reason or "")


def test_unsupported_type_is_flagged_on_the_record_not_dropped():
    rec = convert_barlist_to_records([_bar({"view": "TOP VIEW"})], "t", 1)[0]
    assert rec.needs_review is True
    assert SOURCE_DETAILS_UNSUPPORTED in rec.needs_review_reason
    assert '"view": "TOP VIEW"' in rec.source_details


def test_recorded_opus_g06_response_builds_the_classic_barlist():
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    resp = json.loads((FIX / "bar_takeoff_response.json").read_text())
    page_map = json.loads((FIX / "page_map_response.json").read_text())
    assert isinstance(resp["structures"][0]["source_details"], list)        # the shape that crashed
    out = apply_parametric_solvers({"job_id": "t", "structures": copy.deepcopy(resp["structures"])}, page_map)
    recs = convert_barlist_to_records(copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)
    by = {r.bar_mark: r for r in recs}
    assert set(by) == {"S400", "400", "401"}
    assert all(r.source_details == "TOP VIEW; DRILLED PIER FOOTING-RBP section" for r in recs)
    rows = {m: r.classic_engine_row["row"] for m, r in by.items()}
    assert (rows["S400"]["size"], rows["S400"]["qty"], rows["S400"]["length_in"]) == ("#4", 18, 115.0)
    assert (rows["400"]["shape"], rows["400"]["leg_a_in"], rows["400"]["leg_b_in"], rows["400"]["leg_c_in"]) == (
        "SPI", 115.0, 24.0, 3.0)
    assert (rows["401"]["qty"], rows["401"]["bend_type"], rows["401"]["leg_a_in"], rows["401"]["leg_b_in"],
            rows["401"]["leg_g_in"]) == (2, "2", 24.0, 23.0, 24.0)            # spiral cage: held 2'-0" legs
    # 296.7 before 2026-11-22; the spiral now runs on the confirmed 2 finishing turns each end (one more
    # turn, 75.4") plus two 4 1/2" #4 hook tails (+4.7 lb), and 2'-0" brace legs on a spiral cage (+2.7 lb).
    assert round(sum(r.classic_engine_row["weight_lb"] for r in recs), 1) == 304.1
    da = by["S400"].classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False
    assert by["400"].needs_review and "mill stock length" in by["400"].needs_review_reason
    assert by["401"].needs_review and "company_standard: brace_count" in by["401"].needs_review_reason
