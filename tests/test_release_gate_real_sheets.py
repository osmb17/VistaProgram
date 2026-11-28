"""Release gate on real multi-detail sheets (2026-11-28 real-job baseline).

Two real pile jobs released wrong cage cuts that the dev drawings never triggered. Each test
here is synthetic (typed cage_params, invented values) and pins one general rule:

1. An extent reading that says the length is not shown is not a measured extent, even when
   it mentions some other dimension ("not shown ... + 4'-0\" bar extension").
2. A spiral with several pitches (pitch zones) has no single pitch: the first note's pitch
   must not stand in for the whole cage.
3. A row with no printed quantity is never cut-ready (every real-job release with a bad length
   had no printed count).
"""
from __future__ import annotations

import pytest

from src.cage_dimension_referent import resolve_extent
from src.fabrication_gate import restriction
from tests.test_cage_dimension_referent import _circ, _row, _run


@pytest.mark.parametrize("text", [
    "not shown (cut-off to tip elevation per Note 1) + 4'-0\" bar extension",
    "NOT DIMENSIONED - see pile data table; 3'-0\" top zone",
    "Length not defined on this sheet; 2'-0\" projection",
    "varies, 4'-0\" min",
])
def test_stated_absent_extent_is_never_a_single_reading(text):
    rec = resolve_extent("cage_depth", {"verbatim": text, "authority": "UNKNOWN"})
    assert rec["status"] in ("unresolved", "withdrawn")


def test_stated_absent_extent_withholds_the_verticals():
    s = _circ("P1", cage_depth={"verbatim": "not shown (cut-off to tip elevation per Note 1) + 4'-0\" bar extension",
                                "authority": "UNKNOWN"})
    _structs, rows, _review = _run([s])
    verts = [r for r in rows if r["shape"] in ("straight", "Str") and r["size"] == "#6"]
    assert verts, "the verticals are still listed"
    assert all(not r["cut"] for r in verts)


def test_a_printed_extent_still_releases():
    _structs, rows, _review = _run([_circ("P1")])
    verts = [r for r in rows if r["shape"] in ("straight", "Str") and r["size"] == "#6"]
    assert verts and all(r["cut"] for r in verts)


def _two_pitch_spiral():
    return _circ("P1", rings=[
        {"bar_size": "#4", "spacing": "4\"", "verbatim": "#4 SPIRAL @ 4\" PITCH FOR UPPER 10'-0\"", "evidence_view": "ELEV"},
        {"bar_size": "#4", "spacing": "5\"", "verbatim": "#4 SPIRAL @ 5\" PITCH FOR REMAINDER", "evidence_view": "ELEV"}])


def test_spiral_pitch_zones_withhold_the_spiral():
    _structs, rows, _review = _run([_two_pitch_spiral()])
    spi = [r for r in rows if r["shape"] == "spiral"]
    assert spi, "the spiral is still listed"
    assert all(not r["cut"] for r in spi)
    assert any("pitch" in r["reason"].lower() for r in spi)


def test_spiral_pitch_zones_leave_the_verticals_alone():
    _structs, rows, _review = _run([_two_pitch_spiral()])
    verts = [r for r in rows if r["shape"] in ("straight", "Str") and r["size"] == "#6"]
    assert verts and all(r["cut"] for r in verts)


def test_one_spiral_pitch_still_releases():
    s = _circ("P1", rings=[{"bar_size": "#4", "spacing": "4\"", "verbatim": "#4 SPIRAL @ 4\" PITCH",
                            "evidence_view": "SECTION"}],
              spiral_end_turns=None)
    _structs, rows, _review = _run([s])
    assert [r for r in rows if r["shape"] == "spiral"]


@pytest.mark.parametrize("reason", ["quantity_not_on_view",
                                    "geometry_basis_missing missing_or_bad_structure_dims quantity_not_on_view"])
def test_a_row_with_no_printed_quantity_is_restricted(reason):
    assert restriction(reason) is not None


def test_a_not_placed_row_with_a_printed_count_still_releases():
    # existing rule (tests/test_partial_cage_duplicate_reads.py): printed count + printed length stays cut-ready
    assert restriction("geometry_basis_missing missing_or_bad_structure_dims placeholder_bar_mark") is None


def test_a_spiral_with_a_separate_tie_note_is_not_two_pitch_zones():
    s = _circ("P1", rings=[
        {"bar_size": "#4", "spacing": "4\"", "verbatim": "#4 SPIRAL @ 4\" PITCH", "evidence_view": "SECTION"},
        {"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 TIES @ 12\" OC", "evidence_view": "SECTION"}])
    _structs, rows, _review = _run([s])
    spi = [r for r in rows if r["shape"] == "spiral"]
    assert spi and not any("pitches" in r["reason"] for r in spi)


def test_not_shown_to_scale_is_a_printed_extent():
    rec = resolve_extent("cage_depth", {"verbatim": "CAGE LENGTH 20'-0\" (not shown to scale)", "authority": "DESIGN"})
    assert rec["status"] == "single"
