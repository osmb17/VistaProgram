"""
Tests for the text-layer oracle (src/text_oracle.py).

The oracle is a verifier, never a corrector: claimed bar sizes / spacings
absent from the page's text layer flag the callout for review; scans are
skipped; engine-computed rows are exempt.
"""

from __future__ import annotations

from src.text_oracle import (
    MIN_PAGE_TEXT_CHARS,
    apply_text_oracle,
    callout_oracle_problems,
    page_canon_text,
)

# A vector page's word list: the pad sheet's real callout, padded to clear the
# scan threshold.
PAGE_WORDS = [{"text": t} for t in (
    '6"', "THICK", "CONCRETE", "SLAB", "WITH", "#4", "REINFORCING",
    "BAR", "@", '12"', "O.C.", "EACH", "WAY", "CONCRETE", "PAD",
)] + [{"text": "NOTE"}] * 60


def _data(callouts):
    return {"structures": [{"structure_label": "PAD", "rebar_callouts": callouts}]}


def test_matching_callout_passes():
    c = {"bar_size": "#4", "spacing": '12" O.C.', "quantity": 6}
    assert apply_text_oracle(_data([c]), PAGE_WORDS) == 0
    assert "needs_review" not in c


def test_quote_glyphs_and_spacing_variants_canonicalize():
    canon = page_canon_text([{"text": "#8"}, {"text": "@"}, {"text": "10”"}, {"text": "O.C."}])
    assert callout_oracle_problems({"bar_size": "#8", "spacing": '10" O.C.'}, canon) == []


def test_hallucinated_size_is_flagged_not_dropped():
    c = {"bar_size": "#9", "spacing": '12"', "quantity": 6}
    flagged = apply_text_oracle(_data([c]), PAGE_WORDS)
    assert flagged == 1
    assert c["needs_review"] is True
    assert "#9" in c["review_reason"] and "not in page text layer" in c["review_reason"]


def test_hallucinated_spacing_flagged_and_reason_appended():
    c = {"bar_size": "#4", "spacing": '18" O.C.', "review_reason": "prior"}
    apply_text_oracle(_data([c]), PAGE_WORDS)
    assert c["needs_review"] is True
    assert c["review_reason"].startswith("prior; ")


def test_scan_pages_are_skipped():
    words = [{"text": "#4"}]  # far below MIN_PAGE_TEXT_CHARS
    assert len(page_canon_text(words)) < MIN_PAGE_TEXT_CHARS
    c = {"bar_size": "#9", "spacing": '99"'}
    assert apply_text_oracle(_data([c]), words) == 0
    assert "needs_review" not in c


def test_engine_rows_exempt():
    rows = [
        {"bar_size": "#9", "source": "parametric_replace", "parametric_plan": "X"},
        {"bar_size": "#9", "source": "imported_bars"},
    ]
    assert apply_text_oracle(_data(rows), PAGE_WORDS) == 0
    assert all("needs_review" not in r for r in rows)


def test_quantity_never_checked():
    # Quantities are computed, not printed — a qty absent from the page must
    # not flag anything by itself.
    c = {"bar_size": "#4", "spacing": '12"', "quantity": 999}
    assert apply_text_oracle(_data([c]), PAGE_WORDS) == 0
