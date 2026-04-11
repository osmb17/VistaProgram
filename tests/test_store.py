"""
Unit tests for JobStore — the SQLite metadata layer.

These tests are pure Python, no FastAPI or HTTP involved.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from src.cnstruct_store import JobStore


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(tmp_path / "test.db")


def test_create_and_get_job(store):
    job = store.create_job(
        job_id="CN_001",
        filename="test.pdf",
        pdf_path="/tmp/test.pdf",
        out_dir="/tmp/out",
        model="claude-sonnet-4-5-20250929",
        ocr=False,
    )
    assert job["job_id"] == "CN_001"
    assert job["status"] == "pending"
    fetched = store.get_job("CN_001")
    assert fetched is not None
    assert fetched["filename"] == "test.pdf"


def test_update_job_status(store):
    store.create_job("CN_002", "f.pdf", "/t.pdf", "/out", "claude-sonnet-4-5-20250929", False)
    store.update_job_status("CN_002", "completed", message="Ready for review")
    job = store.get_job("CN_002")
    assert job["status"] == "completed"
    assert job["message"] == "Ready for review"


def test_list_jobs_returns_all(store):
    for i in range(5):
        store.create_job(f"CN_00{i}", f"f{i}.pdf", "/t.pdf", "/out", "m", False)
    rows = store.list_jobs(limit=100)
    assert len(rows) == 5


def test_list_jobs_filter_by_status(store):
    store.create_job("CN_a", "a.pdf", "/t.pdf", "/out", "m", False)
    store.create_job("CN_b", "b.pdf", "/t.pdf", "/out", "m", False)
    store.update_job_status("CN_a", "completed")
    rows = store.list_jobs(status="completed")
    assert len(rows) == 1
    assert rows[0]["job_id"] == "CN_a"


def test_delete_job_cascades(store):
    store.create_job("CN_del", "d.pdf", "/t.pdf", "/out", "m", False)
    store.init_metrics("CN_del")
    store.push_progress("CN_del", "started", "Starting", 0)
    deleted = store.delete_job("CN_del")
    assert deleted is not None
    assert store.get_job("CN_del") is None


def test_progress_push_and_poll(store):
    store.create_job("CN_prog", "p.pdf", "/t.pdf", "/out", "m", False)
    store.push_progress("CN_prog", "rendering_pdf", "Rendering…", 5)
    store.push_progress("CN_prog", "extracting", "Extracting page 1…", 30)
    events = store.get_progress_since("CN_prog", since_id=0)
    assert len(events) == 2
    assert events[0]["stage"] == "rendering_pdf"
    assert events[1]["pct"] == 30


def test_override_upsert(store):
    store.create_job("CN_ov", "o.pdf", "/t.pdf", "/out", "m", False)
    store.upsert_override("CN_ov", 0, "BarSize", "#4", "#5", False)
    overrides = store.get_overrides("CN_ov")
    assert len(overrides) == 1
    assert overrides[0]["new_value"] == "#5"
    # Upsert same key — should update
    store.upsert_override("CN_ov", 0, "BarSize", "#5", "#6", False)
    overrides = store.get_overrides("CN_ov")
    assert len(overrides) == 1
    assert overrides[0]["new_value"] == "#6"


def test_metrics_init_and_update(store):
    store.create_job("CN_met", "m.pdf", "/t.pdf", "/out", "m", False)
    store.init_metrics("CN_met")
    store.update_metrics("CN_met", llm_calls=5, llm_tokens=12000, processing_seconds=42.5)
    m = store.get_metrics("CN_met")
    assert m["llm_calls"] == 5
    assert m["llm_tokens"] == 12000
    assert m["processing_seconds"] == 42.5


def test_heartbeat_write_and_read(store):
    store.write_heartbeat(current_job_id="CN_hb", worker_pid=12345)
    hb = store.get_heartbeat()
    assert hb is not None
    assert hb["worker_pid"] == 12345


def test_schema_migration_idempotent(tmp_path):
    """Opening the store twice shouldn't fail on duplicate column additions."""
    db = tmp_path / "idempotent.db"
    s1 = JobStore(db)
    s2 = JobStore(db)  # Second open should not crash
    s1.create_job("CN_x", "x.pdf", "/t", "/o", "m", False)
    assert s2.get_job("CN_x") is not None
