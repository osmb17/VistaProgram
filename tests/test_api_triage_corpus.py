"""A gold triage rebuilds the retrieval corpus; other outcomes leave it alone."""
from __future__ import annotations

from pathlib import Path

from src.cnstruct_store import JobStore


def _seed(tmp_out: Path, tmp_db: Path, job_id: str) -> None:
    job_dir = tmp_out / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "barlist.csv").write_text(
        "StructureRef,StructureLabel,BarMark,BarSize,Quantity\nG2-1,G2 Inlet,401,#4,12\n",
        encoding="utf-8")
    store = JobStore(tmp_db)
    store.create_job(job_id, "seed.pdf", str(job_dir / "seed.pdf"), str(job_dir), "m", False)
    store.upsert_override(job_id, 0, "Quantity", "12", "24", True, note="read weight column")


def _triage(client, job_id: str, status: str):
    return client.post("/api/v1/feedback/corrections/triage", json={
        "items": [{"job_id": job_id, "row_idx": 0, "field": "Quantity"}], "status": status})


def test_gold_triage_rebuilds_the_corpus(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    corpus = tmp_path / "retrieval" / "corpus.jsonl"
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(corpus))
    _seed(tmp_out, tmp_db, "CN_TEST_tc1")
    body = _triage(client, "CN_TEST_tc1", "gold").json()
    assert body["updated"] == 1 and body["corpus"]["ok"] is True
    assert corpus.exists()


def test_non_gold_triage_does_not_rebuild(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    corpus = tmp_path / "retrieval" / "corpus.jsonl"
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(corpus))
    _seed(tmp_out, tmp_db, "CN_TEST_tc2")
    body = _triage(client, "CN_TEST_tc2", "bug").json()
    assert "corpus" not in body and not corpus.exists()


def test_rebuild_failure_is_reported_and_triage_still_saved(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")                                   # a file where a folder is needed
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(blocker / "corpus.jsonl"))
    _seed(tmp_out, tmp_db, "CN_TEST_tc3")
    resp = _triage(client, "CN_TEST_tc3", "gold")
    assert resp.status_code == 200
    body = resp.json()
    assert body["updated"] == 1 and body["corpus"]["ok"] is False
