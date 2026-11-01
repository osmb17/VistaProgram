"""A drawn concrete structure with no reinforcement on the drawing becomes one
explicit review item -- never bars, never borrowed from a neighbour.

Case: the AT&T generator pad (G10, page 2) is a plan outline only -- 4'-0" x
8'-6", no rebar note, no thickness, no section. Vision correctly reported no
callouts; the pad then reached structures.csv / review_queue.csv but nothing the
PRO app reads, so it vanished from the job.
"""
from __future__ import annotations

import json

from src.engine_review import reconcile_withheld_cages
from src.parametric_dispatcher import (
    REINFORCEMENT_NOT_SHOWN,
    apply_parametric_solvers,
    review_reinforcement_not_shown,
)
from tests.pro_auth_support import bearer, make_job, secured_client

# As Vision returned it for G10 page 2 (bar takeoff), verbatim fields.
GENERATOR_PAD = {
    "structure_ref": "Generator pad plan (no detail reference visible)",
    "structure_label": "New concrete pad for new AT&T 30 kW AC Generac generator with 190 gal diesel tank",
    "element_type": "equipment_pad", "plan_view_ref": None, "governing_detail_ref": None,
    "section_ref": None, "source_details": None,
    "dimensions": {"length": "8-6", "width": "4-0", "thickness": None, "footing_extension": None},
    "rebar_callouts": [],
}


def test_generator_pad_becomes_one_review_item_with_no_rows():
    item = review_reinforcement_not_shown(dict(GENERATOR_PAD))
    assert item["status"] == REINFORCEMENT_NOT_SHOWN
    assert item["fabrication_rows"] == 0 and item["approval_ready"] is False
    assert item["withholds_bars"] is False
    assert "no reinforcement is shown" in item["reason"] and "length 8-6, width 4-0" in item["reason"]
    assert "no thickness" in item["reason"]
    assert item["withheld_callouts"] == []


def test_dispatcher_attaches_it_and_generates_nothing():
    out = apply_parametric_solvers({"structures": [dict(GENERATOR_PAD)]}, None)["structures"][0]
    assert out["engine_refusal"]["status"] == REINFORCEMENT_NOT_SHOWN
    assert out.get("rebar_callouts") == [] and not out.get("parametric_plan")


def test_not_raised_when_reinforcement_or_its_source_is_known():
    base = dict(GENERATOR_PAD)
    with_callout = dict(base, rebar_callouts=[{"bar_size": "#4", "spacing": "12in"}])
    with_detail = dict(base, governing_detail_ref="3/S2")        # cross-page resolver's job
    with_section = dict(base, section_ref="A-A")
    solved = dict(base, parametric_plan="VISTA_EQUIPMENT_PAD")
    already = dict(base, engine_refusal={"status": "STANDARD_PLAN_UNSUPPORTED"})
    for s in (with_callout, with_detail, with_section, solved, already):
        assert review_reinforcement_not_shown(s) is None


def test_not_raised_for_non_structures_or_undimensioned_items():
    assert review_reinforcement_not_shown(dict(GENERATOR_PAD, dimensions={})) is None
    assert review_reinforcement_not_shown(dict(GENERATOR_PAD, element_type="equipment",
                                               structure_label="Generac generator GEN-1")) is None
    assert review_reinforcement_not_shown(dict(GENERATOR_PAD, element_type="title_block",
                                               structure_label="Sheet title")) is None


def test_never_withholds_a_neighbours_bars():
    """Same page, names that contain each other: the absence item owns no bars."""
    item = dict(review_reinforcement_not_shown(dict(GENERATOR_PAD, structure_label="NEW CONCRETE PAD")),
                page_number=1)
    neighbour = {"page_number": 1, "structure_ref": "P-A", "structure_label": "NEW CONCRETE PAD A",
                 "bar_mark": "400"}
    kept, items = reconcile_withheld_cages([neighbour], [item])
    assert kept == [neighbour] and not items[0].get("cross_pass_rows")


def test_a_withheld_cage_still_withholds_its_bars():
    """Guard: the existing cage behaviour is unchanged."""
    cage = {"page_number": 1, "structure_ref": "P-A", "structure_label": "NEW CONCRETE PAD A",
            "status": "ENGINE_REFUSED", "plan_code": "CAGE_DRILLED_PIER", "reason": "x"}
    bar = {"page_number": 1, "structure_ref": "P-A", "structure_label": "NEW CONCRETE PAD A", "bar_mark": "400"}
    kept, items = reconcile_withheld_cages([bar], [cage])
    assert kept == [] and len(items[0]["cross_pass_rows"]) == 1


def test_api_engine_review_serves_the_item(monkeypatch, tmp_path):
    from src.export import export_engine_review
    item = dict(review_reinforcement_not_shown(dict(GENERATOR_PAD)), job_id="CN_G10_job", page_number=2)
    with secured_client(monkeypatch, tmp_path) as c:
        out = make_job(c, "CN_G10_job", "user_a", status="completed")
        export_engine_review([item], out)
        r = c.get("/api/v1/jobs/CN_G10_job/engine-review", headers=bearer("user_a"))
        assert r.status_code == 200, r.text
        (served,) = r.json()["engine_review"]
        assert served["status"] == REINFORCEMENT_NOT_SHOWN and served["page_number"] == 2
        assert served["fabrication_rows"] == 0 and served["approval_ready"] is False
        assert c.get("/api/v1/jobs/CN_G10_job/engine-review", headers=bearer("user_b")).status_code == 404
        csv_text = (out / "engine_review.csv").read_text(encoding="utf-8")
        assert REINFORCEMENT_NOT_SHOWN in csv_text and "ReviewRequired" in csv_text
