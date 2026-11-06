"""G07 rectangular tie row cites the WHOLE tie note, band clause included.

Offline, $0. On every G07 read (opus55, replay_baseline/fix/fix2/final) Vision
splits the drawn tie note over two adjacent lines into two callouts:

    '#4 CLOSED STIRRUPS @ 12" O.C.'   row_bbox [1200, 338, 362, 30]
    '& (2) WITHIN TOP 5" OF PIER'     row_bbox [1200, 366, 320, 30]

Before this change the 7-tie row (5 @ 12" + the 2 in the top 5") quoted only
the first line, so the clause behind 2 of the 7 ties was not in the evidence.
The rectangular tie row now cites both lines, with their union bbox, when the
second line is the ONE unambiguous continuation of the first. Evidence only:
quantity, length, legs, shape, provenance and withholding are unchanged; rack
braces still cite nothing; circular cage rows are untouched.
"""
from __future__ import annotations

import copy
import json

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from tests.test_rect_cage_engine import G07_PARAMS, _final  # noqa: E402

TIE_LINE = '#4 CLOSED STIRRUPS @ 12" O.C.'
BAND_LINE = '& (2) WITHIN TOP 5" OF PIER'
FULL_NOTE = f"{TIE_LINE} {BAND_LINE}"
TIE_BBOX = [1200.0, 338.0, 362.0, 30.0]
BAND_BBOX = [1200.0, 366.0, 320.0, 30.0]
UNION_BBOX = [1200.0, 338.0, 362.0, 58.0]


def _callout(i, size, qty, spacing, text, bbox, location, page=1):
    return {"bar_size": size, "quantity": qty, "spacing": spacing, "location": location,
            "evidence_text": text, "row_bbox": bbox,
            "_coordinate_provenance": [{"pointer": f"/structures/0/rebar_callouts/{i}/row_bbox",
                                        "target_frame": f"page_{page}:raster"}]}


def g07_callouts(band_bbox=BAND_BBOX, band_page=1, band_text=BAND_LINE, extra=()):
    """The cached G07 bar_takeoff Vision callouts (texts and boxes verbatim)."""
    out = [
        _callout(0, "#6", 12, None, "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER",
                 [1200.0, 437.0, 230.0, 88.0], "pier vertical, equally spaced around perimeter"),
        _callout(1, "#4", None, "12in", TIE_LINE, TIE_BBOX, "pier closed stirrups/ties over full height"),
        _callout(2, "#4", 2, None, band_text, band_bbox, 'additional closed stirrups within top 5" of pier',
                 page=band_page),
    ]
    for c in extra:
        out.append(_callout(len(out), *c))
    return out


def _routed_with(callouts, params=G07_PARAMS):
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    return _final({"structure_label": "Square pier", "structure_ref": "P", "page_number": 1,
                   "dimensions": {}, "rebar_callouts": copy.deepcopy(callouts)}, stub)


def _entries(rec):
    return json.loads(rec.source_evidence_json or "[]")


# ── 1. G07: the band clause is cited, with its box ──────────────────────────

def test_g07_tie_row_cites_the_full_tie_note_with_union_bbox():
    t = _routed_with(g07_callouts())["400"]
    assert t.quantity == "7"
    assert t.evidence_text == FULL_NOTE
    assert list(t.bbox_xywh or []) == UNION_BBOX
    chosen = [e for e in _entries(t) if e.get("chosen")]
    assert [e["text"] for e in chosen] == [TIE_LINE, BAND_LINE]
    assert [e.get("evidence_role") for e in chosen] == [None, "band_continuation"]
    assert all(e["engine_match"] == "MATCHED" for e in chosen)
    assert "engine_row_evidence" not in (t.needs_review_reason or "")


def test_g07_vertical_row_evidence_is_unchanged():
    v = _routed_with(g07_callouts())["S600"]
    assert v.evidence_text == "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"
    assert list(v.bbox_xywh or []) == [1200.0, 437.0, 230.0, 88.0]


def test_rack_braces_still_cite_no_drawing_text():
    """The 2 #4 braces share size AND count with the band line; they must still cite nothing."""
    b = _routed_with(g07_callouts())["401"]
    assert not b.evidence_text and b.bbox_xywh is None
    assert "engine_row_evidence_unavailable" in (b.needs_review_reason or "")
    assert _entries(b) == []


# ── 2. Evidence only: nothing else on any row moves ─────────────────────────

_EVIDENCE_ONLY = {"evidence_text", "bbox_xywh", "source_evidence_count", "source_evidence_json",
                  "needs_review", "needs_review_reason", "confidence"}


def test_band_citation_changes_no_quantity_length_leg_shape_or_provenance():
    """Same rows with the band line removed vs present: only evidence fields may differ,
    and for the tie row the review state is identical too (it was already MATCHED)."""
    full = _routed_with(g07_callouts())
    tie_only = _routed_with([c for c in g07_callouts() if c["evidence_text"] != BAND_LINE])
    assert set(full) == set(tie_only) == {"S600", "400", "401"}
    for mark in full:
        a, b = full[mark].model_dump(), tie_only[mark].model_dump()
        diff = {k for k in a if a[k] != b[k]}
        assert diff <= _EVIDENCE_ONLY, (mark, diff)
        assert a["classic_engine_row"] == b["classic_engine_row"]
    t_full, t_tie = full["400"], tie_only["400"]
    assert (t_full.needs_review, t_full.needs_review_reason, t_full.confidence) == \
        (t_tie.needs_review, t_tie.needs_review_reason, t_tie.confidence)
    assert t_tie.evidence_text == TIE_LINE            # the band line is what adds the clause


# ── 3. Only an unambiguous continuation is joined ───────────────────────────

def test_band_line_far_from_the_tie_line_is_not_joined():
    t = _routed_with(g07_callouts(band_bbox=[1200.0, 900.0, 320.0, 30.0]))["400"]
    assert t.evidence_text == TIE_LINE and list(t.bbox_xywh or []) == TIE_BBOX


def test_band_line_offset_sideways_is_not_joined():
    t = _routed_with(g07_callouts(band_bbox=[1700.0, 366.0, 320.0, 30.0]))["400"]
    assert t.evidence_text == TIE_LINE


def test_band_line_on_another_page_is_not_joined():
    t = _routed_with(g07_callouts(band_page=2))["400"]
    assert t.evidence_text == TIE_LINE


def test_two_candidate_continuations_join_neither():
    """Two adjacent band lines: which one belongs to the tie note is not knowable -> keep the tie line."""
    second = ("#4", 3, None, '& (3) WITHIN BOTTOM 6" OF PIER', [1200.0, 394.0, 320.0, 30.0], "bottom band")
    t = _routed_with(g07_callouts(band_bbox=[1200.0, 366.0, 320.0, 30.0], extra=[second]))["400"]
    assert t.evidence_text == TIE_LINE and list(t.bbox_xywh or []) == TIE_BBOX


def test_an_independent_note_below_is_not_a_continuation():
    """A line that does not open with '&' / AND / PLUS is its own note, not part of the tie note."""
    t = _routed_with(g07_callouts(band_text='(2) #4 TIES WITHIN TOP 5" OF PIER'))["400"]
    assert t.evidence_text == TIE_LINE


def test_a_conjunction_line_without_a_band_is_not_joined():
    t = _routed_with(g07_callouts(band_text="& (2) AT ANCHOR GROUP"))["400"]
    assert t.evidence_text == TIE_LINE


# ── 4. Circular cages are not on this path ──────────────────────────────────

def test_circular_ring_rows_never_join_a_band_line():
    from src.engine_evidence import attach, collect_sources
    struct = {"rebar_callouts": [
        _callout(0, "#4", None, "12in", '#4 HOOPS @ 12" O.C.', TIE_BBOX, "hoops"),
        _callout(1, "#4", 2, None, BAND_LINE, BAND_BBOX, "band"),
    ]}
    ring = {"bar_size": "#4", "quantity": 7, "description": '#4 hoops @12" oc', "classic_engine_row": {
        "row": {"source_rule": "rule_cage_rings"}, "assumptions": []}}
    (out,) = attach([ring], collect_sources(struct))
    ev = out["drawing_evidence"]
    assert ev["status"] == "MATCHED" and ev["text"] == '#4 HOOPS @ 12" O.C.' and ev["bbox"] == TIE_BBOX
    assert ev["match_basis"] == "bar_size+spacing"
