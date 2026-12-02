"""PRO never reuses a job folder: same-second uploads and reprocesses get distinct ids."""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import pytest

from tests.pro_auth_support import bearer, make_job, secured_client

A = bearer("user_a")
FROZEN = _dt.datetime(2026, 11, 22, 10, 30, 0)
FROZEN_TS = "20261122_103000"
JOB_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,128}")


class _FrozenDatetime:
    @staticmethod
    def utcnow():
        return FROZEN


@pytest.fixture
def c(monkeypatch, tmp_path):
    from src import cnstruct_api
    with secured_client(monkeypatch, tmp_path) as client:
        monkeypatch.setattr(cnstruct_api, "datetime", _FrozenDatetime)
        yield client


def _upload(c, pdf: bytes, name: str = "sheet.pdf"):
    return c.post("/api/v1/jobs/upload", headers=A,
                  files={"file": (name, pdf, "application/pdf")}, data={"extract": "false"})


def test_same_second_same_name_uploads_get_distinct_jobs(c, minimal_pdf):
    pdf1 = minimal_pdf
    pdf2 = minimal_pdf + b"% second upload\n"
    r1, r2 = _upload(c, pdf1), _upload(c, pdf2)
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    id1, id2 = r1.json()["job_id"], r2.json()["job_id"]
    assert id2 == id1 + "_2"
    assert JOB_ID_RE.fullmatch(id1) and JOB_ID_RE.fullmatch(id2)
    for job_id, pdf in ((id1, pdf1), (id2, pdf2)):
        row = c.store.get_job(job_id)
        assert row is not None
        assert Path(row["out_dir"]).name == job_id
        assert Path(row["pdf_path"]).read_bytes() == pdf
    assert sorted(p.name for p in (c.tmp / "jobs").iterdir()) == sorted([id1, id2])


def test_single_upload_id_format_unchanged(c, minimal_pdf):
    from src.cnstruct_api import _make_job_id
    r = _upload(c, minimal_pdf)
    assert r.status_code == 200, r.text
    assert r.json()["job_id"] == _make_job_id(FROZEN_TS, "sheet")


def test_allocator_skips_existing_folder_and_existing_row(tmp_path):
    from src.cnstruct_api import _allocate_job_dir
    (tmp_path / "CN_x").mkdir()
    job_id, job_dir = _allocate_job_dir(tmp_path, "CN_x", lambda j: j == "CN_x_2")
    assert (job_id, job_dir) == ("CN_x_3", tmp_path / "CN_x_3")
    assert job_dir.is_dir()


def test_allocator_gives_up_after_the_cap(tmp_path):
    from src.cnstruct_api import _allocate_job_dir
    with pytest.raises(RuntimeError, match="could not allocate a job id"):
        _allocate_job_dir(tmp_path, "CN_x", lambda j: True)


def test_allocator_candidates_stay_inside_the_job_id_pattern(tmp_path):
    from src.cnstruct_api import _allocate_job_dir, _make_job_id
    seen = []

    def taken(j):
        seen.append(j)
        return True

    base = _make_job_id(FROZEN_TS, "x" * 200, "reprocess")
    with pytest.raises(RuntimeError):
        _allocate_job_dir(tmp_path, base, taken)
    assert seen[0] == base and len(seen) == 999
    assert all(JOB_ID_RE.fullmatch(j) for j in seen)


def test_reprocess_twice_in_one_second_gets_distinct_jobs(c):
    make_job(c, "CN_A_job", "user_a")
    c.store.update_job_status("CN_A_job", "completed", message="done")
    r1 = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={})
    r2 = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={})
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    id1, id2 = r1.json()["job_id"], r2.json()["job_id"]
    assert id1 == f"CN_{FROZEN_TS}_plans_reprocess"
    assert id2 == id1 + "_2"
    dirs = {Path(c.store.get_job(j)["out_dir"]) for j in (id1, id2)}
    assert len(dirs) == 2
    for j in (id1, id2):
        row = c.store.get_job(j)
        assert Path(row["pdf_path"]).parent == Path(row["out_dir"])
        assert Path(row["pdf_path"]).read_bytes() == b"%PDF-1.4 fake"


# ── a refused request leaves nothing behind ────────────────────────────────────

def _folders(c):
    root = c.tmp / "jobs"
    return sorted(p.name for p in root.iterdir()) if root.exists() else []


def test_refused_pages_upload_leaves_no_folder(c, minimal_pdf):
    before = _folders(c)
    r = c.post("/api/v1/jobs/upload", headers=A,
               files={"file": ("sheet.pdf", minimal_pdf, "application/pdf")},
               data={"extract": "false", "pages": "1-3-5"})
    assert r.status_code == 422, r.text
    assert _folders(c) == before


def test_reprocess_refused_by_model_policy_leaves_no_folder(c):
    make_job(c, "CN_A_job", "user_a")
    c.store.update_job_status("CN_A_job", "completed", message="done")
    before = _folders(c)
    r = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={"model": "not-a-real-model"})
    assert r.status_code == 400, r.text
    assert _folders(c) == before


def test_reprocess_with_missing_original_pdf_leaves_no_folder(c):
    out_dir = make_job(c, "CN_A_job", "user_a")
    c.store.update_job_status("CN_A_job", "completed", message="done")
    (out_dir / "plans.pdf").unlink()
    before = _folders(c)
    r = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={})
    assert r.status_code == 404, r.text
    assert _folders(c) == before


def test_reprocess_bad_pages_leaves_no_folder(c):
    make_job(c, "CN_A_job", "user_a")
    c.store.update_job_status("CN_A_job", "completed", message="done")
    before = _folders(c)
    r = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={"pages": "1-3-5"})
    assert r.status_code == 422, r.text
    assert _folders(c) == before


class _Boom(Exception):
    pass


def test_create_job_failure_on_upload_leaves_no_folder_and_is_not_swallowed(c, minimal_pdf, monkeypatch):
    def boom(self, **kw):
        raise _Boom("db down")
    monkeypatch.setattr(type(c.store), "create_job", boom)
    before = _folders(c)
    assert _upload(c, minimal_pdf).status_code == 500   # not swallowed
    assert _folders(c) == before


def test_create_job_failure_on_reprocess_leaves_no_folder_and_is_not_swallowed(c, monkeypatch):
    make_job(c, "CN_A_job", "user_a")
    c.store.update_job_status("CN_A_job", "completed", message="done")
    before = _folders(c)

    def boom(self, **kw):
        raise _Boom("db down")
    monkeypatch.setattr(type(c.store), "create_job", boom)
    assert c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={}).status_code == 500
    assert _folders(c) == before


def test_exclusive_write_refuses_to_overwrite_an_existing_input(c, minimal_pdf, monkeypatch):
    from src import cnstruct_api
    existing = c.tmp / "jobs" / "CN_old"
    existing.mkdir(parents=True)
    (existing / "sheet.pdf").write_bytes(b"customer bytes")
    monkeypatch.setattr(cnstruct_api, "_allocate_job_dir", lambda out_root, base, taken: ("CN_old", existing))
    r = _upload(c, minimal_pdf)
    assert r.status_code >= 500
    assert (existing / "sheet.pdf").read_bytes() == b"customer bytes"
