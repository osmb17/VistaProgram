"""Forwarded RFQs, Google account notices, and dates that are not delivery dates.

Synthetic data only, shaped like the first live Gmail import (2026-11-12): a
forwarded RFQ, a forward of a forward, drawing PDFs with rebar callouts, an RFP
form with empty labels, and Google's own security / welcome mail.
"""
import base64
import json
import sqlite3
from datetime import date
from email.message import EmailMessage

import pytest

from src.frontdesk import gmail_ingest as gi
from src.frontdesk.forwards import scan_forwards, sent_date
from src.frontdesk.parsers import TextOrderExtractor
from src.frontdesk.schema import OrderDraft, OrderSource, SourceKind
from src.frontdesk.validation import validate_order
from src.frontdesk.workflow import ROLE_EDITOR, Actor, FrontDeskError, FrontDeskStore

TODAY = date(2030, 1, 10)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
BOX = "test-inbox@example.invalid"

FORWARDER_SIG = "-- \nBest Regards,\nFwd Person\nEstimator\nCell: 805-555-0199\n"
GMAIL_FWD = (
    "Can you price this one?\n\n"
    "---------- Forwarded message ---------\n"
    "From: Orig Sender <orig@contractor.example>\n"
    "Date: Thu, Jan 3, 2030 at 8:53 AM\n"
    "Subject: SYNTH RFQ\n"
    "To: fwd@shop.example <fwd@shop.example>\n\n\n"
    "Please quote the cages per the attached detail.\n\n"
    "Orig Sender\nSYNTH Contractor Inc.\nP: 805.555.0100\n\n"
    + FORWARDER_SIG)


def _pdf(text):
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in text.splitlines():
        page.insert_text((72, y), line, fontsize=10)
        y += 14
    data = doc.tobytes()
    doc.close()
    return data


def eml(body, *, subject="Fwd: SYNTH RFQ", sender="Fwd Person <fwd@shop.example>",
        attachments=(), msg_id="<synth-1@shop.example>", headers=()):
    m = EmailMessage()
    for k, v in headers:
        m[k] = v
    m["From"], m["Subject"], m["Message-ID"] = sender, subject, msg_id
    m["Date"] = "Thu, 03 Jan 2030 09:47:49 -0800"
    m.set_content(body)
    for name, ctype, data in attachments:
        main, sub = ctype.split("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    if m.is_multipart():
        m.set_boundary("synthetic-boundary")
    return bytes(m)


def extract(text, subject=None):
    return TextOrderExtractor().extract(OrderSource(kind=SourceKind.EMAIL, raw_text=text, subject=subject))


def codes(issues):
    return {i["code"] if isinstance(i, dict) else i.code for i in issues}


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


# ── forwarded emails ─────────────────────────────────────────────────────────

def test_forward_original_sender_is_the_contact_and_the_forwarder_is_recorded(store):
    o = store.intake_email(EDITOR, eml(GMAIL_FWD), today=TODAY)
    d = o["draft"]
    assert (d["contact"]["name"], d["contact"]["email"]) == ("Orig Sender", "orig@contractor.example")
    assert d["contact"]["phone"] == "805.555.0100"               # the customer's own signature line,
    assert d["contact"]["phone"] != "805-555-0199"               # never the forwarder's "Cell:"
    assert d["provenance"]["contact.email"]["evidence"] == "From: Orig Sender <orig@contractor.example>"
    by, orig = d["forward_chain"]
    assert (by["role"], by["email"], by["sent_date"]) == ("forwarded_by", "fwd@shop.example", "2030-01-03")
    assert (orig["role"], orig["email"], orig["sent"], orig["sent_date"], orig["subject"]) == (
        "original", "orig@contractor.example", "Thu, Jan 3, 2030 at 8:53 AM", "2030-01-03", "SYNTH RFQ")
    msg = next(i["message"] for i in o["issues"] if i["code"] == "forwarded_email")
    assert "Forwarded by Fwd Person <fwd@shop.example>" in msg and "Orig Sender <orig@contractor.example>" in msg
    # the forwarded Date header is never a requested date; the message is kept as received
    assert d["fulfillment"]["requested_date"] is None and d["fulfillment"]["requested_date_text"] is None
    assert "Date: Thu, Jan 3, 2030 at 8:53 AM" in d["source"]["raw_text"]
    assert d["request_type"] == "rfq"


def test_forward_of_a_forward_keeps_every_layer():
    inner = GMAIL_FWD.replace("Can you price this one?\n\n", "").replace(FORWARDER_SIG, "")
    text = ("From: Fwd Person <fwd@shop.example>\n\nsee below\n\n"
            "---------- Forwarded message ---------\nFrom: Middle Person <middle@shop.example>\n"
            "Date: Wed, Jan 2, 2030 at 5:33 AM\nSubject: Fwd: SYNTH RFQ\nTo: Fwd Person <fwd@shop.example>\n\n"
            "can u get this guy a quote\n\n" + inner + FORWARDER_SIG)
    d = extract(text, "Fwd: SYNTH RFQ")
    assert [(x["role"], x.get("email")) for x in d.forward_chain] == [
        ("forwarded_by", "fwd@shop.example"), ("forwarded_by", "middle@shop.example"),
        ("original", "orig@contractor.example")]
    assert d.contact.email == "orig@contractor.example" and d.contact.phone == "805.555.0100"
    msg = next(i.message for i in validate_order(d, TODAY) if i.code == "forwarded_email")
    assert "Fwd Person <fwd@shop.example>, then Middle Person <middle@shop.example>" in msg


@pytest.mark.parametrize("block", [
    "Begin forwarded message:\n\nFrom: Orig Sender <orig@contractor.example>\n"
    "Subject: SYNTH RFQ\nDate: January 3, 2030 at 8:53:00 AM PST\nTo: fwd@shop.example\n\n",
    "-----Original Message-----\nFrom: Orig Sender [mailto:orig@contractor.example]\n"
    "Sent: Thursday, January 3, 2030 8:53 AM\nTo: Fwd Person\nSubject: SYNTH RFQ\n\n",
])
def test_apple_and_outlook_forward_blocks(block):
    d = extract("From: Fwd Person <fwd@shop.example>\n\nFYI\n\n" + block + "Please quote.\n", "FW: SYNTH RFQ")
    orig = d.forward_chain[-1]
    assert (orig["role"], orig["email"], orig["sent_date"]) == ("original", "orig@contractor.example", "2030-01-03")
    assert d.contact.email == "orig@contractor.example"


@pytest.mark.parametrize("text, subject", [
    ("From: Fwd Person <fwd@shop.example>\n\n---------- Forwarded message ---------\n"
     "From: Orig Sender\nDate: Thu, Jan 3, 2030\n\nPlease quote.\n", "Fwd: SYNTH"),      # no address
    ("From: Fwd Person <fwd@shop.example>\n\nPlease quote the attached.\n", "Fwd: SYNTH"),  # no block at all
])
def test_ambiguous_forward_is_flagged_not_guessed(text, subject):
    d = extract(text, subject)
    assert d.contact.email is None and d.contact.name is None    # the forwarder is not taken as the customer
    assert d.forward_chain[-1]["role"] == "ambiguous"
    c = codes(validate_order(d, TODAY))
    assert {"forward_ambiguous", "contact_missing"} <= c and "forwarded_email" not in c


def test_a_direct_email_is_not_a_forward():
    d = extract("From: Jo Buyer <jo@contractor.example>\n\nPlease quote 10 pcs #4 Gr60 20'-0\" straight\n",
                "SYNTH RFQ")
    assert d.forward_chain == [] and d.contact.email == "jo@contractor.example"
    assert not {"forwarded_email", "forward_ambiguous"} & codes(validate_order(d, TODAY))


def test_contact_label_in_the_original_message_still_wins():
    text = GMAIL_FWD.replace("Please quote", "Contact: Site Boss, boss@contractor.example\nPlease quote")
    d = extract("From: Fwd Person <fwd@shop.example>\n\n" + text, "Fwd: SYNTH RFQ")
    assert (d.contact.name, d.contact.email) == ("Site Boss", "boss@contractor.example")


def test_sent_date_reads_only_explicit_full_dates():
    assert sent_date("Thu, Nov 12, 2026 at 8:53 AM") == "2026-11-12"
    assert sent_date("Monday, November 9, 2026 2:40 PM") == "2026-11-09"
    assert sent_date("Thursday at 8:53") is None and sent_date(None) is None
    assert scan_forwards(["hello"], None).is_forward is False


# ── dates, empty labels, PO ──────────────────────────────────────────────────

def test_document_dates_are_not_requested_dates():
    d = extract("Customer: X\nDate: 11/12/2030\n\n--- Attachment: plan.pdf ---\nDATE: 04/01/2021\n")
    assert d.fulfillment.requested_date is None and d.fulfillment.requested_date_text is None
    d = extract("Customer: X\nNeed by: 2030-11-20\n")
    assert d.fulfillment.requested_date == "2030-11-20"
    d = extract("Customer: X\nDelivery: 2030-11-12 7am-9am\n")
    assert (d.fulfillment.method.value, d.fulfillment.requested_date) == ("delivery", "2030-11-12")


def test_delivery_address_label_is_an_address_not_a_method():
    d = extract("Customer: X\n\n--- Attachment: rfp.pdf ---\nDelivery Address:\nJob No.:\n")
    assert d.fulfillment.method is None and d.fulfillment.address is None
    assert d.project.job_number is None                          # empty form labels set nothing
    d = extract("Customer: X\nDelivery Address: 12 Example Rd\n")
    assert d.fulfillment.method is None and d.fulfillment.address == "12 Example Rd"


@pytest.mark.parametrize("line, po", [
    ("POST AS NEEDED, PAINTED TO MATCH", None), ("POLE FOOTING", None),
    ("Purchase Order as per terms stated in the RFQ", None),
    ("PO: SYN-0001", "SYN-0001"), ("PO# 77", "77"), ("PO 4512", "4512"), ("P.O. No. A-12", "A-12"),
])
def test_po_label_needs_a_separator_or_a_number(line, po):
    assert extract(f"Customer: X\n{line}\n").project.po_number == po


def test_rfq_type_comes_from_the_message_not_attachment_boilerplate():
    d = extract("Customer: X\nPlease quote the attached.\n\n--- Attachment: rfp.pdf ---\n"
                "Purchaser shall submit a Purchase Order based on the accepted proposal.\n")
    assert d.request_type == "rfq"


# ── drawing callouts in attachments ──────────────────────────────────────────

def test_drawing_callouts_in_a_pdf_are_shown_not_itemized(store):
    detail = "CAGE DETAIL\n8 #5 spaced evenly\n9 #4 rings @8oc\n96 #4\n#4 TIES @ 8\" O.C\nCell: 805-555-0199\n"
    o = store.intake_email(EDITOR, eml(GMAIL_FWD, attachments=[
        ("cage.detail.pdf", "application/pdf", _pdf(detail))]), today=TODAY)
    d = o["draft"]
    assert d["items"] == [] and "items_missing" in codes(o["issues"])
    assert [c["line"] for c in d["unread_callouts"]] == ["8 #5 spaced evenly", "9 #4 rings @8oc", "96 #4",
                                                         "#4 TIES @ 8\" O.C"]
    msg = next(i["message"] for i in o["issues"] if i["code"] == "attachment_callouts_unread")
    assert msg.startswith("cage.detail.pdf: 4 rebar callout(s)") and "estimator" in msg
    assert d["contact"]["phone"] == "805.555.0100"               # the customer's signature, not the
    assert d["contact"]["phone"] != "805-555-0199"               # phone on an attached sketch


def test_complete_order_lines_in_a_pdf_are_still_read(store):
    order = "Items:\n1) 40 pcs #5 Gr60 20'-0\" straight\n2) 6 #4 Gr60 8'-0\" @ 12\" o.c.\n"
    o = store.intake_email(EDITOR, eml("Customer: X\nPlease see order.\n", subject="SYNTH PO",
                                       attachments=[("order.pdf", "application/pdf", _pdf(order))]),
                           today=TODAY)
    d = o["draft"]
    assert [(i["quantity"], i["bar_size"], i["length_in"]) for i in d["items"]] == [(40, "#5", 240.0)]
    assert [c["line"] for c in d["unread_callouts"]] == ["2) 6 #4 Gr60 8'-0\" @ 12\" o.c."]  # spacing: not an order line


# ── stored drafts ────────────────────────────────────────────────────────────

def test_older_drafts_without_the_new_fields_still_load_and_cannot_set_them(store):
    o = store.intake_email(EDITOR, eml(GMAIL_FWD), today=TODAY)
    old = dict(o["draft"])
    old.pop("forward_chain")
    old.pop("unread_callouts")
    assert OrderDraft.from_dict(old).forward_chain == []
    with pytest.raises(FrontDeskError, match="Not editable"):
        store.edit(EDITOR, o["order_id"], o["version"], {"forward_chain": []}, reason="t", today=TODAY)
    with pytest.raises(ValueError):
        OrderDraft.from_dict({**o["draft"], "forward_chain": [{"role": 3}]})


# ── Google account notices (Gmail ingestion) ─────────────────────────────────

GOOD_AUTH = ("mx.google.com; dkim=pass header.i=@accounts.google.com header.s=20230601 header.b=x; "
             "spf=pass smtp.mailfrom=bounces.google.com")


def notice(i, *, sender="Google <no-reply@accounts.google.com>", auth=GOOD_AUTH, extra_auth=None):
    m = EmailMessage()
    if auth:
        m["Authentication-Results"] = auth
    if extra_auth:
        m["Authentication-Results"] = extra_auth
    m["From"], m["Subject"], m["Message-ID"] = sender, "Security alert", f"<notice-{i}@accounts.google.com>"
    m.set_content("A new sign-in on Mac. If this was you, you don't need to do anything.")
    return bytes(m)


class FakeGmail:
    def __init__(self, messages):
        self.messages, self.calls = dict(messages), []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if url == gi.TOKEN_URL:
            return 200, json.dumps({"access_token": "t", "scope": gi.READONLY_SCOPE}).encode()
        assert method == "GET"
        path = url[len(gi.API):].split("?")[0]
        if path == "profile":
            return 200, json.dumps({"emailAddress": BOX}).encode()
        if path == "messages":
            return 200, json.dumps({"messages": [{"id": i} for i in list(self.messages)[::-1]]}).encode()
        mid = path.split("/")[1]
        raw = base64.urlsafe_b64encode(self.messages[mid]).decode().rstrip("=")
        return 200, json.dumps({"id": mid, "threadId": "t1", "raw": raw}).encode()   # all in ONE thread


def poll(store, fake):
    return gi.poll_once(store, gi.GmailReadOnly(gi.GmailConfig(BOX, "c", "s", "r", "2030-01-01"), fake))


def test_google_account_notices_make_no_draft_and_are_not_refetched(store, tmp_path):
    welcome = notice(3, sender="Google <no-reply@google.com>",
                     auth="mx.google.com; dkim=pass header.i=@google.com header.s=x header.b=y")
    fake = FakeGmail({"n1": notice(1), "n2": notice(2), "n3": welcome})
    rep = poll(store, fake)
    assert (rep["new_drafts"], rep["added_to_existing"], rep["skipped"]) == (0, 0, 3)
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        rows = c.execute("SELECT outcome, raw IS NULL, order_id FROM fd_inbound ORDER BY provider_id").fetchall()
        assert c.execute("SELECT COUNT(*) FROM fd_orders").fetchone()[0] == 0
    assert rows == [("skipped:google_account_notice", 1, None)] * 3      # minimal record, no content
    rep = poll(store, fake)
    assert (rep["duplicates"], rep["skipped"]) == (3, 0)
    assert {m for m, _ in fake.calls} == {"GET", "POST"}                  # read-only as before


@pytest.mark.parametrize("raw", [
    notice(1, auth="mx.google.com; dkim=fail header.i=@accounts.google.com"),          # signature failed
    notice(1, auth=None, extra_auth=None),                                           # no Gmail result
    notice(1, auth="mx.google.com; dkim=pass header.i=@evil.example",                # someone else's signature
           extra_auth="mx.google.com; dkim=pass header.i=@accounts.google.com"),     # forged lower header
    notice(1, sender="Google <no-reply@accounts.google.com.evil.example>"),
])
def test_forged_or_unsigned_notices_are_not_skipped(raw):
    assert gi.google_account_notice(raw) is False


def test_a_contractor_rfq_with_alarming_words_is_never_skipped(store):
    rfq = eml("Security alert: please verify and quote 10 pcs #4 Gr60 20'-0\" straight\n",
              subject="Security alert - 2-Step verification - Welcome", sender="Jo <jo@contractor.example>",
              headers=[("Authentication-Results", "mx.google.com; dkim=pass header.i=@contractor.example")])
    assert gi.google_account_notice(rfq) is False
    assert poll(store, FakeGmail({"r1": rfq}))["new_drafts"] == 1


# ── bid-portal vendor alerts share the inbox but are not RFQs ─────────────────
PB_OK = "mx.google.com; dkim=pass header.i=@planetbids.com header.s=x header.b=y"


def test_bid_portal_alerts_make_no_draft_and_are_not_refetched(store, tmp_path):
    alert = notice(1, sender="PlanetBids <customercare@planetbids.com>", auth=PB_OK)
    fake = FakeGmail({"p1": alert})
    rep = poll(store, fake)
    assert (rep["new_drafts"], rep["skipped"]) == (0, 1)
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        assert c.execute("SELECT outcome, raw IS NULL, order_id FROM fd_inbound").fetchall() == \
            [("skipped:bid_portal_alert", 1, None)]                         # no content kept
        assert c.execute("SELECT COUNT(*) FROM fd_orders").fetchone()[0] == 0
    assert poll(store, fake)["duplicates"] == 1


def test_a_forwarded_or_forged_portal_alert_is_still_reviewed(store):
    forged = notice(1, sender="PlanetBids <customercare@planetbids.com>",
                    auth="mx.google.com; dkim=pass header.i=@evil.example")
    assert gi.bid_portal_alert(forged) is False
    # A contractor forwarding an alert and asking for a quote is a real request.
    fwd = eml("Fwd: Opportunity Alert. Can you quote 10 pcs #4 Gr60 20'-0\" straight for this one?\n",
              subject="Fwd: Opportunity Alert: Sewer Rehabilitation", sender="Jo <jo@contractor.example>",
              headers=[("Authentication-Results", "mx.google.com; dkim=pass header.i=@contractor.example")])
    assert gi.bid_portal_alert(fwd) is False
    assert poll(store, FakeGmail({"f1": fwd}))["new_drafts"] == 1
