"""POST /jobs/{id}/cage-completions banks the values typed to finish a withheld cage."""
from __future__ import annotations

from pathlib import Path

from src.correction_capture import TakeoffCaptureStore, refusal_key


def _seed_job(tmp_out: Path, tmp_db: Path, job_id: str) -> None:
    from src.cnstruct_store import JobStore

    job_dir = tmp_out / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    store = JobStore(tmp_db)
    store.create_job(job_id=job_id, filename="seed.pdf", pdf_path=str(job_dir / "seed.pdf"),
                     out_dir=str(job_dir), model="claude-sonnet-4-5-20250929", ocr=False)
    store.update_job_status(job_id, "completed", message="seeded")


BODY = {"page_number": 3, "structure_ref": "Pier 1", "status": "needs_input",
        "inputs": {"cage_depth_ft": "12"}, "corrector": "DR"}


def test_completion_pairs_with_the_banked_refusal(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    _seed_job(tmp_out, tmp_db, "CN_TEST_cc1")
    store = TakeoffCaptureStore()
    store.record_refusals("CN_TEST_cc1", [{"page_number": 3, "structure_ref": "Pier 1",
                                          "status": "needs_input", "reason": "depth not stated"}])

    resp = client.post("/api/v1/jobs/CN_TEST_cc1/cage-completions", json=BODY)
    assert resp.status_code == 200
    assert resp.json()["row_key"] == refusal_key("CN_TEST_cc1", BODY)

    pair = store.export_refusal_pairs()[0]
    assert pair["label"] == "completed" and pair["inputs"] == {"cage_depth_ft": "12"}


def test_completion_rejects_unknown_job_and_empty_inputs(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    assert client.post("/api/v1/jobs/NOPE/cage-completions", json=BODY).status_code == 404
    _seed_job(tmp_out, tmp_db, "CN_TEST_cc2")
    assert client.post("/api/v1/jobs/CN_TEST_cc2/cage-completions",
                       json={**BODY, "inputs": {}}).status_code == 422
