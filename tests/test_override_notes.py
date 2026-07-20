"""
Tests for the override `note` pathway — PATCH payload → store → retrieval memory.

A correction note ("qty column was actually weight") must survive the round
trip so feed_to_gold training pairs carry the reviewer's reasoning:
  - upsert_override persists the note; empty notes stay NULL
  - a later noteless upsert on the same key does not wipe an existing note
  - pre-note DBs migrate in place (ALTER TABLE) without data loss
  - build_reviewed_override_entries surfaces notes as `correction_notes`
  - build_reviewed_override_entries tolerates legacy DBs with no note column
  - render_retrieval_prior_block includes reviewer notes in the prompt block

Pure deterministic, no API calls.
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest

from src.cnstruct_store import JobStore
from src.retrieval_memory import (
    RetrievalMatch,
    build_reviewed_override_entries,
    render_retrieval_prior_block,
)


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(tmp_path / "test.db")


def _write_barlist(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "barlist.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["StructureRef", "StructureLabel", "BarMark", "BarSize", "Quantity"]
        )
        writer.writeheader()
        writer.writerow(
            {
                "StructureRef": "CB-1",
                "StructureLabel": "Catch Basin",
                "BarMark": "401",
                "BarSize": "#4",
                "Quantity": "12",
            }
        )


def test_note_round_trip(store):
    store.create_job("CN_note", "n.pdf", "/t.pdf", "/out", "m", False)
    store.upsert_override("CN_note", 0, "Quantity", "46", "23", True, note="qty column was weight")
    ov = store.get_overrides("CN_note")[0]
    assert ov["note"] == "qty column was weight"


def test_empty_note_stored_as_null(store):
    store.create_job("CN_null", "n.pdf", "/t.pdf", "/out", "m", False)
    store.upsert_override("CN_null", 0, "BarSize", "#4", "#5", False, note="   ")
    assert store.get_overrides("CN_null")[0]["note"] is None


def test_noteless_upsert_preserves_existing_note(store):
    store.create_job("CN_keep", "n.pdf", "/t.pdf", "/out", "m", False)
    store.upsert_override("CN_keep", 0, "BarSize", "#4", "#5", True, note="scale factor wrong")
    # accept-all / re-edit without a note must not wipe the reviewer's reasoning
    store.upsert_override("CN_keep", 0, "BarSize", "#5", "#6", True)
    ov = store.get_overrides("CN_keep")[0]
    assert ov["new_value"] == "#6"
    assert ov["note"] == "scale factor wrong"


def test_pre_note_db_migrates_in_place(tmp_path):
    """A DB created before the note column existed gains it via ALTER TABLE."""
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            CREATE TABLE barlist_overrides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                row_idx INTEGER NOT NULL,
                field TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                override_by TEXT DEFAULT 'user',
                feed_to_gold INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(job_id, row_idx, field)
            )
            """
        )
        conn.execute(
            "INSERT INTO barlist_overrides (job_id, row_idx, field, old_value, new_value)"
            " VALUES ('CN_old', 0, 'BarSize', '#4', '#5')"
        )
    store = JobStore(db)  # migration runs on init
    ov = store.get_overrides("CN_old")[0]
    assert ov["note"] is None
    store.upsert_override("CN_old", 0, "BarSize", "#5", "#6", True, note="now with note")
    assert store.get_overrides("CN_old")[0]["note"] == "now with note"


def test_reviewed_override_entries_surface_correction_notes(store, tmp_path):
    out_dir = tmp_path / "out_note"
    _write_barlist(out_dir)
    store.create_job("CN_gold", "g.pdf", "/t.pdf", str(out_dir), "m", False)
    store.upsert_override("CN_gold", 0, "Quantity", "12", "24", True, note="each-way, doubled")
    # Only gold-triaged edits teach, so the note surfaces once triaged gold.
    store.set_triage_status("CN_gold", 0, "Quantity", "gold")
    entries = build_reviewed_override_entries(store.db_path)
    assert len(entries) == 1
    assert entries[0]["source_kind"] == "reviewed_override"
    assert entries[0]["correction_notes"] == ["each-way, doubled"]


def test_reviewed_override_entries_tolerate_legacy_db(tmp_path):
    """A gold-flagged override in a DB with no note column must not crash."""
    out_dir = tmp_path / "out_legacy"
    _write_barlist(out_dir)
    db = tmp_path / "legacy2.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, out_dir TEXT)")
        conn.execute(
            "CREATE TABLE barlist_overrides ("
            " job_id TEXT, row_idx INTEGER, field TEXT,"
            " old_value TEXT, new_value TEXT, feed_to_gold INTEGER DEFAULT 0)"
        )
        conn.execute("INSERT INTO jobs VALUES ('CN_leg', ?)", (str(out_dir),))
        conn.execute(
            "INSERT INTO barlist_overrides VALUES ('CN_leg', 0, 'Quantity', '12', '24', 1)"
        )
    entries = build_reviewed_override_entries(db)
    assert len(entries) == 1
    assert "correction_notes" not in entries[0]


def _seed_patchable_job(tmp_db: Path, tmp_out: Path, job_id: str) -> None:
    out_dir = tmp_out / job_id
    _write_barlist(out_dir)
    JobStore(tmp_db).create_job(job_id, "p.pdf", "/t.pdf", str(out_dir), "m", False)


def test_patch_row_carries_note_end_to_end(client, tmp_db, tmp_out):
    _seed_patchable_job(tmp_db, tmp_out, "CN_patch")
    res = client.patch(
        "/api/v1/jobs/CN_patch/rows/0",
        json={
            "field": "Quantity",
            "new_value": "24",
            "feed_to_gold": True,
            "note": "each-way, doubled",
        },
    )
    assert res.status_code == 200
    assert res.json()["note"] == "each-way, doubled"
    ov = JobStore(tmp_db).get_overrides("CN_patch")[0]
    assert ov["note"] == "each-way, doubled"
    assert ov["feed_to_gold"] == 1


def test_patch_row_without_note_stays_compatible(client, tmp_db, tmp_out):
    """Pre-note clients omit the field entirely — PATCH must still work."""
    _seed_patchable_job(tmp_db, tmp_out, "CN_compat")
    res = client.patch(
        "/api/v1/jobs/CN_compat/rows/0",
        json={"field": "BarSize", "new_value": "#5"},
    )
    assert res.status_code == 200
    assert JobStore(tmp_db).get_overrides("CN_compat")[0]["note"] is None


def test_prior_block_renders_reviewer_notes():
    match = RetrievalMatch(
        score=42.0,
        entry={
            "structure_label": "Catch Basin",
            "archetype": "catch_basin",
            "source_kind": "reviewed_override",
            "correction_notes": ["qty column was weight"],
        },
    )
    block = render_retrieval_prior_block([match])
    assert "reviewer notes: qty column was weight" in block
