"""Front Desk -> Send to PRO Takeoff (synthetic PDFs only; no model calls)."""
import asyncio
import hashlib
import sqlite3
from collections import namedtuple
from email.message import EmailMessage

import fitz  # type: ignore
import pytest

from src.frontdesk import backup as fb
from src.frontdesk import marked_copies, pro_takeoff
from src.frontdesk.marked_copies import MarkedCopyStore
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


def send(store, pro, actor, oid, idx, **kw):
    return asyncio.run(send_to_pro(store, pro, actor, None, None, oid, idx, **kw))


def marked_pdf(note: str) -> bytes:
    """The synthetic drawing with one text-box markup, as a marked copy holds it."""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "SYNTHETIC DRAWING S-1")
    page.add_freetext_annot(fitz.Rect(72, 100, 300, 140), note)
    data = doc.tobytes()
    doc.close()
    return data


MARKED = marked_pdf("check cover")          # built once: fitz output is not byte-stable
MARKED_2 = marked_pdf("verify ties")

Usage = namedtuple("Usage", "total used free")


def roomy_disk(path):                       # never this machine's real free space
    return Usage(10**12, 10**11, 9 * 10**11)


@pytest.fixture
def mc(store, tmp_path):
    return MarkedCopyStore(store, tmp_path / "marked", disk_usage=roomy_disk)


def marked_order(store, mc, *versions: bytes) -> str:
    """An RFQ whose PDF (attachment 0) has marked copy 1, one stored version per item."""
    oid = store.intake_email(EDITOR, RFQ)["order_id"]
    for base, data in enumerate(versions):
        mc.save(EDITOR, oid, 0, copy=1, base_version=base, data=data)
    return oid


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


# ── a marked copy as the source (storage numbers: stored versions start at 1) ─

def test_marked_copy_gets_its_own_link(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)
    pro, jobs = fake_pro(tmp_path)
    orig = send(store, pro, EDITOR, oid, 0)["link"]
    res = send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 1))
    link = res["link"]
    assert res["existing"] is False and orig["status"] == "linked" and link["status"] == "linked"
    assert link["link_id"] != orig["link_id"] and link["pro_job_id"] != orig["pro_job_id"]
    stored_sha = mc.summary(oid, 0)["copies"][0]["versions"][0]["sha256"]
    with open(jobs[link["pro_job_id"]]["pdf_path"], "rb") as fh:
        assert sha256_hex(fh.read()) == stored_sha == sha256_hex(MARKED)
    with open(jobs[orig["pro_job_id"]]["pdf_path"], "rb") as fh:
        assert fh.read() == PDF
    assert jobs[orig["pro_job_id"]]["filename"] == "S-1 cages.pdf"
    assert jobs[link["pro_job_id"]]["filename"] == "Marked copy 1 v2 - S-1 cages.pdf"   # app numbering
    assert (link["source_copy"], link["source_version"]) == (1, 1)
    assert link["attachment_sha256"] == link["pro_input_sha256"] == stored_sha
    assert (orig["source_copy"], orig["source_version"]) == (None, None)
    assert orig["attachment_sha256"] == sha256_hex(PDF)
    assert [x["status"] for x in store.pro_links(oid)] == ["linked", "linked"]
    assert store.attachment(oid, 0)["data"] == PDF                   # the original is untouched


def test_repeat_marked_send_returns_existing(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED, MARKED_2)
    pro, jobs = fake_pro(tmp_path)
    first = send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 1))["link"]
    again = send(store, pro, APPROVER, oid, 0, marked=mc, source=(1, 1))
    assert again["existing"] is True and again["link"]["link_id"] == first["link_id"]
    assert again["link"]["pro_job_id"] == first["pro_job_id"] and len(jobs) == 1
    # another version of the same copy is another source: its own link and job
    v2 = send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 2))
    assert v2["existing"] is False and v2["link"]["link_id"] != first["link_id"]
    assert (v2["link"]["source_copy"], v2["link"]["source_version"]) == (1, 2)
    assert v2["link"]["attachment_sha256"] == sha256_hex(MARKED_2)
    assert len(jobs) == 2 and len(store.pro_links(oid)) == 2
    # PRO names use the app's numbering: stored version k is shown as k+1
    assert jobs[v2["link"]["pro_job_id"]]["filename"] == "Marked copy 1 v3 - S-1 cages.pdf"


MARKED_3 = marked_pdf("conflict copy note")


def test_copy_and_version_are_never_swapped(store, mc, tmp_path):
    """(1, 2) and (2, 1) are different sources: a lookup or route that swaps
    copy and version, or keys on the version only, would mix them up."""
    oid = marked_order(store, mc, MARKED, MARKED_2)                  # copy 1: v1, v2
    assert mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=MARKED_3)["copy"] == 2   # copy 2: v1
    pro, jobs = fake_pro(tmp_path)
    links = {}
    for src_, data in (((1, 1), MARKED), ((1, 2), MARKED_2), ((2, 1), MARKED_3)):
        res = send(store, pro, EDITOR, oid, 0, marked=mc, source=src_)
        assert res["existing"] is False, src_
        link = res["link"]
        assert (link["source_copy"], link["source_version"]) == src_
        assert link["attachment_sha256"] == sha256_hex(data)
        with open(jobs[link["pro_job_id"]]["pdf_path"], "rb") as fh:
            assert fh.read() == data
        links[src_] = link["link_id"]
    for src_ in links:                                               # repeats find their own link
        assert send(store, pro, EDITOR, oid, 0, marked=mc, source=src_)["link"]["link_id"] == links[src_]
    assert len(jobs) == 3


def test_stale_retry_of_the_original_leaves_a_pending_marked_send_alone(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)
    m = store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED)["link"]
    o = store.claim_pro_takeoff(EDITOR, oid, 0)["link"]
    retry = store.claim_pro_takeoff(EDITOR, oid, 0, stale_after_s=0)["link"]   # the original's attempt crashed
    assert {x["link_id"]: x["status"] for x in store.pro_links(oid)} == {
        m["link_id"]: "pending", o["link_id"]: "failed", retry["link_id"]: "pending"}
    [ev] = [e for e in store.audit(oid) if e["action"] == "pro_takeoff_failed"]
    assert ev["details"]["link_id"] == o["link_id"] and ev["details"]["source_copy"] is None
    done = store.finish_pro_takeoff(EDITOR, m["link_id"], pro_job_id="job_marked",
                                    pro_input_sha256=sha256_hex(MARKED))
    assert done["status"] == "linked"


def test_tampered_marked_file_is_refused(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)
    pro, jobs = fake_pro(tmp_path)
    [f] = mc.files_dir.glob("*.pdf")
    f.write_bytes(MARKED_2)                                          # the stored file was changed
    with pytest.raises(Conflict):
        send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 1))
    assert jobs == {} and store.pro_links(oid) == []
    # the claim checks the bytes itself too: what it is given must hash to the version
    with pytest.raises(Conflict, match="SHA-256"):
        store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED_2)
    assert store.pro_links(oid) == []


def test_marked_source_needs_the_switch(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)                            # a stored version exists
    pro, jobs = fake_pro(tmp_path)
    with pytest.raises(NotFound, match="^Marked copies are not enabled.$"):
        send(store, pro, EDITOR, oid, 0, source=(1, 1))
    assert jobs == {} and store.pro_links(oid) == []


def test_original_link_digest_unchanged(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)
    pro, _ = fake_pro(tmp_path)
    orig = send(store, pro, EDITOR, oid, 0)["link"]
    send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 1))
    conn = sqlite3.connect(store.db_path)
    try:
        digests = fb._inspect(conn)["pro_links"]
    finally:
        conn.close()
    idx, status, job = 0, "linked", orig["pro_job_id"]
    want = hashlib.sha256(f"{oid}\0{idx}\0{sha256_hex(PDF)}\0{status}\0{job}".encode()).hexdigest()
    assert len(digests) == 2 and digests[orig["link_id"]] == want


@pytest.mark.parametrize("pending_source", ["original", "marked"])
def test_pending_send_of_one_source_leaves_the_other_alone(store, mc, tmp_path, pending_source):
    """One source's upload in flight neither blocks nor fails a send of the other."""
    oid = marked_order(store, mc, MARKED)
    as_marked = {"source": (1, 1), "source_data": MARKED}
    pending = store.claim_pro_takeoff(EDITOR, oid, 0,
                                      **(as_marked if pending_source == "marked" else {}))["link"]
    pro, _ = fake_pro(tmp_path)
    other = send(store, pro, EDITOR, oid, 0,
                 **({"marked": mc, "source": (1, 1)} if pending_source == "original" else {}))
    assert other["existing"] is False and other["link"]["status"] == "linked"
    assert {x["link_id"]: (x["status"], x["failure"]) for x in store.pro_links(oid)} == {
        pending["link_id"]: ("pending", None), other["link"]["link_id"]: ("linked", None)}
    done = store.finish_pro_takeoff(EDITOR, pending["link_id"], pro_job_id="job_first",
                                    pro_input_sha256=sha256_hex(MARKED if pending_source == "marked"
                                                                else PDF))
    assert done["status"] == "linked"
    assert {x["source_copy"]: x["status"] for x in store.pro_links(oid)} == {None: "linked", 1: "linked"}
    assert "pro_takeoff_failed" not in [e["action"] for e in store.audit(oid)]


def test_stale_claim_abandon_only_touches_the_same_source(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED, MARKED_2)
    o = store.claim_pro_takeoff(EDITOR, oid, 0)["link"]
    # every pending claim counts as crashed here (stale_after_s=0), yet none of
    # these three sends may abandon another source's pending link
    m1 = store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED,
                                 stale_after_s=0)["link"]
    m2 = store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 2), source_data=MARKED_2,
                                 stale_after_s=0)["link"]
    assert [x["status"] for x in store.pro_links(oid)] == ["pending"] * 3
    with pytest.raises(Conflict):                                    # same source, still in flight
        store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED)
    retry = store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED,
                                    stale_after_s=0)["link"]         # (1, 1)'s attempt crashed
    assert {x["link_id"]: x["status"] for x in store.pro_links(oid)} == {
        o["link_id"]: "pending", m1["link_id"]: "failed", m2["link_id"]: "pending",
        retry["link_id"]: "pending"}
    assert next(x for x in store.pro_links(oid) if x["link_id"] == m1["link_id"])[
        "failure"].startswith("abandoned")
    [ev] = [e for e in store.audit(oid) if e["action"] == "pro_takeoff_failed"]
    assert ev["details"]["link_id"] == m1["link_id"]
    assert (ev["details"]["source_copy"], ev["details"]["source_version"]) == (1, 1)


def test_send_audits_its_source(store, mc, tmp_path):
    oid = marked_order(store, mc, MARKED)
    pro, _ = fake_pro(tmp_path)
    o = send(store, pro, EDITOR, oid, 0)["link"]
    m = send(store, pro, EDITOR, oid, 0, marked=mc, source=(1, 1))["link"]
    ev = {(e["action"], e["details"]["link_id"]): e["details"] for e in store.audit(oid)
          if e["action"].startswith("pro_takeoff")}
    for action in ("pro_takeoff_requested", "pro_takeoff_linked"):
        d = ev[(action, o["link_id"])]
        assert (d["source_copy"], d["source_version"], d["attachment_sha256"]) == (None, None, sha256_hex(PDF))
        d = ev[(action, m["link_id"])]
        assert (d["source_copy"], d["source_version"], d["attachment_sha256"]) == (1, 1, sha256_hex(MARKED))


def test_marked_send_links_only_the_marked_bytes(store, mc, tmp_path):
    """A PRO job whose input is the original, when the marked copy was sent, is not linked."""
    oid = marked_order(store, mc, MARKED)
    jobs = {}

    async def wrong_file(principal, request, filename, data):
        p = tmp_path / "mixup" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(PDF)
        jobs["job_mixup"] = {"job_id": "job_mixup", "status": "queued", "pdf_path": str(p)}
        return jobs["job_mixup"]

    with pytest.raises(FrontDeskError, match="marked copy") as ei:
        send(store, ProJobs(create=wrong_file, get=jobs.get), EDITOR, oid, 0, marked=mc, source=(1, 1))
    assert ei.value.status_code == 409
    [x] = store.pro_links(oid)
    assert x["status"] == "failed" and x["pro_job_id"] == "job_mixup"
    assert x["failure"] == "sha256_mismatch: the PRO job input does not match the marked copy"
    assert (x["source_copy"], x["source_version"]) == (1, 1)
    good, _ = fake_pro(tmp_path / "good")                            # a retry of the same source links
    assert send(store, good, EDITOR, oid, 0, marked=mc, source=(1, 1))["link"]["status"] == "linked"


def test_marked_claim_needs_a_stored_version_and_its_bytes(store, mc):
    oid = marked_order(store, mc, MARKED)
    for source in [(1, 2), (2, 1), (0, 0), (0, 1), (1, 0)]:          # (0, 0) is never "the original"
        with pytest.raises(NotFound, match="No such marked copy"):
            store.claim_pro_takeoff(EDITOR, oid, 0, source=source, source_data=MARKED)
    with pytest.raises(ValueError):                                  # a source needs its bytes
        store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1))
    with pytest.raises(ValueError):                                  # and bytes need their source
        store.claim_pro_takeoff(EDITOR, oid, 0, source_data=MARKED)
    with pytest.raises(Forbidden):                                   # never a service key
        store.claim_pro_takeoff(SERVICE, oid, 0, source=(1, 1), source_data=MARKED)
    o = store.get(oid)
    store.reject(APPROVER, oid, o["version"], "synthetic")
    with pytest.raises(Conflict):                                    # nor from a rejected order
        store.claim_pro_takeoff(EDITOR, oid, 0, source=(1, 1), source_data=MARKED)
    assert store.pro_links(oid) == []


# ── HTTP: real PRO upload path ───────────────────────────────────────────────

def _env(**extra):
    return dict(CNSTRUCT_FRONTDESK_ENABLED="1", CNSTRUCT_ADMIN_IDS="admin_d,user_b,user_a",
                CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d", CNSTRUCT_FRONTDESK_EDITOR_IDS="user_b", **extra)


def _intake(c, who="admin_d", rfq=RFQ):
    from tests.pro_auth_support import bearer
    r = c.post(f"{BASE}/email", headers=bearer(who),
               files={"file": ("rfq.eml", rfq, "message/rfc822")})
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


HUGE = "99999999999999999999"          # above 2**63: SQLite cannot bind it


def _markup_on(monkeypatch):
    """Markup switched on for this test only, with the app's MarkedCopyStore
    built on a stubbed disk (never this machine's real free space)."""
    def build(*a, **k):
        return MarkedCopyStore(*a, disk_usage=roomy_disk, **k)

    monkeypatch.setattr(marked_copies, "MarkedCopyStore", build)
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "1")


def _save_marked(c, oid, data, base=0):
    from tests.pro_auth_support import bearer
    r = c.post(f"{BASE}/{oid}/attachments/0/marked-copies/1/versions?base_version={base}",
               headers={**bearer("user_b"), "Content-Type": "application/pdf"}, content=data)
    assert r.status_code == 200, r.text
    return r.json()


def test_http_send_marked_copy(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    _markup_on(monkeypatch)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        assert _save_marked(c, oid, MARKED)["version"] == 1          # stored version 1
        url = f"{BASE}/{oid}/attachments/0/pro-takeoff"
        orig = c.post(url, headers=bearer("user_b"))
        assert orig.status_code == 200, orig.text
        r = c.post(f"{url}?copy=1&version=1", headers=bearer("user_b"))
        assert r.status_code == 200, r.text
        link = r.json()["link"]
        assert r.json()["existing"] is False and link["status"] == "linked"
        assert (link["source_copy"], link["source_version"]) == (1, 1)
        assert link["attachment_sha256"] == sha256_hex(MARKED)
        assert link["pro_job_id"] != orig.json()["link"]["pro_job_id"]
        with open(c.store.get_job(link["pro_job_id"])["pdf_path"], "rb") as fh:
            assert fh.read() == MARKED                               # the marked bytes, unchanged
        assert len(c.enqueued) == 2 and all(e["render_only"] for e in c.enqueued)
        again = c.post(f"{url}?copy=1&version=1", headers=bearer("admin_d"))
        assert again.status_code == 200 and again.json()["existing"] is True
        assert again.json()["link"]["link_id"] == link["link_id"] and len(c.enqueued) == 2
        # the route passes copy and version through unswapped: (1, 2) and (2, 1) differ
        _save_marked(c, oid, MARKED_2, base=1)                       # copy 1 v2
        assert _save_marked(c, oid, MARKED_3, base=1)["copy"] == 2   # copy 2 v1 (conflict copy)
        for copy_, version_, data in ((1, 2, MARKED_2), (2, 1, MARKED_3)):
            x = c.post(f"{url}?copy={copy_}&version={version_}", headers=bearer("user_b")).json()["link"]
            assert (x["source_copy"], x["source_version"]) == (copy_, version_)
            assert x["attachment_sha256"] == sha256_hex(data)
        lst = c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("admin_d")).json()["links"]
        assert [(x["source_copy"], x["source_version"]) for x in lst] == [
            (None, None), (1, 1), (1, 2), (2, 1)]
        assert c.get(f"{BASE}/{oid}/attachments/0", headers=bearer("admin_d")).content == PDF


@pytest.mark.parametrize("att_name", ["S-1 cages.pdf", "plans/S-1 cages.pdf"])
def test_http_original_and_marked_in_the_same_second_get_separate_jobs(monkeypatch, tmp_path, att_name):
    """PRO names a job after its upload second and the file name: a marked
    copy is uploaded under its own name, so sending both in one second can
    neither collide nor overwrite the original job's input file. A "/" in the
    attachment's name (PRO keeps only the part after it) must not undo that."""
    import datetime as dt

    from src import cnstruct_api
    from tests.pro_auth_support import bearer, secured_client

    class FrozenSecond(dt.datetime):
        @classmethod
        def utcnow(cls):
            return dt.datetime(2030, 1, 1, 8, 0, 0)

    _markup_on(monkeypatch)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c, rfq=eml([(att_name, "application/pdf", PDF)]))
        assert c.get(f"{BASE}/{oid}/sources", headers=bearer("admin_d")).json()[
            "sources"][0]["attachments"][0]["filename"] == att_name        # stored as sent
        _save_marked(c, oid, MARKED)
        monkeypatch.setattr(cnstruct_api, "datetime", FrozenSecond)
        url = f"{BASE}/{oid}/attachments/0/pro-takeoff"
        o = c.post(url, headers=bearer("user_b"))
        m = c.post(f"{url}?copy=1&version=1", headers=bearer("user_b"))
        assert (o.status_code, m.status_code) == (200, 200), m.text
        oj = c.store.get_job(o.json()["link"]["pro_job_id"])
        mj = c.store.get_job(m.json()["link"]["pro_job_id"])
        assert oj["job_id"] != mj["job_id"]
        assert oj["filename"] == "S-1_cages.pdf"                      # the original's name, as before
        assert mj["filename"] == "Marked_copy_1_v2_-_S-1_cages.pdf"
        with open(oj["pdf_path"], "rb") as fh:
            assert fh.read() == PDF
        with open(mj["pdf_path"], "rb") as fh:
            assert fh.read() == MARKED


def test_http_marked_source_is_both_or_neither_and_bounded(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    _markup_on(monkeypatch)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        _save_marked(c, oid, MARKED)
        url = f"{BASE}/{oid}/attachments/0/pro-takeoff"
        for query in ("?copy=1", "?version=1"):                      # one alone never means the original
            r = c.post(url + query, headers=bearer("user_b"))
            assert r.status_code == 400, (query, r.status_code)
        bad = [f"{BASE}/{oid}/attachments/{HUGE}/pro-takeoff", f"{BASE}/{oid}/attachments/-1/pro-takeoff",
               f"{BASE}/{oid}/attachments/{2**31}/pro-takeoff",
               f"{url}?copy={HUGE}&version=1", f"{url}?copy=1&version={HUGE}",
               f"{url}?copy={2**31}&version=1", f"{url}?copy=0&version=1", f"{url}?copy=1&version=0",
               f"{url}?copy=-1&version=1", f"{url}?copy=x&version=1"]
        for u in bad:
            r = c.post(u, headers=bearer("user_b"))
            assert r.status_code == 422, (u, r.status_code)
        r = c.post(f"{url}?copy=1&version=2", headers=bearer("user_b"))
        assert (r.status_code, r.json()["detail"]) == (404, "No such marked copy.")
        assert c.enqueued == []
        assert c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("user_b")).json()["links"] == []


def test_http_marked_send_with_switch_off_is_404(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    monkeypatch.delenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", raising=False)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        url = f"{BASE}/{oid}/attachments/0/pro-takeoff"
        r = c.post(f"{url}?copy=1&version=1", headers=bearer("user_b"))
        assert (r.status_code, r.json()["detail"]) == (404, "Marked copies are not enabled.")
        assert c.enqueued == []
        assert c.get(f"{BASE}/{oid}/pro-takeoffs", headers=bearer("user_b")).json()["links"] == []
        assert c.post(url, headers=bearer("user_b")).json()["link"]["status"] == "linked"   # the original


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
