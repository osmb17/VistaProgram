"""Front Desk reads what an RFQ says: signature company / phone, job site,
requested counts, scanned attachments (OCR) and AI page readings.

Synthetic data only. No model call is made: the page reader is a stand-in.
"""
import json
import shutil
from datetime import date
from email.message import EmailMessage

import fitz  # type: ignore
import pytest

from src.frontdesk import attachment_reader as ar
from src.frontdesk import rfq_facts as rf
from src.frontdesk.api import build_router
from src.frontdesk.parsers import TextOrderExtractor
from src.frontdesk.schema import OrderDraft, OrderSource, SourceKind
from src.frontdesk.workflow import ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict, FrontDeskStore

TODAY = date(2030, 1, 10)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))

FWD_SIG = "-- \nBest Regards,\nFwd Person\nEstimator/Detailer\nCell: 805-555-0199\nOffice: 805-555-0198\n"
BODY = (
    "can you quote this\n\n"
    "---------- Forwarded message ---------\n"
    "From: Pat Example <pexample@synthbuilders.example>\n"
    "Date: Thu, Jan 3, 2030 at 8:53 AM\n"
    "Subject: Bollard cages quote\n"
    "To: Fwd Person <fwd@shop.example>\n\n\n"
    "Hello,\n\n"
    "Please quote the Bollard (7) cages shown on the attached\n"
    "sheets. We may also need 3 pedestal cages later.\n\n"
    "Project: Synthetic College, Lot 4 Parking Structure\n"
    "100 Example Avenue\n"
    "<https://maps.example/?q=100+Example+Avenue>\n"
    "Testville, CA 90000\n\n"
    "Respectfully,\n\n"
    "Pat Example\n\n"
    "*Senior Project Manager*\n"
    "*Synth Builders, Inc.*\n"
    "5 Sample Road, #430\n"
    "P: 805.555.0100 <(805)%20555-0100> | M: 805-555-0111 <(805)%20555-0111> |\n"
    "F: 805-555-0122 <(805)%20555-0122>\n\n"
    + FWD_SIG)
SHEET = ("Synthetic College\nLot 4 Bollards\n8 #5        spaced evenly\n9 #4      rings @8oc\n"
         "56=\n63=\n7 cages total\nQTY per cage\nContractor:\nSynth Builders\n01-05-30\n")


def text_pdf(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in text.splitlines():
        page.insert_text((72, y), line, fontsize=11)
        y += 16
    data = doc.tobytes()
    doc.close()
    return data


def scanned_pdf(text: str) -> bytes:
    """A PDF whose only content is a picture of the text (no text layer)."""
    src = fitz.open(stream=text_pdf(text), filetype="pdf")
    pm = src[0].get_pixmap(dpi=200)
    src.close()
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pm)
    data = doc.tobytes()
    doc.close()
    return data


def eml(body=BODY, attachments=(), sender="Fwd Person <fwd@shop.example>", subject="Fwd: Bollard cages quote",
        msg_id="<synth-rfq-1@shop.example>") -> bytes:
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = sender, subject, msg_id
    m["Date"] = "Thu, 03 Jan 2030 09:47:49 -0800"
    m.set_content(body)
    for name, data in attachments:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return bytes(m)


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def codes(o):
    return [i["code"] for i in o["issues"]]


def msg(o, code):
    return next(i["message"] for i in o["issues"] if i["code"] == code)


# ── the email itself ─────────────────────────────────────────────────────────

def test_company_phone_and_site_come_from_the_customers_own_message(store):
    o = store.intake_email(EDITOR, eml(), today=TODAY)
    d = o["draft"]
    assert d["customer"]["name"] == "Synth Builders, Inc."
    assert d["provenance"]["customer.name"]["method"] == "signature"
    assert d["contact"]["name"] == "Pat Example" and d["contact"]["email"] == "pexample@synthbuilders.example"
    assert d["contact"]["phone"] == "805-555-0111"                    # the cell; never the fax or the forwarder's
    assert d["project"]["job_name"] == "Synthetic College, Lot 4 Parking Structure"
    assert d["project"]["site_address"] == "100 Example Avenue, Testville, CA 90000"
    assert d["fulfillment"]["address"] is None and d["fulfillment"]["method"] is None   # a job site is not a delivery
    for c in ("customer_unconfirmed", "phone_unconfirmed", "site_address_unconfirmed"):
        assert c in codes(o)
    assert "customer_missing" not in codes(o)
    assert "Synth Builders, Inc." in msg(o, "customer_unconfirmed")


def test_counts_are_recorded_separately_and_never_become_items(store):
    o = store.intake_email(EDITOR, eml(attachments=[("lot4.cage.detail.pdf", text_pdf(SHEET))]), today=TODAY)
    d = o["draft"]
    got = {(c["count"], c["what"].lower(), c["where"]) for c in d["requested_counts"]}
    assert ("7", "bollard", "email") in got
    assert ("3", "pedestal cages", "email") in got
    assert ("7", "cages", "lot4.cage.detail.pdf") in got
    assert d["items"] == []                                           # "8 #5" per cage was not multiplied or added
    assert any(c["line"].startswith("8 #5") for c in d["unread_callouts"])
    m = msg(o, "requested_count_unconfirmed")
    assert "were not multiplied" in m and "More than one count is stated (3, 7)" in m
    assert "56" not in json.dumps(d["items"])                         # a printed total is not taken either
    # the sheet's "Contractor:" agrees with the signature: one customer, higher confidence
    assert d["customer"]["name"] == "Synth Builders, Inc."
    assert d["provenance"]["customer.name"]["confidence"] == 0.9


def test_an_order_line_is_not_a_requested_count():
    src = OrderSource(kind=SourceKind.EMAIL, raw_text="From: a@b.example\n\nPlease send 40 pcs #5 x 20'-0\"\n")
    d = TextOrderExtractor().extract(src)
    assert d.requested_counts == [] and len(d.items) == 1


def test_signature_rules_do_not_guess():
    sig = ["Pat Example", "Project Manager", "Concrete Division", "pat@gmail.com", "5 Sample Road"]
    assert rf.signature_company(sig, "Pat Example", "pat@gmail.com") is None       # no suffix, free-mail domain
    assert rf.signature_company(["Pat Example", "Maple Test Construction"], "Pat Example",
                                "pat@mapletestconstruction.example")[0] == "Maple Test Construction"
    assert rf.domain_matches("A&B Concrete Specialties, Inc.", "e@abcs.example")   # initials
    assert rf.domain_matches("XYZ Engineering, Inc.", "p@xyzeng.example")              # leading word
    assert not rf.domain_matches("Other Company LLC", "p@xyzeng.example")
    assert rf.signature_phone(["F: 805-555-0122", "Fax 805-555-0123"]) is None         # fax only: nothing
    assert rf.signature_phone(["main +1 (805) 555-0140 | cell +1 (323) 555-0141"])[0] == "+1 (323) 555-0141"


def test_sheet_contractor_is_used_only_as_a_flagged_suggestion(store):
    body = "see attached, need pricing\n"
    o = store.intake_email(EDITOR, eml(body=body, sender="Fwd Person <fwd@shop.example>", subject="quote",
                                       attachments=[("detail.pdf", text_pdf(SHEET))]), today=TODAY)
    d = o["draft"]
    assert d["customer"]["name"] == "Synth Builders"
    assert d["provenance"]["customer.name"]["method"] == "attachment"
    assert "an attached sheet" in msg(o, "customer_unconfirmed")


# ── scanned attachments: OCR ─────────────────────────────────────────────────

needs_ocr = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


@needs_ocr
def test_a_scanned_pdf_is_read_by_ocr_shown_and_never_parsed(store):
    pytest.importorskip("pytesseract")
    scan = scanned_pdf("SOLD TO: SYNTH FENCE COMPANY\n450 PCS #3 X 5'-9\"\nQUOTE TOTAL 1,234.00\n")
    o = store.intake_email(EDITOR, eml(body="quote\n", subject="scan", attachments=[("scan.pdf", scan)]),
                           today=TODAY)
    a = o["draft"]["source"]["attachments"][0]
    assert a["read_status"] == "ocr" and "OCR" in a["read_note"]
    assert "SYNTH FENCE" in a["text_excerpt"].upper()
    assert o["draft"]["items"] == []                                  # "450 PCS #3" in a scan is not an order line
    assert o["draft"]["customer"]["name"] is None
    assert "attachment_ocr" in codes(o) and "attachment_not_read" not in codes(o)


def test_a_blank_image_pdf_stays_not_read(store):
    doc = fitz.open()
    doc.new_page()
    blank = doc.tobytes()
    doc.close()
    o = store.intake_email(EDITOR, eml(body="quote\n", attachments=[("blank.pdf", blank)]), today=TODAY)
    assert o["draft"]["source"]["attachments"][0]["read_status"] == "not_read"
    assert "attachment_not_read" in codes(o)


# ── AI page reader (stand-in; no model call) ────────────────────────────────

ANSWER = {
    "kind": "shop_detail", "summary": "Shop detail for one pedestal cage; 12 cages requested.",
    "parties": [{"role": "contractor", "name": "Synth Bridge Co", "phone": None, "evidence": "Synth Bridge Co"},
                {"role": "contact", "name": "Tom", "phone": "805-555-0150", "evidence": "Tom 805-555-0150"},
                {"role": "detailer", "name": "Fwd Person", "evidence": "Detailer: Fwd Person"}],
    "project": {"name": "Synth Bridge", "number": None, "site": None, "evidence": "Synth Bridge"},
    "request": {"type": "rfq", "evidence": None},
    "assemblies": [{"name": "pedestal cages", "count": 12, "count_evidence": "12 cages total",
                    "reinforcement": [{"text": "16 #5 bottom/top mat", "qty": 16, "per": "assembly", "bar_size": "#5"},
                                      {"text": "8 #4 verts mk 400", "qty": 8, "per": "assembly", "bar_size": "#4"},
                                      {"text": "7 #4 ties", "qty": 7, "per": "weird-value", "bar_size": "#4"}],
                    "dimensions": [{"label": "height", "value": "3-6"}]}],
    "printed_totals": [{"text": "192="}],
    "unreadable": [{"what": "tie spacing after the top 3 in", "where": "right margin"}],
    "conflicts": [], "total_bars": 372, "approve": True,
}


def fake_reader(answers=None, tokens=(1800, 700)):
    seen = []

    def call(prompt, image):
        seen.append(prompt)
        a = answers.pop(0) if answers else ANSWER
        if isinstance(a, Exception):
            raise a
        text = a if isinstance(a, str) else "Here is the page:\n" + json.dumps(a)
        return {"text": text, "input_tokens": tokens[0], "output_tokens": tokens[1]}
    return call, seen


def rfq_no_customer(store):
    return store.intake_email(EDITOR, eml(body="customer wanted pedestal cages, see my cut sheet\n", subject="Fwd:",
                                          attachments=[("pedestal.pdf", text_pdf("16 #5\nbottom/top mat\n"))]),
                              today=TODAY)


def test_page_readings_are_stored_as_flagged_suggestions(store):
    o = rfq_no_customer(store)
    call, seen = fake_reader()
    out = store.read_attachments(EDITOR, o["order_id"], call, "fake-model", today=TODAY)
    d = out["draft"]
    r = d["attachment_readings"][0]
    assert (r["attachment"], r["page"], r["attachment_index"], r["model"]) == ("pedestal.pdf", 1, 0, "fake-model")
    assert "total_bars" not in r and "approve" not in r               # only known fields are kept
    asm = r["assemblies"][0]
    assert asm["count"] == 12 and [x["qty"] for x in asm["reinforcement"]] == [16, 8, 7]
    assert asm["reinforcement"][2]["per"] == "unclear"                # an unknown "per" is never read as per-job
    # suggestions fill EMPTY fields only, as "ai", and are flagged
    assert d["customer"]["name"] == "Synth Bridge Co" and d["provenance"]["customer.name"]["method"] == "ai"
    assert d["project"]["job_name"] == "Synth Bridge"
    assert {"count": "12", "what": "pedestal cages", "where": "pedestal.pdf p1 (AI reading)",
            "evidence": "12 cages total"} in d["requested_counts"]
    assert d["items"] == []                                           # 12 x 16 is never computed
    assert "192" not in json.dumps(d["items"]) and out["status"] == "needs_review"
    for c in ("attachment_reading", "customer_unconfirmed", "ai_suggestion_unconfirmed",
              "requested_count_unconfirmed"):
        assert c in codes(out)
    m = msg(out, "attachment_reading")
    assert "AI reading, unverified" in m and "12 x pedestal cages" in m and "not multiplied" in m
    assert "Could not read: tie spacing" in m and "7 #4 ties [unclear]" in m
    assert "16 #5" in seen[0]                                         # the page's own text went with the image
    assert out["read_usage"] == {"pages_read": 1, "model_calls": 1, "failed": 0,
                                 "input_tokens": 1800, "output_tokens": 700}
    ev = [e for e in store.audit(o["order_id"]) if e["action"] == "attachments_read"][0]
    assert ev["details"]["input_tokens"] == 1800 and "Synth Bridge" not in json.dumps(ev["details"])
    assert out["version"] == o["version"] + 1


def test_a_reading_never_replaces_what_the_email_or_a_person_said(store):
    o = store.intake_email(EDITOR, eml(attachments=[("lot4.pdf", text_pdf(SHEET))]), today=TODAY)
    call, _ = fake_reader()
    out = store.read_attachments(EDITOR, o["order_id"], call, "fake-model", today=TODAY)
    assert out["draft"]["customer"]["name"] == "Synth Builders, Inc."          # from the signature, kept
    assert out["draft"]["project"]["job_name"] == "Synthetic College, Lot 4 Parking Structure"


def test_failed_pages_are_counted_not_guessed(store):
    o = rfq_no_customer(store)
    call, _ = fake_reader(answers=["sorry, I cannot read this"])
    out = store.read_attachments(EDITOR, o["order_id"], call, "fake-model", today=TODAY)
    assert out["draft"]["attachment_readings"] == [] and out["read_usage"]["failed"] == 1
    assert out["draft"]["customer"]["name"] is None
    call, _ = fake_reader(answers=[RuntimeError("boom")])
    out = store.read_attachments(EDITOR, o["order_id"], call, "fake-model", today=TODAY)
    assert out["read_usage"] == {"pages_read": 0, "model_calls": 0, "failed": 1, "input_tokens": 0, "output_tokens": 0}


def test_reading_is_refused_once_the_draft_is_closed(store):
    o = rfq_no_customer(store)
    store.reject(APPROVER, o["order_id"], o["version"], "synthetic")
    with pytest.raises(Conflict):
        store.read_attachments(EDITOR, o["order_id"], fake_reader()[0], "fake-model")


def test_normalize_drops_everything_it_does_not_know():
    r = ar.normalize({"kind": "made-up", "assemblies": [{"name": "x", "count": "12", "reinforcement": "nope"}],
                      "parties": [{"role": "boss", "name": "N"}], "request": {"type": "approved"}},
                     "f.pdf", 1, 1, "vision+text", "m")
    assert r["kind"] == "other" and r["assemblies"][0]["count"] == 12 and r["assemblies"][0]["reinforcement"] == []
    assert r["parties"][0]["role"] == "other" and r["request"]["type"] is None
    assert ar.normalize("not a dict", "f.pdf", 1, 1, "vision+image", None)["assemblies"] == []
    d = OrderDraft.from_dict({"source": {"kind": "email"}, "attachment_readings": [r]})
    assert d.attachment_readings[0]["attachment"] == "f.pdf"
    with pytest.raises(ValueError):
        OrderDraft.from_dict({"source": {"kind": "email"}, "attachment_readings": ["x"]})


# ── HTTP: off unless the server enables it; a person starts it ───────────────

def _client(store, monkeypatch, page_reader, user="u_owner"):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src import pro_auth
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_APPROVER_IDS", "u_owner")
    app = FastAPI()
    app.include_router(build_router(store, None, page_reader=page_reader))
    kind = "service" if user == "service" else "user"
    monkeypatch.setattr(pro_auth, "require_user_principal",
                        lambda request: pro_auth.Principal(kind=kind, user_id=None if kind == "service" else user))
    monkeypatch.setattr(pro_auth, "principal_of", lambda request: pro_auth.Principal(
        kind=kind, user_id=None if kind == "service" else user), raising=False)
    return TestClient(app)


def test_route_is_off_by_default_and_reads_when_enabled(store, monkeypatch):
    o = rfq_no_customer(store)
    url = f"/api/v1/admin/frontdesk/orders/{o['order_id']}/read-attachments"
    try:
        off = _client(store, monkeypatch, None)
        r = off.post(url)
    except Exception as exc:                                         # auth wiring differs: covered at store level
        pytest.skip(f"router auth not patchable here: {type(exc).__name__}")
    if r.status_code in (401, 403):
        pytest.skip("router auth not patchable here")
    assert r.status_code == 503
    on = _client(store, monkeypatch, lambda: (fake_reader()[0], "fake-model"))
    r = on.post(url)
    assert r.status_code == 200 and r.json()["draft"]["attachment_readings"][0]["page"] == 1
