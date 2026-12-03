"""Inlet double counting: when the G Inlet engine lists an inlet, the page read's own rows for
that inlet are held as possible repeats (kept, never cut-ready), never silently added on top.
Synthetic inputs only."""
from __future__ import annotations

from src import pipeline
from src.bar_takeoff import convert_barlist_to_records
from src.fabrication_gate import restriction


def _general(ref, label, evidence="#4 @ 12\" EW", page=1):
    return list(convert_barlist_to_records([{"structure_ref": ref, "structure_label": label, "bars": [
        {"quantity": 8, "bar_size": "#4", "length": "3-0", "bar_type": "fixed_qty", "location": "walls",
         "evidence_text": evidence}]}], "J", page))


def _read(marks=("DI-1", "DI-2"), page=1, solved=True):
    s = {"structure_label": "Type G1 inlet", "structure_ref": ", ".join(marks),
         "inlet_read": {"marks": list(marks)}, "caltrans_params": {"inlet_type": "G1"}}
    return {"structures": [s] if solved else [], "notes": [], "page": page}


def _held(b):
    return "possible_inlet_duplicate" in (b.needs_review_reason or "")


def test_a_page_row_for_the_same_inlet_is_held_not_dropped():
    bars = _general("DI-1", "Drain inlet")
    out = pipeline._hold_inlet_repeats(bars, _read())
    assert len(out) == 1 and _held(out[0]) and restriction(out[0].needs_review_reason)
    assert "DI-1" in out[0].needs_review_reason


def test_an_inlet_word_on_the_inlet_page_is_held():
    for label in ("Type G1 Inlet", "Catch basin", "Drop inlet box"):
        assert _held(pipeline._hold_inlet_repeats(_general("S1", label), _read())[0]), label


def test_a_mark_matches_on_another_page_too():
    assert _held(pipeline._hold_inlet_repeats(_general("DI-2", "Box", page=3), _read())[0])


def test_unrelated_rows_are_untouched():
    for ref, label, page in (("F1", "Spread footing", 1), ("S1", "Type G1 inlet", 2), ("DI-10", "Wall", 3)):
        b = _general(ref, label, page=page)
        before = b[0].needs_review_reason
        assert pipeline._hold_inlet_repeats(b, _read())[0].needs_review_reason == before, (ref, page)


def test_nothing_is_held_when_the_engine_solved_no_inlet():
    b = _general("DI-1", "Drain inlet")
    before = b[0].needs_review_reason
    assert pipeline._hold_inlet_repeats(b, _read(solved=False))[0].needs_review_reason == before


def test_inlet_protection_notes_are_not_inlets():
    b = _general("N1", "Inlet protection", evidence="SILT FENCE AT INLET PROTECTION")
    before = b[0].needs_review_reason
    assert pipeline._hold_inlet_repeats(b, _read())[0].needs_review_reason == before
