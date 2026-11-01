"""
Customer revisions (UCSB pole base: drawing says 66in verticals, Carlos asked for 48in).

A revision is not a correction. A correction says the extraction misread the
drawing; a revision says the customer wants something other than what the
drawing specifies. So a revision:
  * must name who asked for it (note required)
  * keeps the drawing value (old_value) and shows it on the export
  * never feeds gold, the triage queue or the correction bank
"""

from __future__ import annotations

import io

from tests.test_row_review import bank_events, review_client  # noqa: F401  (fixture)


def _revise(c, row, fields, note="Carlos 2026-11-01: customer revision"):
    return c.post(f"/api/v1/jobs/J_REVIEW/rows/{row}/review",
                  json={"action": "revise", "fields": fields, "note": note, "corrector": "dane"})


def test_revision_requires_a_note(review_client):
    c, _, _ = review_client
    r = _revise(c, 0, {"Quantity": "4"}, note="  ")
    assert r.status_code == 400 and "who requested" in r.json()["detail"]


def test_revision_keeps_the_drawing_value_and_stays_out_of_feedback(review_client):
    c, jobs, bank = review_client
    r = _revise(c, 0, {"Quantity": "4"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "revised"
    assert body["changed"] == {"Quantity": {"old_value": "6", "new_value": "4"}}
    assert body["banked"] is False                      # not a reading correction
    ov = [o for o in jobs.get_overrides("J_REVIEW") if o["field"] == "Quantity"][0]
    assert ov["old_value"] == "6" and ov["override_by"] == "revision" and ov["feed_to_gold"] == 0
    assert not any(e.get("kind") == "correction" for e in bank_events(bank))
    assert not [f for f in jobs.list_feedback_corrections() if f["job_id"] == "J_REVIEW"]


def test_revision_cannot_feed_gold_even_when_asked(review_client):
    c, jobs, _ = review_client
    r = c.post("/api/v1/jobs/J_REVIEW/rows/1/review",
               json={"action": "revise", "fields": {"Quantity": "9"}, "note": "customer", "feed_to_gold": True})
    assert r.status_code == 200, r.text
    ov = [o for o in jobs.get_overrides("J_REVIEW") if o["row_idx"] == 1][0]
    assert ov["feed_to_gold"] == 0


def test_a_correction_still_cannot_set_length(review_client):
    c, _, _ = review_client
    r = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"Length": "4-0"}})
    assert r.status_code == 400 and "derived" in r.json()["detail"]


def test_revision_cannot_set_cut_length_directly(review_client):
    c, _, _ = review_client
    r = _revise(c, 0, {"CutLengthFinal": "4ft 0in"})
    assert r.status_code == 400


def test_export_shows_generated_and_revised_values(review_client):
    import openpyxl

    c, _, _ = review_client
    assert _revise(c, 2, {"Quantity": "8"}).status_code == 200
    assert c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                  json={"action": "correct", "fields": {"BarMark": "502"}}).status_code == 200
    r = c.get("/api/v1/jobs/J_REVIEW/export/xlsx")
    assert r.status_code == 200, r.text
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    barlist = [row for row in wb["Barlist"].iter_rows(values_only=True)]
    head = barlist[0]
    assert barlist[3][head.index("Quantity")] in ("8", 8)     # the job builds the revision
    changes = [row for row in wb["Changes"].iter_rows(values_only=True)]
    assert changes[0][:6] == ("Row", "BarMark", "Field", "Generated value", "Value used", "Kind")
    by_field = {(r[0], r[2]): r for r in changes[1:]}
    assert by_field[(3, "Quantity")][3:6] == ("10", "8", "customer revision")
    assert by_field[(1, "BarMark")][3:6] == ("500", "502", "correction")


def test_export_without_changes_has_no_changes_sheet(review_client):
    import openpyxl

    c, _, _ = review_client
    r = c.get("/api/v1/jobs/J_REVIEW/export/xlsx")
    assert "Changes" not in openpyxl.load_workbook(io.BytesIO(r.content)).sheetnames
