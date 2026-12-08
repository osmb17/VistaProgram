"""A refused structure lists what was read as HELD rows, with the refusal as the question.

Before: one missing fact gave the estimator zero rows. Now: every bar family whose size was
read is a row with size, a printed count (or none) and shape, never a cut length, restricted
by ``engine_refused``. Synthetic inputs only.
"""
from __future__ import annotations

import copy

from src.bar_takeoff import convert_barlist_to_records
from src.engine_review import add_refusal_held_rows, reconcile_withheld_cages
from src.fabrication_gate import restriction
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist
from tests.test_cage_dimension_referent import _circ


def _job(structs):
    ex = apply_parametric_solvers({"structures": copy.deepcopy(structs)}, None)
    items = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
             if isinstance(s.get("engine_refusal"), dict)]
    solved = [s for s in ex["structures"] if not s.get("view_of")]
    bars = convert_barlist_to_records(generate_full_barlist({**ex, "structures": solved}), "t", 1)
    bars, items = reconcile_withheld_cages(bars, items)
    return add_refusal_held_rows(bars, items, "t"), items


def _d(b):
    return b.model_dump()


def test_a_cage_refused_for_its_depth_lists_its_verticals_and_rings_held():
    s = _circ("P1")
    s["cage_params"].pop("cage_depth")
    bars, items = _job([s])
    assert items and items[0]["status"].endswith("REFUSED")
    rows = [_d(b) for b in bars]
    assert sorted((r["bar_size"], r["quantity"]) for r in rows) == [("#4", None), ("#6", "12")]
    for r in rows:
        assert not r["cut_length_final"] and not r["cut_length"] and not r["length"]
        assert "engine_refused" in r["needs_review_reason"] and "cage_depth" in r["needs_review_reason"]
        assert restriction(r["needs_review_reason"])
        assert r["structure_ref"] == "P1" and r["page_number"] == 1
    assert items[0]["held_rows"] == 2


def test_spacing_and_shape_are_kept_as_read():
    s = _circ("P1")
    s["cage_params"].pop("cage_depth")
    rings = next(_d(b) for b in _job([s])[0] if _d(b)["bar_size"] == "#4")
    assert rings["bar_shape"] in ("ring", "circular_hoop", "spiral") and "12" in str(rings["spacing"])


def test_a_refusal_with_no_bar_size_read_adds_nothing():
    s = _circ("P1")
    s["cage_params"].pop("cage_depth")
    s["cage_params"]["vertical_bars"] = [{"bar_size": "", "verbatim": "VERTS", "evidence_view": "SECTION"}]
    s["cage_params"]["rings"] = [{"bar_size": None, "spacing": "", "verbatim": "", "evidence_view": "SECTION"}]
    bars, _ = _job([s])
    assert bars == []


def test_withheld_callouts_of_a_refused_structure_become_held_rows():
    item = {"job_id": "t", "page_number": 2, "status": "INPUT_BLOCKED", "structure_ref": "S1",
            "structure_label": "Slab on grade", "reason": "the bar end treatment is not drawn",
            "withheld_callouts": [{"bar_size": "#4", "quantity": None, "spacing": "18in", "shape_type": "straight",
                                   "evidence_text": "#4 @ 18\" EW"},
                                  {"bar_size": "", "quantity": 3, "evidence_text": "NOTE"}],
            "fabrication_rows": 0}
    bars = add_refusal_held_rows([], [item], "t")
    assert len(bars) == 1
    r = _d(bars[0])
    assert (r["bar_size"], r["quantity"], r["page_number"]) == ("#4", None, 2)
    assert "bar end treatment" in r["needs_review_reason"] and not r["cut_length_final"]


def test_a_refused_structure_that_already_has_rows_gets_no_more():
    existing = convert_barlist_to_records([{"structure_ref": "S1", "structure_label": "Slab on grade", "bars": [
        {"quantity": 4, "bar_size": "#4", "length": "3-0", "bar_type": "fixed_qty", "location": "mat"}]}], "t", 2)
    item = {"job_id": "t", "page_number": 2, "status": "INPUT_BLOCKED", "structure_ref": "S1",
            "structure_label": "Slab on grade", "reason": "x",
            "withheld_callouts": [{"bar_size": "#4", "evidence_text": "#4"}], "fabrication_rows": 0}
    assert len(add_refusal_held_rows(list(existing), [item], "t")) == len(existing)


def test_absence_records_and_partly_solved_cages_get_no_rows():
    for status in ("REINFORCEMENT_NOT_SHOWN", "TRANSVERSE_WITHHELD"):
        item = {"job_id": "t", "page_number": 1, "status": status, "structure_ref": "X", "structure_label": "X",
                "reason": "x", "withheld_callouts": [{"bar_size": "#4", "evidence_text": "#4"}], "fabrication_rows": 0}
        assert add_refusal_held_rows([], [item], "t") == []


def test_hardware_is_never_a_held_row():
    item = {"job_id": "t", "page_number": 1, "status": "ENGINE_REFUSED", "structure_ref": "P", "structure_label": "P",
            "reason": "x", "withheld_callouts": [{"bar_size": "#6", "evidence_text": "(4) 3/4\" ANCHOR BOLTS",
                                                  "location": "anchor bolts"}], "fabrication_rows": 0}
    assert add_refusal_held_rows([], [item], "t") == []


def test_a_solved_cage_is_unchanged():
    bars, items = _job([_circ("P1")])
    assert not items and all("engine_refused" not in (_d(b)["needs_review_reason"] or "") for b in bars)


def _refused(ref, size="#6", page=1, shape="straight"):
    return {"job_id": "t", "page_number": page, "status": "ENGINE_REFUSED", "structure_ref": ref, "structure_label": ref,
            "reason": "cage contract: required facts missing", "fabrication_rows": 0,
            "withheld_callouts": [{"bar_size": size, "shape_type": shape, "evidence_text": f"{size} VERT"}]}


def test_several_refused_reads_of_the_same_bars_give_one_held_row():
    bars = add_refusal_held_rows([], [_refused("Pile table"), _refused("Pile plan"), _refused("Pile section")], "t")
    assert len(bars) == 1


def test_a_family_another_pass_already_lists_on_the_page_is_not_repeated():
    existing = convert_barlist_to_records([{"structure_ref": "Pole base", "structure_label": "Pole base", "bars": [
        {"quantity": 4, "bar_size": "#6", "length": "5-6", "bar_type": "fixed_qty", "location": "verts"}]}], "t", 1)
    assert len(add_refusal_held_rows(list(existing), [_refused("Pole base section")], "t")) == len(existing)


def test_the_same_size_on_another_page_or_as_another_kind_is_kept():
    bars = add_refusal_held_rows([], [_refused("A"), _refused("B", page=2), _refused("C", shape="ring")], "t")
    assert len(bars) == 3


def test_two_directions_of_one_refused_slab_are_both_kept():
    item = {"job_id": "t", "page_number": 1, "status": "INPUT_BLOCKED", "structure_ref": "S1", "structure_label": "Slab",
            "reason": "end treatment not drawn", "fabrication_rows": 0,
            "withheld_callouts": [{"bar_size": "#4", "quantity": 16, "spacing": "18in", "evidence_text": "#4 @ 18 EW"},
                                  {"bar_size": "#4", "quantity": 18, "spacing": "18in", "evidence_text": "#4 @ 18 EW"}]}
    assert sorted(b.model_dump()["quantity"] for b in add_refusal_held_rows([], [item], "t")) == ["16", "18"]
