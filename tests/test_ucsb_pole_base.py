"""UCSB 14ft pole base: a bar length or zone depth is never a spacing; PDF comments flag, never apply."""

from types import SimpleNamespace

from src.pdf_comments import REASON_TOKEN, comment_lengths_in, flag_rows_named_by_comments
from src.rebar_calculator import _recover_fixed_qty_spacing_override, _recover_spacing_text_from_callout


def _c(evidence, **kw):
    return {"bar_type": "fixed_qty", "evidence_text": evidence, **kw}


def test_bar_length_is_not_spacing():
    c = _c('4-NO.6 BARS 66" LONG AT QUARTER POINTS', location="pier vertical bars at quarter points")
    assert _recover_spacing_text_from_callout(c) is None
    assert _recover_fixed_qty_spacing_override(c) is None


def test_zone_depth_is_not_spacing():
    c = _c('(3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE, SEE NOTE 1.')
    assert _recover_spacing_text_from_callout(c) is None


def test_explicit_spacing_still_recovered():
    assert _recover_spacing_text_from_callout(_c('#3 REBAR TIES AT 12" O.C. TYPICAL')) == "12in"
    assert _recover_spacing_text_from_callout(_c("#5 @12 EW")) == "12in"
    assert _recover_spacing_text_from_callout(_c('#4 BARS 10" EACH WAY')) == "10in"


def test_comment_lengths():
    assert sorted(comment_lengths_in('Please make the Bars 48" long and NOT 66" long.')) == [48.0, 66.0]
    assert comment_lengths_in('1 - 1" CONDUIT FOR POWER TO GROUND BOX') == []


def _bar(**kw):
    base = dict(page_number=1, length=None, cut_length_final=None, needs_review=False,
                needs_review_reason=None, conflict_summary=None, conflict_count=0)
    return SimpleNamespace(**{**base, **kw})


def test_comment_flags_named_row_without_applying():
    vert = _bar(length="5-6", needs_review_reason="placeholder_bar_mark")
    tie = _bar(length=None)
    other_page = _bar(page_number=2, length="5-6")
    comments = [{"page_number": 1, "text": 'Please make the Bars 48" long and NOT 66" long. Carlos Zavala',
                 "author": "zavalac", "date": "D:20220816112907"}]
    assert flag_rows_named_by_comments([vert, tie, other_page], comments) == 1
    assert vert.length == "5-6"  # drawn value kept
    assert vert.needs_review and REASON_TOKEN in vert.needs_review_reason.split()
    assert "placeholder_bar_mark" in vert.needs_review_reason
    assert "48" in vert.conflict_summary and "not applied" in vert.conflict_summary
    assert not tie.needs_review and not other_page.needs_review


def test_model_spacing_equal_to_stated_length_is_cleared():
    from src.rebar_calculator import _spacing_is_stated_bar_length
    grid = {"bar_type": "grid", "spacing": "66in", "dim_b": "66in",
            "evidence_text": 'NO.6 BARS 66" LONG AT QUARTER POINTS'}
    assert _spacing_is_stated_bar_length(grid)
    assert not _spacing_is_stated_bar_length({**grid, "evidence_text": '#6 @ 66" O.C., 66" LONG'})
    assert not _spacing_is_stated_bar_length({**grid, "spacing": "12in"})
    assert not _spacing_is_stated_bar_length({"spacing": "12in", "evidence_text": "#5 @12 EW"})


def test_length_with_unit_word_in_notes_is_not_spacing():
    c = _c('4-NO.6 BARS 66" LONG AT QUARTER POINTS', quantity=4, location="at quarter points",
           notes="4 no.6 bars 66 inches long at quarter points")
    assert _recover_fixed_qty_spacing_override(c) is None
    assert _recover_spacing_text_from_callout(_c("#4 ties 6 inches o.c.")) == "6in"
