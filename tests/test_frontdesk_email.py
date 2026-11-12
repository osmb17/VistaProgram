"""Front Desk email intake: .eml body + attachments -> draft -> flags -> review.

Synthetic data only (built here), no network, no model call. Nothing is ever
sent to a customer or to Pinnacle.
"""
from __future__ import annotations

import hashlib
from datetime import date
from email.message import EmailMessage

import pytest

from src.frontdesk.email_intake import EmailIntakeError, parse_eml
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, FrontDeskError,
                                    FrontDeskStore)

TODAY = date(2030, 1, 1)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))

HEADER_BODY = """Customer: Example Builders Inc
Account #: EB-1001
Job: Maple St Retaining Wall
Job #: 24-117
PO: PO-5531
Phone: 555-010-0199
Delivery: 2030-11-12 7am-9am
Address: 123 Example Rd, Testville CA
Site contact: Sam (555-010-0100)
"""
ITEMS = """Items:
1) 40 pcs #5 Gr60 20'-0" straight
2) 24 pcs #4 Gr60 6'-6" shape 17 A=12" B=4'-0"
"""


def _pdf(text: str | None) -> bytes:
    """A one-page PDF: with a text layer (text) or image-only (None)."""
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    if text is None:
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), False)
        pix.clear_with(200)
        page.insert_image(fitz.Rect(50, 50, 250, 250), pixmap=pix)   # no text at all
    else:
        y = 72
        for line in text.splitlines():
            page.insert_text((72, y), line, fontsize=10)
            y += 14
    data = doc.tobytes()
    doc.close()
    return data


def _eml(body: str = HEADER_BODY + "\n" + ITEMS, *, html: str | None = None,
         attachments=(), subject="Rebar order - Maple St (SYNTHETIC)") -> bytes:
    m = EmailMessage()
    m["From"] = "Dana Example <dana@example-builders.test>"
    m["To"] = "orders@vista.test"
    m["Subject"] = subject
    m["Message-ID"] = "<synthetic-001@example-builders.test>"
    m["Date"] = "Mon, 01 Jan 2030 08:00:00 -0800"
    if html is not None:
        m.set_content(html, subtype="html")
    else:
        m.set_content(body)
    for name, ctype, data in attachments:
        main, sub = ctype.split("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return bytes(m)


def codes(issues):
    return {i["code"] for i in issues}


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


# ── parsing ──────────────────────────────────────────────────────────────────

def test_parse_headers_body_and_text_pdf_attachment():
    em = parse_eml(_eml(HEADER_BODY, attachments=[("order.pdf", "application/pdf", _pdf(ITEMS))]))
    assert em.from_addr == "dana@example-builders.test" and em.from_name == "Dana Example"
    assert em.subject.startswith("Rebar order") and em.message_id.startswith("<synthetic-001")
    [a] = em.attachments
    assert a.read_status == "read" and "40 pcs #5" in a.text
    assert a.sha256 == hashlib.sha256(a.data).hexdigest()
    t = em.extraction_text()
    assert "--- Attachment: order.pdf ---" in t and t.index("Customer:") < t.index("--- Attachment")


def test_scanned_pdf_and_photo_are_kept_but_not_read():
    em = parse_eml(_eml(attachments=[("scan.pdf", "application/pdf", _pdf(None)),
                                     ("photo.jpg", "image/jpeg", b"\xff\xd8\xff\xe0fakejpeg")]))
    scan, photo = em.attachments
    assert scan.read_status == "not_read" and "no text layer" in scan.read_note and scan.text is None
    assert photo.read_status == "unsupported" and photo.text is None
    assert "--- Attachment" not in em.extraction_text()       # nothing guessed from them


def test_html_only_email_body_is_read_as_text():
    html = "<html><body><p>" + HEADER_BODY.replace("\n", "<br>") + "</p><p>" + \
           ITEMS.replace("\n", "<br>") + "</p></body></html>"
    em = parse_eml(_eml(html=html))
    assert "Customer: Example Builders Inc" in em.body_text and "<" not in em.body_text


@pytest.mark.parametrize("raw", [b"", b"   ", b"just some text with no headers\n"])
def test_unusable_uploads_are_refused(raw):
    with pytest.raises(EmailIntakeError):
        parse_eml(raw)


# ── workflow ─────────────────────────────────────────────────────────────────

def test_email_with_order_in_body_becomes_a_reviewable_draft(store):
    o = store.intake_email(EDITOR, _eml(), today=TODAY)
    d = o["draft"]
    assert o["status"] == "needs_review"
    assert d["source"]["kind"] == "email" and d["source"]["subject"].startswith("Rebar order")
    assert d["source"]["source_ref"] == "<synthetic-001@example-builders.test>"
    assert d["customer"]["name"] == "Example Builders Inc"
    assert d["contact"]["email"] == "dana@example-builders.test"      # from the From header
    assert d["project"]["po_number"] == "PO-5531"
    assert [i["quantity"] for i in d["items"]] == [40, 24]
    assert d["provenance"]["contact.email"]["evidence"].startswith("From:")
    assert "attachment_not_read" not in codes(o["issues"])


def test_items_in_a_pdf_attachment_are_extracted(store):
    o = store.intake_email(EDITOR, _eml(HEADER_BODY, attachments=[
        ("order.pdf", "application/pdf", _pdf(ITEMS))]), today=TODAY)
    d = o["draft"]
    assert [i["bar_size"] for i in d["items"]] == ["#5", "#4"]
    [a] = d["source"]["attachments"]
    assert a["read_status"] == "read" and a["filename"] == "order.pdf" and a["text_chars"] > 0
    assert "items_missing" not in codes(o["issues"])


def test_unread_attachment_is_flagged_and_the_missing_items_are_too(store):
    o = store.intake_email(EDITOR, _eml(HEADER_BODY, attachments=[
        ("barlist-scan.pdf", "application/pdf", _pdf(None))]), today=TODAY)
    c = codes(o["issues"])
    assert {"attachment_not_read", "items_missing"} <= c
    msg = next(i for i in o["issues"] if i["code"] == "attachment_not_read")
    assert msg["severity"] == "review" and "barlist-scan.pdf" in msg["message"]
    assert msg["field"] == "source.attachments[0]"


def test_original_attachment_is_kept_byte_for_byte(store):
    pdf = _pdf(None)
    o = store.intake_email(EDITOR, _eml(attachments=[("scan.pdf", "application/pdf", pdf)]),
                           today=TODAY)
    a = store.attachment(o["order_id"], 0)
    assert a["data"] == pdf and a["filename"] == "scan.pdf"
    with pytest.raises(FrontDeskError):
        store.attachment(o["order_id"], 5)


def test_admin_corrects_the_draft_and_the_audit_records_it(store):
    o = store.intake_email(EDITOR, _eml(HEADER_BODY, attachments=[
        ("barlist-scan.pdf", "application/pdf", _pdf(None))]), today=TODAY)
    items = [{"line_no": 1, "quantity": 12, "bar_size": "#6", "grade": "60",
              "length_in": 240.0, "straight": True}]
    o2 = store.edit(EDITOR, o["order_id"], o["version"], {"items": items},
                    reason="read from the scanned barlist", today=TODAY)
    assert o2["draft"]["items"][0]["quantity"] == 12
    assert "items_missing" not in codes(o2["issues"])
    assert "attachment_not_read" in codes(o2["issues"])        # still needs acknowledging
    assert o2["draft"]["provenance"]["items[0]"]["method"] == "human"   # the added line
    actions = [e["action"] for e in store.audit(o["order_id"])]
    assert actions == ["received", "extracted", "validated", "edited"]


def test_reviewer_cannot_rewrite_what_was_received(store):
    o = store.intake_email(EDITOR, _eml(), today=TODAY)
    with pytest.raises(FrontDeskError):
        store.edit(EDITOR, o["order_id"], o["version"], {"source": {"subject": "changed"}})


def test_intake_needs_the_editor_role(store):
    with pytest.raises(FrontDeskError):
        store.intake_email(Actor("nobody"), _eml())


# ── HTTP ─────────────────────────────────────────────────────────────────────

def test_http_email_upload_and_attachment_download(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    base = "/api/v1/admin/frontdesk/orders"
    pdf = _pdf(ITEMS)
    eml = _eml(HEADER_BODY, attachments=[("order.pdf", "application/pdf", pdf)])
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_ADMIN_IDS="admin_d,user_b",
                        CNSTRUCT_FRONTDESK_EDITOR_IDS="user_b") as c:
        files = {"file": ("order.eml", eml, "message/rfc822")}
        assert c.post(f"{base}/email", files=files).status_code == 401
        assert c.post(f"{base}/email", files=files, headers=bearer("user_a")).status_code == 403
        r = c.post(f"{base}/email", files=files, headers=bearer("user_b"))
        assert r.status_code == 200, r.text
        oid = r.json()["order_id"]
        assert len(r.json()["draft"]["items"]) == 2
        r = c.get(f"{base}/{oid}/attachments/0", headers=bearer("user_b"))
        assert r.status_code == 200 and r.content == pdf
        assert r.headers["content-type"] == "application/octet-stream"
        assert "attachment" in r.headers["content-disposition"]
        assert c.get(f"{base}/{oid}/attachments/0", headers=bearer("user_a")).status_code == 403
        bad = {"file": ("x.eml", b"no headers here", "message/rfc822")}
        assert c.post(f"{base}/email", files=bad, headers=bearer("user_b")).status_code == 400
