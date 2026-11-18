"""PRO extraction runs on one model: Claude Opus 5.5.

Before: the upload endpoint accepted any of nine allow-listed models from the
client, and /extract and /reprocess reused whatever model a job was created
with. The app's model picker therefore put real cage jobs on Sonnet.

Policy (src/pro_model_policy.py), enforced where a job is created or an
extraction is started, before anything is known about the drawing:
  * a new job that names no model gets Opus 5.5;
  * a new job that names another model is refused with a clear message, never
    quietly switched;
  * an extraction on an older job created with another model is refused, the
    job and its model record are left as they are;
  * reprocess makes a NEW Opus job and leaves the original untouched;
  * a failed Opus call fails the job: there is no fallback model.

The queue is replaced by a recorder so nothing runs (no pipeline, no API call).
"""
from __future__ import annotations

import io

import pytest

import src.pro_model_policy as policy

OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-4-6"


@pytest.fixture()
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr("src.cnstruct_api.enqueue_pipeline_job", lambda **kw: calls.append(kw) or "test-task")
    return calls


def _upload(client, pdf, **data):
    return client.post("/api/v1/jobs/upload", files={"file": ("drawing.pdf", io.BytesIO(pdf), "application/pdf")},
                       data={"extract": "false", **data})


def _historical_job(client, pdf, monkeypatch, tmp_db, tmp_out, model=SONNET):
    """A job as it was created before the policy: stored with another model, rendered."""
    from src.cnstruct_store import JobStore
    monkeypatch.setenv("CNSTRUCT_PRO_MODEL_POLICY", "open")
    job = _upload(client, pdf, model=model).json()
    monkeypatch.delenv("CNSTRUCT_PRO_MODEL_POLICY")
    pages = tmp_out / job["job_id"] / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    (pages / "page_001.png").write_bytes(b"png")
    JobStore(tmp_db).update_job_status(job["job_id"], "rendered", message="ready")
    return job


# ── the policy itself ─────────────────────────────────────────────────────────

def test_the_pinned_model_is_the_exact_opus_identifier():
    assert policy.PRO_EXTRACTION_MODEL == OPUS
    assert policy.policy_enabled()                                   # on unless explicitly opened


@pytest.mark.parametrize("requested", [None, "", "  ", OPUS])
def test_new_job_model_resolves_to_opus(requested):
    assert policy.resolve_new_job_model(requested) == OPUS


@pytest.mark.parametrize("requested", [SONNET, "claude-sonnet-4-5-20250929", "claude-haiku-4-5-20251001",
                                       "claude-opus-4-5-20251101", "gpt-5.1", "gemini-3.1-pro-preview"])
def test_any_other_model_is_refused_not_switched(requested):
    with pytest.raises(policy.ModelPolicyError) as e:
        policy.resolve_new_job_model(requested)
    assert requested in str(e.value) and OPUS in str(e.value)


# ── upload ──────────────────────────────────────────────────────────────────

def test_upload_without_a_model_is_an_opus_job_and_says_so(client, minimal_pdf, queued):
    r = _upload(client, minimal_pdf)
    assert r.status_code == 200 and r.json()["model"] == OPUS         # the job record names the model
    assert queued[-1]["model"] == OPUS


def test_upload_naming_sonnet_is_refused_with_a_clear_message(client, minimal_pdf, queued):
    r = _upload(client, minimal_pdf, model=SONNET)
    assert r.status_code == 400
    assert SONNET in r.json()["detail"] and "Opus 5.5" in r.json()["detail"]
    assert queued == []                                              # nothing was queued on any model


# ── extract on an older job ─────────────────────────────────────────────────────

def test_extract_on_an_older_sonnet_job_is_refused_and_the_job_is_untouched(client, minimal_pdf, queued, monkeypatch,
                                                                            tmp_db, tmp_out):
    from src.cnstruct_store import JobStore
    job = _historical_job(client, minimal_pdf, monkeypatch, tmp_db, tmp_out)
    n = len(queued)
    x = client.post(f"/api/v1/jobs/{job['job_id']}/extract")
    assert x.status_code == 409
    assert SONNET in x.json()["detail"] and "Opus 5.5" in x.json()["detail"] and "reprocess" in x.json()["detail"].lower()
    assert len(queued) == n                                          # no extraction started
    row = JobStore(tmp_db).get_job(job["job_id"])
    assert row["model"] == SONNET and row["status"] == "rendered"     # history preserved, not reprocessed


def test_extract_on_an_opus_job_runs_on_opus(client, minimal_pdf, queued, monkeypatch, tmp_db, tmp_out):
    job = _historical_job(client, minimal_pdf, monkeypatch, tmp_db, tmp_out, model=OPUS)
    x = client.post(f"/api/v1/jobs/{job['job_id']}/extract")
    assert x.status_code == 200 and queued[-1]["model"] == OPUS and x.json()["model"] == OPUS


# ── the worker: defence in depth, and no fallback ───────────────────────────────

def test_worker_refuses_to_extract_on_another_model(tmp_path, monkeypatch):
    from src import cnstruct_tasks
    from src.cnstruct_store import JobStore
    store = JobStore(tmp_path / "t.db")
    pdf = tmp_path / "d.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    store.create_job(job_id="J1", filename="d.pdf", pdf_path=str(pdf), out_dir=str(tmp_path / "out"), model=SONNET, ocr=False)
    ran = []
    monkeypatch.setattr(cnstruct_tasks, "_run_job", lambda *a, **k: ran.append(a))
    cnstruct_tasks.process_job("J1", str(tmp_path / "t.db"), str(tmp_path), SONNET)
    row = store.get_job("J1")
    assert ran == [] and row["status"] == "failed"
    assert SONNET in (row.get("error") or "") + (row.get("message") or "")
    assert row["model"] == SONNET                                    # the record is not rewritten


def test_worker_renders_an_older_job_without_a_model_call(tmp_path, monkeypatch):
    """Render-only work makes no model call, so the policy does not block it."""
    from src import cnstruct_tasks
    from src.cnstruct_store import JobStore
    store = JobStore(tmp_path / "t.db")
    pdf = tmp_path / "d.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    store.create_job(job_id="J2", filename="d.pdf", pdf_path=str(pdf), out_dir=str(tmp_path / "out"), model=SONNET, ocr=False)
    ran = []
    monkeypatch.setattr(cnstruct_tasks, "_run_job", lambda *a, **k: ran.append(k))
    cnstruct_tasks.process_job("J2", str(tmp_path / "t.db"), str(tmp_path), SONNET, render_only=True)
    assert len(ran) == 1


def test_there_is_no_fallback_model_in_the_extractor():
    """A failed Opus call must fail the job. The extractor holds one model for its whole life."""
    import inspect
    import src.llm_claude as LC
    src = inspect.getsource(LC.ClaudeExtractor)
    assert "fallback_model" not in src and "FALLBACK_MODEL" not in src
    ex = LC.ClaudeExtractor(api_key="sk-ant-test-no-call", model=OPUS)
    assert ex.model == OPUS


def test_the_run_records_the_model_it_used(tmp_path):
    from src.run_config import collect_run_config
    cfg = collect_run_config(model=OPUS, pdf=tmp_path / "d.pdf", out_dir=tmp_path, job_id="J", dpi=300, ocr=False)
    assert cfg["model"] == OPUS


# ── reprocess: a new Opus job, the original untouched ───────────────────────────

def test_reprocess_of_an_older_sonnet_job_makes_a_new_opus_job(client, minimal_pdf, queued, monkeypatch, tmp_db, tmp_out):
    from src.cnstruct_store import JobStore
    job = _historical_job(client, minimal_pdf, monkeypatch, tmp_db, tmp_out)
    r = client.post(f"/api/v1/jobs/{job['job_id']}/reprocess", json={})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["job_id"] != job["job_id"] and new["model"] == OPUS
    assert queued[-1]["model"] == OPUS
    assert JobStore(tmp_db).get_job(job["job_id"])["model"] == SONNET   # the original record is preserved


def test_reprocess_naming_another_model_is_refused(client, minimal_pdf, queued, monkeypatch, tmp_db, tmp_out):
    job = _historical_job(client, minimal_pdf, monkeypatch, tmp_db, tmp_out)
    n = len(queued)
    r = client.post(f"/api/v1/jobs/{job['job_id']}/reprocess", json={"model": SONNET})
    assert r.status_code == 400 and SONNET in r.json()["detail"] and len(queued) == n
