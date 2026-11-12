"""Two views of ONE cage that disagree about its vertical / longitudinal bars.

Release blocker (2026-11-12, found by the #33 session, reproduced on main and the
v26 candidate): plan "(4) #6 VERT", section "(8) #8 VERT", same detail, same depth.
The views were combined into one cage; the section's #8 x 8 survived only as a
dimension candidate, the primary's vert_bar_size / vert_count went UNRESOLVED, and
neither is cut geometry, so 4 #6 came out cut-ready at 4'-6" and the 8 #8 were in
no row at all.

Rule (src/parametric_dispatcher._view_family_conflicts): a view's bar family that
matches none of the primary's families (same size; same count where both print
one) is a conflict. The engine's row for that role is withheld (family_not_modelled
through the existing vertical_family ambiguity) and the view's family is its own
withheld row with its size, its printed count (or open) and its verbatim. Neither
is cut-ready; nothing is added up. Views that agree, or that show another of the
cage's own families, are unchanged; separate details are never combined.
"""
from __future__ import annotations

import logging

import pytest

from src.page_cage_pass import defer_cage_reads, run_page_cage_pass

TOKEN = "family_not_modelled"


def _params(label, verts, depth="5'-0\""):
    """verts: [(bar_size or None, verbatim)]"""
    return {"archetype": "drilled_shaft_cage", "structure_label": label,
            "cage_depth": {"verbatim": depth, "authority": "DESIGN", "source_ref": label},
            "hole_diameter": {"verbatim": "24\"", "authority": "DESIGN", "source_ref": label},
            "vertical_bars": [{"bar_size": s, "spacing": None, "verbatim": v, "evidence_view": label} for s, v in verts],
            "rings": [{"bar_size": "#3", "spacing": "12in", "verbatim": "#3 TIES AT 12\" O.C.", "evidence_view": label}],
            "top_clear": {"verbatim": "3\"", "authority": "DESIGN", "source_ref": label},
            "bottom_clear": {"verbatim": "3\"", "authority": "DESIGN", "source_ref": label},
            "notes": [], "cover_notes": []}


def _solve(reads, routed=False):
    """reads: [(structure_ref, label, verts)] solved by the page-level cage pass."""
    logging.disable(logging.WARNING)
    collector = []
    for i, (ref, label, verts) in enumerate(reads):
        s = {"structure_label": label, "structure_ref": ref, "element_type": "pier", "dimensions": {},
             "rebar_callouts": []}
        if routed:
            prefetch = pytest.importorskip("src.parametric_dispatcher").__dict__.get("prefetch_cage_params")
            if prefetch is None:
                pytest.skip("label-routed association (#37) not in this tree")
            data = prefetch({"structures": [s]}, None, lambda st, a, label=label, verts=verts: {"params": _params(label, verts)})
        else:
            s["cage_params"] = _params(label, verts)
            data = {"structures": [s]}
        defer_cage_reads(data, collector, f"region_{i}")
    review = []
    bars, summary = run_page_cage_pass(collector, [], job_id="t", page_number=1, page_map=None, engine_review=review)
    logging.disable(logging.NOTSET)
    return bars, summary, review


def _verts(bars):
    return sorted((b.structure_ref, b.bar_size, None if b.quantity in (None, "") else int(b.quantity),
                   bool(b.cut_length_final), TOKEN in (b.needs_review_reason or ""))
                  for b in bars if b.bar_size in ("#5", "#6", "#8", "#9"))


PLAN, SECTION = "Drilled pier footing - Plan View", "Drilled pier footing - Section"


@pytest.mark.parametrize("routed", [False, True], ids=["cage_params", "label_routed"])
def test_different_sizes_and_counts_both_stay_visible_and_neither_is_cut_ready(routed):
    bars, summary, _ = _solve([("Detail B", PLAN, [("#6", "(4) #6 VERT")]),
                               ("Detail B", SECTION, [("#8", "(8) #8 VERT")])], routed)
    assert summary["cages"] == 1
    assert _verts(bars) == [("Detail B", "#6", 4, False, True), ("Detail B", "#8", 8, False, True)]
    eight = next(b for b in bars if b.bar_size == "#8")
    assert "(8) #8 VERT" in (eight.needs_review_reason or "") and "Section" in (eight.needs_review_reason or "")


@pytest.mark.parametrize("routed", [False, True], ids=["cage_params", "label_routed"])
def test_same_size_conflicting_counts_both_stay_visible(routed):
    bars, _, _ = _solve([("Detail B", PLAN, [("#6", "(4) #6 VERT")]),
                         ("Detail B", SECTION, [("#6", "(8) #6 VERT")])], routed)
    assert _verts(bars) == [("Detail B", "#6", 4, False, True), ("Detail B", "#6", 8, False, True)]


@pytest.mark.parametrize("routed", [False, True], ids=["cage_params", "label_routed"])
def test_identical_bars_in_two_views_are_one_unchanged_family(routed):
    """Same steel worded differently is the same family: one row, cut as before."""
    bars, _, _ = _solve([("Detail B", PLAN, [("#6", "(4) #6 VERT")]),
                         ("Detail B", SECTION, [("#6", "4-NO.6 BARS AT QUARTER POINTS")])], routed)
    assert _verts(bars) == [("Detail B", "#6", 4, True, False)]


def test_two_separate_cages_are_never_combined():
    bars, summary, _ = _solve([("Detail A", "Drilled pier footing - Detail A", [("#6", "(4) #6 VERT")]),
                               ("Detail B", "Drilled pier footing - Detail B", [("#8", "(8) #8 VERT")])])
    assert summary["cages"] == 2
    assert _verts(bars) == [("Detail A", "#6", 4, True, False), ("Detail B", "#8", 8, True, False)]


def test_a_view_showing_the_cages_second_family_is_not_a_conflict():
    """The section lists both families; the plan shows only the corner bars. Not a conflict:
    the plan's family is one of the cage's own. The second family stays a withheld family
    row (existing behaviour), the main family is not withheld for a view conflict."""
    bars, _, _ = _solve([("Detail B", SECTION, [("#8", "(8) #8 VERT"), ("#6", "(4) #6 CORNER")]),
                         ("Detail B", PLAN, [("#6", "(4) #6 CORNER")])])
    rows = _verts(bars)
    assert ("Detail B", "#8", 8, True, False) in rows             # main family: still cut as before
    assert ("Detail B", "#6", 4, False, True) in rows             # second family: withheld family row
    assert all("views of this detail disagree on the bar family" not in (b.needs_review_reason or "")
               for b in bars)


def test_a_conflicting_view_with_no_printed_count_keeps_its_count_open():
    bars, _, _ = _solve([("Detail B", PLAN, [("#6", "(4) #6 VERT")]),
                         ("Detail B", SECTION, [("#8", "#8 VERT EQ SPA")])])
    assert _verts(bars) == [("Detail B", "#6", 4, False, True), ("Detail B", "#8", None, False, True)]


def test_conflict_rows_stay_restricted_through_the_gate_and_api_views():
    """Neither row offers a cut; the restriction token keeps them withheld wherever
    derived_recalc / the API judge them (Accept, Revise, PATCH, exports)."""
    from src.derived_recalc import fabrication_restricted
    bars, _, _ = _solve([("Detail B", PLAN, [("#6", "(4) #6 VERT")]),
                         ("Detail B", SECTION, [("#8", "(8) #8 VERT")])])
    for b in bars:
        if b.bar_size in ("#6", "#8"):
            row = {"NeedsReviewReason": b.needs_review_reason or "", "BarShape": b.bar_shape or "",
                   "BendChartType": b.bend_chart_type or ""}
            assert fabrication_restricted(row), b.bar_size


def _rect(label, longs):
    return {"archetype": "rectangular_cage", "structure_label": label,
            "section_width": {"verbatim": "24\"", "authority": "DESIGN", "source_ref": label},
            "section_depth": {"verbatim": "24\"", "authority": "DESIGN", "source_ref": label},
            "cage_length": {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": label},
            "longitudinal_bars": [{"bar_size": s, "verbatim": v, "evidence_view": label} for s, v in longs],
            "ties": [{"bar_size": "#4", "spacing": "12\"", "verbatim": "#4 TIES @ 12\"", "evidence_view": label}],
            "cover_notes": ["3\" CLR"], "notes": []}


def test_rectangular_cage_views_that_disagree_on_longitudinal_bars_stay_visible():
    logging.disable(logging.WARNING)
    collector = []
    for i, (label, longs) in enumerate((("Pier - Plan", [("#6", "(8) #6 VERT")]),
                                        ("Pier - Section", [("#8", "(12) #8 VERT")]))):
        s = {"structure_label": label, "structure_ref": "Detail P", "element_type": "pier", "dimensions": {},
             "rebar_callouts": [], "cage_params": _rect(label, longs)}
        defer_cage_reads({"structures": [s]}, collector, f"region_{i}")
    bars, summary = run_page_cage_pass(collector, [], job_id="t", page_number=1, page_map=None, engine_review=[])
    logging.disable(logging.NOTSET)
    longs = sorted((b.bar_size, None if b.quantity in (None, "") else int(b.quantity), bool(b.cut_length_final),
                    TOKEN in (b.needs_review_reason or "")) for b in bars if b.bar_size in ("#6", "#8"))
    assert summary["cages"] + summary["refused"] == 1
    if summary["cages"]:
        assert longs == [("#6", 8, False, True), ("#8", 12, False, True)]


def test_views_that_disagree_on_the_ring_size_keep_both_and_release_neither():
    """A ring with a stated lap is cut-ready on its own; a view naming a different ring size
    makes the size unverified: the engine's ring row is withheld and the other size is its row."""
    logging.disable(logging.WARNING)
    collector = []
    for i, (label, rsize) in enumerate(((PLAN, "#3"), (SECTION, "#4"))):
        cp = _params(label, [("#6", "(4) #6 VERT")])
        cp["rings"] = [{"bar_size": rsize, "spacing": "12in", "verbatim": f"{rsize} TIES AT 12\" O.C.",
                        "evidence_view": label}]
        cp["lap"] = "LAP 1'-6\""
        defer_cage_reads({"structures": [{"structure_label": label, "structure_ref": "Detail B", "element_type": "pier",
                                          "dimensions": {}, "rebar_callouts": [], "cage_params": cp}]},
                         collector, f"region_{i}")
    bars, summary = run_page_cage_pass(collector, [], job_id="t", page_number=1, page_map=None, engine_review=[])
    logging.disable(logging.NOTSET)
    rings = sorted((b.bar_size, bool(b.cut_length_final), TOKEN in (b.needs_review_reason or ""))
                   for b in bars if b.bar_size in ("#3", "#4") and "brace" not in (b.location or "").lower()
                   and (b.bar_shape or "") != "u_bar")
    assert summary["cages"] == 1
    assert ("#3", False, True) in rings and ("#4", False, True) in rings


def test_a_tie_callout_misfiled_as_a_vertical_in_one_view_is_not_a_vertical_family():
    """GPT-5.1 pole base r3 (recorded): a plan read put "(3) #3 REBAR TIES WITHIN TOP 5\\"" in
    vertical_bars. Ties are not a competing vertical family; no conflict row is made for them."""
    bars, _, _ = _solve([("Detail B", SECTION, [("#6", "(4) #6 VERT")]),
                         ("Detail B", PLAN, [("#3", "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1.")])])
    assert all("disagree on the bar family" not in (b.needs_review_reason or "") for b in bars)
    assert _verts(bars) == [("Detail B", "#6", 4, True, False)]
