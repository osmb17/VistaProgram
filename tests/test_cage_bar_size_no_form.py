"""A cage read may write the bar size as the drawing prints it: "NO.6" / "NO. 6".

Two recorded Gemini 3.1 Pro reads of the UCSB pole base (2026-11-11 replay) wrote
``vertical_bars[0].bar_size = "NO.6"`` (the sheet prints "4-NO.6 BARS"). The cage
input check only knew the "#6" form, so the whole cage was INPUT_BLOCKED with zero
rows: "vertical_bars[0].bar_size 'NO.6' is not a bar size (#3-#18)". PR #23 had
already taught the count reader the "NO." form; the size check was left behind.

Only the notation is normalised. The number is the one the read states, the
entry's bar_size / verbatim are not rewritten, and anything that is not exactly
one bar size #3-#18 still blocks.
"""
from __future__ import annotations

import copy

import pytest

from src.cage_engine import solve_circular_cage
from src.param_solver_bridge import _bar_size, _cage_extras, _rect_cage_extras, normalize_bar_size
from src.parametric_dispatcher import _cage_input_problems, _cage_params_to_dims, apply_parametric_solvers
from tests.test_pole_base_partial_facts import SECTION, _by_rule, _page, _tok
from tests.test_rect_cage_engine import G07_PARAMS, _routed

NO_FORMS = ["NO.6", "NO. 6", "No 6", "no.6", "NO 6", " NO.6 "]


@pytest.mark.parametrize("raw, size", [
    *[(f, "#6") for f in NO_FORMS],
    ("#6", "#6"), ("# 6", "#6"), ("#06", "#6"), ("NO.3", "#3"), ("NO. 18", "#18"), ("NO.11", "#11"),
    # not exactly one US bar size → never coerced
    ("#8#4", None), ("NO.6NO.4", None), ("18M", None), ("NO.2", None), ("#2", None), ("NO.19", None),
    ("#20", None), ("NO.", None), ("NO", None), ("6", None), ("NO.6 BARS", None), ("NOTE 6", None),
    ("NO.6M", None), ("N0.6", None), ("", None), (None, None),
])
def test_normalize_bar_size(raw, size):
    assert normalize_bar_size(raw) == size


@pytest.mark.parametrize("form", NO_FORMS)
@pytest.mark.parametrize("key", ["vertical_bars", "rings", "longitudinal_bars", "ties"])
def test_input_check_accepts_the_no_form(form, key):
    assert _cage_input_problems({key: [{"bar_size": form}]}, {}) == []


@pytest.mark.parametrize("bad", ["#8#4", "18M", "NO.2", "NO.19", "#2", "#19", "NO.6NO.4", "NO.6 BARS", "6"])
def test_input_check_still_blocks_what_is_not_a_bar_size(bad):
    problems = _cage_input_problems({"vertical_bars": [{"bar_size": bad}]}, {})
    assert problems == [f"vertical_bars[0].bar_size '{bad}' is not a bar size (#3-#18)"]


def test_bar_size_helper_reads_the_no_form_only_as_a_whole_field():
    assert _bar_size("NO.6") == "#6" and _bar_size("No 5") == "#5"
    assert _bar_size("# 5") == "#5" and _bar_size("(8) #5 VERT") == "#5"      # unchanged
    # free text is never read with the "NO." form: a note number is not a bar
    assert _bar_size("SEE NOTE NO. 3") == ""
    assert _bar_size("NO.6 BARE SOLID COPPER GROUND WIRE") == ""


def _no_form_section(form="NO.6", ring_form="NO. 3"):
    p = copy.deepcopy(SECTION)
    p["vertical_bars"][0]["bar_size"] = form
    for r in p["rings"]:
        r["bar_size"] = ring_form
    return p


def test_circular_bridge_normalises_and_leaves_the_read_untouched():
    p = _no_form_section()
    before = copy.deepcopy(p)
    out = _cage_extras(p)
    assert out["vert_bar_size"] == "#6" and out["ring_bar_size"] == "#3"
    assert out["vert_count"] == 4
    assert p == before, "the read's own bar_size / verbatim are kept as written"


def test_rect_bridge_normalises_longs_and_ties():
    p = copy.deepcopy(G07_PARAMS)
    p["longitudinal_bars"][0]["bar_size"] = "NO. 6"
    p["ties"][0]["bar_size"] = "No 4"
    out = _rect_cage_extras(p)
    assert out["long_bar_size"] == "#6" and out["tie_bar_size"] == "#4"
    assert _rect_cage_extras(copy.deepcopy(G07_PARAMS))["long_bar_size"] == "#6"


def test_bridge_passes_nonsense_through_unnormalised():
    p = copy.deepcopy(SECTION)
    p["vertical_bars"][0]["bar_size"] = "#8#4"
    assert _cage_extras(p)["vert_bar_size"] == "#8#4"      # the input check then blocks it


def _withheld_view(rows):
    return sorted((c["bar_size"], c["quantity"], c["classic_engine_row"]["row"]["source_rule"], _tok(c),
                   c["classic_engine_row"]["row"].get("length_in")) for c in rows)


def test_no_form_cage_runs_exactly_like_the_hash_form():
    """Same rows, same withheld cuts: the notation changes nothing else."""
    dims_no, plan, info = _cage_params_to_dims(_no_form_section())
    dims_hash, _, _ = _cage_params_to_dims(copy.deepcopy(SECTION))
    assert plan == "CAGE_DRILLED_PIER" and info["blocking"] == []
    assert (dims_no["vert_bar_size"], dims_no["ring_bar_size"]) == ("#6", "#3")
    out_no, out_hash = solve_circular_cage(dims_no), solve_circular_cage(dims_hash)
    assert _withheld_view(out_no) == _withheld_view(out_hash)
    verts = _by_rule(out_no, "rule_cage_verticals")
    assert (verts["quantity"], verts["bar_size"]) == (4, "#6")
    assert _tok(verts) is not None, "the derived-depth cut stays withheld"


def _records(page):
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    out = apply_parametric_solvers(page, None)
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)]
    return out, [r for r in recs if "DET. B" in str(r.get("structure_ref"))]


def test_full_chain_no_form_is_not_blocked_and_releases_no_cut():
    """Plan view and section both written "NO.6" (as the sheet prints it): the cage
    yields its rows instead of INPUT_BLOCKED, the two views still combine once, and
    no row has a cut length the "#6" read does not have."""
    page = _page()
    for s in page["structures"]:
        for e in (s.get("cage_params") or {}).get("vertical_bars") or []:
            e["bar_size"] = "NO.6"
    out, det_b = _records(page)
    blocked = [s["engine_refusal"] for s in out["structures"] if isinstance(s.get("engine_refusal"), dict)]
    assert not any("not a bar size" in str(b) for b in blocked)
    _, det_b_hash = _records(_page())
    key = lambda r: (r["bar_size"], str(r["quantity"]), r["cut_length_final"])
    assert sorted(map(key, det_b), key=str) == sorted(map(key, det_b_hash), key=str)
    assert sum(1 for r in det_b if r["bar_size"] == "#6") == 1
    for r in det_b:
        if r["bar_size"] in ("#6", "#3"):
            assert r["cut_length_final"] in (None, "")


def test_mixed_notation_views_are_one_family():
    """One view reads "NO.6", the other "#6": the same bar, not two families and not a conflict."""
    page = _page()
    plan = next(s for s in page["structures"] if s["structure_label"].startswith("Plan view"))
    plan["cage_params"]["vertical_bars"][0]["bar_size"] = "NO.6"
    _, det_b = _records(page)
    _, det_b_hash = _records(_page())
    key = lambda r: (r["bar_size"], str(r["quantity"]), r["cut_length_final"])
    assert sorted(map(key, det_b), key=str) == sorted(map(key, det_b_hash), key=str)


def test_rect_cage_no_form_matches_hash_form_rows():
    p = copy.deepcopy(G07_PARAMS)
    p["longitudinal_bars"][0]["bar_size"] = "NO.6"
    p["ties"][0]["bar_size"] = "NO.4"
    a, b = _routed(p), _routed(G07_PARAMS)
    view = lambda by: {m: (r.bar_size, str(r.quantity), r.cut_length_final) for m, r in by.items()}
    assert view(a) == view(b) and a
