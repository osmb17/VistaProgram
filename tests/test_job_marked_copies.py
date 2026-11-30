"""PDF Studio in Takeoff: marked copies saved on the job.

The original is never touched, saves are write-once versions, a stale save
forks a conflict copy, and only the job's owner (or an admin), signed in, can
open or save. Switch off = the routes do not exist.
"""
from __future__ import annotations

import collections
import sqlite3

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")
fitz = pytest.importorskip("fitz")

from src import job_marked_copies as jm  # noqa: E402
from tests.pro_auth_support import bearer, make_job, secured_client  # noqa: E402

A, B, ADMIN = bearer("user_a"), bearer("user_b"), bearer("admin_d")
ON = {"CNSTRUCT_TAKEOFF_PDF_STUDIO": "1"}
Usage = collections.namedtuple("Usage", "total used free")


def pdf(text: str = "marked") -> bytes:
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture()
def client(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, **ON) as c:
        make_job(c, "CN_A_job", "user_a")
        yield c


def save(c, body, base=0, copy=1, headers=A, job="CN_A_job"):
    return c.post(f"/api/v1/jobs/{job}/marked-copies/{copy}/versions?base_version={base}",
                  content=body, headers={**headers, "Content-Type": "application/pdf"})


# ── store ────────────────────────────────────────────────────────────────────

def _store(tmp_path, **kw):
    return jm.JobMarkedCopyStore(tmp_path / "t.db", tmp_path / "marked", **kw)


def test_versions_then_a_conflict_copy(tmp_path):
    s = _store(tmp_path)
    v1, v2, stale = pdf("one"), pdf("two"), pdf("stale")
    assert s.save("J", "plans.pdf", 1, 0, v1, user_id="u") == {
        "copy": 1, "version": 1, "conflict": False, "label": "plans.pdf"}
    assert s.save("J", "plans.pdf", 1, 1, v2, user_id="u")["version"] == 2
    out = s.save("J", "plans.pdf", 1, 1, stale, user_id="u")      # based on v1, latest is v2
    assert (out["copy"], out["version"], out["conflict"]) == (2, 1, True)
    assert s.read("J", 1) == v2 and s.read("J", 1, 1) == v1 and s.read("J", 2) == stale
    summ = s.summary("J")
    assert [len(c["versions"]) for c in summ["copies"]] == [2, 1]
    assert summ["copies"][1]["forked_from_copy"] == 1


def test_refusals_write_nothing(tmp_path):
    s = _store(tmp_path)
    for bad in (b"not a pdf", b"%PDF-1.4 broken"):
        with pytest.raises(jm.MarkedCopyError):
            s.save("J", "p.pdf", 1, 0, bad, user_id="u")
    with pytest.raises(jm.NotFound):
        s.save("J", "p.pdf", 2, 0, pdf(), user_id="u")            # no copy 2 yet
    with pytest.raises(jm.MarkedCopyError):
        s.save("J", "p.pdf", 1, 5, pdf(), user_id="u")            # unknown base
    with pytest.raises(jm.MarkedCopyError):
        s.save("J", "p.pdf", 1, 0, pdf(), user_id="")             # nobody signed in
    assert s.summary("J")["copies"] == [] and not (tmp_path / "marked").exists()


def test_disk_floor(tmp_path):
    s = _store(tmp_path, disk_usage=lambda p: Usage(1000, 850, 150))   # 15% free
    with pytest.raises(jm.StorageFull):
        s.save("J", "p.pdf", 1, 0, pdf(), user_id="u")
    assert s.summary("J")["copies"] == []


def test_rows_are_write_once_and_a_tampered_file_is_refused(tmp_path):
    s = _store(tmp_path)
    s.save("J", "p.pdf", 1, 0, pdf(), user_id="u")
    with sqlite3.connect(tmp_path / "t.db") as c:
        for sql in ("UPDATE job_marked_versions SET sha256='x'", "DELETE FROM job_marked_versions",
                    "DELETE FROM job_marked_copies"):
            with pytest.raises(sqlite3.DatabaseError):
                c.execute(sql)
    f = next((tmp_path / "marked").glob("*.pdf"))
    f.write_bytes(b"%PDF-1.4 swapped")
    with pytest.raises(jm.Conflict):
        s.read("J", 1)


def test_record_sent_names_the_newest_save(tmp_path):
    s = _store(tmp_path)
    assert s.record_sent("J")["version"] is None                  # nothing saved yet
    s.save("J", "p.pdf", 1, 0, pdf("a"), user_id="u")
    s.save("J", "p.pdf", 1, 1, pdf("b"), user_id="u")
    sent = s.record_sent("J")
    assert (sent["copy"], sent["version"]) == (1, 2)
    assert s.summary("J")["sent"]["version"] == 2


# ── routes ───────────────────────────────────────────────────────────────────

def test_switch_off_means_no_routes(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_TAKEOFF_PDF_STUDIO="") as c:
        make_job(c, "CN_A_job", "user_a")
        assert c.get("/api/v1/jobs/CN_A_job/source", headers=A).status_code == 404
        assert c.get("/api/v1/jobs/CN_A_job/marked-copies", headers=A).status_code == 404
        assert save(c, pdf()).status_code in (404, 405)
        # extraction still works with the switch off
        assert c.post("/api/v1/jobs/CN_A_job/extract", headers=A, json={}).status_code == 200


def test_owner_opens_the_original_and_saves_versions(client):
    r = client.get("/api/v1/jobs/CN_A_job/source", headers=A)
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "plans" not in r.headers["content-disposition"]        # neutral name only

    body = pdf("v1")
    assert save(client, body).json() == {"copy": 1, "version": 1, "conflict": False,
                                         "label": "plans.pdf"}
    assert save(client, pdf("v2"), base=1).json()["version"] == 2
    summ = client.get("/api/v1/jobs/CN_A_job/marked-copies", headers=A).json()
    assert summ["enabled"] is True and summ["latest"] == {"copy": 1, "version": 2}
    assert summ["sent"] is None
    assert "saved_by" not in summ["copies"][0]["versions"][0]     # a label, never a raw id
    got = client.get("/api/v1/jobs/CN_A_job/marked-copies/1/file?version=1", headers=A)
    assert got.content == body
    # the original on disk is untouched
    assert (client.tmp / "jobs" / "CN_A_job" / "plans.pdf").read_bytes() == b"%PDF-1.4 fake"


def test_only_the_owner_or_an_admin(client):
    save(client, pdf())
    for path in ("source", "marked-copies", "marked-copies/1/file"):
        assert client.get(f"/api/v1/jobs/CN_A_job/{path}", headers=B).status_code in (403, 404)
        assert client.get(f"/api/v1/jobs/CN_A_job/{path}").status_code == 401
        assert client.get(f"/api/v1/jobs/CN_A_job/{path}", headers=ADMIN).status_code == 200
    assert save(client, pdf("b"), base=1, headers=B).status_code in (403, 404)
    assert save(client, pdf("anon"), base=1, headers={}).status_code == 401
    assert save(client, pdf("admin"), base=1, headers=ADMIN).status_code == 200


def test_no_signed_link_and_no_service_key_can_save_or_read(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_SERVICE_KEY="svc-key", **ON) as c:
        make_job(c, "CN_A_job", "user_a")
        svc = {"X-Service-Key": "svc-key"}
        assert save(c, pdf(), headers=svc).status_code == 403
        links = c.get("/api/v1/jobs/CN_A_job/link-token", headers=A).json().get("links", {})
        assert not any("marked" in k or "source" in k for k in links)
        q = next(iter(links.values()))
        assert c.get(f"/api/v1/jobs/CN_A_job/source?{q}").status_code in (401, 403)


def test_bad_bodies_and_numbers(client):
    assert save(client, b"hello").status_code == 400
    assert save(client, pdf(), copy=0).status_code == 422
    assert save(client, pdf(), copy=2).status_code == 404
    assert save(client, pdf(), base=3).status_code == 400
    assert client.get("/api/v1/jobs/CN_A_job/marked-copies/1/file", headers=A).status_code == 404
    assert client.get("/api/v1/jobs/NOPE/marked-copies", headers=ADMIN).status_code == 404


def test_save_cap_follows_the_upload_cap(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_MAX_UPLOAD_MB="1", **ON) as c:
        make_job(c, "CN_A_job", "user_a")
        assert save(c, b"%PDF-" + b"0" * (3 * 1024 * 1024)).status_code == 413


def test_generate_barlist_records_the_marked_version_and_reads_the_original(client):
    save(client, pdf("v1"))
    save(client, pdf("v2"), base=1)
    assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A, json={}).status_code == 200
    sent = client.get("/api/v1/jobs/CN_A_job/marked-copies", headers=A).json()["sent"]
    assert (sent["copy"], sent["version"]) == (1, 2)
    # the queued job carries no marked copy: the pipeline reads the job's own PDF
    assert not any("marked" in str(v) for v in client.enqueued[0].values())
    # saves stay open after sending
    assert save(client, pdf("v3"), base=2).json()["version"] == 3
