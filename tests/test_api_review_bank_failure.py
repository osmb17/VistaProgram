"""A failing correction bank must not lose the reviewer's confirm (it used to 500)."""
from __future__ import annotations

from pathlib import Path

from src.cnstruct_store import JobStore


def test_confirm_still_saves_when_the_bank_cannot_be_written(client, tmp_out, tmp_db, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")                                    # a file where the bank folder must go
    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(blocker / "bank"))
    job_dir = Path(tmp_out) / "CN_TEST_rb1"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "barlist.csv").write_text(
        "BarMark,BarSize,Quantity,NeedsReview,NeedsReviewReason\n400,#4,6,True,low confidence\n",
        encoding="utf-8")
    JobStore(tmp_db).create_job("CN_TEST_rb1", "seed.pdf", str(job_dir / "seed.pdf"),
                                str(job_dir), "m", False)

    resp = client.post("/api/v1/jobs/CN_TEST_rb1/rows/0/review",
                       json={"action": "confirm", "corrector": "DR"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["banked"] is False and body["bank_error"]
