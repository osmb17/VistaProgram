"""Front Desk -> Send to PRO Takeoff (synthetic PDFs only; no model calls)."""
import asyncio
import hashlib
import sqlite3
from email.message import EmailMessage

import fitz  # type: ignore
import pytest

from src.frontdesk import backup as fb
from src.frontdesk import pro_takeoff
from src.frontdesk.pro_takeoff import ProJobs, send_to_pro
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict, FrontDeskError,
                                    FrontDeskStore, Forbidden, NotFound)

BASE = "/api/v1/admin/frontdesk/orders"
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
SERVICE = Actor("service", frozenset({ROLE_EDITOR}), is_human=False)


def synthetic_pdf(label: str = "SYNTHETIC DRAWING S-1") -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), label)
    data = doc.tobytes()
    doc.close()
    return data


PDF = synthetic_pdf()


def eml(attachments) -> bytes:
    m = EmailMessage()
    m["From"] = "Jo Example <jo@example-builders.test>"
    m["To"] = "bids@vista.test"
    m["Subject"] = "RFQ - Maple St pier cages (SYNTHETIC)"
    m["Message-ID"] = "<synthetic-takeoff@example-builders.test>"
    m["Date"] = "Mon, 01 Jan 2030 08:00:00 -0800"
    m.set_content("Please quote the attached drawings.\nCustomer: SYNTHETIC BUILDERS\n")
    for name, ctype, data in attachments:
        main, sub = ctype.split("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return bytes(m)


RFQ = eml([("S-1 cages.pdf", "application/pdf", PDF), ("notes.txt", "text/plain", b"call Jo")])


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def fake_pro(tmp_path, tamper: bool = False):
    """Stands in for PRO's upload path: writes the input file like PRO does."""
    jobs = {}

    async def create(principal, request, filename, data):
        jid = f"job_{tmp_path.name}_{len(jobs) + 1}"
        p = tmp_path / jid / filename
        p.parent.mkdir(parents=True)
        p.write_bytes(data + (b"x" if tamper else b""))
        jobs[jid] = {"job_id": jid, "status": "queued", "pdf_path": str(p), "filename": filename}
        return jobs[jid]

    return ProJobs(create=create, get=jobs.get), jobs


def send(store, pro, actor, oid, idx):
    return asyncio.run(send_to_pro(store, pro, actor, None, None, oid, idx))


# ── store + orchestration ────────────────────────────────────────────────────

def test_links_when_sha_matches_and_audits_who_and_when(store, tmp_path):
    o = store.intake_email(EDITOR, RFQ)
    oid = o["order_id"]
    pro, jobs = fake_pro(tmp_path)
    res = send(store, pro, EDITOR, oid, 0)
    link = res["link"]
    assert res["existing"] is False and link["status"] == "linked"
    assert link["pro_job_id"] in jobs and link["attachment_sha256"] == hashlib.sha256(PDF).hexdigest()
    assert link["pro_input_sha256"] == link["attachment_sha256"]
    assert link["requested_by"] == "u_editor" and link["requested_at"] and link["finished_at"]
    acts = [(e["action"], e["actor"]) for e in store.audit(oid)]
    assert ("pro_takeoff_requested", "u_editor") in acts and ("pro_takeoff_linked", "u_editor") in acts
    linked = [e for e in store.audit(oid) if e["action"] == "pro_takeoff_linked"][0]
    assert linked["details"]["extract"] is False and linked["details"]["sha256_match"] is True
    # original bytes untouched; order fields untouched (nothing copied back)
    assert store.attachment(oid, 0)["data"] == PDF
    assert store.get(oid)["draft"] == o["draft"] and store.get(oid)["status"] == o["status"]


def test_repeat_click_returns_same_job_and_makes_no_second_upload(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    pro, jobs = fake_pro(tmp_path)
    first = send(store, pro, EDITOR, oid, 0)["link"]
    again = send(store, pro, APPROVER, oid, 0)
    assert again["existing"] is True and again["link"]["pro_job_id"] == first["pro_job_id"]
    assert len(jobs) == 1 and len(store.pro_links(oid)) == 1


def test_concurrent_claim_refused_and_crashed_claim_can_be_retried(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    store.claim_pro_takeoff(EDITOR, oid, 0)                     # upload "in flight"
    with pytest.raises(Conflict):
        store.claim_pro_takeoff(EDITOR, oid, 0)
    retry = store.claim_pro_takeoff(EDITOR, oid, 0, stale_after_s=0)   # earlier attempt crashed
    assert retry["existing"] is False
    states = [x["status"] for x in store.pro_links(oid)]
    assert states == ["failed", "pending"]
    assert store.pro_links(oid)[0]["failure"].startswith("abandoned")


def test_sha_mismatch_is_refused_recorded_and_retryable(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    bad, _ = fake_pro(tmp_path / "bad", tamper=True)
    with pytest.raises(FrontDeskError) as ei:
        send(store, bad, EDITOR, oid, 0)
    assert ei.value.status_code == 409
    [failed] = store.pro_links(oid)
    assert failed["status"] == "failed" and failed["pro_job_id"] == "job_bad_1"
    assert failed["failure"].startswith("sha256_mismatch")
    ev = store.audit(oid)[-1]
    assert ev["action"] == "pro_takeoff_failed" and ev["details"]["sha256_match"] is False
    good, _ = fake_pro(tmp_path / "good")
    assert send(store, good, EDITOR, oid, 0)["link"]["status"] == "linked"


def test_upload_error_closes_the_claim(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]

    async def boom(*a):
        raise RuntimeError("PRO down")

    with pytest.raises(RuntimeError):
        send(store, ProJobs(create=boom, get=lambda j: None), EDITOR, oid, 0)
    [x] = store.pro_links(oid)
    assert x["status"] == "failed" and x["failure"].startswith("upload_failed")


def test_only_pdfs_real_attachments_open_orders_and_people(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    with pytest.raises(FrontDeskError, match="Only PDF"):
        store.claim_pro_takeoff(EDITOR, oid, 1)                 # the .txt
    with pytest.raises(NotFound):
        store.claim_pro_takeoff(EDITOR, oid, 9)
    with pytest.raises(Forbidden):
        store.claim_pro_takeoff(SERVICE, oid, 0)                # never a service key
    with pytest.raises(Forbidden):
        store.claim_pro_takeoff(Actor("u_none", frozenset()), oid, 0)
    o = store.get(oid)
    store.reject(APPROVER, oid, o["version"], "synthetic")
    with pytest.raises(Conflict):
        store.claim_pro_takeoff(EDITOR, oid, 0)
    assert store.pro_links(oid) == []


def test_finished_links_are_permanent(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    send(store, fake_pro(tmp_path)[0], EDITOR, oid, 0)
    with sqlite3.connect(store.db_path) as c:
        for sql in ("UPDATE fd_pro_links SET pro_job_id='other'", "DELETE FROM fd_pro_links"):
            with pytest.raises(sqlite3.DatabaseError, match="permanent"):
                c.execute(sql)
    with pytest.raises(Conflict):
        store.finish_pro_takeoff(EDITOR, store.pro_links(oid)[0]["link_id"],
                                 pro_job_id="x", pro_input_sha256="y")


def test_backup_counts_cover_links(store, tmp_path):
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    before = fb.summary(store.db_path)
    assert before["pro_links"] == 0
    send(store, fake_pro(tmp_path)[0], EDITOR, oid, 0)
    after = fb.summary(store.db_path)
    assert after["pro_links"] == 1 and after["pro_links_sha256"] != before["pro_links_sha256"]
    copy = fb.backup(store.db_path, tmp_path / "bk")
    assert fb.summary(copy)["pro_links_sha256"] == after["pro_links_sha256"]


def test_status_view_reads_only_job_status(tmp_path):
    link = {"pro_job_id": "j1"}
    pro = ProJobs(create=None, get=lambda j: {"status": "rendered", "message": "Sheets ready",
                                              "page_count": 3, "updated_at": "t",
                                              "barlist": "must not leak"})
    v = pro_takeoff.with_pro_status(link, pro)["pro"]
    assert v == {"status": "rendered", "label": pro_takeoff.STATUS_LABELS["rendered"],
                 "message": "Sheets ready", "page_count": 3, "updated_at": "t"}
    assert pro_takeoff.with_pro_status(link, ProJobs(None, lambda j: None))["pro"]["status"] == "missing"


# ── HTTP: real PRO upload path ───────────────────────────────────────────────

def _env(**extra):
    return dict(CNSTRUCT_FRONTDESK_ENABLED="1", CNSTRUCT_ADMIN_IDS="admin_d,user_b,user_a",
                CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d", CNSTRUCT_FRONTDESK_EDITOR_IDS="user_b", **extra)


def _intake(c, who="admin_d"):
    from tests.pro_auth_support import bearer
    r = c.post(f"{BASE}/email", headers=bearer(who),
               files={"file": ("rfq.eml", RFQ, "message/rfc822")})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


def test_http_send_creates_render_only_pro_job_with_identical_input(monkeypatch, tmp_path):
    from src import pro_auth
    from tests.pro_auth_support import bearer, secured_client

    def no_paid(*a, **k):
        raise AssertionError("Send to PRO must never pass the paid gate")

    # paid PRO operations switched off on the server: the send still works
    with secured_client(monkeypatch, tmp_path, **_env(CNSTRUCT_PRO_PAID_DISABLED="1")) as c:
        monkeypatch.setattr(pro_auth, "check_paid", no_paid)
        oid = _intake(c)
        r = c.post(f"{BASE}/{oid}/attachments/0/pro-takeoff", headers=bearer("user_b"))
        assert r.status_code == 200, r.text
        link = r.json()["link"]
        assert link["status"] == "linked" and r.json()["existing"] is False
        assert link["requested_by_label"] == "Editor"
        job = c.store.get_job(link["pro_job_id"])
        assert job["owner_source"] == "frontdesk" and job["owner_id"] == "user_b"
        with open(job["pdf_path"], "rb") as fh:
            assert fh.read() == PDF                                    # the original bytes
        assert len(c.enqueued) == 1 and c.enqueued[0]["render_only"] is True
        # repeat click: same job, no second upload
        r2 = c.post(f"{BASE}/{oid}/attachments/0/pro-takeoff", headers=bearer("admin_d"))
        assert r2.json()["existing"] is True and r2.json()["link"]["pro_job_id"] == link["pro_job_id"]
        assert len(c.enqueued) == 1
        # status display + Open in PRO targets the linked job
        lst = c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("admin_d")).json()["links"]
        assert [x["pro_job_id"] for x in lst] == [link["pro_job_id"]]
        assert lst[0]["pro"]["status"] in ("queued", "processing")   # preview mode runs in-process
        got = c.get(f"/api/v1/jobs/{link['pro_job_id']}", headers=bearer("user_b"))
        assert got.status_code == 200 and got.json()["job_id"] == link["pro_job_id"]
        # the order's original attachment is still byte-identical
        att = c.get(f"{BASE}/{oid}/attachments/0", headers=bearer("admin_d"))
        assert att.content == PDF


def test_http_sha_mismatch_rejected(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        monkeypatch.setattr(pro_takeoff, "_file_sha256", lambda p: "0" * 64)
        oid = _intake(c)
        r = c.post(f"{BASE}/{oid}/attachments/0/pro-takeoff", headers=bearer("admin_d"))
        assert r.status_code == 409 and "SHA-256" in r.json()["detail"]
        [x] = c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("admin_d")).json()["links"]
        assert x["status"] == "failed" and x["failure"].startswith("sha256_mismatch")


def test_http_unauthorized(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        url = f"{BASE}/{oid}/attachments/0/pro-takeoff"
        assert c.post(url).status_code == 401
        assert c.post(url, headers=bearer("free_c")).status_code == 403       # not staff
        assert c.post(url, headers=bearer("user_a")).status_code == 403      # staff, no Front Desk role
        assert c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("user_a")).status_code == 403
        assert c.enqueued == []
        assert c.post(f"{BASE}/{oid}/attachments/1/pro-takeoff",
                      headers=bearer("admin_d")).status_code == 400            # not a PDF
        assert c.post(f"{BASE}/nope/attachments/0/pro-takeoff",
                      headers=bearer("admin_d")).status_code == 404


def test_plain_upload_route_unchanged(monkeypatch, tmp_path):
    """/jobs/upload still runs the paid gate when extract=true and skips it on extract=false."""
    from tests.pro_auth_support import bearer, secured_client
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_PRO_PAID_DISABLED="1") as c:
        files = {"file": ("plan.pdf", PDF, "application/pdf")}
        r = c.post("/api/v1/jobs/upload", headers=bearer("user_a"), files=files)
        assert r.status_code == 503                                     # paid gate
        r = c.post("/api/v1/jobs/upload", headers=bearer("user_a"), files=files, data={"extract": "false"})
        assert r.status_code == 200 and r.json()["status"] in ("queued", "processing")
        assert c.enqueued[-1]["render_only"] is True
        assert c.store.get_job(r.json()["job_id"])["owner_source"] == "upload"
