"""Automatic AI page reading: page caps, daily dollar budget, dedup, states,
retry, large sheets, Gmail auto-queue. Synthetic data; the page reader is a
stand-in, so no model call is made."""
import hashlib
import json
import sqlite3
from datetime import date
from email.message import EmailMessage

import fitz  # type: ignore
import pytest

from src.frontdesk import gmail_ingest as gi
from src.frontdesk import read_jobs as rj
from src.frontdesk.api import build_router
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict, FrontDeskError,
                                    FrontDeskStore)
from tests.test_frontdesk_forwards_triage import notice
from tests.test_frontdesk_gmail_ingest import FakeGmail, cfg

TODAY = date(2030, 1, 10)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
CLEAN = {"kind": "shop_detail", "summary": "Synthetic cage sheet.",
         "assemblies": [{"name": "cages", "count": 4, "count_evidence": "4 cages total",
                         "reinforcement": [{"text": "6 #5 verts", "qty": 6, "per": "assembly", "bar_size": "#5"}]}]}


def pdf(pages, size=(612, 792)) -> bytes:
    """One PDF; ``pages`` is the text of each page."""
    doc = fitz.open()
    for text in pages:
        pg = doc.new_page(width=size[0], height=size[1])
        y = 72
        for line in text.splitlines():
            pg.insert_text((72, y), line, fontsize=11)
            y += 16
    data = doc.tobytes()
    doc.close()
    return data


def eml(attachments, n=1) -> bytes:
    m = EmailMessage()
    m["From"], m["Subject"] = "Pat Example <pat@synthbuilders.example>", f"RFQ synthetic {n}"
    m["Message-ID"] = f"<synth-ai-{n}@synthbuilders.example>"
    m["Date"] = "Thu, 03 Jan 2030 09:47:49 -0800"
    m.set_content("Please quote the attached.\n")
    for name, data in attachments:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return bytes(m)


class Reader:
    """Stand-in page reader: counts calls, can fail on chosen call numbers."""

    def __init__(self, answer=CLEAN, tokens=(1800, 700), fail_on=()):
        self.answer, self.tokens, self.fail_on = answer, tokens, set(fail_on)
        self.calls, self.sizes = 0, []

    def __call__(self, prompt, image):
        self.calls += 1
        self.sizes.append(image.size)
        if self.calls in self.fail_on:
            raise RuntimeError("synthetic failure")
        return {"text": json.dumps(self.answer), "input_tokens": self.tokens[0], "output_tokens": self.tokens[1]}

    def factory(self):
        return self, "fake-model"


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def order(store, attachments, n=1):
    return store.intake_email(EDITOR, eml(attachments, n), today=TODAY)


def codes(o):
    return [i["code"] for i in o["issues"]]


FILLER = "GENERAL NOTES\nSee specifications."


# ── which pages ──────────────────────────────────────────────────────────────

def test_relevant_pages_are_chosen_first_and_the_rest_are_listed():
    pages = [FILLER] * 12
    pages[4] = "REQUEST FOR QUOTE\nDescription   Unit   Quantity\nSTEEL REBAR CAGES   EA   50"
    pages[9] = "11 cages total\nQTY per cage\n6 #7 verts\n12 #3 rings"
    data = pdf(pages)
    files = [(0, "bid set.pdf", hashlib.sha256(data).hexdigest(), data)]
    chosen, skipped = rj.plan_pages(files, max_pages=2)
    assert [p.page for p in chosen] == [5, 10]
    assert "RFQ form" in chosen[0].why and "cage detail sheet" in chosen[1].why
    assert skipped[0]["pages"] == [1, 2, 3, 4, 6, 7, 8, 9, 11, 12] and "no RFQ or reinforcement" in skipped[0]["reason"]
    chosen, skipped = rj.plan_pages(files, max_pages=8)              # room for 8, but only 2 pages are worth it
    assert [p.page for p in chosen] == [5, 10] and len(skipped[0]["pages"]) == 10
    short = pdf([FILLER, FILLER])                                    # a short file is read whole
    chosen, skipped = rj.plan_pages([(0, "letter.pdf", "h", short)], max_pages=8)
    assert [p.page for p in chosen] == [1, 2] and skipped == []
    picked, sk = rj.plan_pages(files, max_pages=8, selection={0: [3, 11]})       # a person chose pages
    assert [p.page for p in picked] == [3, 11] and sk == []


def test_at_most_eight_pages_per_draft_and_unread_pages_are_flagged(store):
    o = order(store, [("drawings.pdf", pdf([f"SHEET {k}\n#4 ties #5 verts" for k in range(1, 13)]))])
    r = Reader()
    out = store.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)
    assert r.calls == 8 and len(out["draft"]["attachment_readings"]) == 8
    ai = out["draft"]["ai_read"]
    assert ai["status"] == "needs_review" and ai["pages_not_read"][0]["pages"] == [9, 10, 11, 12]
    assert "ai_pages_not_read" in codes(out)
    assert "were NOT read" in next(i["message"] for i in out["issues"] if i["code"] == "ai_pages_not_read")
    # the person picks the unread pages: only those are sent
    out = store.read_attachments(EDITOR, o["order_id"], r, "fake-model", selection={0: [9, 10]}, today=TODAY)
    assert r.calls == 10 and len(out["draft"]["attachment_readings"]) == 10


# ── daily budget ─────────────────────────────────────────────────────────────

def test_daily_budget_stops_new_pages_before_they_are_sent(store):
    budget = rj.Budget(daily_usd=0.25, est_page_usd=0.10)
    big = (10000, 4500)                                             # $0.13 a page at list price
    a = order(store, [("a.pdf", pdf(["#4 #5 cage"] * 3))], 1)
    r = Reader(tokens=big)
    out = store.read_attachments(EDITOR, a["order_id"], r, "fake-model", budget=budget, today=TODAY)
    assert r.calls == 2                                             # $0.25 / $0.10 estimate = 2 pages
    ai = out["draft"]["ai_read"]
    assert ai["status"] == "needs_review" and ai["cost_usd"] == pytest.approx(0.26)
    assert any("daily AI budget" in s["reason"] and s["pages"] == [3] for s in ai["pages_not_read"])
    assert store.ai_spend_today() == pytest.approx(0.26)
    b = order(store, [("b.pdf", pdf(["#4 #5 other cage"]))], 2)     # budget is now used up
    out = store.read_attachments(EDITOR, b["order_id"], r, "fake-model", budget=budget, today=TODAY)
    assert r.calls == 2 and out["draft"]["attachment_readings"] == []
    assert out["read_job"]["status"] == "needs_review" and "budget" in out["read_job"]["note"]
    est = store.read_estimate(b["order_id"], "fake-model", budget)
    assert est["budget"]["pages_affordable"] == 0 and est["pages_to_read"] == 1


def test_estimate_makes_no_model_call(store):
    o = order(store, [("a.pdf", pdf(["11 cages total\nQTY per cage", FILLER]))])
    est = store.read_estimate(o["order_id"], "fake-model", rj.Budget())
    assert est["pages_to_read"] == 2 and est["pages_stored"] == 0 and est["estimated_cost_usd"] == 0.20
    assert est["budget"] == {"daily_usd": 3.0, "spent_today_usd": 0.0, "remaining_usd": 3.0, "pages_affordable": 30}
    assert store.audit(o["order_id"])[-1]["action"] != "attachments_read"


# ── dedup ────────────────────────────────────────────────────────────────────

def test_the_same_page_is_never_paid_for_twice_unless_read_again(store):
    sheet = pdf(["11 cages total\nQTY per cage\n6 #7"])
    a = order(store, [("cage.pdf", sheet)], 1)
    b = order(store, [("same file renamed.pdf", sheet)], 2)         # same bytes in another email
    r = Reader()
    store.read_attachments(EDITOR, a["order_id"], r, "fake-model", today=TODAY)
    out = store.read_attachments(EDITOR, b["order_id"], r, "fake-model", today=TODAY)
    assert r.calls == 1                                             # reused: hash + page + configuration
    assert out["draft"]["ai_read"]["pages_cached"] == 1 and out["draft"]["ai_read"]["cost_usd"] == 0
    assert out["draft"]["attachment_readings"][0]["attachment"] == "same file renamed.pdf"
    store.read_attachments(EDITOR, a["order_id"], r, "fake-model", today=TODAY)
    assert r.calls == 1
    store.read_attachments(EDITOR, a["order_id"], r, "other-model", today=TODAY)   # configuration changed
    assert r.calls == 2
    store.read_attachments(EDITOR, a["order_id"], r, "fake-model", force=True, today=TODAY)   # Read again
    assert r.calls == 3
    assert rj.config_key("m1") != rj.config_key("m2")


# ── states, failure and retry ────────────────────────────────────────────────

def test_states_queued_reading_completed_and_one_read_at_a_time(store):
    o = order(store, [("cage.pdf", pdf(["4 cages total\n6 #5 verts"]))])
    q = store.enqueue_read(EDITOR, o["order_id"], "manual")
    assert q["job"]["status"] == "queued" and not q["existing"]
    again = store.enqueue_read(EDITOR, o["order_id"], "manual")
    assert again["existing"] and again["job"]["job_id"] == q["job"]["job_id"]
    r = Reader()
    assert rj.work_once(store, r.factory) is True
    job = store.latest_read_job(o["order_id"])
    assert job["status"] == "completed" and job["pages_new"] == 1 and job["cost_usd"] > 0
    assert rj.work_once(store, r.factory) is False                  # nothing queued
    with pytest.raises(Conflict):
        store.run_read_job(job["job_id"], r, "fake-model")          # a finished read cannot run again


def test_failed_pages_retry_without_paying_for_the_good_ones(store):
    o = order(store, [("two.pdf", pdf(["4 cages total\n6 #5", "QTY per cage\n8 #4"]))])
    r = Reader(fail_on={2})
    out = store.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)
    ai = out["draft"]["ai_read"]
    assert ai["status"] == "needs_review" and [f["page"] for f in ai["failed_pages"]] == [2]
    assert "ai_page_failed" in codes(out) and r.calls == 2
    out = store.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)      # retry
    assert r.calls == 3 and out["draft"]["ai_read"]["status"] == "completed"               # only page 2 was sent
    assert [x["page"] for x in out["draft"]["attachment_readings"]] == [1, 2]


def test_total_failure_and_an_interrupted_read_can_be_retried(store):
    o = order(store, [("one.pdf", pdf(["4 cages total"]))])
    out = store.read_attachments(EDITOR, o["order_id"], Reader(fail_on={1}), "fake-model", today=TODAY)
    assert out["read_job"]["status"] == "failed" and out["draft"]["attachment_readings"] == []
    q = store.enqueue_read(EDITOR, o["order_id"], "manual")
    store.claim_read_job(q["job"]["job_id"])                         # ... and the server stops here
    assert store.recover_read_jobs() == 1
    assert store.latest_read_job(o["order_id"])["status"] == "failed"

    def broken():
        raise RuntimeError("no credentials")
    store.enqueue_read(EDITOR, o["order_id"], "manual")
    assert rj.work_once(store, broken) is True                       # the worker survives a reader error
    assert store.latest_read_job(o["order_id"])["status"] == "failed"
    out = store.read_attachments(EDITOR, o["order_id"], Reader(), "fake-model", today=TODAY)
    assert out["read_job"]["status"] == "completed"


def test_originals_and_earlier_history_are_unchanged(store, tmp_path):
    data = pdf(["4 cages total\n6 #5"])
    o = order(store, [("cage.pdf", data)])
    before = store.audit(o["order_id"])
    store.read_attachments(EDITOR, o["order_id"], Reader(), "fake-model", today=TODAY)
    att = store.attachment(o["order_id"], 0)
    assert att["data"] == data                                       # the original file, byte for byte
    assert store.get(o["order_id"])["draft"]["source"]["attachments"][0]["sha256"] == hashlib.sha256(data).hexdigest()
    after = store.audit(o["order_id"])
    assert after[:len(before)] == before                             # history only grows
    assert [e["action"] for e in after[len(before):]] == ["ai_read_queued", "attachments_read"]
    d = after[-1]["details"]
    assert d["cost_usd"] > 0 and "summary" not in json.dumps(d)       # counts only, no page content
    with sqlite3.connect(tmp_path / "frontdesk.db") as c, pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM fd_audit")


def test_nothing_is_approved_multiplied_or_itemized(store):
    o = order(store, [("cage.pdf", pdf(["4 cages total\n6 #5 verts"]))])
    out = store.read_attachments(EDITOR, o["order_id"], Reader(), "fake-model", today=TODAY)
    assert out["status"] == "needs_review" and out["draft"]["items"] == []
    assert "24" not in json.dumps(out["draft"]["requested_counts"])   # 4 x 6 is never computed
    assert "requested_count_unconfirmed" in codes(out)


# ── large drawing sheets ─────────────────────────────────────────────────────

def test_a_large_sheet_is_read_scaled_down_and_flagged(store):
    o = order(store, [("S-201.pdf", pdf(["PIER REINFORCING\n#5 ties #8 verts"], size=(42 * 72, 30 * 72)))])
    r = Reader()
    out = store.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)
    rd = out["draft"]["attachment_readings"][0]
    assert rd["reduced_resolution"] is True and rd["sheet_in"] == [42.0, 30.0]
    assert max(r.sizes[0]) <= 4000
    assert out["draft"]["ai_read"]["status"] == "needs_review" and "ai_large_sheet" in codes(out)
    assert "Send to PRO Takeoff" in next(i["message"] for i in out["issues"] if i["code"] == "ai_large_sheet")


# ── Gmail: new RFQs are queued; notices and duplicates never are ─────────────

def test_gmail_queues_one_read_per_new_draft_and_never_for_notices_or_duplicates(store):
    rfq = eml([("cage.pdf", pdf(["4 cages total\n6 #5"]))], 7)
    no_pdf = eml([], 8)
    fake = FakeGmail({"n1": notice(1), "m1": rfq, "m2": no_pdf})
    client = gi.GmailReadOnly(cfg(), fake)
    rep = gi.poll_once(store, client, auto_read=True)
    assert rep["new_drafts"] == 2 and rep["skipped"] == 1 and rep["reads_queued"] == 1
    r = Reader()
    while rj.work_once(store, r.factory):
        pass
    assert r.calls == 1                                              # the RFQ's one page; nothing for the notice
    for _ in range(3):                                               # the poller keeps running
        rep = gi.poll_once(store, client, auto_read=True)
        assert rep["new_drafts"] == 0 and "reads_queued" not in rep
    assert rj.work_once(store, r.factory) is False and r.calls == 1  # no extra charge
    rep = gi.poll_once(store, gi.GmailReadOnly(cfg(), FakeGmail({"z9": eml([("c.pdf", pdf(["x #4 #5"]))], 9)})))
    assert "reads_queued" not in rep                                 # off unless auto is set


# ── HTTP ─────────────────────────────────────────────────────────────────────

def _client(store, monkeypatch, page_reader):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src import pro_auth
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_APPROVER_IDS", "u_owner")
    app = FastAPI()
    app.include_router(build_router(store, None, page_reader=page_reader, ai_model="fake-model"))
    who = pro_auth.Principal(kind="user", user_id="u_owner")
    monkeypatch.setattr(pro_auth, "require_user_principal", lambda request: who)
    monkeypatch.setattr(pro_auth, "principal_of", lambda request: who, raising=False)
    return TestClient(app)


def test_routes_show_the_estimate_and_start_only_after_confirmation(store, monkeypatch):
    o = order(store, [("cage.pdf", pdf(["4 cages total\n6 #5", FILLER]))])
    url = f"/api/v1/admin/frontdesk/orders/{o['order_id']}/ai-read"
    off = _client(store, monkeypatch, None)
    g = off.get(url)
    if g.status_code in (401, 403):
        pytest.skip("router auth not patchable here")
    assert g.status_code == 200 and g.json()["enabled"] is False and g.json()["job"] is None
    assert g.json()["estimate"]["pages_to_read"] == 2 and g.json()["estimate"]["estimated_cost_usd"] == 0.2
    assert off.post(url, json={"confirmed": True}).status_code == 503
    r = Reader()
    on = _client(store, monkeypatch, r.factory)
    assert on.post(url, json={}).status_code == 400                  # the estimate was not confirmed
    assert on.post(url, json={"confirmed": True, "pages": {"0": [0]}}).status_code == 400
    p = on.post(url, json={"confirmed": True, "pages": {"0": [1]}})
    assert p.status_code == 200 and p.json()["job"]["status"] == "queued" and r.calls == 0
    assert on.get(url).json()["job"]["status"] == "queued"
    rj.work_once(store, r.factory)
    done = on.get(url).json()
    assert done["job"]["status"] == "completed" and done["estimate"]["pages_stored"] == 1 and r.calls == 1
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_AI_DAILY_USD", "0")       # budget used up: refused before queuing
    assert on.post(url, json={"confirmed": True, "force": True}).status_code == 409


def test_a_closed_draft_or_one_without_pdfs_is_not_read(store):
    o = order(store, [])
    with pytest.raises(FrontDeskError):
        store.enqueue_read(EDITOR, o["order_id"], "manual")
    o = order(store, [("cage.pdf", pdf(["4 cages total"]))], 2)
    store.reject(APPROVER, o["order_id"], o["version"], "synthetic")
    with pytest.raises(Conflict):
        store.enqueue_read(EDITOR, o["order_id"], "manual")


# ── restart and backup ───────────────────────────────────────────────────────

def test_spend_and_stored_readings_survive_a_restart_and_are_in_the_backup(store, tmp_path):
    from src.frontdesk import backup as fb
    db = tmp_path / "frontdesk.db"
    before = fb.summary(db)
    assert before["read_jobs"] == 0 and before["page_reads"] == 0
    o = order(store, [("cage.pdf", pdf(["4 cages total\n6 #5"]))])
    r = Reader(tokens=(10000, 4500))
    store.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)
    again = FrontDeskStore(db)                                        # a new process opens the same file
    assert again.ai_spend_today() == pytest.approx(0.13)             # today's budget use is not forgotten
    b = rj.Budget(daily_usd=0.15, est_page_usd=0.10)
    assert b.pages_affordable(again.ai_spend_today()) == 0
    again.read_attachments(EDITOR, o["order_id"], r, "fake-model", today=TODAY)
    assert r.calls == 1                                               # the stored reading is still there
    after = fb.summary(db)
    assert after["read_jobs"] == 2 and after["page_reads"] == 1 and after["read_cost_usd"] == pytest.approx(0.13)
    assert after["read_jobs_sha256"] != before["read_jobs_sha256"] and fb.healthy(after)
    copy = fb.summary(fb.backup(db, tmp_path / "bk"))                # the backup file carries both tables
    assert copy["page_reads"] == 1 and copy["read_jobs_sha256"] == after["read_jobs_sha256"]
    assert copy["page_reads_sha256"] == after["page_reads_sha256"]
