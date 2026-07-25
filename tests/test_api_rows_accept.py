"""
Regression tests for POST /jobs/{id}/accept vs row overrides.

Bug (2026-07-14): accept_rows evaluated NeedsReview from the raw barlist.csv,
while GET /rows serves the override-merged view. A row whose flag state was
changed by an override (e.g. flagged after extraction, or already accepted)
was judged on stale CSV state, so the accept silently disagreed with what the
UI displayed. Accept must use the same merged semantics as GET /rows.
"""
from __future__ import annotations

from pathlib import Path

import pytest


def _seed_completed_job(tmp_out: Path, tmp_db: Path, job_id: str, csv_text: str) -> None:
    """Insert a completed job whose out_dir contains the given barlist.csv."""
    from src.cnstruct_store import JobStore

    job_dir = tmp_out / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "barlist.csv").write_text(csv_text, encoding="utf-8")

    store = JobStore(tmp_db)
    store.create_job(
        job_id=job_id,
        filename="seed.pdf",
        pdf_path=str(job_dir / "seed.pdf"),
        out_dir=str(job_dir),
        model="claude-sonnet-4-5-20250929",
        ocr=False,
    )
    store.update_job_status(job_id, "completed", message="seeded")


CSV_NO_FLAGS = (
    "BarMark,BarSize,Quantity,NeedsReview,NeedsReviewReason\n"
    "400,#4,6,False,\n"
    "401,#4,10,False,\n"
)

CSV_ROW0_FLAGGED = (
    "BarMark,BarSize,Quantity,NeedsReview,NeedsReviewReason\n"
    "400,#4,6,True,low confidence\n"
    "401,#4,10,False,\n"
)


def test_rows_endpoint_merges_overrides(client, tmp_out, tmp_db):
    job_id = "CN_TEST_merge"
    _seed_completed_job(tmp_out, tmp_db, job_id, CSV_NO_FLAGS)

    resp = client.patch(
        f"/api/v1/jobs/{job_id}/rows/1",
        json={"field": "Quantity", "new_value": "12"},
    )
    assert resp.status_code == 200

    rows = client.get(f"/api/v1/jobs/{job_id}/rows").json()["rows"]
    assert rows[1]["Quantity"] == "12"
    assert rows[1]["_overridden"] is True
    assert rows[0]["_overridden"] is False


def test_accept_honors_override_flagged_row(client, tmp_out, tmp_db):
    """A row flagged via override (CSV says False) must be accepted."""
    job_id = "CN_TEST_ovr_flag"
    _seed_completed_job(tmp_out, tmp_db, job_id, CSV_NO_FLAGS)

    # Flag row 0 through an override — the UI now shows it as needing review.
    client.patch(
        f"/api/v1/jobs/{job_id}/rows/0",
        json={"field": "NeedsReview", "new_value": "true"},
    )

    resp = client.post(f"/api/v1/jobs/{job_id}/accept?reviewed_only=true")
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 1  # old buggy behavior: 0

    rows = client.get(f"/api/v1/jobs/{job_id}/rows").json()["rows"]
    assert all(str(r["NeedsReview"]).lower() == "false" for r in rows)


def test_accept_skips_row_already_accepted_via_override(client, tmp_out, tmp_db):
    """A CSV-flagged row already cleared by an override must not be re-accepted."""
    job_id = "CN_TEST_ovr_clear"
    _seed_completed_job(tmp_out, tmp_db, job_id, CSV_ROW0_FLAGGED)

    # User already accepted row 0 (override clears the CSV flag).
    client.patch(
        f"/api/v1/jobs/{job_id}/rows/0",
        json={"field": "NeedsReview", "new_value": "false"},
    )

    resp = client.post(f"/api/v1/jobs/{job_id}/accept?reviewed_only=true")
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 0  # old buggy behavior: 1 (re-accepted)


def test_accept_reviewed_only_touches_only_flagged_rows(client, tmp_out, tmp_db):
    job_id = "CN_TEST_flag_scope"
    _seed_completed_job(tmp_out, tmp_db, job_id, CSV_ROW0_FLAGGED)

    resp = client.post(f"/api/v1/jobs/{job_id}/accept?reviewed_only=true")
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 1

    rows = client.get(f"/api/v1/jobs/{job_id}/rows").json()["rows"]
    assert str(rows[0]["NeedsReview"]).lower() == "false"
    assert rows[0]["_overridden"] is True
    # Row 1 was never flagged — accept must not create an override for it.
    assert rows[1]["_overridden"] is False
