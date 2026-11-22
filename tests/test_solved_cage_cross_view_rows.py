"""A SOLVED cage is not counted twice by an unlinked read of the same printed callouts.

Benchmark 2026-11-11 (PR #28 harness, Opus 5.5, UCSB pole base, round 3): the page-level cage
pass solved "Detail B" into 3 rows (#3x7 T13 rings, #4x2 braces, #6x4 verticals), and a region
crop of the same section came back as a generic structure "Pole Foundation detail (no detail
number visible)" with no cage_params and no detail key. Its three rows (#6x4 "4-NO.6 BARS 66"
LONG AT QUARTER POINTS" with a cut-ready 5'-6", #3x3 "(3) #3 REBAR TIES WITHIN TOP 5" ...",
#3 "#3 REBAR TIES AT 12" O.C. ...") quote the callouts the cage consumed: 6 rows for 3.
``reconcile_withheld_cages`` only covers withheld cages, by name; a solved cage had nothing.

Rule (src/page_cage_pass.absorb_solved_cage_duplicates): a generic row moves out of the barlist
onto the solved cage only when it is provably the same printed callout: identical callout text
(normalised) that exactly one solved cage on the page consumed, the same bar size, no detail key
naming another detail, and either the same place on the sheet or a second such callout from the
same generic read. Everything else stays.
"""
from __future__ import annotations

import copy

from src.engine_review import reconcile_withheld_cages, unique_items
from src.schema import BarRecord
from tests.test_page_cage_pass import _invoke, _sig

_GENERIC_REF = "Pole Foundation detail (no detail number visible)"
_GENERIC_LABEL = "Pole Foundation (Light/Signal Pole Pier)"


def _fixture():
    from tests.test_cage_view_identity import _page
    return _page()["structures"]


def _generic_read(ref=_GENERIC_REF, callouts=None):
    """r3's unlinked region read: the section's callouts, no cage_params, no detail number."""
    s = copy.deepcopy(_fixture()[5])        # callout-only read quoting the section's three callouts
    s["structure_ref"] = ref
    s["structure_label"] = _GENERIC_LABEL
    for k in ("governing_detail_ref", "section_ref", "plan_view_ref"):
        s.pop(k, None)
    if callouts is not None:
        s["rebar_callouts"] = callouts
    return s


def _run(regions):
    """src/pipeline.py for one page: per-invocation extraction, page-level cage pass, reconcile."""
    from src.page_cage_pass import run_page_cage_pass
    engine_review, collector, page_bars = [], [], []
    for i, structs in enumerate(regions):
        page_bars += _invoke(structs, collector, f"region_{i}", engine_review)
    page_bars, summary = run_page_cage_pass(collector, page_bars, job_id="t", page_number=1, page_map=None,
                                            engine_review=engine_review)
    bars, review = reconcile_withheld_cages(page_bars, engine_review)
    return [b.model_dump() for b in bars], unique_items(review), summary


def _cage_and_generic(generic):
    """Every read of the pole-base page in its own region (they solve "Detail B" together),
    plus the unlinked generic read in one more region."""
    return [[s] for s in _fixture()] + [[generic]]


def test_the_page_alone_solves_detail_b_into_three_rows():
    bars, _, summary = _run([[s] for s in _fixture()])
    assert summary["cages"] == 1 and _sig(bars) == [("#3", "7"), ("#4", "2"), ("#6", "4")]


def test_an_unlinked_read_of_the_same_callouts_is_absorbed_by_the_solved_cage():
    bars, review, summary = _run(_cage_and_generic(_generic_read()))
    assert _sig(bars) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert all(b.get("classic_engine_row") for b in bars), "only the cage's engine rows remain"
    assert _GENERIC_REF not in {b["structure_ref"] for b in bars}
    assert [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")] == []
    rows = summary["cross_view_rows"]
    # the calculator split the 12" o.c. note into two rows; both quote the same consumed callout
    assert sorted((r["bar_size"], str(r["quantity"])) for r in rows) == [("#3", "3"), ("#3", "3"), ("#3", "6"), ("#6", "4")]
    for r in rows:   # evidence preserved: what was read, by which structure, which callout it duplicates
        assert r["structure_ref"] == _GENERIC_REF and r["evidence_text"] and r["consumed_verbatim"]
        assert r["absorbed_by"]
    # the cage's own rows say so, with the other read's numbers kept as an observation
    verts = next(b for b in bars if b["bar_size"] == "#6")
    assert "cross_view_duplicate" in verts["needs_review_reason"] and _GENERIC_REF in verts["needs_review_reason"]
    rings = next(b for b in bars if b["bar_size"] == "#3")
    assert "cross_view_duplicate" in rings["needs_review_reason"]


def test_a_generic_row_with_different_text_is_kept():
    other = {"bar_size": "#4", "quantity": None, "spacing": "12in", "bar_type": "grid",
             "evidence_text": '#4 @ 12" O.C. EACH WAY TOP OF GROUND BOX SLAB'}
    g = _generic_read(callouts=copy.deepcopy(_fixture()[5]["rebar_callouts"]) + [other])
    bars, _, summary = _run(_cage_and_generic(g))
    assert len(summary["cross_view_rows"]) == 4
    kept = [b for b in bars if b["structure_ref"] == _GENERIC_REF]
    assert kept and {b["bar_size"] for b in kept} == {"#4"}     # the calculator's rows for the #4 note


def test_a_read_naming_another_detail_is_never_absorbed():
    """Same printed text in "Detail C" is a different pier, not another view of Detail B."""
    g = _generic_read(ref="Detail C")
    bars, _, summary = _run(_cage_and_generic(g))
    assert summary.get("cross_view_rows", []) == []
    assert len([b for b in bars if b["structure_ref"] == "Detail C"]) == 4


def test_one_lone_matching_row_without_a_location_is_kept():
    """One shared sentence and nothing placing it on the cage's callout is not proof."""
    one = [c for c in _fixture()[5]["rebar_callouts"] if c["bar_size"] == "#6"]
    g = _generic_read(callouts=copy.deepcopy(one))
    for c in g["rebar_callouts"]:
        c.pop("bbox_xywh", None)
    bars, _, summary = _run(_cage_and_generic(g))
    assert summary.get("cross_view_rows", []) == []
    assert [b["bar_size"] for b in bars if b["structure_ref"] == _GENERIC_REF] == ["#6"]


# ── the rule itself, on records (located evidence) ─────────────────────────────
def _rec(ref, size, qty, text, bbox=None, classic=False):
    return BarRecord(job_id="t", page_number=1, bar_mark="auto", bar_size=size, quantity=str(qty),
                     evidence_text=text, structure_ref=ref, structure_label=ref, bbox_xywh=bbox,
                     classic_engine_row={"row": {}} if classic else None)


def _cage(ref="Detail B", verbatims=(("#6", "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"),)):
    return {"structure_ref": ref, "structure_label": ref, "parametric_plan": "CAGE_DRILLED_PIER",
            "cage_params": {"vertical_bars": [{"bar_size": sz, "verbatim": v} for sz, v in verbatims]}}


def test_a_lone_row_at_the_cage_callouts_place_is_absorbed():
    from src.page_cage_pass import absorb_solved_cage_duplicates
    text = "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"
    cage_rows = [_rec("Detail B", "#6", 4, text, bbox=(1093, 1161, 379, 68), classic=True)]
    gen = _rec(_GENERIC_REF, "#6", 4, text, bbox=(1093, 1162, 380, 68))
    kept, absorbed = absorb_solved_cage_duplicates([_cage()], [gen], cage_rows)
    assert kept == [] and len(absorbed) == 1 and absorbed[0]["absorbed_by"] == "Detail B"


def test_the_same_text_printed_elsewhere_on_the_sheet_is_kept():
    from src.page_cage_pass import absorb_solved_cage_duplicates
    text = "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"
    cage_rows = [_rec("Detail B", "#6", 4, text, bbox=(1093, 1161, 379, 68), classic=True)]
    gen = _rec(_GENERIC_REF, "#6", 4, text, bbox=(200, 2000, 380, 68))
    kept, absorbed = absorb_solved_cage_duplicates([_cage()], [gen], cage_rows)
    assert kept == [gen] and absorbed == []


def test_text_two_solved_cages_consumed_is_ambiguous_and_kept():
    from src.page_cage_pass import absorb_solved_cage_duplicates
    text = "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"
    gen = _rec(_GENERIC_REF, "#6", 4, text, bbox=(1093, 1162, 380, 68))
    rows = [_rec("Detail B", "#6", 4, text, bbox=(1093, 1161, 379, 68), classic=True),
            _rec("Detail C", "#6", 4, text, bbox=(1093, 1161, 379, 68), classic=True)]
    kept, absorbed = absorb_solved_cage_duplicates([_cage("Detail B"), _cage("Detail C")], [gen], rows)
    assert kept == [gen] and absorbed == []


def test_a_different_bar_size_is_kept():
    from src.page_cage_pass import absorb_solved_cage_duplicates
    text = "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"
    gen = _rec(_GENERIC_REF, "#5", 4, text, bbox=(1093, 1162, 380, 68))
    rows = [_rec("Detail B", "#6", 4, text, bbox=(1093, 1161, 379, 68), classic=True)]
    kept, absorbed = absorb_solved_cage_duplicates([_cage()], [gen], rows)
    assert kept == [gen] and absorbed == []


def test_a_same_size_second_group_the_cage_does_not_build_is_kept():
    """Release blocker (integration review 2026-11-12): the engine builds the first vertical
    group only and flags a later group only when its size differs. A later SAME-size group
    ("(2) #6 ADDITIONAL VERT AT CONDUIT") is not in the cage's rows, so the generic row that
    carries those bars is the only place they exist: it stays in the barlist."""
    extra_text = "(2) #6 ADDITIONAL VERT AT CONDUIT"
    structs = _fixture()
    structs[2]["cage_params"]["vertical_bars"].append(
        {"bar_size": "#6", "spacing": None, "verbatim": extra_text, "evidence_view": "section"})
    extra = {"bar_size": "#6", "quantity": 2, "spacing": None, "bar_type": "fixed_qty", "location": "vertical",
             "shape_type": "straight", "evidence_text": extra_text}
    g = _generic_read(callouts=copy.deepcopy(structs[5]["rebar_callouts"]) + [extra])
    bars, _, summary = _run([[s] for s in structs] + [[g]])
    kept = [b for b in bars if b["structure_ref"] == _GENERIC_REF]
    assert [(b["bar_size"], str(b["quantity"])) for b in kept] == [("#6", "2")], kept
    # the true duplicates of the cage's own groups are still absorbed
    assert sorted((b["bar_size"], str(b["quantity"])) for b in bars if b.get("classic_engine_row")) == \
        [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {r["consumed_verbatim"] for r in summary["cross_view_rows"]} and \
        extra_text not in {r["consumed_verbatim"] for r in summary["cross_view_rows"]}


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
