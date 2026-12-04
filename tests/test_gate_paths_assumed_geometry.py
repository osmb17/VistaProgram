"""Every path that serves, accepts, corrects or exports a row honours the gate for
assumed geometry (shape not drawn, count from an unprinted spacing).

The job below is written the way a barlist.csv from BEFORE this fix looks: the
assumed-shape curb rows still carry their 2'-5" cut on disk. Nothing may serve it
as a cut. Next to them: a valid drawn straight bar, a zero-quantity candidate, and
a circular-cage vertical that is cut-ready and must stay so. Synthetic rows.
"""
from __future__ import annotations

import csv
import io

import pytest

from src import fabrication_gate as FG

ASSUMED = "placeholder_bar_mark shape_and_length_not_drawn shape_not_drawn_straight_assumed"
CUT = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")


def _row(**kw):
    base = {"StructureLabel": "Synthetic inlet", "StructureRef": "S1", "BarMark": "auto", "BarSize": "#4",
            "Quantity": "5", "BarShape": "straight", "BendChartType": "0", "DimA": "", "DimB": "2-5", "DimC": "",
            "DimG": "", "Length": "2-5", "EstimatedCutLength": "2-5", "CutLength": "2-5", "CutLengthRaw": "2-5",
            "CutLengthFinal": "2-5", "FabricatorCutLength": "2-5", "JipDeduction": "0-0", "Location": "curb",
            "Description": "curb", "Spacing": "6in", "NeedsReview": "True", "NeedsReviewReason": ASSUMED}
    return {**base, **kw}


ROWS = [
    _row(),                                                                    # 0 assumed shape, cut on disk
    _row(Quantity="12", Location="top"),                                       # 1 assumed shape, cut on disk
    _row(NeedsReviewReason="placeholder_bar_mark", BarSize="#5", Quantity="8", DimB="3-0", Length="3-0",
         EstimatedCutLength="3-0", CutLength="3-0", CutLengthRaw="3-0", CutLengthFinal="3-0",
         FabricatorCutLength="3-0"),                                           # 2 valid drawn straight bar
    _row(Quantity="", DimB="", Length="", CutLength="", CutLengthRaw="", CutLengthFinal="",
         FabricatorCutLength="", EstimatedCutLength="0-6",
         NeedsReviewReason="placeholder_bar_mark quantity_not_on_view"),       # 3 zero-quantity candidate
    _row(StructureLabel="Circular cage", BarMark="S400", Quantity="18", DimB="9-7", Length="9-7",
         EstimatedCutLength="9-7", CutLength="9-7", CutLengthRaw="9-7", CutLengthFinal="9-7",
         FabricatorCutLength="9-7", NeedsReviewReason="engine_row_evidence_ambiguous",
         Location="verticals"),                                                # 4 READY cage vertical
]


def _seed(tmp_out, tmp_db, job_id, rows=ROWS):
    from src.cnstruct_store import JobStore
    d = tmp_out / job_id
    d.mkdir(parents=True, exist_ok=True)
    with (d / "barlist.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    store = JobStore(tmp_db)
    store.create_job(job_id=job_id, filename="seed.pdf", pdf_path=str(d / "seed.pdf"), out_dir=str(d),
                     model="claude-opus-5-5", ocr=False)
    store.update_job_status(job_id, "completed", message="seeded")
    return store


def _served(client, jid):
    return client.get(f"/api/v1/jobs/{jid}/rows").json()["rows"]


def _held(r):
    return all(str(r.get(c) or "") == "" for c in CUT) and r["_fabrication"]["status"] == "restricted"


def _check_all_paths(client, jid):
    rows = _served(client, jid)
    assert _held(rows[0]) and _held(rows[1]) and _held(rows[3])
    assert rows[0]["EstimatedCutLength"] == "2-5" and rows[0]["Quantity"] in (5, "5")   # kept, as an estimate
    assert rows[2]["CutLengthFinal"] == "3-0" and rows[2]["_fabrication"]["status"] == "unrestricted"
    assert rows[4]["CutLengthFinal"] == "9-7" and rows[4]["_fabrication"]["status"] == "unrestricted"
    dl = list(csv.DictReader(io.StringIO(client.get(f"/api/v1/jobs/{jid}/download/barlist.csv").text)))
    assert [d["CutLengthFinal"] for d in dl] == ["", "", "3-0", "", "9-7"]
    openpyxl = pytest.importorskip("openpyxl")
    x = client.get(f"/api/v1/jobs/{jid}/export/xlsx")
    assert x.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(x.content))["Barlist"]
    hdr = [c.value for c in ws[1]]
    vals = [[c.value for c in row] for row in ws.iter_rows(min_row=2, max_row=6)]
    assert [v[hdr.index("CutLengthFinal")] or "" for v in vals] == ["", "", "3-0", "", "9-7"]
    p = client.get(f"/api/v1/jobs/{jid}/export/pdf")
    if p.status_code == 200:
        import fitz
        text = "".join(pg.get_text() for pg in fitz.open(stream=p.content, filetype="pdf"))
        assert "EST 2-5" in text


def test_every_output_holds_assumed_geometry_and_keeps_valid_cuts(client, tmp_out, tmp_db):
    _seed(tmp_out, tmp_db, "CN_TEST_assumed")
    _check_all_paths(client, "CN_TEST_assumed")


def test_bulk_accept_does_not_release_a_hold(client, tmp_out, tmp_db):
    _seed(tmp_out, tmp_db, "CN_TEST_accept")
    assert client.post("/api/v1/jobs/CN_TEST_accept/accept").status_code == 200
    rows = _served(client, "CN_TEST_accept")
    assert rows[0]["NeedsReview"] in ("false", False)                  # acknowledged...
    _check_all_paths(client, "CN_TEST_accept")                         # ...not released


def test_a_reviewer_correction_or_revision_does_not_release_assumed_geometry(client, tmp_out, tmp_db):
    _seed(tmp_out, tmp_db, "CN_TEST_correct")
    r = client.post("/api/v1/jobs/CN_TEST_correct/rows/0/review",
                    json={"action": "correct", "fields": {"Quantity": "6"}})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/jobs/CN_TEST_correct/rows/1/review",
                    json={"action": "revise", "fields": {"Length": "2-6"}, "note": "customer asked"})
    assert r.status_code == 200, r.text
    rows = _served(client, "CN_TEST_correct")
    assert rows[0]["Quantity"] in (6, "6") and _held(rows[0])         # the correction is kept; still not a cut
    assert _held(rows[1])


@pytest.mark.parametrize("field,value", [
    ("NeedsReviewReason", ""), ("CutLengthFinal", "2-5"), ("CutLength", "2-5"),
    ("FabricatorCutLength", "2-5"), ("EstimatedCutLength", "2-5"), ("Length", "2-5"), ("BarShape", "straight"),
    ("_fabrication", "unrestricted"), ("NotAColumn", "x"),
])
def test_the_row_edit_endpoint_refuses_fields_that_could_release_a_cut(client, tmp_out, tmp_db, field, value):
    _seed(tmp_out, tmp_db, "CN_TEST_patch")
    r = client.patch("/api/v1/jobs/CN_TEST_patch/rows/0", json={"field": field, "new_value": value})
    assert r.status_code == 400, (field, r.status_code, r.text)
    _check_all_paths(client, "CN_TEST_patch")


@pytest.mark.parametrize("field,value", [
    ("BarMark", "C1"), ("BarSize", "#5"), ("Quantity", "4"), ("BendChartType", "2"), ("DimA", "0-6"),
    ("NeedsReview", "false"),                                   # the per-row acknowledge, not a release
    ("DimB", "2-0"), ("DimC", "0-6"), ("DimG", "0-6"), ("Location", "curb face"),
])
def test_the_screen_s_own_edits_still_save_and_never_release(client, tmp_out, tmp_db, field, value):
    _seed(tmp_out, tmp_db, "CN_TEST_patch_ok")
    r = client.patch("/api/v1/jobs/CN_TEST_patch_ok/rows/0", json={"field": field, "new_value": value})
    assert r.status_code == 200, r.text
    assert _held(_served(client, "CN_TEST_patch_ok")[0])


def test_a_stored_reason_edit_from_before_the_check_is_never_applied(client, tmp_out, tmp_db):
    store = _seed(tmp_out, tmp_db, "CN_TEST_stale_edit")
    for i in (0, 1, 3):
        store.upsert_override(job_id="CN_TEST_stale_edit", row_idx=i, field="NeedsReviewReason",
                              old_value=ASSUMED, new_value="", feed_to_gold=False)
    _check_all_paths(client, "CN_TEST_stale_edit")


def test_a_stored_reason_edit_that_keeps_every_restriction_is_still_served(client, tmp_out, tmp_db):
    # A customer revision appends its own token to the reason; that edit is served.
    store = _seed(tmp_out, tmp_db, "CN_TEST_keep_edit")
    store.upsert_override(job_id="CN_TEST_keep_edit", row_idx=0, field="NeedsReviewReason",
                          old_value=ASSUMED, new_value=f"{ASSUMED} customer_revision_cut_length_pending",
                          feed_to_gold=False)
    assert _served(client, "CN_TEST_keep_edit")[0]["NeedsReviewReason"].endswith("customer_revision_cut_length_pending")
    _check_all_paths(client, "CN_TEST_keep_edit")


def test_reviewer_approvals_offer_no_release_for_assumed_geometry(client, tmp_out, tmp_db):
    _seed(tmp_out, tmp_db, "CN_TEST_approvals")
    r = client.get("/api/v1/jobs/CN_TEST_approvals/clearance-approvals")
    assert r.status_code == 200, r.text
    items = r.json().get("items") or []
    assert not any(it.get("row_idx") in (0, 1, 3) for it in items)     # nothing a reviewer could approve them by
    _check_all_paths(client, "CN_TEST_approvals")
