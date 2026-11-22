"""Rectangular cage with no single printed cage length: partial rows and height chains.

Real case (a pedestal on a spread footing, development drawing, 2026-11-15): the
sheet never prints one pedestal height. It prints parts: the pedestal top above
grade, and the footing below grade by two different routes, all but one as
MINIMUMS. Before: "rect cage contract: required facts missing:
['cage_length_ft']", the cage refused, ZERO rows; and because the refused cage
owns every row of its detail, the footing's own bottom mat was withheld too.

After:
  * the read may carry a height chain (what each printed part measures, on which
    component, exact or minimum, in which view); the bridge passes it to the
    engine's existing pedestal -> footing link, which derives the vertical run;
  * a run derived from a chain is never cut-ready, and a minimum is labelled a
    minimum: the engine number shows as an estimate;
  * two chains that disagree are not resolved here: no run, the rows stay open;
  * with no length and no chain, the printed families are still listed
    (verticals with their count, size and hook; ties with size and spacing),
    open and withheld;
  * a cage with a printed length behaves exactly as before.

No pedestal dimension lives in production code: every number below comes from
the test's own params or from the saved read.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from src.archetype_schemas import RECTANGULAR_CAGE
from src.cage_engine import CLASSIC_ROW_KEY
from src.param_solver_bridge import params_to_solver_dims
from src.rect_cage_engine import (LENGTH_WITHHELD, UNVERIFIED_DIMENSION_TOKEN, build_rect_contract, length_review_item,
                                  solve_rectangular_cage)

LONGS, TIES, BRACES = "rule_rect_cage_longs", "rule_rect_cage_ties", "rule_rect_cage_braces"


def _params(**kw):
    p = {"structure_label": "Pedestal on spread footing",
         "section_width": '10"', "section_depth": '10"', "cage_length": "",
         "longitudinal_bars": [{"bar_size": "#4", "verbatim": '(4) #4 Vert. Bars w/ 8" Hooks'}],
         "ties": [{"bar_size": "#3", "spacing": '12" o.c.', "verbatim": '#3 Ties 12" o.c.'}]}
    p.update(kw)
    return p


def _seg(verbatim, measures, qualifier, component="pedestal", view="Detail 1"):
    return {"verbatim": verbatim, "measures": measures, "qualifier": qualifier, "component": component,
            "evidence_view": view}


TOP = _seg('8"', "pedestal_top_above_grade", "exact")
DIRECT_MIN = _seg('24" Min.', "footing_bottom_below_grade", "min", "footing")
DIRECT_EXACT = _seg('24"', "footing_bottom_below_grade", "exact", "footing")
VIA_TOP_MIN = _seg('6" Min.', "footing_top_below_grade", "min", "footing")
VIA_THICK_MIN = _seg('12" Min.', "footing_thickness", "min", "footing")


def _solve(params):
    return solve_rectangular_cage(params_to_solver_dims("CAGE_RECTANGULAR", copy.deepcopy(params)))


def _by_rule(rows):
    return {r[CLASSIC_ROW_KEY]["row"]["source_rule"]: r for r in rows}


# ── the read schema ─────────────────────────────────────────────────────────

def test_schema_asks_for_the_height_chain_with_its_qualifier_component_and_view():
    seg = RECTANGULAR_CAGE["properties"]["height_chain"]["items"]["properties"]
    assert set(seg) >= {"verbatim", "measures", "qualifier", "component", "evidence_view"}
    assert set(seg["qualifier"]["enum"]) == {"exact", "min", "max", "unknown"}
    assert {"pedestal_top_above_grade", "footing_bottom_below_grade", "footing_top_below_grade",
            "footing_thickness"} <= set(seg["measures"]["enum"])
    assert "height_chain" not in RECTANGULAR_CAGE["required"]             # older reads stay valid


# ── the bridge keeps what the drawing said ────────────────────────────────────────

def test_bridge_passes_the_chain_to_the_engine_inputs_and_keeps_its_evidence():
    dims = params_to_solver_dims("CAGE_RECTANGULAR", _params(height_chain=[TOP, DIRECT_MIN]))
    assert dims["supporting_footing"] == "footing below"
    assert (dims["pedestal_top_above_grade_in"], dims["footing_bottom_below_grade_in"]) == (8.0, 24.0)
    assert "footing_bottom_basis" not in dims                             # nothing chooses a governing chain
    seg = next(s for s in dims["_height_chain"] if s["field"] == "footing_bottom_below_grade_in")
    assert (seg["verbatim"], seg["qualifier"], seg["component"], seg["evidence_view"]) == ('24" Min.', "min", "footing", "Detail 1")


def test_a_minimum_written_only_in_the_text_is_still_a_minimum():
    seg = _seg('24" MIN', "footing_bottom_below_grade", "unknown", "footing")
    dims = params_to_solver_dims("CAGE_RECTANGULAR", _params(height_chain=[TOP, seg]))
    assert next(s for s in dims["_height_chain"] if s["field"] == "footing_bottom_below_grade_in")["qualifier"] == "min"


# ── one chain: the engine derives the run; it is an estimate, never a cut ─────────────

def test_a_single_chain_gives_the_engine_run_as_a_withheld_estimate():
    rows = _by_rule(_solve(_params(height_chain=[TOP, DIRECT_EXACT])))
    longs = rows[LONGS][CLASSIC_ROW_KEY]
    assert (longs["row"]["qty"], longs["row"]["size"], longs["row"]["shape"]) == (4, "#4", "L")
    assert (longs["row"]["leg_a_in"], longs["row"]["leg_b_in"]) == (8.0, 26.0)        # 8" + 24" less the two 3" end clears
    w = longs["fabrication_withheld"]
    assert w and w["token"] == UNVERIFIED_DIMENSION_TOKEN
    assert "derived" in w["why"] and '8"' in w["why"] and '24"' in w["why"]
    assert TIES in rows and rows[TIES][CLASSIC_ROW_KEY]["row"]["qty"]                 # ties run on the derived height


def test_a_minimum_chain_is_labelled_a_minimum_and_never_an_exact_length():
    longs = _by_rule(_solve(_params(height_chain=[TOP, DIRECT_MIN])))[LONGS][CLASSIC_ROW_KEY]
    w = longs["fabrication_withheld"]
    assert w and w["token"] == UNVERIFIED_DIMENSION_TOKEN and w["bound"] == "min"
    assert "minimum" in w["why"] and '24" Min.' in w["why"]
    assert longs["provenance"]["footing_bottom_below_grade_in"]["bound"] == "min"
    assert longs["provenance"]["footing_bottom_below_grade_in"]["class"] == "UNRESOLVED"
    ties = _by_rule(_solve(_params(height_chain=[TOP, DIRECT_MIN])))[TIES][CLASSIC_ROW_KEY]
    assert any("minimum" in r for r in ties["review_reasons"])                        # the count rests on a minimum height


# ── two chains that disagree: nothing is chosen ───────────────────────────────────

def test_disagreeing_exact_chains_leave_the_verticals_and_ties_open():
    """Two EXACT routes to the same footing bottom that give different depths cannot both be
    true: nothing is chosen. (Two minimums are a different case: see the tests below.)"""
    rows = _solve(_params(height_chain=[TOP, DIRECT_EXACT, _seg('6"', "footing_top_below_grade", "exact", "footing"),
                                        _seg('12"', "footing_thickness", "exact", "footing")]))
    by = _by_rule(rows)
    longs, ties = by[LONGS][CLASSIC_ROW_KEY], by[TIES][CLASSIC_ROW_KEY]
    assert (by[LONGS]["quantity"], by[LONGS]["bar_size"]) == (4, "#4")               # printed, so kept
    assert longs["row"]["length_in"] is None and longs["weight_lb"] is None
    assert by[TIES]["quantity"] is None and by[TIES]["bar_size"] == "#3" and ties["row"]["length_in"] is None
    for payload in (longs, ties):
        w = payload["fabrication_withheld"]
        assert w["token"] == UNVERIFIED_DIMENSION_TOKEN
        assert "2'-0\"" in w["why"] and "1'-6\"" in w["why"]                          # both routes, quoted
    assert "footing_bottom_basis" not in longs["inputs"]
    assert not any(r[CLASSIC_ROW_KEY]["row"].get("length_in") == 0 for r in rows)    # never a 0-length bar


# ── no length and no chain: the printed families are still listed ──────────────────────

def test_missing_length_no_longer_refuses_the_cage():
    by = _by_rule(_solve(_params()))
    assert set(by) == {LONGS, TIES}
    longs = by[LONGS]
    assert (longs["quantity"], longs["bar_size"]) == (4, "#4")
    assert longs[CLASSIC_ROW_KEY]["row"]["length_in"] is None
    assert '8" Hooks' in longs["needs_review_reason"]                                # the printed hook stays on the row
    ties = by[TIES]
    assert ties["quantity"] is None and ties["bar_size"] == "#3"
    assert '12"' in ties[CLASSIC_ROW_KEY]["row"]["notes"]
    for r in (longs, ties):
        w = r[CLASSIC_ROW_KEY]["fabrication_withheld"]
        assert w["token"] == UNVERIFIED_DIMENSION_TOKEN and w["field"] == "cage_length_ft"
        assert r["confidence"] == 0.0 and r["needs_review"]


def test_the_cage_is_listed_as_not_approval_ready_without_owning_other_rows():
    rows = _solve(_params())
    item = length_review_item({"structure_ref": "1", "structure_label": "Pedestal"}, rows)
    assert item["status"] == LENGTH_WITHHELD and item["withholds_bars"] is False and item["approval_ready"] is False


def test_other_missing_facts_still_refuse():
    with pytest.raises(ValueError, match="long_count"):
        build_rect_contract(params_to_solver_dims("CAGE_RECTANGULAR",
                                                  _params(longitudinal_bars=[{"bar_size": "#4", "verbatim": "#4 Vert."}])))


# ── a printed length: unchanged ──────────────────────────────────────────────────

def test_a_printed_cage_length_runs_exactly_as_before():
    p = _params(cage_length="5'-3\"", section_width="2'-6\"", section_depth="2'-6\"",
                longitudinal_bars=[{"bar_size": "#6", "verbatim": "#6 VERT, TYP OF (12)"}],
                ties=[{"bar_size": "#4", "spacing": '12"', "verbatim": '#4 CLOSED STIRRUPS @ 12" O.C.'}])
    by = _by_rule(_solve(p))
    longs = by[LONGS][CLASSIC_ROW_KEY]
    assert (longs["row"]["qty"], longs["row"]["length_in"]) == (12, 57.0)            # 5'-3" less 3" + 3"
    assert length_review_item({}, list(by.values())) is None


# ── the real pipeline on the saved development read ($0; private gate) ──────────────────

_JOB = Path("/Users/osmb/VistaSteel/_private_benchmark/cage_mvp_2026-11-15/paid_runs/AGHS/vista_out")
_PDF = next(iter(sorted(Path("/Users/osmb/VistaSteel/VistaProgram/data/gold/clean_examples").glob("*pedastool.cage.layout.pdf"))), Path("missing"))


def test_saved_read_gets_the_footing_mat_the_verticals_and_the_ties(tmp_path, monkeypatch):
    from tests.test_page_cage_pipeline_replay import _replay
    if not _JOB.exists() or not _PDF.exists():
        pytest.skip("private development read not present")
    items, rows = _replay(_JOB, tmp_path, monkeypatch, pdf=_PDF)
    assert not [i for i in items if i.get("status") == "ENGINE_REFUSED"]
    assert [i["status"] for i in items if str(i.get("plan_code") or "").startswith("CAGE")] == [LENGTH_WITHHELD]
    mats = [r for r in rows if r["BarShape"] == "straight" and r["BarSize"] == "#4" and r["Quantity"] == "3"]
    assert len(mats) == 2                                                            # the footing's two mat directions are back
    assert all(not r["CutLengthFinal"] and r["EstimatedCutLength"] == "1-6" for r in mats)   # listed, estimated, not released
    verts = [r for r in rows if r["BarSize"] == "#4" and r["Quantity"] == "4"]
    assert len(verts) == 1 and not verts[0]["CutLengthFinal"] and not verts[0]["EstimatedCutLength"]
    ties = [r for r in rows if r["BarSize"] == "#3"]
    assert len(ties) == 1 and not ties[0]["Quantity"] and not ties[0]["CutLengthFinal"]


# ── minimums are lower bounds, not competing exact dimensions ────────────────────────
# 24" MIN to the footing bottom and (6" MIN + 12" MIN) to the same footing bottom are both
# satisfied by a footing bottom 24" or more below grade. That is not a conflict: the larger
# minimum is the governing lower bound. It is still a minimum, never a cut length.

ALL_MIN = [TOP, DIRECT_MIN, VIA_TOP_MIN, VIA_THICK_MIN]


def test_two_compatible_minimums_resolve_to_the_larger_lower_bound():
    by = _by_rule(_solve(_params(height_chain=ALL_MIN)))
    longs = by[LONGS][CLASSIC_ROW_KEY]
    assert (longs["row"]["shape"], longs["row"]["leg_a_in"], longs["row"]["leg_b_in"]) == ("L", 8.0, 26.0)
    w = longs["fabrication_withheld"]
    assert w["token"] == UNVERIFIED_DIMENSION_TOKEN and w["bound"] == "min"
    for text in ('24" Min.', '6" Min.', '12" Min.', "lower bound"):
        assert text in w["why"], text
    basis = longs["provenance"]["footing_bottom_basis"]
    assert basis["value"].startswith("direct") and basis["class"] == "INFERRED"
    assert "conflict" not in w["why"].lower()


def test_the_smaller_route_governs_when_it_is_the_larger_minimum():
    chain = [TOP, _seg('12" Min.', "footing_bottom_below_grade", "min", "footing"), VIA_TOP_MIN, VIA_THICK_MIN]
    longs = _by_rule(_solve(_params(height_chain=chain)))[LONGS][CLASSIC_ROW_KEY]
    assert longs["provenance"]["footing_bottom_basis"]["value"].startswith("indirect")
    assert longs["row"]["leg_b_in"] == 20.0                               # 8" + 18" less the two 3" end clears


def test_every_row_that_depends_on_a_minimum_height_is_withheld():
    by = _by_rule(_solve(_params(height_chain=ALL_MIN)))
    for rule in (LONGS, TIES):
        w = by[rule][CLASSIC_ROW_KEY]["fabrication_withheld"]
        assert w and w["token"] == UNVERIFIED_DIMENSION_TOKEN, rule
        assert "minimum" in w["why"]
    assert by[TIES][CLASSIC_ROW_KEY]["row"]["qty"]                        # the count shows, as an estimate


def test_an_exact_depth_that_satisfies_the_minimum_route_governs_as_exact():
    by = _by_rule(_solve(_params(height_chain=[TOP, DIRECT_EXACT, VIA_TOP_MIN, VIA_THICK_MIN])))
    w = by[LONGS][CLASSIC_ROW_KEY]["fabrication_withheld"]
    assert w["bound"] == "exact" and "derived" in w["why"]                # still added up from parts: an estimate


def test_an_exact_depth_below_the_minimum_route_is_a_real_conflict():
    chain = [TOP, _seg('12"', "footing_bottom_below_grade", "exact", "footing"), VIA_TOP_MIN, VIA_THICK_MIN]
    by = _by_rule(_solve(_params(height_chain=chain)))
    assert by[LONGS][CLASSIC_ROW_KEY]["row"]["length_in"] is None         # 12" exact cannot meet 6" MIN + 12" MIN
    assert "footing_bottom_basis" not in by[LONGS][CLASSIC_ROW_KEY]["inputs"]


@pytest.mark.parametrize("thickness_component", ["pedestal", ""])
def test_minimums_are_not_merged_unless_both_routes_end_on_the_same_member(thickness_component):
    """The two routes are only the same measurement when every part belongs to the footing.
    A thickness filed under another member, or under none, is not demonstrably the same endpoint."""
    chain = [TOP, DIRECT_MIN, VIA_TOP_MIN, _seg('12" Min.', "footing_thickness", "min", thickness_component)]
    by = _by_rule(_solve(_params(height_chain=chain)))
    assert by[LONGS][CLASSIC_ROW_KEY]["row"]["length_in"] is None
    assert "footing_bottom_basis" not in by[LONGS][CLASSIC_ROW_KEY]["inputs"]


# ── the rack brace is a shop addition, and reads as one ────────────────────────────────

def test_rack_brace_row_is_labelled_an_unconfirmed_shop_addition():
    brace = _by_rule(_solve(_params(height_chain=ALL_MIN)))[BRACES]
    assert brace["description"].startswith("SHOP ADDITION, NOT ON THE DRAWING (unconfirmed)")
    assert brace[CLASSIC_ROW_KEY]["shop_addition"] is True
    assert brace[CLASSIC_ROW_KEY]["fabrication_withheld"]                # never cut-ready as drawing steel
    assert "SHOP ADDITION" not in brace[CLASSIC_ROW_KEY]["row"]["notes"]  # the engine's own row is untouched


def test_a_brace_the_drawing_calls_for_is_not_labelled_a_shop_addition():
    dims = params_to_solver_dims("CAGE_RECTANGULAR", _params(height_chain=ALL_MIN))
    dims["brace_count"] = 2
    dims["_provenance"]["brace_count"] = "OBSERVED"
    brace = _by_rule(solve_rectangular_cage(dims))[BRACES]
    assert not brace["description"].startswith("SHOP ADDITION")


# ── pedestal cover is never taken from a footing cover note ────────────────────────────

def test_a_footing_bottom_cover_note_does_not_set_the_pedestal_cover():
    p = _params(height_chain=ALL_MIN, cover_notes=['3" Cover (bottom of pad footing, Detail 1)'],
                structure_label="Isolated pad foundation: pedestal on spread footing")
    dims = params_to_solver_dims("CAGE_RECTANGULAR", p)
    assert dims["_provenance"].get("cover_in") != "OBSERVED" and dims["_provenance"].get("cover_in") != "INFERRED"
    ties = _by_rule(solve_rectangular_cage(dims))[TIES][CLASSIC_ROW_KEY]
    assert ties["provenance"]["cover_in"]["class"] in ("COMPANY_STANDARD", "UNRESOLVED")


# ── the saved production-model answer (one paid read, 2026-11-19; private gate) ─────────

_LIVE = Path("/Users/osmb/VistaSteel/_private_benchmark/cage_mvp_2026-11-15/aghs_paid/live")


def test_saved_opus_answer_gives_minimum_estimates_and_releases_nothing(tmp_path, monkeypatch):
    from tests.test_page_cage_pipeline_replay import _replay
    if not _LIVE.exists() or not _PDF.exists():
        pytest.skip("private development read not present")
    # The saved run's calls, with its rectangular-cage parameter answer replaced by the one
    # live answer (the live folder keeps only that call's parsed response).
    import shutil
    job = tmp_path / "job"
    for d in sorted((_JOB / "debug" / "calls").iterdir()):
        if not d.name.endswith("params_rectangular_cage"):
            shutil.copytree(d, job / "debug" / "calls" / d.name)
    live = next(d for d in sorted((_LIVE / "debug" / "calls").iterdir()) if d.name.endswith("params_rectangular_cage"))
    shutil.copytree(live, job / "debug" / "calls" / ("99999999_999999_9999_" + "params_rectangular_cage"))
    items, rows = _replay(job, tmp_path, monkeypatch, pdf=_PDF)
    cage_items = [i for i in items if str(i.get("plan_code") or "").startswith("CAGE")]
    assert [(i["status"], i["withholds_bars"], i["approval_ready"]) for i in cage_items] == [(LENGTH_WITHHELD, False, False)]
    mats = [r for r in rows if r["BarShape"] == "straight" and r["BarSize"] == "#4"]
    # Six #4 in all (3 each way), at the calculated 1-6. Not released: the read's own note says the
    # footing width that length is built from "appears hand-edited over the original dimension"
    # (tests/test_edited_dimension_evidence.py). The estimate stays.
    assert [(r["Quantity"], r["CutLengthFinal"], r["EstimatedCutLength"]) for r in mats] == [("3", "", "1-6"), ("3", "", "1-6")]
    assert all("markup_not_drawing_evidence" in r["NeedsReviewReason"] and "authorized revision" in r["NeedsReviewReason"]
               for r in mats)
    cage = [r for r in rows if r not in mats]
    assert cage and all(not r["CutLengthFinal"] for r in cage)            # nothing on the pedestal is cut-ready
    assert not [r for r in rows if r["CutLengthFinal"]]                   # no cut on this sheet is released
    vert = next(r for r in cage if r["BarSize"] == "#4" and r["Quantity"] == "4")
    assert vert["EstimatedCutLength"] and "minimum" in vert["NeedsReviewReason"]
    assert (vert["DimA"], vert["DimB"]) == ("0-8", "2-2")                 # the engine's estimate, shown, not released
    ties = next(r for r in cage if r["BarSize"] == "#3")
    assert ties["Quantity"] == "3" and "tie count withheld" in ties["NeedsReviewReason"]
    assert "names another component" in ties["NeedsReviewReason"]         # the footing cover note is not the pedestal's
    brace = next(r for r in cage if r["BarShape"] == "u_bar")
    assert brace["Description"].startswith("SHOP ADDITION, NOT ON THE DRAWING")
