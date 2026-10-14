"""New PRO jobs default to Opus 5.5; explicit models still work; existing jobs keep theirs.

The queue is replaced by a recorder so nothing runs (no pipeline, no API call).
"""
from __future__ import annotations

import io

import pytest

OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-4-5-20250929"


@pytest.fixture()
def queued(monkeypatch):
    calls = []

    def fake_enqueue(**kw):
        calls.append(kw)
        return "test-task"

    monkeypatch.setattr("src.cnstruct_api.enqueue_pipeline_job", fake_enqueue)
    return calls


def _upload(client, pdf, **data):
    return client.post("/api/v1/jobs/upload",
                       files={"file": ("drawing.pdf", io.BytesIO(pdf), "application/pdf")},
                       data={"extract": "false", **data})


def test_upload_without_a_model_creates_an_opus_job(client, minimal_pdf, queued):
    r = _upload(client, minimal_pdf)
    assert r.status_code == 200 and r.json()["model"] == OPUS
    assert queued[-1]["model"] == OPUS


def test_blank_model_also_defaults_to_opus(client, minimal_pdf, queued):
    r = _upload(client, minimal_pdf, model="")
    assert r.status_code == 200 and r.json()["model"] == OPUS


def test_explicit_sonnet_still_works(client, minimal_pdf, queued):
    r = _upload(client, minimal_pdf, model=SONNET)
    assert r.status_code == 200 and r.json()["model"] == SONNET
    assert queued[-1]["model"] == SONNET


def test_existing_job_keeps_its_original_model_on_extract(client, tmp_db, tmp_out, minimal_pdf, queued):
    """A job created as Sonnet (before the switch) extracts with Sonnet, not the new default."""
    from src.cnstruct_store import JobStore
    job = _upload(client, minimal_pdf, model=SONNET).json()
    pages = tmp_out / job["job_id"] / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    (pages / "page_001.png").write_bytes(b"png")               # rendered, so /extract is allowed
    JobStore(tmp_db).update_job_status(job["job_id"], "rendered", message="ready")
    x = client.post(f"/api/v1/jobs/{job['job_id']}/extract")    # no model in the request
    assert x.status_code == 200, x.text
    assert queued[-1]["model"] == SONNET and x.json()["model"] == SONNET


def test_unknown_model_is_still_rejected(client, minimal_pdf, queued):
    assert _upload(client, minimal_pdf, model="gpt-4-turbo").status_code == 400


def test_builtin_dashboard_defaults_to_opus(client):
    html = client.get("/").text
    assert "let pendingModel = 'claude-opus-5-5';" in html and "Claude Opus 5.5" in html
    assert "setUploadModel('claude-sonnet-4-5-20250929')" in html            # Sonnet still selectable


def test_a_failed_opus_run_fails_the_job_and_never_retries_on_sonnet(tmp_db, tmp_out, monkeypatch):
    """No silent model fallback: one pipeline call with Opus, then status failed."""
    from src import cnstruct_tasks
    from src.cnstruct_store import JobStore
    store = JobStore(tmp_db)
    out = tmp_out / "J_FAIL"
    out.mkdir()
    store.create_job("J_FAIL", "x.pdf", str(out / "x.pdf"), str(out), OPUS, False)
    seen = []

    def boom(**kw):
        seen.append(kw["model"])
        raise RuntimeError("anthropic overloaded")

    monkeypatch.setattr(cnstruct_tasks, "run_pipeline", boom)
    cnstruct_tasks.process_job("J_FAIL", str(tmp_db), str(tmp_out), OPUS)
    row = store.get_job("J_FAIL")
    assert seen == [OPUS]
    assert row["status"] == "failed" and "anthropic overloaded" in (row["error"] or "")
    assert row["model"] == OPUS


def test_a_job_row_with_an_empty_model_runs_on_the_default_not_sonnet(tmp_db, tmp_out, monkeypatch):
    from src import cnstruct_tasks
    from src.cnstruct_store import JobStore
    store = JobStore(tmp_db)
    out = tmp_out / "J_LEGACY"
    out.mkdir()
    store.create_job("J_LEGACY", "x.pdf", str(out / "x.pdf"), str(out), "", False)   # column is NOT NULL
    seen = []
    monkeypatch.setattr(cnstruct_tasks, "run_pipeline", lambda **kw: seen.append(kw["model"]))
    cnstruct_tasks.process_job("J_LEGACY", str(tmp_db), str(tmp_out), "")
    assert seen == [OPUS]
