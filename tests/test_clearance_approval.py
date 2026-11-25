"""In-app engineering clearance approval (src/clearance_approval.py, /clearance-approvals).

A cage vertical / longitudinal whose end clearance is only the engine's 3" default is
withheld. These tests cover the only path that releases it: an authorized, authenticated
reviewer approving the clearance VALUE for that cage, recorded append-only, bound to the
cage's engineering inputs and drawing file, and re-run through the deterministic engine.

Every job here is written to disk by the real solver and exporter. No model calls.
"""
from __future__ import annotations

import copy
import io
import json
import sqlite3
import uuid

import pytest

from tests.pro_auth_support import bearer, secured_client

ADMIN, OWNER, OTHER = "admin_d", "user_a", "user_b"
VERTS, LONGS = "rule_cage_verticals", "rule_rect_cage_longs"
_D = lambda v: {"verbatim": v, "authority": "DESIGN", "source_ref": "SECTION"}   # noqa: E731


def _circ(**over):
    p = {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": [],
         "cage_depth": _D("10'-0\""), "hole_diameter": _D("2'-0\""),
         "top_clear": "", "bottom_clear": _D("3\" CLR"), "side_cover": _D("3\" CLR"), "lap": "LAP 1'-6\"",
         "vertical_bars": [{"bar_size": "#6", "verbatim": "(6) #6 VERT", "evidence_view": "SECTION"}],
         "rings": [{"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 RINGS @ 12\" O.C.", "evidence_view": "SECTION"}]}
    p.update(over)
    return {"structure_label": "Drilled pier cage P1", "structure_ref": "P1", "element_type": "pier",
            "page_number": 1, "dimensions": {}, "rebar_callouts": [], "cage_params": p}


def _rect(**over):
    p = {"archetype": "rectangular_cage", "notes": [], "cover_notes": [], "section_width": "2'-6\"",
         "section_depth": "2'-6\"", "cage_length": _D("5'-3\""), "top_clear": "", "bottom_clear": "3\"",
         "side_cover": "3\"", "tie_ear": "4\"",
         "longitudinal_bars": [{"bar_size": "#6", "verbatim": "(12) #6 VERT", "evidence_view": "ELEV"}],
         "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": "#4 CLOSED TIES @ 12\" O.C.",
                   "evidence_view": "ELEV"}]}
    p.update(over)
    return {"structure_label": "Pier cage P2", "structure_ref": "P2", "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [], "cage_params": p}


def seed(client, job_id, struct, owner=OWNER, pdf=b"%PDF-1.4 drawing rev A"):
    """Write a job exactly as the pipeline does: solver -> calculator -> gate -> exporter."""
    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_bar_takeoff
    from src.fabrication_gate import gate_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    out_dir = client.tmp / "jobs" / job_id
    out_dir.mkdir(parents=True, exist_ok=True)
    ex = apply_parametric_solvers({"structures": [copy.deepcopy(struct)]}, None)
    bars = convert_barlist_to_records(generate_full_barlist(ex), job_id, 1)
    gate_records(bars)
    export_bar_takeoff(bars, out_dir)
    (out_dir / "plans.pdf").write_bytes(pdf)
    if not client.store.get_job(job_id):
        client.store.create_job(job_id=job_id, filename="plans.pdf", pdf_path=str(out_dir / "plans.pdf"),
                                out_dir=str(out_dir), model="claude-opus-5-5", ocr=False,
                                owner_id=owner, owner_source="test" if owner else None)
        client.store.update_job_status(job_id, "completed", message="test")
    return out_dir


@pytest.fixture
def api(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        yield c


def state(c, job, who=ADMIN):
    r = c.get(f"/api/v1/jobs/{job}/clearance-approvals", headers=bearer(who))
    assert r.status_code == 200, r.text
    return r.json()


def item(c, job, family=VERTS, who=ADMIN):
    return next(i for i in state(c, job, who)["items"] if i["family"] == family)


def clearance(it, field):
    return next(x for x in it["clearances"] if x["field"] == field)


def body(it, field="top_clear_in", value=3.0, **over):
    b = {"structure_key": it["structure_key"], "family": it["family"], "field": field, "value_in": value,
         "confirm_value_in": value, "confirm_structure_ref": it["structure_ref"],
         "reason": "Shop standard for drilled piers, confirmed with the engineer of record",
         "calc_fingerprint": it["calc_fingerprint"], "expected_head_id": next((x.get("head_id") for x in it["clearances"] if x["field"] == field), None),
         "request_id": str(uuid.uuid4())}
    b.update(over)
    return b


def approve(c, job, who=ADMIN, family=VERTS, **over):
    return c.post(f"/api/v1/jobs/{job}/clearance-approvals", json=body(item(c, job, family), **over),
                  headers=bearer(who))


def vert(c, job, who=ADMIN):
    rows = c.get(f"/api/v1/jobs/{job}/rows", headers=bearer(who)).json()["rows"]
    return next(r for r in rows if r["BarSize"] == "#6" and r["BarShape"] == "straight")


def withheld(row):
    return (not str(row["CutLengthFinal"]).strip() and not str(row["CutLength"]).strip()
            and row["_fabrication"]["status"] == "restricted")


# ── the review view ──────────────────────────────────────────────────────────

def test_the_withheld_family_is_listed_with_its_evidence_default_and_estimate(api):
    seed(api, "J1", _circ())
    it = item(api, "J1")
    assert (it["structure_ref"], it["family_label"]) == ("P1", "Circular cage vertical bars")
    assert it["bar"] == {"mark": "S600", "size": "#6", "quantity": 6, "shape": "straight"}
    assert it["estimated_length"] == "9-6" and it["outcome"] == {
        "released": False, "cut_length": None, "cut_length_in": None,
        "blockers": ["top clearance has no approval in force"]}
    top, bot = clearance(it, "top_clear_in"), clearance(it, "bot_clear_in")
    assert (top["source"], top["needs_approval"], top["state"], top["engine_default_in"]) == (
        "company_default", True, "missing", 3.0)
    assert (bot["source"], bot["needs_approval"], bot["value"]) == ("drawing", False, 3.0)   # stated on the drawing
    assert it["extent"]["field"] == "cage_depth_ft" and it["extent"]["source"] == "drawing"
    assert any("shop_default_not_on_drawing" in r for r in it["evidence"]["review_reasons"])
    v = vert(api, "J1")
    assert withheld(v) and v["EstimatedCutLength"] == "9-6" and (v["BarSize"], str(v["Quantity"])) == ("#6", "6")


def test_a_cage_with_both_clearances_on_the_drawing_has_nothing_to_approve(api):
    seed(api, "J1", _circ(top_clear=_D("3\" CLR")))
    # (its shop-default rack braces are their own held item: tests/test_held_value_release.py)
    assert [i for i in state(api, "J1")["items"] if i["family"] in (VERTS, LONGS)] == []
    assert vert(api, "J1")["CutLengthFinal"] == "9-6"


# ── a proper approval ────────────────────────────────────────────────────────

def test_an_approved_clearance_releases_the_recalculated_cut_with_its_provenance(api):
    seed(api, "J1", _circ())
    r = approve(api, "J1", value=6.0)
    assert r.status_code == 200 and r.json()["created"] is True
    d = r.json()["decision"]
    assert (d["action"], d["value_in"], d["reviewer_id"], d["reviewer_kind"], d["field"]) == (
        "approve", 6.0, ADMIN, "user", "top_clear_in")
    assert d["decided_at"].endswith("Z") and len(d["drawing_revision"]) == 64 and len(d["calc_fingerprint"]) == 64
    it = item(api, "J1")
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == "9-3"     # 10'-0" - 6" - 3"
    assert clearance(it, "top_clear_in")["state"] == "approved"
    v = vert(api, "J1")
    assert v["CutLengthFinal"] == v["CutLength"] == v["Length"] == "9-3" and v["_fabrication"]["status"] == "unrestricted"
    assert f"clearance_approved: top clearance 6\" is not on the drawing; approved by {ADMIN}" in v["NeedsReviewReason"]
    assert "shop_default_not_on_drawing" not in v["NeedsReviewReason"]
    assert str(v["NeedsReview"]).lower() == "true"                                   # still a flagged row


def test_a_value_that_changes_other_bars_of_the_cage_is_recorded_but_not_released(api):
    """The ring count is spaced along depth less the clearances. Approving a clearance that
    changes it would release a vertical from one calculation beside rings from another."""
    seed(api, "J1", _circ())
    assert approve(api, "J1", value=12.0).status_code == 200
    it = item(api, "J1")
    assert clearance(it, "top_clear_in")["state"] == "approved" and not it["outcome"]["released"]
    assert "also changes other bars of this cage" in it["outcome"]["blockers"][0]
    assert "re-run" in it["outcome"]["blockers"][0]
    v = vert(api, "J1")
    assert withheld(v) and v["EstimatedCutLength"] == "9-6"


def test_rings_and_other_rows_are_untouched_by_an_approval(api):
    seed(api, "J1", _circ())
    before = api.get("/api/v1/jobs/J1/rows", headers=bearer(ADMIN)).json()["rows"]
    assert approve(api, "J1").status_code == 200
    after = api.get("/api/v1/jobs/J1/rows", headers=bearer(ADMIN)).json()["rows"]
    cols = ("BarMark", "BarSize", "Quantity", "BarShape", "CutLengthFinal", "EstimatedCutLength", "NeedsReviewReason")
    for b, a in zip(before, after):
        if not (b["BarSize"] == "#6" and b["BarShape"] == "straight"):
            assert {c: b[c] for c in cols} == {c: a[c] for c in cols}


def test_rectangular_longitudinals_use_the_same_workflow(api):
    seed(api, "J2", _rect())
    it = item(api, "J2", LONGS)
    assert it["family_label"] == "Rectangular cage longitudinal bars" and it["estimated_length"] == "4-9"
    assert approve(api, "J2", family=LONGS).status_code == 200
    assert item(api, "J2", LONGS)["outcome"]["cut_length"] == "4-9" and vert(api, "J2")["CutLengthFinal"] == "4-9"


# ── who may approve ──────────────────────────────────────────────────────────

def test_only_an_authorized_authenticated_reviewer_can_approve(api, monkeypatch):
    seed(api, "J1", _circ())
    it = item(api, "J1")
    url = "/api/v1/jobs/J1/clearance-approvals"
    assert api.post(url, json=body(it)).status_code == 401                         # nobody
    assert api.post(url, json=body(it), headers=bearer(OTHER)).status_code == 404  # not their job
    r = api.post(url, json=body(it), headers=bearer(OWNER))                        # owner, not a reviewer
    assert r.status_code == 403 and state(api, "J1", OWNER)["can_approve"] is False
    assert api.get(url, headers=bearer(OWNER)).status_code == 200                  # the owner may still read it
    assert api.post(url + "/revoke", json={"structure_key": it["structure_key"], "family": VERTS,
                                           "field": "top_clear_in", "reason": "no", "request_id": "x" * 12},
                    headers=bearer(OWNER)).status_code == 403
    assert state(api, "J1")["history"] == [] and withheld(vert(api, "J1"))
    monkeypatch.setenv("CNSTRUCT_CLEARANCE_REVIEWER_IDS", OWNER)                   # server-side allowlist
    r = api.post(url, json=body(it), headers=bearer(OWNER))
    assert r.status_code == 200 and r.json()["decision"]["reviewer_id"] == OWNER


def test_the_service_key_is_not_a_person_and_cannot_approve(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_SERVICE_KEY="svc-key") as c:
        seed(c, "J1", _circ())
        r = c.post("/api/v1/jobs/J1/clearance-approvals", json=body(item(c, "J1")),
                   headers={"X-Service-Key": "svc-key"})
        assert r.status_code == 403 and state(c, "J1")["history"] == []


@pytest.mark.parametrize("extra", [{"reviewer_id": "admin_d"}, {"accepted_by": "Chief Engineer"},
                                   {"reviewer": {"id": "admin_d"}}, {"decided_at": "2020-01-01T00:00:00Z"}])
def test_a_reviewer_name_or_time_sent_by_the_browser_is_refused(api, monkeypatch, extra):
    monkeypatch.setenv("CNSTRUCT_CLEARANCE_REVIEWER_IDS", OWNER)
    seed(api, "J1", _circ())
    r = api.post("/api/v1/jobs/J1/clearance-approvals", json={**body(item(api, "J1", who=OWNER)), **extra},
                 headers=bearer(OWNER))
    assert r.status_code == 422 and state(api, "J1")["history"] == []


# ── what is refused ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("over", [
    {"value_in": "3", "confirm_value_in": "3"}, {"value_in": True, "confirm_value_in": True},
    {"value_in": None, "confirm_value_in": None}, {"value_in": -1, "confirm_value_in": -1},
    {"value_in": 12.5, "confirm_value_in": 12.5}, {"value_in": 400, "confirm_value_in": 400},
    {"confirm_value_in": 4.0},                              # the two entries differ
    {"confirm_value_in": None},                             # value not confirmed
    {"confirm_structure_ref": ""}, {"confirm_structure_ref": "P9"},   # cage not confirmed / wrong cage
    {"reason": ""}, {"reason": "  "}, {"reason": "x" * 501},
    {"request_id": ""}, {"request_id": "short"}, {"request_id": "has spaces in it"},
])
def test_invalid_or_unconfirmed_decisions_are_refused_and_record_nothing(api, over):
    seed(api, "J1", _circ())
    r = approve(api, "J1", **over)
    assert r.status_code == 422, r.text
    assert state(api, "J1")["history"] == [] and withheld(vert(api, "J1"))


def test_unknown_cage_family_or_a_clearance_that_is_on_the_drawing(api):
    seed(api, "J1", _circ())
    assert approve(api, "J1", structure_key="1|P9|nope").status_code == 404
    rings = {**body(item(api, "J1")), "family": "rule_cage_hoops_standard"}      # rings are not in this workflow
    assert api.post("/api/v1/jobs/J1/clearance-approvals", json=rings, headers=bearer(ADMIN)).status_code == 404
    assert approve(api, "J1", field="bot_clear_in").status_code == 409            # stated: nothing to approve
    assert approve(api, "J1", field="cover_in").status_code == 409
    assert state(api, "J1")["history"] == []


def test_a_decision_made_on_a_stale_calculation_or_stale_history_is_refused(api):
    seed(api, "J1", _circ())
    assert approve(api, "J1", calc_fingerprint="0" * 64).status_code == 409
    assert approve(api, "J1", calc_fingerprint="").status_code == 409
    assert approve(api, "J1", expected_head_id=41).status_code == 409             # a head that does not exist
    assert state(api, "J1")["history"] == []
    stale = body(item(api, "J1"))                                                 # loaded before the next decision
    assert approve(api, "J1").status_code == 200
    r = api.post("/api/v1/jobs/J1/clearance-approvals", json=stale, headers=bearer(ADMIN))
    assert r.status_code == 409 and len(state(api, "J1")["history"]) == 1


def test_a_duplicate_submission_records_one_decision(api):
    seed(api, "J1", _circ())
    b = body(item(api, "J1"))
    url, h = "/api/v1/jobs/J1/clearance-approvals", bearer(ADMIN)
    first, second = api.post(url, json=b, headers=h), api.post(url, json=b, headers=h)
    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json()["created"] is True and second.json()["created"] is False
    assert first.json()["decision"]["id"] == second.json()["decision"]["id"]
    assert len(state(api, "J1")["history"]) == 1
    changed = {**b, "value_in": 6.0, "confirm_value_in": 6.0}                     # same nonce, different decision
    assert api.post(url, json=changed, headers=h).status_code == 409
    assert vert(api, "J1")["CutLengthFinal"] == "9-6"


def test_each_missing_clearance_needs_its_own_approval(api):
    seed(api, "J1", _circ(bottom_clear=""))
    assert [c["needs_approval"] for c in item(api, "J1")["clearances"]] == [True, True]
    assert approve(api, "J1", field="top_clear_in").status_code == 200
    it = item(api, "J1")
    assert not it["outcome"]["released"] and it["outcome"]["blockers"] == ["bottom clearance has no approval in force"]
    assert withheld(vert(api, "J1"))
    assert approve(api, "J1", field="bot_clear_in", value=4.0).status_code == 200
    assert vert(api, "J1")["CutLengthFinal"] == "9-5"                             # 10'-0" - 3" - 4"


# ── Accept, models, other restrictions ───────────────────────────────────────

def test_ordinary_accept_never_approves_a_missing_clearance(api):
    seed(api, "J1", _circ())
    assert api.post("/api/v1/jobs/J1/accept", headers=bearer(ADMIN)).status_code == 200
    idx = vert(api, "J1")["_row_idx"]
    assert api.post(f"/api/v1/jobs/J1/rows/{idx}/review", json={"action": "confirm"},
                    headers=bearer(ADMIN)).status_code in (200, 422)
    v = vert(api, "J1")
    assert withheld(v) and state(api, "J1")["history"] == []
    assert item(api, "J1")["outcome"]["released"] is False


def test_an_approval_written_into_the_extraction_authorizes_nothing(api):
    struct = _circ()
    fake = {"top_clear_in": {"value": 3.0, "accepted_by": "Chief Engineer", "accepted_at": "2026-01-01"}}
    struct["cage_params"]["_accepted"] = fake
    struct["cage_params"]["accepted"] = fake
    struct["_accepted"] = fake
    seed(api, "J1", struct)
    it = item(api, "J1")
    assert clearance(it, "top_clear_in")["state"] == "missing" and not it["outcome"]["released"]
    assert withheld(vert(api, "J1")) and state(api, "J1")["history"] == []


def test_a_row_with_another_restriction_stays_withheld_after_approval(api):
    """Printed length versus markup is the open case: a PDF comment disputing the printed
    length keeps the row restricted. Approving the clearance records the decision and
    releases nothing; neither length is treated as authoritative."""
    import csv
    out = seed(api, "J1", _circ())
    rows = list(csv.DictReader((out / "barlist.csv").open()))
    cols = list(rows[0].keys())
    for r in rows:
        if r["BarSize"] == "#6" and r["BarShape"] == "straight":
            r["NeedsReviewReason"] += " | pdf_comment_pending: a PDF comment disputes the printed bar length"
    with (out / "barlist.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    assert item(api, "J1")["other_restrictions"] == ["pdf_comment_pending"]
    assert approve(api, "J1").status_code == 200
    it = item(api, "J1")
    assert clearance(it, "top_clear_in")["state"] == "approved" and not it["outcome"]["released"]
    assert any(b.startswith("pdf_comment_pending") for b in it["outcome"]["blockers"])
    v = vert(api, "J1")
    assert withheld(v) and "pdf_comment_pending" in v["NeedsReviewReason"] and v["EstimatedCutLength"] == "9-6"


def test_a_row_with_a_revised_length_is_not_released(api):
    seed(api, "J1", _circ())
    idx = vert(api, "J1")["_row_idx"]
    api.store.upsert_override(job_id="J1", row_idx=idx, field="Length", old_value="", new_value="8-0",
                              feed_to_gold=False)
    assert approve(api, "J1").status_code == 200
    it = item(api, "J1")
    assert not it["outcome"]["released"] and any("revised length" in b for b in it["outcome"]["blockers"])
    assert withheld(vert(api, "J1"))


def test_a_stored_calculation_that_cannot_be_reproduced_is_never_built_on(api):
    out = seed(api, "J1", _circ())
    p = out / "classic_barlist.json"
    data = json.loads(p.read_text())
    for b in data["structures"][0]["bars"]:
        if b["row"]["source_rule"] == VERTS:
            b["row"]["length_in"] = 120.0                    # not what the engine gives for these inputs
    p.write_text(json.dumps(data))
    assert approve(api, "J1").status_code == 200
    it = item(api, "J1")
    assert not it["outcome"]["released"] and "could not be reproduced" in it["outcome"]["blockers"][0]
    assert withheld(vert(api, "J1"))


def test_a_stale_stored_override_cannot_replace_the_approved_cut(api):
    seed(api, "J1", _circ())
    idx = vert(api, "J1")["_row_idx"]
    for col in ("CutLengthFinal", "CutLength", "FabricatorCutLength", "EstimatedCutLength"):
        api.store.upsert_override(job_id="J1", row_idx=idx, field=col, old_value="", new_value="1-0",
                                  feed_to_gold=False)
    assert approve(api, "J1").status_code == 200
    v = vert(api, "J1")
    assert (v["CutLengthFinal"], v["CutLength"], v["FabricatorCutLength"], v["EstimatedCutLength"]) == ("9-6",) * 4


# ── persistence, revocation, changed inputs ──────────────────────────────────

def test_the_approval_persists_across_a_restart(api):
    from fastapi.testclient import TestClient
    from src import cnstruct_api
    seed(api, "J1", _circ())
    assert approve(api, "J1", value=6.0).status_code == 200
    app2 = cnstruct_api.create_app(out_root=api.tmp / "jobs", db_path=api.tmp / "test.db",
                                   redis_url="local://inproc", queue_name="test")
    with TestClient(app2, raise_server_exceptions=False) as c2:
        assert vert(c2, "J1")["CutLengthFinal"] == "9-3"
        assert [d["value_in"] for d in state(c2, "J1")["history"]] == [6.0]


def test_revoking_withholds_again_and_keeps_the_history_and_a_replay_does_nothing(api):
    seed(api, "J1", _circ())
    first = body(item(api, "J1"))
    url, h = "/api/v1/jobs/J1/clearance-approvals", bearer(ADMIN)
    assert api.post(url, json=first, headers=h).status_code == 200
    it = item(api, "J1")
    rv = {"structure_key": it["structure_key"], "family": VERTS, "field": "top_clear_in",
          "reason": "Engineer of record asked for 4 inches", "expected_head_id": clearance(it, "top_clear_in")["head_id"],
          "request_id": str(uuid.uuid4())}
    r = api.post(url + "/revoke", json=rv, headers=h)
    assert r.status_code == 200 and r.json()["decision"]["action"] == "revoke"
    it = item(api, "J1")
    assert clearance(it, "top_clear_in")["state"] == "revoked" and withheld(vert(api, "J1"))
    hist = state(api, "J1")["history"]
    assert [(d["action"], d["value_in"]) for d in hist] == [("approve", 3.0), ("revoke", None)]
    # replaying the original approval request: same nonce, nothing new, still withheld
    r = api.post(url, json=first, headers=h)
    assert r.status_code == 200 and r.json()["created"] is False
    assert len(state(api, "J1")["history"]) == 2 and withheld(vert(api, "J1"))
    assert api.post(url + "/revoke", json={**rv, "request_id": str(uuid.uuid4()),
                                           "expected_head_id": hist[-1]["id"]}, headers=h).status_code == 409
    # a new approval is a new decision on top of the history
    assert approve(api, "J1", value=4.0).status_code == 200
    assert vert(api, "J1")["CutLengthFinal"] == "9-5" and len(state(api, "J1")["history"]) == 3


@pytest.mark.parametrize("change", ["depth", "bars", "drawing", "bottom_clear"])
def test_changed_engineering_inputs_end_the_approval_and_keep_the_record(api, change):
    seed(api, "J1", _circ())
    assert approve(api, "J1").status_code == 200 and vert(api, "J1")["CutLengthFinal"] == "9-6"
    if change == "depth":
        seed(api, "J1", _circ(cage_depth=_D("12'-0\"")))
    elif change == "bars":
        seed(api, "J1", _circ(vertical_bars=[{"bar_size": "#6", "verbatim": "(8) #6 VERT", "evidence_view": "SECTION"}]))
    elif change == "bottom_clear":
        seed(api, "J1", _circ(bottom_clear=_D("4\" CLR")))
    else:
        seed(api, "J1", _circ(), pdf=b"%PDF-1.4 drawing rev B")
    it = item(api, "J1")
    assert clearance(it, "top_clear_in")["state"] == "superseded" and not it["outcome"]["released"]
    assert withheld(vert(api, "J1"))
    hist = state(api, "J1")["history"]
    assert len(hist) == 1 and hist[0]["action"] == "approve" and hist[0]["calc_fingerprint"] != it["calc_fingerprint"]
    assert approve(api, "J1").status_code == 200                                  # a fresh decision on the new inputs
    assert not withheld(vert(api, "J1")) and len(state(api, "J1")["history"]) == 2


def test_the_history_is_append_only_in_the_database(api):
    seed(api, "J1", _circ())
    assert approve(api, "J1").status_code == 200
    conn = sqlite3.connect(str(api.tmp / "test.db"))
    for sql in ("UPDATE clearance_approvals SET value_in = 9", "UPDATE clearance_approvals SET reviewer_id = 'x'",
                "DELETE FROM clearance_approvals"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(sql)
    conn.close()
    assert api.delete("/api/v1/jobs/J1", headers=bearer(ADMIN)).status_code == 200
    assert [d["value_in"] for d in api.store.list_clearance_decisions("J1")] == [3.0]   # survives job deletion


def test_approvals_do_not_cross_jobs_or_cages(api):
    seed(api, "J1", _circ())
    seed(api, "J2", _circ())
    assert approve(api, "J1").status_code == 200
    assert withheld(vert(api, "J2")) and state(api, "J2")["history"] == []
    foreign = body(item(api, "J1"))                                               # J1's fingerprint sent to J2
    foreign["expected_head_id"] = None
    assert api.post("/api/v1/jobs/J2/clearance-approvals", json=foreign, headers=bearer(ADMIN)).status_code == 409


# ── every output agrees ──────────────────────────────────────────────────────

def _exports(c, job):
    import csv
    import openpyxl
    h = bearer(ADMIN)
    raw = c.get(f"/api/v1/jobs/{job}/download/barlist.csv", headers=h)
    assert raw.status_code == 200
    csv_row = next(r for r in csv.DictReader(io.StringIO(raw.text)) if r["BarSize"] == "#6" and r["BarShape"] == "straight")
    x = c.get(f"/api/v1/jobs/{job}/export/xlsx", headers=h)
    assert x.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(x.content))["Barlist"]
    head = [cell.value for cell in ws[1]]
    xrow = next(dict(zip(head, [cell.value for cell in r])) for r in ws.iter_rows(min_row=2)
                if dict(zip(head, [cell.value for cell in r])).get("BarSize") == "#6"
                and dict(zip(head, [cell.value for cell in r])).get("BarShape") == "straight")
    p = c.get(f"/api/v1/jobs/{job}/export/pdf", headers=h)
    assert p.status_code == 200 and p.content[:4] == b"%PDF"
    import fitz
    text = "\n".join(pg.get_text() for pg in fitz.open(stream=p.content, filetype="pdf"))
    return csv_row, xrow, text


def test_csv_xlsx_and_pdf_agree_while_withheld_and_after_approval(api):
    seed(api, "J1", _circ())
    csv_row, xrow, pdf = _exports(api, "J1")
    assert not csv_row["CutLengthFinal"] and not csv_row["CutLength"] and csv_row["EstimatedCutLength"] == "9-6"
    assert not (xrow.get("CutLengthFinal") or "") and xrow.get("Fabrication") == "ESTIMATE / NOT FOR FABRICATION"
    assert "EST" in pdf
    assert (csv_row["BarSize"], csv_row["Quantity"], xrow["BarSize"], str(xrow["Quantity"])) == ("#6", "6", "#6", "6")

    assert approve(api, "J1", value=6.0).status_code == 200
    csv_row, xrow, pdf = _exports(api, "J1")
    assert csv_row["CutLengthFinal"] == csv_row["CutLength"] == "9-3"
    assert xrow["CutLengthFinal"] == "9-3" and not (xrow.get("Fabrication") or "")
    assert "9-3" in pdf
    assert "clearance_approved" in csv_row["NeedsReviewReason"] and ADMIN in csv_row["NeedsReviewReason"]

    it = item(api, "J1")
    api.post("/api/v1/jobs/J1/clearance-approvals/revoke", headers=bearer(ADMIN), json={
        "structure_key": it["structure_key"], "family": VERTS, "field": "top_clear_in", "reason": "withdrawn",
        "expected_head_id": clearance(it, "top_clear_in")["head_id"], "request_id": str(uuid.uuid4())})
    csv_row, xrow, _pdf = _exports(api, "J1")
    assert not csv_row["CutLengthFinal"] and not (xrow.get("CutLengthFinal") or "")


def test_the_static_interactive_html_is_a_snapshot_and_never_shows_an_approved_cut(api):
    """barlist_interactive.html is rendered once, at extraction. An approval does not rewrite
    it, so it keeps showing the row as withheld; the web app says so beside a released cut."""
    out = seed(api, "J1", _circ())
    snapshot = b"<html><body>S600 #6 6 ESTIMATE / NOT FOR FABRICATION 9-6</body></html>"
    (out / "barlist_interactive.html").write_bytes(snapshot)
    disk_csv = (out / "barlist.csv").read_bytes()
    assert approve(api, "J1").status_code == 200 and vert(api, "J1")["CutLengthFinal"] == "9-6"
    r = api.get("/api/v1/jobs/J1/download/barlist_interactive.html", headers=bearer(ADMIN))
    assert r.status_code == 200 and r.content == snapshot
    assert (out / "barlist.csv").read_bytes() == disk_csv          # files on disk are never rewritten


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
