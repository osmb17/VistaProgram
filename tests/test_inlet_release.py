"""Inlet release confirmation (docs/superpowers/specs/2026-12-03-inlet-release-confirmation-design.md).

An inlet whose height was worked out, not printed, has every cut held. The estimator confirms
the height or types the right one (owner pick: confirm or correct). One decision releases all
of that inlet's rows; a corrected height re-runs the pinned Classic G Inlet engine. The count
is a structure value: entered or confirmed, it changes no row.

Every job is written by the real solver and exporter. Synthetic inputs; no model calls.
"""
from __future__ import annotations

import csv
import json

import pytest

from tests.pro_auth_support import bearer
from tests.test_clearance_approval import ADMIN, api, approve, body, seed, state  # noqa: F401  (fixture)

INLET, COUNT_FAMILY = "inlet", "structure"
HEIGHT, COUNT = "inlet_height_in", "inlet_count"
_ROW_COLS = ("BarMark", "BarSize", "Quantity", "BarShape", "BendChartType", "DimA", "DimB", "DimC", "DimD",
             "Length", "EstimatedCutLength", "CutLength", "CutLengthFinal", "Description")


def _inlet(h_ft=4.5, trust="DERIVED", evidence="top elev 102.50 - flowline 98.00", inlet_type="G1",
           count=1, count_trust="INFERRED"):
    return {"structure_label": f"Type {inlet_type} inlet", "structure_ref": "DI-1", "element_type": "inlet",
            "page_number": 1, "dimensions": {}, "rebar_callouts": [],
            "caltrans_params": {"plan_code": "G_INLET", "inlet_type": inlet_type, "H_ft": h_ft, "h_trust": trust,
                                "h_evidence": evidence, "structure_count": count, "count_trust": count_trust,
                                "count_evidence": f"{count} inlet(s) read: DI-1"},
            "inlet_read": {"marks": ["DI-1"], "height": {"class": trust}}}


def _items(c, job, family=INLET):
    return [i for i in state(c, job)["items"] if i["family"] == family and "inlet" in (i["structure_label"] or "")]


def _rows(c, job):
    rows = c.get(f"/api/v1/jobs/{job}/rows", headers=bearer(ADMIN)).json()["rows"]
    return [r for r in rows if "inlet" in str(r["StructureLabel"])]


def _held(r):
    return not str(r["CutLengthFinal"]).strip() and r["_fabrication"]["status"] == "restricted"


def _decide(c, job, value, family=INLET, field=HEIGHT, **over):
    it = _items(c, job, family)[0]
    return c.post(f"/api/v1/jobs/{job}/clearance-approvals", headers=bearer(ADMIN),
                  json=body(it, field=field, value=value, **over))


# ── stored source of the height ──────────────────────────────────────────────

def test_the_height_source_is_stored_with_the_inlet(api):
    out = seed(api, "J1", _inlet())
    s = json.loads((out / "classic_barlist.json").read_text())["structures"][0]
    pv = s["provenance"]["y_dim_ft"]
    assert (pv["value"], pv["class"], pv["source"]) == (4.5, "DERIVED", "inlet_read")
    assert "flowline" in pv["evidence"]


# ── the review view ──────────────────────────────────────────────────────────

def test_a_worked_out_height_is_one_item_for_the_whole_inlet(api):
    seed(api, "J1", _inlet())
    its = _items(api, "J1")
    assert len(its) == 1
    it = its[0]
    h = next(x for x in it["clearances"] if x["field"] == HEIGHT)
    assert (h["kind"], h["unit"], h["value"], h["needs_approval"], h["state"]) == ("enter", "in", 54.0, True, "missing")
    assert h["class"] == "DERIVED" and "flowline" in h["why"]
    assert it["row_idx"] is None and it["outcome"]["released"] is False
    assert it["outcome"]["rows"] == 7
    assert all(_held(r) for r in _rows(api, "J1"))


def test_a_printed_height_needs_no_decision(api):
    seed(api, "J1", _inlet(trust="OBSERVED", evidence='printed H "H = 4\'-6\\""'))
    assert _items(api, "J1") == []
    assert all(not _held(r) for r in _rows(api, "J1"))


# ── confirm ──────────────────────────────────────────────────────────────────

def test_confirming_the_shown_height_releases_every_row_as_the_engine_built_it(api):
    seed(api, "J1", _inlet())
    seed(api, "REF", _inlet(trust="OBSERVED", evidence='printed H "H = 4\'-6\\""'))
    r = _decide(api, "J1", 54.0)
    assert r.status_code == 200, r.text
    it = _items(api, "J1")[0]
    assert it["outcome"]["released"] is True and it["outcome"]["blockers"] == []
    got, ref = _rows(api, "J1"), _rows(api, "REF")
    assert [[g[c] for c in _ROW_COLS] for g in got] == [[x[c] for c in _ROW_COLS] for x in ref]
    for g in got:
        assert not _held(g)
        assert "unverified_dimension" not in g["NeedsReviewReason"] and "value_approved" in g["NeedsReviewReason"]
        assert "inlet height 4'-6\"" in g["NeedsReviewReason"]


# ── correct ──────────────────────────────────────────────────────────────────

def test_a_corrected_height_re_runs_the_engine_and_releases_its_rows(api):
    seed(api, "J1", _inlet(h_ft=4.5))
    seed(api, "REF", _inlet(h_ft=5.0, trust="OBSERVED", evidence='printed H "H = 5\'-0\\""'))
    seed(api, "REF45", _inlet(h_ft=4.5, trust="OBSERVED", evidence='printed H "H = 4\'-6\\""'))
    assert _decide(api, "J1", 60.0).status_code == 200
    got, ref = _rows(api, "J1"), _rows(api, "REF")
    assert [[g[c] for c in _ROW_COLS] for g in got] == [[x[c] for c in _ROW_COLS] for x in ref]
    # the correction really changed the steel: 5'-0" rows differ from the 4'-6" ones
    assert [[x[c] for c in _ROW_COLS] for x in ref] != [[x[c] for c in _ROW_COLS] for x in _rows(api, "REF45")]
    assert all(not _held(g) and "shown 4'-6\"" in g["NeedsReviewReason"] for g in got)


def test_withdrawing_the_approval_holds_the_rows_again(api):
    seed(api, "J1", _inlet())
    assert _decide(api, "J1", 60.0).status_code == 200
    it = _items(api, "J1")[0]
    h = next(x for x in it["clearances"] if x["field"] == HEIGHT)
    r = api.post("/api/v1/jobs/J1/clearance-approvals/revoke", headers=bearer(ADMIN), json={
        "structure_key": it["structure_key"], "family": INLET, "field": HEIGHT, "reason": "wrong elevation used",
        "expected_head_id": h["head_id"], "request_id": "revoke-0001"})
    assert r.status_code == 200, r.text
    assert all(_held(r) for r in _rows(api, "J1"))


# ── limits ───────────────────────────────────────────────────────────────────

def test_a_fixed_box_inlet_past_the_standard_maximum_cannot_be_released(api):
    seed(api, "J1", _inlet(h_ft=7.0, trust="REVIEW", evidence="top elev - flowline; over the 6'-6\" standard maximum"))
    r = _decide(api, "J1", 84.0)
    assert r.status_code == 422 and "78" in r.text
    assert all(_held(x) for x in _rows(api, "J1"))
    assert _decide(api, "J1", 72.0).status_code == 200            # a lower corrected height is allowed
    assert all(not _held(x) for x in _rows(api, "J1"))


def test_a_row_with_another_restriction_keeps_the_whole_inlet_held(api):
    out = seed(api, "J1", _inlet())
    p = out / "barlist.csv"
    rows = list(csv.DictReader(p.open()))
    rows[0]["NeedsReviewReason"] += " | engineering_conflict: synthetic second restriction"
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert _decide(api, "J1", 54.0).status_code == 200
    it = _items(api, "J1")[0]
    assert it["outcome"]["released"] is False
    assert any("engineering_conflict" in b for b in it["outcome"]["blockers"])
    assert all(_held(x) for x in _rows(api, "J1"))


def test_a_height_that_changes_which_bars_the_inlet_has_is_refused():
    from src import inlet_approval as ia
    before = [{"mark": "S400", "size": "#4", "shape": "Str"}, {"mark": "300", "size": "#3", "shape": "U"}]
    assert ia.bar_set_change(before, before) == []
    assert ia.bar_set_change(before, before[:1]) == ["300 #3 U dropped"]
    assert ia.bar_set_change(before, before + [{"mark": "301", "size": "#3", "shape": "U"}]) == ["301 #3 U added"]


# ── count ────────────────────────────────────────────────────────────────────

def test_an_inferred_count_is_entered_and_changes_no_row(api):
    seed(api, "J1", _inlet(trust="OBSERVED", evidence='printed H "H = 4\'-6\\""', count=3))
    before = [[r[c] for c in _ROW_COLS] for r in _rows(api, "J1")]
    its = _items(api, "J1", COUNT_FAMILY)
    assert len(its) == 1
    c = next(x for x in its[0]["clearances"] if x["field"] == COUNT)
    assert (c["kind"], c["value"], c["integer"]) == ("enter", 3, True)
    assert _decide(api, "J1", 2.5, family=COUNT_FAMILY, field=COUNT).status_code == 422
    assert _decide(api, "J1", 3.0, family=COUNT_FAMILY, field=COUNT).status_code == 200
    assert _items(api, "J1", COUNT_FAMILY)[0]["outcome"]["inlet_count"] == 3
    assert [[r[c] for c in _ROW_COLS] for r in _rows(api, "J1")] == before


def test_a_printed_count_needs_no_decision(api):
    seed(api, "J1", _inlet(trust="OBSERVED", evidence='printed H "H = 4\'-6\\""', count=1, count_trust="OBSERVED"))
    assert _items(api, "J1", COUNT_FAMILY) == []


# ── review follow-ups ────────────────────────────────────────────────────────

def test_confirming_the_shown_height_re_runs_at_the_exact_stored_height(api, monkeypatch):
    from src import inlet_approval as ia
    seed(api, "J1", _inlet(h_ft=4.123456))
    seen = []
    real = ia.engine_rows
    monkeypatch.setattr(ia, "engine_rows", lambda s, h: seen.append(h) or real(s, h))
    shown = next(x for x in _items(api, "J1")[0]["clearances"] if x["field"] == HEIGHT)["value"]
    assert _decide(api, "J1", shown).status_code == 200
    assert seen and set(seen) == {4.123456}


def test_an_inlet_problem_never_breaks_the_job_approvals(api, monkeypatch):
    from src import inlet_approval as ia
    seed(api, "J1", _inlet())
    monkeypatch.setattr(ia, "inlet_items", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    its = _items(api, "J1")
    assert len(its) == 1 and its[0]["outcome"]["released"] is False
    assert any("could not be checked" in b for b in its[0]["outcome"]["blockers"])
    assert all(_held(r) for r in _rows(api, "J1"))
