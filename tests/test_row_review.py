"""
Human review of barlist rows (Track B7).

Confirm and Correct are different signals and are stored differently: a
confirmation changes no value and is never banked as a correction where
old == new. Both close the capture loop that previously recorded predictions
and nothing else.
"""

from __future__ import annotations

import json

import pytest

from src.correction_capture import TakeoffCaptureStore


ROWS = [
    {"PageNumber": 1, "StructureKey": "page_1", "StructureLabel": "Pad",
     "BarMark": "500", "BarSize": "#5", "Quantity": "6", "Spacing": "12in",
     "Location": "top mat", "Description": "top mat EW", "BBox": "110,325,700,45",
     "EvidenceText": '#5 @ 12" O.C.', "CutLengthFinal": "8ft 0in", "DimA": "8-0"},
    {"PageNumber": 1, "StructureKey": "page_1", "StructureLabel": "Pad",
     "BarMark": "501", "BarSize": "#4", "Quantity": "8", "Spacing": "18in",
     "Location": "bottom mat", "Description": "bottom mat", "BBox": "",
     "EvidenceText": "#4 @ 18in", "CutLengthFinal": "6ft 0in", "DimA": "6-0"},
    {"PageNumber": 2, "StructureKey": "page_2", "StructureLabel": "Wall",
     "BarMark": "600", "BarSize": "#6", "Quantity": "10", "Spacing": "12in",
     "Location": "vertical", "Description": "wall vert", "BBox": "10,20,30,40",
     "EvidenceText": "#6 @ 12in", "CutLengthFinal": "10ft 0in", "DimA": "10-0"},
]


@pytest.fixture()
def review_client(tmp_path, monkeypatch):
    """A job with a barlist on disk and an isolated correction bank."""
    import csv
    import tempfile
    from pathlib import Path

    from fastapi.testclient import TestClient

    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))

    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "test.db"
        from src.cnstruct_api import create_app
        from src.cnstruct_store import JobStore

        app = create_app(out_root=Path(d) / "jobs", db_path=db,
                         redis_url="local://inproc", queue_name="test")

        def seed(job_id: str) -> Path:
            job_dir = Path(d) / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            with open(job_dir / "barlist.csv", "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(ROWS[0]))
                w.writeheader()
                w.writerows(ROWS)
            return job_dir

        jobs = JobStore(db)
        jobs.create_job("J_REVIEW", "plans.pdf", str(Path(d) / "p.pdf"),
                        str(seed("J_REVIEW")), "m", False)
        with TestClient(app, raise_server_exceptions=False) as c:
            c.seed_job = seed          # type: ignore[attr-defined]
            c.jobs = jobs              # type: ignore[attr-defined]
            yield c, jobs, tmp_path / "bank"


def bank_events(bank_dir):
    path = bank_dir / "bank.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def rows_of(c, job="J_REVIEW"):
    return c.get(f"/api/v1/jobs/{job}/rows").json()["rows"]


class TestStartsUnreviewed:
    def test_ai_rows_are_never_pre_confirmed(self, review_client):
        c, _, _ = review_client
        rows = rows_of(c)
        assert len(rows) == 3
        assert all(r["_review_status"] == "unreviewed" for r in rows)
        assert all(r["_reviewed_at"] is None for r in rows)


class TestConfirm:
    def test_confirm_sets_state_and_changes_no_value(self, review_client):
        c, _, bank = review_client
        before = rows_of(c)[0]
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "confirm", "corrector": "DR"})
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "confirmed"
        assert body["changed"] == {}
        assert body["banked"] is True

        after = rows_of(c)[0]
        assert after["_review_status"] == "confirmed"
        assert after["_reviewed_at"]
        for field in ("BarMark", "BarSize", "Quantity", "Spacing"):
            assert after[field] == before[field]

    def test_confirmation_is_banked_as_a_confirmation_not_a_correction(self, review_client):
        c, _, bank = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        events = bank_events(bank)
        assert [e["event"] for e in events] == ["confirmation"]
        # Emphatically NOT a correction with old == new.
        assert "corrected" not in events[0]

    def test_confirming_one_row_leaves_the_others_alone(self, review_client):
        c, _, _ = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/1/review", json={"action": "confirm"})
        assert [r["_review_status"] for r in rows_of(c)] == [
            "unreviewed", "confirmed", "unreviewed"]


class TestCorrect:
    def test_single_field_correction_applies_and_persists(self, review_client):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"Quantity": "9"},
                           "note": "recount", "corrector": "DR"})
        assert res.status_code == 200
        assert res.json()["status"] == "corrected"
        assert res.json()["changed"] == {"Quantity": {"old_value": "6", "new_value": "9"}}

        row = rows_of(c)[0]
        assert row["Quantity"] == "9"
        assert row["_review_status"] == "corrected"

    def test_multi_field_correction_is_one_event_with_field_level_detail(self, review_client):
        c, _, bank = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct",
                           "fields": {"Quantity": "12", "BarSize": "#6"},
                           "corrector": "DR"})
        assert res.status_code == 200
        assert set(res.json()["changed"]) == {"Quantity", "BarSize"}

        corrections = [e for e in bank_events(bank) if e["event"] == "correction"]
        assert len(corrections) == 1, "two fields in one review = one event"
        assert corrections[0]["corrected"] == {"Quantity": "12", "BarSize": "#6"}

    def test_the_original_prediction_survives_the_correction(self, review_client):
        c, db, _ = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"Quantity": "9"}})
        ov = [o for o in db.get_overrides("J_REVIEW") if o["field"] == "Quantity"][0]
        assert ov["old_value"] == "6"
        assert ov["new_value"] == "9"

    def test_a_second_correction_keeps_the_first_prediction_and_adds_history(self, review_client):
        c, db, bank = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"Quantity": "9"}})
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"Quantity": "11"}})
        ov = [o for o in db.get_overrides("J_REVIEW") if o["field"] == "Quantity"][0]
        # old_value still the ORIGINAL extraction, not the intermediate 9.
        assert ov["old_value"] == "6"
        assert ov["new_value"] == "11"
        # And both decisions remain in the append-only bank.
        corrections = [e for e in bank_events(bank) if e["event"] == "correction"]
        assert [e["corrected"]["Quantity"] for e in corrections] == ["9", "11"]

    def test_a_no_op_correction_is_rejected_rather_than_banked(self, review_client):
        c, _, bank = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"Quantity": "6"}})
        assert res.status_code == 400
        assert bank_events(bank) == []

    def test_a_correction_with_no_fields_is_rejected(self, review_client):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {}})
        assert res.status_code == 400


class TestFieldOwnership:
    @pytest.mark.parametrize("field", ["CutLengthFinal", "DimA", "BendType", "BarShape"])
    def test_calculator_derived_fields_cannot_be_hand_edited(self, review_client, field):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {field: "99"}})
        assert res.status_code == 400
        assert "derived" in res.json()["detail"]

    def test_unknown_fields_are_rejected(self, review_client):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"Confidence": "1.0"}})
        assert res.status_code == 400

    def test_a_rejected_correction_leaves_the_row_unreviewed(self, review_client):
        c, _, _ = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"DimA": "9-9"}})
        assert rows_of(c)[0]["_review_status"] == "unreviewed"


class TestSemanticsAndProvenance:
    def test_confirmed_and_corrected_are_distinct_states(self, review_client):
        c, _, bank = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        c.post("/api/v1/jobs/J_REVIEW/rows/2/review",
               json={"action": "correct", "fields": {"BarMark": "601"}})
        assert [r["_review_status"] for r in rows_of(c)] == [
            "confirmed", "unreviewed", "corrected"]
        kinds = sorted(e["event"] for e in bank_events(bank))
        assert kinds == ["confirmation", "correction"]

    def test_the_banked_event_carries_row_identity_and_job(self, review_client):
        c, _, bank = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/2/review",
                     json={"action": "correct", "fields": {"Quantity": "14"},
                           "corrector": "DR", "note": "miscount"})
        event = [e for e in bank_events(bank) if e["event"] == "correction"][0]
        assert event["job_id"] == "J_REVIEW"
        assert event["row_key"] == res.json()["row_key"]
        assert event["corrector"] == "DR"
        assert event["reason"] == "miscount"
        assert event["ts"]

    def test_a_row_without_a_bbox_is_still_fully_reviewable(self, review_client):
        # Row 1 has BBox "" — no drawing location, but review must still work.
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/1/review",
                     json={"action": "correct", "fields": {"Quantity": "10"}})
        assert res.status_code == 200
        assert rows_of(c)[1]["_review_status"] == "corrected"

    def test_old_jobs_without_model_metadata_remain_reviewable(self, review_client):
        # These fixture rows carry no model/prompt columns at all.
        c, _, _ = review_client
        assert c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                      json={"action": "confirm"}).status_code == 200


class TestPersistenceAndIsolation:
    def test_review_survives_rereading_the_job(self, review_client):
        c, _, _ = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        c.post("/api/v1/jobs/J_REVIEW/rows/2/review",
               json={"action": "correct", "fields": {"Quantity": "14"}})
        for _ in range(3):                       # repeated reloads
            statuses = [r["_review_status"] for r in rows_of(c)]
            assert statuses == ["confirmed", "unreviewed", "corrected"]

    def test_reviews_do_not_leak_between_jobs(self, review_client):
        c, db, _ = review_client
        db.create_job("J_OTHER", "y.pdf", "p.pdf", str(c.seed_job("J_OTHER")), "m", False)
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        assert all(r["_review_status"] == "unreviewed" for r in rows_of(c, "J_OTHER"))

    def test_clearing_a_review_returns_the_row_to_unreviewed(self, review_client):
        c, _, _ = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        assert c.delete("/api/v1/jobs/J_REVIEW/rows/0/review").json()["ok"] is True
        assert rows_of(c)[0]["_review_status"] == "unreviewed"

    def test_unknown_job_and_out_of_range_row_are_rejected(self, review_client):
        c, _, _ = review_client
        assert c.post("/api/v1/jobs/NOPE/rows/0/review",
                      json={"action": "confirm"}).status_code == 404
        assert c.post("/api/v1/jobs/J_REVIEW/rows/99/review",
                      json={"action": "confirm"}).status_code == 400
        assert c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                      json={"action": "bogus"}).status_code == 400


class TestCaptureLoopClosed:
    def test_the_bank_gains_real_correction_events_end_to_end(self, review_client):
        """The regression this whole track exists to fix: the bank used to
        contain predictions and nothing else."""
        c, _, bank = review_client
        store = TakeoffCaptureStore(bank)
        store.record_predictions("J_REVIEW", [dict(ROWS[0], JobID="J_REVIEW")])
        assert store.stats().get("correction", 0) == 0

        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"Quantity": "9"}, "corrector": "DR"})
        c.post("/api/v1/jobs/J_REVIEW/rows/2/review", json={"action": "confirm"})

        stats = TakeoffCaptureStore(bank).stats()
        assert stats.get("correction", 0) == 1
        assert stats.get("confirmation", 0) == 1
        assert stats.get("prediction", 0) >= 1
