"""
Tests for the weekly customer-feedback review — the bank the team triages.

Workflow under test (customer on a job they don't trust, edits + explains,
exports, feedback lands in the weekly bank):
  - list_feedback_corrections: EVERY substantive edit (not just gold-flagged),
    newest first, filename joined; excludes NeedsReview accept-all rows
  - set_triage_status: gold / bug / dismissed / pending on any edit
  - job_feedback: the "didn't feel good about this one" job-level signal
  - corpus build: only 'gold'-triaged edits teach; bug/dismissed/pending don't
  - API: feedback queue (corrections + job_feedback), triage (422 on bad
    status), job-feedback PUT/GET, corpus rebuild

Pure deterministic, no API calls to the model.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from src.cnstruct_store import JobStore
from src.retrieval_memory import (
    build_reviewed_override_entries,
    load_structure_archetype_corpus,
)


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(tmp_path / "test.db")


def _write_barlist(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "barlist.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["StructureRef", "StructureLabel", "BarMark", "BarSize", "Quantity"]
        )
        w.writeheader()
        w.writerow({"StructureRef": "G2-1", "StructureLabel": "G2 Inlet",
                    "BarMark": "401", "BarSize": "#4", "Quantity": "12"})


def _seed_job(store: JobStore, tmp_path: Path, job_id: str) -> Path:
    out_dir = tmp_path / f"out_{job_id}"
    _write_barlist(out_dir)
    store.create_job(job_id, f"{job_id}.pdf", "/t.pdf", str(out_dir), "m", False)
    return out_dir


# ── Bank shows every edit, not just gold-flagged ─────────────────────────────

def test_bank_lists_all_edits_regardless_of_feed_to_gold(store, tmp_path):
    _seed_job(store, tmp_path, "CN_g2")
    store.upsert_override("CN_g2", 0, "Quantity", "12", "24", True, note="doubled")
    store.upsert_override("CN_g2", 0, "BarSize", "#4", "#5", False)  # NOT feed_to_gold
    corrections = store.list_feedback_corrections()
    assert len(corrections) == 2  # both appear — this is customer feedback
    fields = {c["field"] for c in corrections}
    assert fields == {"Quantity", "BarSize"}
    assert all(c["curation_status"] == "pending" for c in corrections)


def test_bank_excludes_needsreview_accept_rows(store, tmp_path):
    _seed_job(store, tmp_path, "CN_acc")
    store.upsert_override("CN_acc", 0, "Quantity", "12", "24", True)
    # accept-all path writes NeedsReview overrides — not feedback
    store.upsert_override("CN_acc", 0, "NeedsReview", "true", "false", False)
    corrections = store.list_feedback_corrections()
    assert len(corrections) == 1
    assert corrections[0]["field"] == "Quantity"


def test_only_gold_filter(store, tmp_path):
    _seed_job(store, tmp_path, "CN_og")
    store.upsert_override("CN_og", 0, "Quantity", "12", "24", True)
    store.upsert_override("CN_og", 0, "BarSize", "#4", "#5", True)
    store.set_triage_status("CN_og", 0, "Quantity", "gold")
    assert len(store.list_feedback_corrections(only_gold=True)) == 1


# ── Triage outcomes ──────────────────────────────────────────────────────────

def test_triage_any_edit_not_just_gold_flagged(store, tmp_path):
    _seed_job(store, tmp_path, "CN_tr")
    store.upsert_override("CN_tr", 0, "BarSize", "#4", "#5", False)  # not feed_to_gold
    assert store.set_triage_status("CN_tr", 0, "BarSize", "bug") == 1
    assert store.list_feedback_corrections()[0]["curation_status"] == "bug"


def test_triage_pending_clears(store, tmp_path):
    _seed_job(store, tmp_path, "CN_pc")
    store.upsert_override("CN_pc", 0, "Quantity", "12", "24", True)
    store.set_triage_status("CN_pc", 0, "Quantity", "gold")
    store.set_triage_status("CN_pc", 0, "Quantity", "pending")
    assert store.list_feedback_corrections()[0]["curation_status"] == "pending"


# ── Only gold teaches ────────────────────────────────────────────────────────

def test_pending_edit_does_not_teach(store, tmp_path):
    _seed_job(store, tmp_path, "CN_pend")
    store.upsert_override("CN_pend", 0, "Quantity", "12", "24", True, note="each-way")
    assert build_reviewed_override_entries(store.db_path) == []  # untriaged → no teach


def test_only_gold_teaches(store, tmp_path):
    _seed_job(store, tmp_path, "CN_teach")
    store.upsert_override("CN_teach", 0, "Quantity", "12", "24", True, note="each-way")
    for status, expect in [("bug", 0), ("dismissed", 0), ("gold", 1)]:
        store.set_triage_status("CN_teach", 0, "Quantity", status)
        assert len(build_reviewed_override_entries(store.db_path)) == expect


def test_non_gold_value_not_applied_to_gold_entry(store, tmp_path):
    _seed_job(store, tmp_path, "CN_leak")
    store.upsert_override("CN_leak", 0, "BarMark", "401", "501", True)
    store.upsert_override("CN_leak", 0, "BarSize", "#4", "#9", True)
    store.set_triage_status("CN_leak", 0, "BarMark", "gold")
    store.set_triage_status("CN_leak", 0, "BarSize", "bug")  # not gold
    entries = build_reviewed_override_entries(store.db_path)
    assert len(entries) == 1
    assert "501" in entries[0]["common_marks"]
    assert "#9" not in str(entries[0])  # bug-triaged value must not leak in


# ── Job-level sentiment ──────────────────────────────────────────────────────

def test_job_feedback_upsert_and_get(store, tmp_path):
    _seed_job(store, tmp_path, "CN_fb")
    store.set_job_feedback("CN_fb", True, "G2 qtys all looked off")
    fb = store.get_job_feedback("CN_fb")
    assert fb["low_confidence"] is True
    assert fb["comment"] == "G2 qtys all looked off"
    # upsert overwrites
    store.set_job_feedback("CN_fb", False, "")
    fb = store.get_job_feedback("CN_fb")
    assert fb["low_confidence"] is False
    assert fb["comment"] is None


def test_list_job_feedback_joins_filename(store, tmp_path):
    _seed_job(store, tmp_path, "CN_ljf")
    store.set_job_feedback("CN_ljf", True, "not confident")
    rows = store.list_job_feedback()
    assert len(rows) == 1
    assert rows[0]["filename"] == "CN_ljf.pdf"
    assert rows[0]["low_confidence"] is True


# ── API ──────────────────────────────────────────────────────────────────────

def _seed_api(tmp_db: Path, tmp_out: Path) -> None:
    store = JobStore(tmp_db)
    for job_id in ("CN_a1", "CN_a2"):
        out_dir = tmp_out / job_id
        _write_barlist(out_dir)
        store.create_job(job_id, f"{job_id}.pdf", "/t.pdf", str(out_dir), "m", False)
    store.upsert_override("CN_a1", 0, "Quantity", "12", "24", True, note="doubled")
    store.upsert_override("CN_a1", 0, "BarSize", "#4", "#5", False)
    store.upsert_override("CN_a2", 0, "BarMark", "401", "501", True)
    store.set_job_feedback("CN_a1", True, "whole G2 barlist felt wrong")


def test_feedback_queue_returns_edits_and_sentiment(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    body = client.get("/api/v1/feedback/corrections").json()
    assert body["total"] == 3  # all edits, gold-flagged or not
    assert len(body["job_feedback"]) == 1
    assert body["job_feedback"][0]["job_id"] == "CN_a1"
    assert body["job_feedback"][0]["low_confidence"] is True


def test_triage_endpoint_and_bad_status(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    res = client.post(
        "/api/v1/feedback/corrections/triage",
        json={"items": [{"job_id": "CN_a1", "row_idx": 0, "field": "Quantity"}],
              "status": "gold"},
    )
    assert res.status_code == 200
    assert res.json()["updated"] == 1
    bad = client.post(
        "/api/v1/feedback/corrections/triage",
        json={"items": [{"job_id": "CN_a1", "row_idx": 0, "field": "Quantity"}],
              "status": "approved"},  # old vocabulary — now invalid
    )
    assert bad.status_code == 422


def test_job_feedback_put_get(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    res = client.put(
        "/api/v1/jobs/CN_a2/feedback",
        json={"low_confidence": True, "comment": "not sure about the mark"},
    )
    assert res.status_code == 200
    assert res.json()["low_confidence"] is True
    got = client.get("/api/v1/jobs/CN_a2/feedback").json()
    assert got["comment"] == "not sure about the mark"


def test_job_feedback_404_unknown_job(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    res = client.put("/api/v1/jobs/CN_missing/feedback", json={"low_confidence": True})
    assert res.status_code == 404


def test_corpus_rebuild_uses_only_gold(client, tmp_db, tmp_out, tmp_path, monkeypatch):
    _seed_api(tmp_db, tmp_out)
    corpus_path = tmp_path / "corpus" / "corpus.jsonl"
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(corpus_path))
    # Triage only CN_a1's Quantity as gold; CN_a2 stays pending.
    client.post(
        "/api/v1/feedback/corrections/triage",
        json={"items": [{"job_id": "CN_a1", "row_idx": 0, "field": "Quantity"}],
              "status": "gold"},
    )
    res = client.post("/api/v1/feedback/corpus/rebuild")
    assert res.status_code == 200
    assert res.json()["entries"] == 1
    entries = load_structure_archetype_corpus(corpus_path)
    assert len(entries) == 1
    assert entries[0]["job_id"] == "CN_a1"
