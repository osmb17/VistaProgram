"""
Evidence-linked review (PRO): drawing <-> row navigation, evidence status,
correction provenance and calculation consistency. Offline; no model calls.
"""
from __future__ import annotations

import json

import pytest

from src.row_evidence import (APPROXIMATE, CONFIRMED, MISSING, parse_bbox,
                              row_evidence, rows_at_point)
from tests.test_row_review import review_client, rows_of  # noqa: F401  (fixture)


def _row(**kw):
    base = {"PageNumber": 1, "BarSize": "#5", "Quantity": "6", "Location": "top mat",
            "BBox": "", "EvidenceText": "", "NeedsReviewReason": "", "SourceEvidenceJson": ""}
    base.update(kw)
    return base


class TestEvidenceStatus:
    def test_bbox_on_page_is_confirmed(self):
        ev = row_evidence(_row(BBox="10,20,30,40", EvidenceText='#5 @ 12"'))
        assert ev["status"] == CONFIRMED
        assert ev["locations"] == [{"page": 1, "bbox": [10.0, 20.0, 30.0, 40.0], "exact": True,
                                    "source": "row_bbox", "text": '#5 @ 12"'}]

    def test_text_without_box_is_approximate_page_only(self):
        ev = row_evidence(_row(EvidenceText="#5 @ 12in"))
        assert ev["status"] == APPROXIMATE and ev["locations"] == [] and ev["page"] == 1

    def test_ambiguous_box_is_never_exact(self):
        ev = row_evidence(_row(BBox="10,20,30,40", EvidenceText="#5",
                               NeedsReviewReason="engine_row_evidence_ambiguous"))
        assert ev["status"] == APPROXIMATE
        assert ev["locations"] and not any(l["exact"] for l in ev["locations"])

    def test_engine_unavailable_is_missing(self):
        ev = row_evidence(_row(NeedsReviewReason="engine_row_evidence_unavailable"))
        assert ev["status"] == MISSING

    def test_synthesized_placeholder_text_is_not_evidence(self):
        # bar_takeoff writes "qty size location" when the model gave nothing.
        ev = row_evidence(_row(EvidenceText="6 #5 top mat"))
        assert ev["status"] == MISSING and ev["text"] == ""

    @pytest.mark.parametrize("bad", ["", "1,2,3", "1,2,0,4", "-1,2,3,4", "a,b,c,d", "nan,1,2,3"])
    def test_bad_boxes_are_dropped_not_repaired(self, bad):
        assert parse_bbox(bad) is None

    def test_multiple_locations_across_sheets(self):
        src = [{"source_kind": "schedule", "text": "500 #5", "bbox_xywh": [5, 5, 50, 10], "chosen": True},
               {"source_kind": "plan", "text": "#5 @ 12", "bbox_xywh": [100, 100, 40, 10], "page": 3},
               {"source_kind": "dup", "text": "", "bbox_xywh": [5, 5, 50, 10]}]
        ev = row_evidence(_row(BBox="5,5,50,10", SourceEvidenceJson=json.dumps(src)))
        assert ev["status"] == CONFIRMED
        assert sorted((l["page"], l["bbox"][0]) for l in ev["locations"]) == [(1, 5.0), (3, 100.0)]
        assert ev["text"] == "500 #5"          # chosen source text when the row had none


class TestReverseLookup:
    ROWS = [_row(BBox="0,0,100,100"), _row(BBox="10,10,20,20"),
            _row(BBox="0,0,100,100", NeedsReviewReason="engine_row_evidence_ambiguous"),
            _row(EvidenceText="#4 @ 18"), _row(PageNumber=2, BBox="0,0,100,100")]

    def test_smallest_exact_box_first_others_separated(self):
        r = rows_at_point(self.ROWS, 1, 15, 15)
        assert [h["row_idx"] for h in r["hits"]] == [1, 0]
        assert [c["row_idx"] for c in r["candidates"]] == [2]
        assert r["page_only"] == [3]

    def test_other_page_and_empty_point(self):
        assert [h["row_idx"] for h in rows_at_point(self.ROWS, 2, 50, 50)["hits"]] == [4]
        assert rows_at_point(self.ROWS, 1, 500, 500)["hits"] == []


class TestApi:
    def test_rows_carry_evidence_and_summary(self, review_client):  # noqa: F811
        c, _, _ = review_client
        body = c.get("/api/v1/jobs/J_REVIEW/rows").json()
        st = [r["_evidence"]["status"] for r in body["rows"]]
        assert st == [CONFIRMED, APPROXIMATE, CONFIRMED]
        assert body["evidence_summary"]["counts"] == {CONFIRMED: 2, APPROXIMATE: 1, MISSING: 0}
        assert body["evidence_summary"]["pages"] == [1, 2]
        assert all(r["_original"] == {} for r in body["rows"])

    def test_evidence_at_point(self, review_client):  # noqa: F811
        c, _, _ = review_client
        r = c.get("/api/v1/jobs/J_REVIEW/evidence/at", params={"page": 1, "x": 200, "y": 340}).json()
        assert [h["row_idx"] for h in r["hits"]] == [0] and r["page_only"] == [1]
        r2 = c.get("/api/v1/jobs/J_REVIEW/evidence/at", params={"page": 2, "x": 15, "y": 25}).json()
        assert [h["row_idx"] for h in r2["hits"]] == [2]
        assert c.get("/api/v1/jobs/J_REVIEW/evidence/at",
                     params={"page": 0, "x": 1, "y": 1}).status_code == 400
        assert c.get("/api/v1/jobs/NOPE/evidence/at",
                     params={"page": 1, "x": 1, "y": 1}).status_code == 404

    def test_confirm_stores_evidence_provenance(self, review_client):  # noqa: F811
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "confirm", "corrector": "est1",
                           "evidence_location": {"page": 1, "bbox": [110, 325, 700, 45]}})
        assert res.status_code == 200, res.text
        row = rows_of(c)[0]
        assert row["_review_status"] == "confirmed" and row["_reviewed_by"] == "est1"
        ev = row["_review_evidence"]
        assert ev["pipeline"]["status"] == CONFIRMED
        assert ev["reviewer_location"] == {"page": 1, "bbox": [110.0, 325.0, 700.0, 45.0],
                                           "source": "reviewer"}
        assert row["BBox"] == "110,325,700,45"          # drawing box itself untouched

    def test_bad_evidence_location_rejected_and_nothing_written(self, review_client):  # noqa: F811
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/1/review",
                     json={"action": "correct", "fields": {"Quantity": "9"},
                           "evidence_location": {"page": 1, "bbox": [1, 2, 0, 4]}})
        assert res.status_code == 400
        row = rows_of(c)[1]
        assert row["Quantity"] in (8, "8") and row["_review_status"] == "unreviewed"

    @pytest.mark.parametrize("fields", [{"Quantity": "abc"}, {"Quantity": "-3"}, {"Quantity": "2.5"},
                                        {"BarSize": "5"}, {"BarSize": "#99"}])
    def test_invalid_values_rejected_not_coerced(self, review_client, fields):  # noqa: F811
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "correct", "fields": fields})
        assert res.status_code == 400
        assert rows_of(c)[0]["_review_status"] == "unreviewed"

    def test_correction_preserves_ai_value_and_isolates_rows(self, review_client):  # noqa: F811
        c, _, _ = review_client
        before = rows_of(c)
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"BarSize": "#6", "Quantity": "7"},
                           "corrector": "est1", "note": "schedule says #6"})
        assert res.status_code == 200, res.text
        after = rows_of(c)
        r0 = after[0]
        assert r0["BarSize"] == "#6" and str(r0["Quantity"]) == "7"
        assert r0["_original"]["BarSize"]["ai_value"] == "#5"
        assert r0["_original"]["Quantity"]["ai_value"] == "6"
        # evidence still describes the drawing, not the edit
        assert r0["_evidence"] == before[0]["_evidence"]
        # other rows untouched
        for b, a in zip(before[1:], after[1:]):
            assert {k: v for k, v in a.items() if not k.startswith("_")} == \
                   {k: v for k, v in b.items() if not k.startswith("_")}

    def test_size_correction_recalculates_via_engine(self, review_client):  # noqa: F811
        """Derived values come from derived_recalc, the same function the
        correction path always used - not a second copy of the math."""
        from src.derived_recalc import recalculate_after_correction
        c, _, _ = review_client
        base = rows_of(c)[0]
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"BarSize": "#6"}}).json()
        merged = {k: v for k, v in base.items() if not k.startswith("_")}
        merged["BarSize"] = "#6"
        expected = recalculate_after_correction(merged, {"BarSize": {}})
        assert res["recalculated"] == expected
        # a quantity-only fix never touches derived values
        res2 = c.post("/api/v1/jobs/J_REVIEW/rows/2/review",
                      json={"action": "correct", "fields": {"Quantity": "11"}}).json()
        assert res2["recalculated"] == {}
