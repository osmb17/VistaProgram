"""Releasing a held circular-cage spiral or rack brace (src/clearance_approval.py, same workflow
as the end-clearance approval).

Owner, 2026-11-25:
  * spiral: show the drawing's finishing turns and Vista's standard; an authorized reviewer picks
    one; the cut is recalculated with it; hook tails stay their own parameter;
  * braces: show the proposed 2'-0" legs; confirm or enter a corrected leg; recalculate; keep the
    original value and source;
  * one approval never skips another open hold; withdrawal restores the hold; a changed drawing or
    calculation ends the approval.

The job is the recorded G06-family read (tests/fixtures/g06_arrellanes), written to disk by the real
solver, calculator, gate and exporter. No model calls.
"""
from __future__ import annotations

import csv
import io
import json
import math
import uuid
from pathlib import Path

import pytest

from src.derived_recalc import _format_inches_with_step
from tests.pro_auth_support import bearer, secured_client
from tests.test_clearance_approval import ADMIN, OTHER, OWNER, seed, state

FIX = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"
SPIRAL, BRACES = "rule_cage_hoops_standard", "rule_cage_rack_braces"
URL = "/api/v1/jobs/{}/clearance-approvals"


def g06():
    return json.loads(FIX.read_text())


@pytest.fixture
def api(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        yield c


def item(c, job, family, who=ADMIN):
    return next(i for i in state(c, job, who)["items"] if i["family"] == family)


def field(it, name):
    return next(x for x in it["clearances"] if x["field"] == name)


def decide(c, job, family, name, value, who=ADMIN, **over):
    it = item(c, job, family)
    b = {"structure_key": it["structure_key"], "family": family, "field": name, "value_in": value,
         "confirm_value_in": value, "confirm_structure_ref": it["structure_ref"],
         "reason": "Estimator decision for this job", "calc_fingerprint": it["calc_fingerprint"],
         "expected_head_id": field(it, name).get("head_id"), "request_id": str(uuid.uuid4())}
    b.update(over)
    return c.post(URL.format(job), json=b, headers=bearer(who))


def withdraw(c, job, family, name, who=ADMIN):
    it = item(c, job, family)
    return c.post(URL.format(job) + "/revoke", headers=bearer(who), json={
        "structure_key": it["structure_key"], "family": family, "field": name, "reason": "Withdrawn for re-check",
        "expected_head_id": field(it, name)["head_id"], "request_id": str(uuid.uuid4())})


def rows(c, job, who=ADMIN):
    return c.get(f"/api/v1/jobs/{job}/rows", headers=bearer(who)).json()["rows"]


def row(c, job, shape):
    return next(r for r in rows(c, job) if r["BarShape"] == shape)


def held(r):
    return (not str(r["CutLengthFinal"]).strip() and not str(r["CutLength"]).strip()
            and r["_fabrication"]["status"] == "restricted")


def spiral_cut(each_end, height_in=115.0, pitch_in=3.0, od_in=24.0, tail_in=4.5):
    """Classic engine spiral: ceil(active + 2 x finishing) turns x pi x OD, plus two hook tails."""
    turns = math.ceil(height_in / pitch_in + 2 * each_end)
    return _format_inches_with_step(turns * math.pi * od_in + 2 * tail_in, step_in=0.25), turns


# ── what Dane sees ───────────────────────────────────────────────────────────

def test_the_held_spiral_shows_the_drawing_value_and_vistas_standard(api):
    seed(api, "J1", g06())
    it = item(api, "J1", SPIRAL)
    assert it["family_label"] == "Circular cage spiral" and it["bar"]["mark"] == "400"
    assert it["estimated_length"] == "270-11" and it["extent"] is None
    t = field(it, "spiral_end_turns")
    assert (t["kind"], t["needs_approval"], t["state"], t["unit"]) == ("choose", True, "missing", "turns")
    assert [(o["value"], o["source"]) for o in t["options"]] == [(1.5, "drawing"), (2.0, "shop_convention")]
    assert t["options"][1]["rule_id"] == "VISTA-SPIRAL-TURNS-001"
    assert "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" in (it["evidence"]["text"] or "") or any(
        "1.5" in r for r in it["evidence"]["review_reasons"])
    assert it["outcome"]["blockers"] == ["finishing turns each end has no approval in force"]
    assert held(row(api, "J1", "spiral"))


def test_the_held_braces_show_the_proposed_leg_and_count(api):
    seed(api, "J1", g06())
    it = item(api, "J1", BRACES)
    leg, count = field(it, "brace_leg_in"), field(it, "brace_count")
    assert (leg["kind"], leg["value"], leg["unit"], leg["value_origin"]) == ("enter", 24.0, "in", "spiral_estimate")
    assert (count["kind"], count["value"], [o["value"] for o in count["options"]]) == ("confirm", 2.0, [2.0])
    assert it["bar"] == {"mark": "401", "size": "#4", "quantity": 2, "shape": "u_bar"}
    assert held(row(api, "J1", "u_bar"))


def test_the_verticals_that_are_already_ready_are_not_listed(api):
    seed(api, "J1", g06())
    assert {i["family"] for i in state(api, "J1")["items"]} == {SPIRAL, BRACES}
    assert row(api, "J1", "straight")["CutLengthFinal"] == "9-7"


# ── spiral ───────────────────────────────────────────────────────────────────

def test_picking_vistas_standard_releases_the_spiral_with_its_hook_tails(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    it = item(api, "J1", SPIRAL)
    cut, turns = spiral_cut(2.0)
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == cut == "270-11" and turns == 43
    r = row(api, "J1", "spiral")
    assert r["CutLengthFinal"] == r["CutLength"] == r["Length"] == cut and r["_fabrication"]["status"] == "unrestricted"
    assert "unverified_dimension" not in r["NeedsReviewReason"]
    assert f"value_approved: finishing turns each end 2 (Vista standard VISTA-SPIRAL-TURNS-001; the drawing " \
           f"prints 1.5); approved by {ADMIN}" in r["NeedsReviewReason"]
    assert "VISTA-SPIRAL-HOOK-001" in r["NeedsReviewReason"]          # hook tails stay their own part


def test_picking_the_drawing_value_recalculates_the_spiral(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 1.5).status_code == 200
    cut, turns = spiral_cut(1.5)
    assert turns == 42 and cut != "270-11"
    it = item(api, "J1", SPIRAL)
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == cut
    r = row(api, "J1", "spiral")
    assert r["CutLengthFinal"] == r["Length"] == cut and "42 turns" in r["Description"]
    assert "finishing turns each end 1.5 (the drawing)" in r["NeedsReviewReason"]
    assert "spiral finish recalculated: 42 turns" in r["NeedsReviewReason"]
    assert "awaiting an authorized reviewer" not in r["NeedsReviewReason"]


@pytest.mark.parametrize("value", [1.75, 3, 0, "2", True, None])
def test_a_spiral_value_that_is_not_one_of_the_two_choices_is_refused(api, value):
    seed(api, "J1", g06())
    r = decide(api, "J1", SPIRAL, "spiral_end_turns", value)
    assert r.status_code == 422, r.text
    assert state(api, "J1")["history"] == [] and held(row(api, "J1", "spiral"))


# ── braces ───────────────────────────────────────────────────────────────────

def test_a_brace_leg_alone_does_not_release_while_the_count_is_still_open(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, "brace_leg_in", 24.0).status_code == 200
    it = item(api, "J1", BRACES)
    assert field(it, "brace_leg_in")["state"] == "approved" and not it["outcome"]["released"]
    assert it["outcome"]["blockers"] == ["brace count has no approval in force"]
    assert held(row(api, "J1", "u_bar"))


def test_confirming_leg_and_count_releases_the_braces(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, "brace_leg_in", 24.0).status_code == 200
    assert decide(api, "J1", BRACES, "brace_count", 2.0).status_code == 200
    it = item(api, "J1", BRACES)
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == "5-11"
    r = row(api, "J1", "u_bar")
    assert r["CutLengthFinal"] == r["Length"] == "5-11" and (r["DimA"], r["DimG"]) == ("2-0", "2-0")
    assert str(r["Quantity"]) == "2" and r["_fabrication"]["status"] == "unrestricted"
    assert "shop_default_not_on_drawing" not in r["NeedsReviewReason"]
    assert "value_approved: brace leg 24\" (was 24\", spiral_estimate)" in r["NeedsReviewReason"]


def test_a_corrected_brace_leg_recalculates_the_cut_and_keeps_the_original(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, "brace_leg_in", 18.0).status_code == 200
    assert decide(api, "J1", BRACES, "brace_count", 2.0).status_code == 200
    it = item(api, "J1", BRACES)
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == "4-11"     # 18 + 23 + 18
    r = row(api, "J1", "u_bar")
    assert (r["CutLengthFinal"], r["DimA"], r["DimB"], r["DimG"]) == ("4-11", "1-6", "1-11", "1-6")
    assert "brace leg 18\" (was 24\", spiral_estimate)" in r["NeedsReviewReason"]
    assert field(it, "brace_leg_in")["value"] == 24.0                              # the stored original


@pytest.mark.parametrize("name,value", [("brace_count", 3), ("brace_count", 1), ("brace_leg_in", 4),
                                        ("brace_leg_in", 60), ("brace_leg_in", "24")])
def test_out_of_range_or_changed_brace_values_are_refused(api, name, value):
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, name, value).status_code == 422
    assert state(api, "J1")["history"] == []


# ── who, withdrawal, staleness, other holds, exports ─────────────────────────

def test_only_an_authorized_reviewer_can_release(api, monkeypatch):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0, who=OWNER).status_code == 403
    it = item(api, "J1", SPIRAL)
    b = {"structure_key": it["structure_key"], "family": SPIRAL, "field": "spiral_end_turns", "value_in": 2.0,
         "confirm_value_in": 2.0, "confirm_structure_ref": it["structure_ref"], "reason": "x" * 10,
         "calc_fingerprint": it["calc_fingerprint"], "request_id": str(uuid.uuid4())}
    assert api.post(URL.format("J1"), json=b).status_code == 401
    assert api.post(URL.format("J1"), json=b, headers=bearer(OTHER)).status_code == 404
    assert api.post(URL.format("J1"), json={**b, "reviewer_id": ADMIN}, headers=bearer(ADMIN)).status_code == 422
    assert state(api, "J1")["history"] == [] and held(row(api, "J1", "spiral"))
    monkeypatch.setenv("CNSTRUCT_CLEARANCE_REVIEWER_IDS", OWNER)
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0, who=OWNER).status_code == 200


def test_withdrawal_restores_the_hold_and_keeps_the_history(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    assert not held(row(api, "J1", "spiral"))
    assert withdraw(api, "J1", SPIRAL, "spiral_end_turns").status_code == 200
    r = row(api, "J1", "spiral")
    assert held(r) and r["EstimatedCutLength"] == "270-11" and "unverified_dimension" in r["NeedsReviewReason"]
    assert field(item(api, "J1", SPIRAL), "spiral_end_turns")["state"] == "revoked"
    assert [(d["action"], d["field"]) for d in state(api, "J1")["history"]] == [
        ("approve", "spiral_end_turns"), ("revoke", "spiral_end_turns")]


def test_a_stale_screen_or_a_changed_drawing_cannot_release(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0, calc_fingerprint="0" * 64).status_code == 409
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    seed(api, "J1", g06(), pdf=b"%PDF-1.4 drawing rev B")                       # new drawing file
    it = item(api, "J1", SPIRAL)
    assert field(it, "spiral_end_turns")["state"] == "superseded" and not it["outcome"]["released"]
    assert held(row(api, "J1", "spiral")) and len(state(api, "J1")["history"]) == 1


def test_a_changed_extraction_ends_the_approval(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, "brace_leg_in", 24.0).status_code == 200
    s = g06()
    s["cage_params"]["vertical_bars"][0]["verbatim"] = s["cage_params"]["vertical_bars"][0]["verbatim"].replace("18", "16")
    seed(api, "J1", s)
    if any(i["family"] == BRACES for i in state(api, "J1")["items"]):
        assert field(item(api, "J1", BRACES), "brace_leg_in")["state"] in ("superseded", "missing")
    assert held(row(api, "J1", "u_bar"))


def test_another_restriction_on_the_spiral_stays_after_the_pick(api):
    out = seed(api, "J1", g06())
    with (out / "barlist.csv").open() as f:
        data = list(csv.DictReader(f))
    cols = list(data[0].keys())
    for r in data:
        if r["BarShape"] == "spiral":
            r["NeedsReviewReason"] += " | pdf_comment_pending: a PDF comment disputes the spiral pitch"
    with (out / "barlist.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(data)
    assert item(api, "J1", SPIRAL)["other_restrictions"] == ["pdf_comment_pending"]
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    it = item(api, "J1", SPIRAL)
    assert not it["outcome"]["released"] and any(b.startswith("pdf_comment_pending") for b in it["outcome"]["blockers"])
    assert held(row(api, "J1", "spiral"))


def test_one_release_leaves_the_other_held_rows_alone(api):
    seed(api, "J1", g06())
    before = {r["BarShape"]: r for r in rows(api, "J1")}
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    after = {r["BarShape"]: r for r in rows(api, "J1")}
    for shape in ("straight", "u_bar"):
        for c in ("CutLengthFinal", "EstimatedCutLength", "NeedsReviewReason", "Quantity", "DimA"):
            assert before[shape][c] == after[shape][c]


def test_exports_follow_the_release_and_the_withdrawal(api):
    seed(api, "J1", g06())

    def spiral_csv():
        raw = api.get("/api/v1/jobs/J1/download/barlist.csv", headers=bearer(ADMIN))
        return next(r for r in csv.DictReader(io.StringIO(raw.text)) if r["BarShape"] == "spiral")

    assert not spiral_csv()["CutLengthFinal"]
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    assert spiral_csv()["CutLengthFinal"] == "270-11"
    import fitz
    import openpyxl
    p = api.get("/api/v1/jobs/J1/export/pdf", headers=bearer(ADMIN))
    assert p.status_code == 200 and "270-11" in "\n".join(pg.get_text() for pg in fitz.open(stream=p.content, filetype="pdf"))
    x = api.get("/api/v1/jobs/J1/export/xlsx", headers=bearer(ADMIN))
    ws = openpyxl.load_workbook(io.BytesIO(x.content))["Barlist"]
    head = [cell.value for cell in ws[1]]
    xrow = next(d for d in (dict(zip(head, [c.value for c in r])) for r in ws.iter_rows(min_row=2))
                if d.get("BarShape") == "spiral")
    assert xrow["CutLengthFinal"] == "270-11" and not (xrow.get("Fabrication") or "")
    assert withdraw(api, "J1", SPIRAL, "spiral_end_turns").status_code == 200
    assert not spiral_csv()["CutLengthFinal"]


def test_a_recorded_value_outside_the_allowed_range_never_runs(api):
    """Defence in depth: even a decision written straight into the table is re-checked."""
    import sqlite3
    seed(api, "J1", g06())
    assert decide(api, "J1", BRACES, "brace_count", 2.0).status_code == 200
    it = item(api, "J1", BRACES)
    with sqlite3.connect(api.store.db_path) as conn:
        conn.execute(
            "INSERT INTO clearance_approvals (job_id, structure_key, family, field, action, value_in, reason, "
            "reviewer_id, reviewer_kind, decided_at, calc_fingerprint, drawing_revision, request_id) "
            "VALUES ('J1', ?, ?, 'brace_leg_in', 'approve', 400.0, 'direct', ?, 'user', 't', ?, ?, 'direct-write-1')",
            (it["structure_key"], BRACES, ADMIN, it["calc_fingerprint"], it["drawing_revision"]))
    it = item(api, "J1", BRACES)
    assert not it["outcome"]["released"] and any("not allowed" in b for b in it["outcome"]["blockers"])
    assert held(row(api, "J1", "u_bar"))
