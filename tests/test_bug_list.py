"""
Tests for the bug list — edits triaged 'bug' in the weekly review become
engine issues the team works down (open → resolved).

Contract under test:
  - list_bugs: only curation_status='bug' edits; default open state; the
    customer note carries through as the problem description
  - re-triaging away from 'bug' drops it from the list (join-driven)
  - set_bug_status: resolve / reopen with optional resolution note
  - count_open_bugs: open bug badge count
  - status filter open/resolved
  - delete_job cascades bug_reports
  - API: GET /bugs (+ status filter, 422 on bad), POST /bugs/status

Pure deterministic, no model calls.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from src.cnstruct_store import JobStore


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


def _seed(store: JobStore, tmp_path: Path, job_id: str) -> None:
    out_dir = tmp_path / f"out_{job_id}"
    _write_barlist(out_dir)
    store.create_job(job_id, f"{job_id}.pdf", "/t.pdf", str(out_dir), "m", False)


# ── Store ─────────────────────────────────────────────────────────────────────

def test_only_bug_triaged_appear(store, tmp_path):
    _seed(store, tmp_path, "CN_b")
    store.upsert_override("CN_b", 0, "Quantity", "12", "24", True, note="engine read weight col")
    store.upsert_override("CN_b", 0, "BarSize", "#4", "#5", True, note="just a fix")
    store.set_triage_status("CN_b", 0, "Quantity", "bug")
    store.set_triage_status("CN_b", 0, "BarSize", "gold")
    bugs = store.list_bugs()
    assert len(bugs) == 1
    assert bugs[0]["field"] == "Quantity"
    assert bugs[0]["note"] == "engine read weight col"
    assert bugs[0]["status"] == "open"  # default before any resolution
    assert bugs[0]["filename"] == "CN_b.pdf"


def test_retriage_away_from_bug_drops_it(store, tmp_path):
    _seed(store, tmp_path, "CN_rt")
    store.upsert_override("CN_rt", 0, "Quantity", "12", "24", True)
    store.set_triage_status("CN_rt", 0, "Quantity", "bug")
    assert len(store.list_bugs()) == 1
    store.set_triage_status("CN_rt", 0, "Quantity", "dismissed")
    assert store.list_bugs() == []


def test_resolve_and_reopen(store, tmp_path):
    _seed(store, tmp_path, "CN_res")
    store.upsert_override("CN_res", 0, "Quantity", "12", "24", True)
    store.set_triage_status("CN_res", 0, "Quantity", "bug")
    store.set_bug_status("CN_res", 0, "Quantity", "resolved", "fixed weight-col heuristic")
    b = store.list_bugs()[0]
    assert b["status"] == "resolved"
    assert b["resolution"] == "fixed weight-col heuristic"
    assert store.count_open_bugs() == 0
    store.set_bug_status("CN_res", 0, "Quantity", "open")
    assert store.list_bugs()[0]["status"] == "open"
    assert store.count_open_bugs() == 1


def test_status_filter(store, tmp_path):
    _seed(store, tmp_path, "CN_f")
    store.upsert_override("CN_f", 0, "Quantity", "12", "24", True)
    store.upsert_override("CN_f", 0, "BarSize", "#4", "#5", True)
    store.set_triage_status("CN_f", 0, "Quantity", "bug")
    store.set_triage_status("CN_f", 0, "BarSize", "bug")
    store.set_bug_status("CN_f", 0, "BarSize", "resolved")
    assert len(store.list_bugs(status="open")) == 1
    assert len(store.list_bugs(status="resolved")) == 1
    assert len(store.list_bugs()) == 2


def test_delete_job_cascades_bug_reports(store, tmp_path):
    _seed(store, tmp_path, "CN_del")
    store.upsert_override("CN_del", 0, "Quantity", "12", "24", True)
    store.set_triage_status("CN_del", 0, "Quantity", "bug")
    store.set_bug_status("CN_del", 0, "Quantity", "resolved", "done")
    store.delete_job("CN_del")
    with store._connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM bug_reports WHERE job_id='CN_del'").fetchone()[0]
    assert n == 0


# ── API ───────────────────────────────────────────────────────────────────────

def _seed_api(tmp_db: Path, tmp_out: Path) -> None:
    store = JobStore(tmp_db)
    out_dir = tmp_out / "CN_api"
    _write_barlist(out_dir)
    store.create_job("CN_api", "CN_api.pdf", "/t.pdf", str(out_dir), "m", False)
    store.upsert_override("CN_api", 0, "Quantity", "12", "24", True, note="weight col misread")
    store.set_triage_status("CN_api", 0, "Quantity", "bug")


def test_api_list_bugs(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    body = client.get("/api/v1/bugs").json()
    assert body["total"] == 1
    assert body["open"] == 1
    assert body["bugs"][0]["note"] == "weight col misread"


def test_api_resolve_and_filter(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    res = client.post(
        "/api/v1/bugs/status",
        json={"items": [{"job_id": "CN_api", "row_idx": 0, "field": "Quantity"}],
              "status": "resolved", "resolution": "patched heuristic"},
    )
    assert res.status_code == 200
    assert res.json()["updated"] == 1
    assert client.get("/api/v1/bugs?status=open").json()["total"] == 0
    resolved = client.get("/api/v1/bugs?status=resolved").json()
    assert resolved["total"] == 1
    assert resolved["bugs"][0]["resolution"] == "patched heuristic"
    assert resolved["open"] == 0


def test_api_bad_status(client, tmp_db, tmp_out):
    _seed_api(tmp_db, tmp_out)
    assert client.get("/api/v1/bugs?status=nonsense").status_code == 422
    bad = client.post(
        "/api/v1/bugs/status",
        json={"items": [{"job_id": "CN_api", "row_idx": 0, "field": "Quantity"}],
              "status": "wontfix"},
    )
    assert bad.status_code == 422
