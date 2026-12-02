"""A PDF comment that rejects a bar length is tied to a bar by evidence, or to nothing.

Known case (pole base): the sheet prints `4-NO.6 BARS 66" LONG AT QUARTER POINTS`; a PDF
comment says `Please make the Bars 48" long and NOT 66" long.` Both joins that existed needed
the READ to carry the printed 66": the generic one compares the row's parsed length, the cage
one the length on the cage's own vertical callout. Recorded reads omit it (a plan-view callout
`NO.6 BARS 4 PLACES`), file it on another view, or misread it (GPT 5.1 read 6'-6"). The comment
was then tied to no row, and a cage whose clearances are on the drawing released
depth-less-clearances as a cut-ready vertical beside it.

Every fixture here is synthetic. Neither length is ever applied or preferred.
"""
from __future__ import annotations

from types import SimpleNamespace

from src import fabrication_gate as FG
from src.page_cage_pass import run_page_cage_pass
from src.pdf_comments import (CANDIDATE_TOKEN, REASON_TOKEN, UNASSOCIATED_TOKEN, bind_length_disputes,
                              flag_rows_named_by_comments, length_disputes)
from tests.test_page_cage_pass import _invoke

TEXT = 'Please make the Bars 48" long and NOT 66" long.'
COMMENT = [{"page_number": 1, "text": TEXT, "author": "reviewer", "date": "D:20220816112907"}]
PRINTED = '4-NO.6 BARS 66" LONG AT QUARTER POINTS'


def _d(verbatim):
    return {"verbatim": verbatim, "authority": "DESIGN", "source_ref": "Section", "approval_ref": "", "candidates": []}


def _cage(vert="4-NO.6 BARS AT QUARTER POINTS", ref="Detail A", label="Pier", size="#6"):
    """A drilled-shaft cage whose depth, diameter and both end clearances are on the drawing."""
    cp = {"archetype": "drilled_shaft_cage", "structure_label": label, "cage_depth": _d("5'-0\""),
          "hole_diameter": _d('24"'), "top_clear": _d('3"'), "bottom_clear": _d('3"'),
          "vertical_bars": [{"bar_size": size, "spacing": None, "verbatim": vert, "evidence_view": "section"}],
          "rings": [{"bar_size": "#3", "spacing": "12in", "verbatim": '#3 TIES AT 12" O.C. WITH 6" LAP',
                     "evidence_view": "section"}],
          "notes": [], "cover_notes": []}
    return {"structure_ref": ref, "structure_label": label, "cage_params": cp, "rebar_callouts": []}


def _generic(text=PRINTED, dim_b="5-6", qty=4, size="#6", ref="Elevation", shape="straight"):
    return {"structure_ref": ref, "structure_label": "Pole foundation elevation",
            "dimensions": {"length": None, "width": None, "thickness": None, "footing_extension": None},
            "rebar_callouts": [{"bar_size": size, "quantity": qty, "spacing": None, "location": "vertical",
                                "bar_type": "fixed_qty", "bar_marks": [], "shape_type": shape, "dim_b": dim_b,
                                "evidence_text": text, "evidence_source": "PRINTED"}]}


def _run(regions, comments=COMMENT, bind=True):
    """src/pipeline.py for one page: reads -> page cage pass -> comment flags -> binding -> gate."""
    review, collector, bars = [], [], []
    for i, s in enumerate(regions):
        bars += _invoke([s], collector, f"r{i}", review)
    bars, _ = run_page_cage_pass(collector, bars, job_id="t", page_number=1, page_map=None,
                                 engine_review=review, comments=comments)
    flag_rows_named_by_comments(bars, comments)
    counts = bind_length_disputes(bars, comments) if bind else {}
    FG.gate_records(bars)
    return bars, counts


def _row(bars, ref, size):
    return next(b for b in bars if b.structure_ref == ref and b.bar_size == size)


def _cut(b):
    return [getattr(b, f) for f in FG.FABRICATION_ATTRS if getattr(b, f) not in (None, "")]


def _text(b):
    return f"{b.needs_review_reason or ''} {b.conflict_summary or ''}"


# ── what a dispute is ─────────────────────────────────────────────────────────────────────

def test_a_dispute_names_the_rejected_and_the_proposed_length():
    (d,) = length_disputes(COMMENT)
    assert d["rejected_in"] == [66.0] and d["proposed_in"] == [48.0]
    (d,) = length_disputes([{"text": "bars NOT 5'-6\" long"}])
    assert d["rejected_in"] == [66.0] and d["proposed_in"] == []


def test_comments_that_reject_no_bar_length_are_not_disputes():
    assert length_disputes([{"text": 'bars should be 48" long'}]) == []                 # rejects nothing
    assert length_disputes([{"text": 'use 2" conduit NOT 1" conduit'}]) == []           # not about a bar
    assert length_disputes([{"text": '1 - 1" CONDUIT FOR POWER TO GROUND BOX'}]) == []
    assert length_disputes([{"text": ""}, {}]) == []


# ── the gap, reproduced: the read omitted the printed length on the cage ──────────────────

def test_before_the_rule_the_cage_vertical_left_cut_ready_beside_the_comment():
    bars, _ = _run([_cage(), _generic()], bind=False)
    vert = _row(bars, "Detail A", "#6")
    assert _cut(vert) and TEXT not in _text(vert)            # depth less clearances, comment unseen


def test_the_same_bars_read_from_another_view_withhold_the_cage_vertical():
    bars, counts = _run([_cage(), _generic()])
    vert = _row(bars, "Detail A", "#6")
    assert not _cut(vert) and vert.quantity == "4" and vert.bar_size == "#6"
    assert REASON_TOKEN in FG.tokens_of(vert.needs_review_reason)
    assert vert.classic_engine_row["fabrication_withheld"]["token"] == REASON_TOKEN
    assert vert.estimated_cut_length                         # the engine length stays, as an estimate
    said = _text(vert)
    assert TEXT in said and PRINTED in said and "not applied" in said and "Elevation" in said
    assert counts["same_bars"] == 1


def test_neither_length_is_applied():
    bars, _ = _run([_cage(), _generic()])
    vert, printed = _row(bars, "Detail A", "#6"), _row(bars, "Elevation", "#6")
    assert printed.length == "5-6" and not _cut(printed)     # printed value kept, not cut-ready
    assert vert.estimated_cut_length not in ("4-0", "5-6")   # neither 48" nor 66" took the engine's place
    assert not vert.length


def test_ties_and_braces_of_the_same_cage_are_untouched():
    before, _ = _run([_cage(), _generic()], bind=False)
    after, _ = _run([_cage(), _generic()])
    for size in ("#3", "#4"):
        b, a = _row(before, "Detail A", size), _row(after, "Detail A", size)
        assert _cut(a) == _cut(b) and a.needs_review_reason == b.needs_review_reason
    assert _cut(_row(after, "Detail A", "#3"))               # the ring cut is still released


# ── missing extraction facts on a generic row ────────────────────────────────────────────

def test_a_row_whose_callout_prints_the_rejected_length_is_bound_without_a_parsed_length():
    bars, counts = _run([_generic(dim_b=None)])
    (row,) = bars
    assert REASON_TOKEN in FG.tokens_of(row.needs_review_reason) and TEXT in _text(row)
    assert counts["quoted"] == 1 and not _cut(row)


def test_a_plan_view_read_of_the_same_bars_is_bound_through_the_elevation():
    bars, _ = _run([_generic("NO.6 BARS 4 PLACES", None, ref="Plan"), _generic()])
    plan = _row(bars, "Plan", "#6")
    assert REASON_TOKEN in FG.tokens_of(plan.needs_review_reason) and "Elevation" in _text(plan)


# ── association is by evidence, not by proximity ─────────────────────────────────────────

def _bar(**kw):
    base = dict(page_number=1, structure_ref="S", bar_size="#6", quantity="4", length=None, bar_shape="straight",
                evidence_text="", source_evidence_json=None, classic_engine_row=None, needs_review=False,
                needs_review_reason=None, conflict_summary=None, conflict_count=0, cut_length_final="4-6")
    return SimpleNamespace(**{**base, **kw})


def _bind(*bars, comments=COMMENT):
    flag_rows_named_by_comments(list(bars), comments)
    return bind_length_disputes(list(bars), comments)


def _pending(b):
    return REASON_TOKEN in FG.tokens_of(b.needs_review_reason)


def _unassociated(b):
    return UNASSOCIATED_TOKEN in FG.tokens_of(b.needs_review_reason)


def test_a_different_size_or_count_is_not_the_disputed_bar():
    anchor = _bar(evidence_text=PRINTED)
    other_size, other_qty = _bar(bar_size="#5"), _bar(quantity="8")
    _bind(anchor, other_size, other_qty)
    assert _pending(anchor) and not _pending(other_size) and not _pending(other_qty)
    assert not _unassociated(other_size) and other_size.cut_length_final == "4-6"


def test_a_bar_with_its_own_printed_length_is_not_the_disputed_bar():
    anchor = _bar(evidence_text=PRINTED)
    own_callout = _bar(evidence_text='4-NO.6 BARS 36" LONG')
    own_length = _bar(length="3-0")
    _bind(anchor, own_callout, own_length)
    assert not _pending(own_callout) and not _pending(own_length)


def test_a_tie_of_the_same_size_and_count_is_not_the_disputed_bar():
    anchor, tie = _bar(evidence_text=PRINTED), _bar(bar_shape="closed_tie")
    ring = _bar(classic_engine_row={"row": {"shape": "Rng"}})
    _bind(anchor, tie, ring)
    assert not _pending(tie) and not _pending(ring)


def test_a_row_without_a_stated_quantity_is_not_bound_by_size_alone():
    anchor, open_qty = _bar(evidence_text=PRINTED), _bar(quantity=None)
    _bind(anchor, open_qty)
    assert not _pending(open_qty)


def test_another_page_is_untouched():
    anchor, elsewhere = _bar(evidence_text=PRINTED), _bar(page_number=2)
    _bind(anchor, elsewhere)
    assert elsewhere.needs_review_reason is None and elsewhere.conflict_summary is None


def test_a_source_callout_printing_the_rejected_length_binds_the_row():
    row = _bar(source_evidence_json='[{"text": "4-NO.6 BARS 66\\" LONG AT QUARTER POINTS"}]')
    assert _bind(row)["quoted"] == 1 and _pending(row)


# ── a comment tied to no bar: candidates on a detected cage, or a page-level warning ─────

def _candidate(b):
    return CANDIDATE_TOKEN in FG.tokens_of(b.needs_review_reason)


def test_an_untied_dispute_withholds_the_detected_cages_verticals_as_candidates():
    before, _ = _run([_cage()], bind=False)
    assert _cut(_row(before, "Detail A", "#6"))              # released before the rule
    bars, counts = _run([_cage()])
    vert = _row(bars, "Detail A", "#6")
    assert _candidate(vert) and not _cut(vert) and vert.quantity == "4" and vert.estimated_cut_length
    assert vert.classic_engine_row["fabrication_withheld"]["token"] == CANDIDATE_TOKEN
    assert TEXT in _text(vert) and "NOT established" in _text(vert) and "not applied" in _text(vert)
    assert REASON_TOKEN not in FG.tokens_of(vert.needs_review_reason)        # no specific relationship is claimed
    assert counts["candidates"] == 1 and counts["unassociated_comments"] == 0
    assert CANDIDATE_TOKEN in FG.RESTRICTION_TOKENS and UNASSOCIATED_TOKEN not in FG.RESTRICTION_TOKENS


def test_candidate_withholding_leaves_rings_and_braces_alone():
    before, _ = _run([_cage()], bind=False)
    after, _ = _run([_cage()])
    for size in ("#3", "#4"):
        b, a = _row(before, "Detail A", size), _row(after, "Detail A", size)
        assert (_cut(a), a.needs_review_reason, a.conflict_summary) == (_cut(b), b.needs_review_reason, b.conflict_summary)
    assert _cut(_row(after, "Detail A", "#3"))


def _two_cages():
    return [_cage(), _cage("6-NO.8 BARS EQUALLY SPACED", ref="Detail C", label="Signal pier", size="#8")]


def test_two_cages_that_nothing_tells_apart_are_both_candidates():
    bars, counts = _run(_two_cages())
    a, c = _row(bars, "Detail A", "#6"), _row(bars, "Detail C", "#8")
    assert _candidate(a) and _candidate(c) and not _cut(a) and not _cut(c)
    assert "Detail A" in _text(c) and "Detail C" in _text(a)                  # each names the other
    assert counts["candidates"] == 2
    assert all(_cut(b) for b in bars if b.bar_size == "#3")                   # both cages' rings released


def test_a_bar_size_in_the_comment_narrows_the_candidates_to_that_cage():
    named = [{"page_number": 1, "text": 'Make the #8 bars 48" long, NOT 66" long', "author": "r", "date": ""}]
    bars, counts = _run(_two_cages(), comments=named)
    a, c = _row(bars, "Detail A", "#6"), _row(bars, "Detail C", "#8")
    assert _candidate(c) and not _cut(c)
    assert _cut(a) and not a.conflict_summary                                 # the other cage is untouched
    assert counts["candidates"] == 1


def test_a_size_no_cage_has_leaves_the_page_level_warning():
    named = [{"page_number": 1, "text": 'Make the NO. 5 bars 48" long, NOT 66" long', "author": "r", "date": ""}]
    bars, counts = _run(_two_cages(), comments=named)
    assert counts["candidates"] == 0 and counts["unassociated_comments"] == 1
    assert all(UNASSOCIATED_TOKEN in FG.tokens_of(b.needs_review_reason) for b in bars)
    assert _cut(_row(bars, "Detail A", "#6")) and _cut(_row(bars, "Detail C", "#8"))


def test_a_comment_about_ties_makes_no_vertical_a_candidate():
    ties = [{"page_number": 1, "text": 'Ties to be 48" long, NOT 66" long', "author": "r", "date": ""}]
    bars, counts = _run([_cage()], comments=ties)
    vert = _row(bars, "Detail A", "#6")
    assert counts["candidates"] == 0 and _cut(vert)
    assert UNASSOCIATED_TOKEN in FG.tokens_of(vert.needs_review_reason)       # still visible


def test_generic_rows_are_never_candidates():
    bars, counts = _run([_generic("NO.6 BARS 4 PLACES", None, ref="Plan")])
    (row,) = bars
    assert counts["candidates"] == 0 and counts["unassociated_comments"] == 1
    assert UNASSOCIATED_TOKEN in FG.tokens_of(row.needs_review_reason) and not _candidate(row)
    assert "not tied to any bar" in _text(row)


def test_a_generic_row_beside_a_candidate_cage_is_untouched():
    bars, _ = _run([_cage(), _generic("NO.5 DOWELS 8 PLACES", None, qty=8, size="#5", ref="Slab edge")])
    other = _row(bars, "Slab edge", "#5")
    assert _candidate(_row(bars, "Detail A", "#6"))
    assert TEXT not in _text(other) and not _candidate(other)


def test_candidates_are_ruled_out_by_family_page_and_their_own_printed_length():
    def cage_row(rule="rule_cage_verticals", shape="Str", prov=None, **kw):
        return _bar(classic_engine_row={"row": {"source_rule": rule, "shape": shape}, "provenance": prov or {}}, **kw)
    vert, longs = cage_row(), cage_row("rule_rect_cage_longs", structure_ref="R")
    ring = cage_row("rule_cage_hoops_standard", "Rng")
    brace = cage_row("rule_cage_rack_braces", "U")
    tie = cage_row("rule_rect_cage_ties", "Rect")
    other_page = cage_row(page_number=2)
    printed = cage_row(prov={"vert_length_in": {"printed_in": 78.0}})
    quoted = cage_row(evidence_text='4-NO.6 BARS 54" LONG')
    counts = _bind(vert, longs, ring, brace, tie, other_page, printed, quoted)
    assert _candidate(vert) and _candidate(longs) and counts["candidates"] == 2
    for b in (ring, brace, tie, other_page, printed, quoted):
        assert not _candidate(b) and b.cut_length_final == "4-6"
    assert other_page.needs_review_reason is None


def test_a_tied_comment_makes_no_candidates():
    bars, counts = _run([_cage(), _generic()])                                # tier 2 binds the vertical
    assert counts["candidates"] == 0 and not any(_candidate(b) for b in bars)


def test_two_families_with_the_same_size_and_count_are_both_bound_and_a_tie_is_not():
    anchor = _bar(evidence_text=PRINTED, structure_ref="Elevation")
    plan, second = _bar(structure_ref="Plan"), _bar(structure_ref="Other detail")
    tie = _bar(structure_ref="Plan", bar_shape="closed_tie")
    counts = _bind(anchor, plan, second, tie)
    assert _pending(plan) and _pending(second) and not _pending(tie) and counts["same_bars"] == 2


def test_a_misread_printed_length_leaves_the_comment_unassociated_but_visible():
    bars, counts = _run([_cage('4-NO.6 BARS 6\'-6" LONG AT QUARTER POINTS')])    # 66" read as 6'-6"
    vert = _row(bars, "Detail A", "#6")
    assert not _cut(vert)                                     # printed 78" vs computed still withholds
    assert counts["candidates"] == 0                          # it has its own printed length
    assert counts["unassociated_comments"] == 1 and TEXT in _text(vert)


def test_conflicting_revisions_are_all_kept_and_none_is_chosen():
    two = COMMENT + [{"page_number": 1, "text": 'Bars to be 54" long, not 66" long', "author": "engineer",
                      "date": "D:20230101000000"}]
    bars, _ = _run([_cage(), _generic()], comments=two)
    vert = _row(bars, "Detail A", "#6")
    said = _text(vert)
    assert TEXT in said and '54" long, not 66"' in said and not _cut(vert)
    assert vert.estimated_cut_length not in ("4-0", "4-6-0", "5-6")


def test_a_comment_that_proposes_a_length_and_rejects_none_changes_nothing():
    plain = [{"page_number": 1, "text": 'bars should be 48" long', "author": "r", "date": ""}]
    before, _ = _run([_cage()], comments=plain, bind=False)
    after, counts = _run([_cage()], comments=plain)
    assert not any(counts.values())
    assert [(_cut(b), b.needs_review_reason) for b in after] == [(_cut(b), b.needs_review_reason) for b in before]


# ── unchanged behaviour ──────────────────────────────────────────────────────────────────

def test_no_comment_changes_nothing():
    before, _ = _run([_cage(), _generic()], comments=[], bind=False)
    after, counts = _run([_cage(), _generic()], comments=[])
    assert not any(counts.values())
    assert [(_cut(b), b.needs_review_reason) for b in after] == [(_cut(b), b.needs_review_reason) for b in before]
    assert _cut(_row(after, "Detail A", "#6"))


def test_a_cage_that_read_the_printed_length_itself_is_not_flagged_twice():
    bars, counts = _run([_cage(PRINTED)])
    vert = _row(bars, "Detail A", "#6")
    assert not _cut(vert) and _text(vert).count("markup, not design") == 1
    assert counts["unassociated_comments"] == 0


def test_binding_is_idempotent():
    row = _bar(evidence_text=PRINTED)
    _bind(row)
    reason, summary = row.needs_review_reason, row.conflict_summary
    assert not any(bind_length_disputes([row], COMMENT).values())
    assert (row.needs_review_reason, row.conflict_summary) == (reason, summary)
