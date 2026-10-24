"""
Unit tests for src/page_classifier.py (deterministic pre-Vision routing).

Offline OCR-layered evaluation against the clean_examples gold suite
(2026-06-10, tesseract @200dpi): 45/50 correct (90%). Misses were four
low-quality cage scans (OCR found no vocabulary) and one ground-truth
ambiguity (drawing titled "CONCRETE PAD", gold filename says slab).
"""

from __future__ import annotations

from src.page_classifier import classify_drawing_page


def test_explicit_d89a_code_wins() -> None:
    r = classify_drawing_page(text="HEADWALL PER CALTRANS STD PLAN D89A, 8 FT LONG, 36IN PIPE")
    assert r.plan_code == "CALTRANS_D89A"
    assert r.structure_class == "headwall"
    assert r.confidence >= 0.8


def test_d84_routes_to_wingwall() -> None:
    r = classify_drawing_page(text="WINGWALL PER STD PLAN D84B")
    assert r.plan_code == "VISTA_WINGWALL"
    assert r.structure_class == "wingwall"


def test_swbd_is_switchboard_pad_with_no_solver() -> None:
    # Recognised, but no plan: the equipment-pad template cannot represent the
    # hooked double mat every switchboard pad on file carries.
    r = classify_drawing_page(text="Detail for SWBD2A School Canyon EQUIPMENT 7ft 4in SWBD FOUNDATION PLAN")
    assert r.structure_class == "switchboard_pad"
    assert r.plan_code is None


def test_cage_vocabulary_without_title() -> None:
    r = classify_drawing_page(text="135 SEISMIC HOOKS END SPIRAL VERTICAL BASE PLATE REBAR PROVIDE TAPER")
    assert r.structure_class == "cage"
    assert r.plan_code == "CAGE_DRILLED_PIER"


def test_untitled_mat_drawing_is_flat_slab() -> None:
    r = classify_drawing_page(text="#4 each way @12in center 9-0 @12oc mat 3-0 @12oc mat")
    assert r.structure_class == "flat_slab"


def test_collar() -> None:
    r = classify_drawing_page(text="CONCRETE PIPE COLLAR DETAIL 4-8 x 3-10")
    assert r.plan_code == "VISTA_COLLAR"


def test_empty_page_is_unknown() -> None:
    r = classify_drawing_page(text="")
    assert r.structure_class == "unknown"
    assert r.plan_code is None
    assert r.confidence == 0.0


def test_mixed_sheet_lowers_confidence() -> None:
    single = classify_drawing_page(text="HEADWALL DETAIL D89A")
    mixed = classify_drawing_page(text="HEADWALL DETAIL D89A AND PIPE COLLAR DETAIL AND SEATWALL")
    assert mixed.confidence < single.confidence


def test_word_dicts_accepted() -> None:
    words = [{"text": "PIPE"}, {"text": "ENCASEMENT"}, {"text": "40FT"}]
    r = classify_drawing_page(words)
    assert r.structure_class == "pipe_encasement"
