"""Source & Communication History and RFQ-vs-order classification (synthetic data)."""
import json
import sqlite3
from datetime import date
from email.message import EmailMessage

import pytest

from src.frontdesk import backup as fb
from src.frontdesk.parsers import classify_request
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict, FrontDeskError,
                                    FrontDeskStore, NotFound)

TODAY = date(2030, 1, 1)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
ORDER_TEXT = ("Customer: DRILL TEST CO\nContact: Jo, jo@example.invalid\nPO: SYN-9\nPickup: 2030-02-01\n"
              "10 pcs #4 Gr60 20'-0\" straight\n")
TRANSCRIPT = "Jo: Can we change the #4s to 12 pieces?\nDane: Sure, I'll update it.\n"


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def new_order(store, text=ORDER_TEXT):
    return store.intake(EDITOR, "email", text=text, today=TODAY)


# ── classification ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("Can you quote 10 #4 20' straight?", "rfq"),
    ("RFQ - Maple St job\n10 #4", "rfq"),
    ("Please send pricing on the attached barlist", "rfq"),
    ("PO: 5531\n10 #4 20' straight", "order"),
    ("Please deliver Thursday: 10 #4", "order"),
    ("Please send the barlist back", None),             # "please send" alone is not an order
    ("We'd like to order the following", "order"),
    ("Quote attached. PO# 77 to follow", None),          # both cues -> not decided
    ("10 #4 20' straight", None),                        # no cue -> not decided
    ("Customer: Sample Concrete LLC", None),             # "Concrete" is not a quote cue
])
def test_classify_request(text, expected):
    assert classify_request(text)[0] == expected


def test_type_flows_into_draft_and_is_editable_with_audit(store):
    o = new_order(store, "Customer: X\nCan you quote 10 #4 Gr60 20'-0\" straight?\n")
    assert o["draft"]["request_type"] == "rfq"
    assert "request_is_rfq" in {i["code"] for i in o["issues"]}
    assert o["draft"]["provenance"]["request_type"]["evidence"].startswith("Can you quote")
    o = store.edit(EDITOR, o["order_id"], o["version"], {"request_type": "order"}, reason="customer confirmed")
    assert o["draft"]["request_type"] == "order"
    ev = store.audit(o["order_id"])[-1]
    assert ev["action"] == "edited" and ev["details"]["reason"] == "customer confirmed"
    with pytest.raises(FrontDeskError):
        store.edit(EDITOR, o["order_id"], o["version"], {"request_type": "maybe"})


def test_old_drafts_without_type_still_load(store, tmp_path):
    o = new_order(store)
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:      # a draft stored before this release
        d = json.loads(c.execute("SELECT draft_json FROM fd_orders").fetchone()[0])
        d.pop("request_type")
        c.execute("UPDATE fd_orders SET draft_json=?", (json.dumps(d),))
    got = store.get(o["order_id"])
    assert "request_type" not in got["draft"]                    # served as stored, not rewritten
    o = store.edit(EDITOR, o["order_id"], got["version"], {"special_instructions": "x"}, reason="t")
    assert o["draft"]["request_type"] is None                    # re-validated -> flagged, not guessed
    assert "request_type_unknown" in {i["code"] for i in o["issues"]}


def test_rfq_never_reaches_order_entry(store):
    o = new_order(store, "Customer: X\nContact: Jo, jo@x.com\nJob: Maple\nPickup: 2030-02-01\nPO: P-1\n"
                         "Please quote this:\n10 pcs #4 Gr60 20'-0\" straight\n")
    o = store.edit(EDITOR, o["order_id"], o["version"], {"request_type": "rfq"}, reason="t")
    o = store.approve(APPROVER, o["order_id"], o["version"],
                      acknowledged=[i["code"] for i in o["issues"] if i["severity"] == "review"], today=TODAY)
    with pytest.raises(Conflict, match="confirmed order"):
        store.mark_ready(APPROVER, o["order_id"], o["version"])


# ── sources ──────────────────────────────────────────────────────────────────

def test_first_source_is_the_original_message(store):
    o = new_order(store)
    s = store.sources(o["order_id"])
    assert len(s) == 1 and s[0]["first"] and s[0]["channel"] == "email"
    assert s[0]["content_kind"] == "verbatim" and s[0]["body"] == ORDER_TEXT


def test_pasted_phone_transcript_at_intake_is_not_claimed_verbatim(store):
    o = store.intake(EDITOR, "phone_transcript", text=TRANSCRIPT + "10 #4 Gr60 20'-0\" straight", today=TODAY)
    assert store.sources(o["order_id"])[0]["content_kind"] == "not_stated"


def test_add_transcript_keeps_draft_unchanged_and_audits_without_content(store):
    o = new_order(store)
    before = store.get(o["order_id"])
    s = store.add_source(EDITOR, o["order_id"], channel="phone", content_kind="verbatim", body=TRANSCRIPT,
                         occurred_at="2030-01-02 10:15", participants="Jo (customer); Dane (Vista)")
    after = store.get(o["order_id"])
    assert after["draft"] == before["draft"] and after["version"] == before["version"]
    assert s["body"] == TRANSCRIPT and s["participants"] == "Jo (customer); Dane (Vista)"
    ev = store.audit(o["order_id"])[-1]
    assert ev["action"] == "source_added" and ev["details"]["channel"] == "phone"
    assert "12 pieces" not in json.dumps(ev)                      # no content in the audit row
    assert [x["channel"] for x in store.sources(o["order_id"])] == ["email", "phone"]


def test_summary_must_say_who_wrote_it_and_verbatim_must_not(store):
    oid = new_order(store)["order_id"]
    with pytest.raises(FrontDeskError, match="who or what"):
        store.add_source(EDITOR, oid, channel="phone", content_kind="summary", body="Jo wants 12")
    s = store.add_source(EDITOR, oid, channel="phone", content_kind="summary", body="Jo wants 12",
                         summary_by="Dane's call notes")
    assert s["content_kind"] == "summary" and s["summary_by"] == "Dane's call notes"
    with pytest.raises(FrontDeskError):
        store.add_source(EDITOR, oid, channel="phone", content_kind="verbatim", body="x", summary_by="AI")
    with pytest.raises(FrontDeskError, match="verbatim text or a summary"):
        store.add_source(EDITOR, oid, channel="phone", content_kind="", body="x")


@pytest.mark.parametrize("bad", [
    {"channel": "fax", "content_kind": "verbatim", "body": "x"},
    {"channel": "text", "content_kind": "verbatim", "body": "   "},
    {"channel": "text", "content_kind": "verbatim", "body": "x", "participants": "p" * 501},
])
def test_bad_sources_refused(store, bad):
    oid = new_order(store)["order_id"]
    with pytest.raises(FrontDeskError):
        store.add_source(EDITOR, oid, **bad)
    assert len(store.sources(oid)) == 1


def test_sources_are_immutable(store, tmp_path):
    oid = new_order(store)["order_id"]
    store.add_source(EDITOR, oid, channel="text", content_kind="verbatim", body="ok 12 pcs")
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE fd_sources SET body='changed'")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("DELETE FROM fd_sources")


def test_document_and_eml_sources_keep_files_byte_for_byte(store):
    oid = new_order(store)["order_id"]
    drawing = b"%PDF-1.4 synthetic drawing bytes"
    s = store.add_source(EDITOR, oid, channel="document", content_kind="verbatim",
                         files=[("RFQ-drawing.pdf", "application/pdf", drawing)])
    assert s["attachments"][0]["filename"] == "RFQ-drawing.pdf"
    assert store.attachment(oid, s["attachments"][0]["index"])["data"] == drawing
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Jo <jo@example.invalid>", "orders@example.invalid", "Re: change"
    m["Date"] = "Wed, 02 Jan 2030 10:00:00 -0800"
    m.set_content("Make it 12 pieces please.")
    m.add_attachment(b"rev B sketch", maintype="image", subtype="png", filename="sketch.png")
    e = store.add_source_eml(EDITOR, oid, bytes(m))
    assert e["channel"] == "email" and e["content_kind"] == "verbatim" and "12 pieces" in e["body"]
    assert "From: Jo" in e["participants"] and e["occurred_at"] == "2030-01-02T10:00:00-08:00"
    assert store.attachment(oid, e["attachments"][0]["index"])["data"] == b"rev B sketch"
    idx = [a["index"] for x in store.sources(oid) for a in x["attachments"]]
    assert len(idx) == len(set(idx)) == 2                        # no index collision


def test_unknown_order_and_source(store):
    with pytest.raises(NotFound):
        store.add_source(EDITOR, "fd_nope", channel="text", content_kind="verbatim", body="x")
    oid = new_order(store)["order_id"]
    with pytest.raises(NotFound):
        store.source(oid, "src_nope")


def test_backup_counts_and_verifies_sources(store, tmp_path):
    oid = new_order(store)["order_id"]
    store.add_source(EDITOR, oid, channel="text", content_kind="verbatim", body="ok 12 pcs")
    b = fb.backup(tmp_path / "frontdesk.db", tmp_path / "bk")
    s = fb.summary(b)
    assert s["sources"] == 1 and s["sources_mismatched"] == 0 and fb.healthy(s)


def test_http_sources_owner_only(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    base = "/api/v1/admin/frontdesk/orders"
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_ADMIN_IDS="admin_d", CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d") as c:
        r = c.post(base, json={"source_kind": "email", "text": ORDER_TEXT}, headers=bearer("admin_d"))
        oid = r.json()["order_id"]
        body = {"channel": "phone", "content_kind": "verbatim", "body": TRANSCRIPT}
        assert c.post(f"{base}/{oid}/sources", json=body).status_code == 401
        assert c.post(f"{base}/{oid}/sources", json=body, headers=bearer("user_a")).status_code == 403
        assert c.get(f"{base}/{oid}/sources", headers=bearer("user_a")).status_code == 403
        r = c.post(f"{base}/{oid}/sources", json=body, headers=bearer("admin_d"))
        assert r.status_code == 200 and r.json()["content_kind"] == "verbatim"
        r = c.post(f"{base}/{oid}/sources/file", headers=bearer("admin_d"),
                   files={"file": ("drawing.pdf", b"%PDF synthetic", "application/pdf")},
                   data={"channel": "document", "content_kind": "verbatim"})
        assert r.status_code == 200 and r.json()["attachments"][0]["filename"] == "drawing.pdf"
        r = c.get(f"{base}/{oid}/sources", headers=bearer("admin_d"))
        assert [s["channel"] for s in r.json()["sources"]] == ["email", "phone", "document"]
        assert c.post(f"{base}/{oid}/sources", json={**body, "channel": "fax"},
                      headers=bearer("admin_d")).status_code == 400


# ── actor labels + email Date (2026-11-12 follow-up) ─────────────────────────

def test_email_date_header_on_the_timeline_only_when_it_parses(store):
    def eml(date_hdr):
        m = EmailMessage()
        m["From"], m["Subject"] = "Jo <jo@example.invalid>", "SYNTHETIC"
        if date_hdr is not None:
            m["Date"] = date_hdr
        m.set_content("Customer: X\nPO: P-1\n10 pcs #4 Gr60 20'-0\" straight\n")
        return bytes(m)
    o = store.intake_email(EDITOR, eml("Fri, 13 Nov 2026 08:05:00 -0800"), today=TODAY)
    assert o["draft"]["source"]["sent_at"] == "2026-11-13T08:05:00-08:00"
    assert store.sources(o["order_id"])[0]["occurred_at"] == "2026-11-13T08:05:00-08:00"
    for bad in ("sometime last week", "Fri, 13 Nov 2026 08:05:00", None):     # junk / no zone / absent
        o = store.intake_email(EDITOR, eml(bad), today=TODAY)
        assert o["draft"]["source"]["sent_at"] is None
        assert store.sources(o["order_id"])[0]["occurred_at"] is None
    o = store.intake(EDITOR, "email", text=ORDER_TEXT, today=TODAY)            # pasted text: no header
    assert store.sources(o["order_id"])[0]["occurred_at"] is None


def test_older_drafts_without_sent_at_still_list_sources(store, tmp_path):
    o = new_order(store)
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        d = json.loads(c.execute("SELECT draft_json FROM fd_orders").fetchone()[0])
        d["source"].pop("sent_at", None)
        c.execute("UPDATE fd_orders SET draft_json=?", (json.dumps(d),))
    assert store.sources(o["order_id"])[0]["occurred_at"] is None


@pytest.mark.parametrize("uid, env, label", [
    ("user_owner", {"CNSTRUCT_FRONTDESK_APPROVER_IDS": "user_owner", "CNSTRUCT_ADMIN_IDS": "user_owner"}, "Owner"),
    ("user_ap", {"CNSTRUCT_FRONTDESK_APPROVER_IDS": "user_ap", "CNSTRUCT_ADMIN_IDS": "user_owner"}, "Approver"),
    ("user_ed", {"CNSTRUCT_FRONTDESK_EDITOR_IDS": "user_ed"}, "Editor"),
    ("gmail-ingest", {}, "Gmail intake"),
    ("local-dev", {}, "Local dev"),
    ("user_unknown", {}, "Staff user"),
])
def test_actor_label(monkeypatch, uid, env, label):
    from src.frontdesk.api import actor_label
    for k in ("CNSTRUCT_FRONTDESK_APPROVER_IDS", "CNSTRUCT_ADMIN_IDS", "CNSTRUCT_FRONTDESK_EDITOR_IDS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert actor_label(uid) == label


def test_http_history_shows_labels_and_keeps_ids_in_the_db(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    base = "/api/v1/admin/frontdesk/orders"
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_ADMIN_IDS="admin_d", CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d") as c:
        oid = c.post(base, json={"source_kind": "email", "text": ORDER_TEXT}, headers=bearer("admin_d")).json()["order_id"]
        c.post(f"{base}/{oid}/sources", json={"channel": "text", "content_kind": "verbatim", "body": "ok"},
               headers=bearer("admin_d"))
        ev = c.get(f"{base}/{oid}/audit", headers=bearer("admin_d")).json()["events"]
        assert {e["actor_label"] for e in ev} == {"Owner"} and {e["actor"] for e in ev} == {"admin_d"}
        src = c.get(f"{base}/{oid}/sources", headers=bearer("admin_d")).json()["sources"]
        assert src[1]["added_by_label"] == "Owner" and src[1]["added_by"] == "admin_d"
