"""
Customer length revisions — the cut-length policy (derived_after_revision).

Rows are copied from the real 2026-11-01 PRO runs:
  * UCSB light standard: 4 #6 straight, drawing says 66in ("4-NO.6 BARS 66" LONG").
    Carlos later asked for 48in: a customer revision, not a misread.
  * Oct 27 pier: 4 #5 with a 0-9 hook (bend chart 1): a bent bar.

Policy: a straight bar's cut length becomes the revised length; a bent bar's
stale cut lengths are blanked and the row goes to engineering review; an
invalid length is rejected and nothing is stored. The drawing value survives.
"""

from __future__ import annotations

import csv
import io
import tempfile
from pathlib import Path

import pytest

UCSB_66 = {
    "PageNumber": "1", "StructureKey": "page_1", "StructureLabel": "Light Standard Foundation (LIGHT STANDARD FDN. DET.)",
    "BarMark": "auto", "BarSize": "#6", "Quantity": "4", "Length": "5-6", "CutLength": "5-6",
    "CutLengthRaw": "5-6", "CutLengthFinal": "5-6", "EstimatedCutLength": "5-6", "FabricatorCutLength": "5-6",
    "JipDeduction": "0-0", "BarShape": "straight", "BendType": "0", "BendChartType": "0",
    "DimA": "", "DimB": "5-6", "DimC": "", "DimG": "", "HookLeft": "none", "HookRight": "none",
    "Location": "vertical longitudinal bars at quarter points — typ",
    "Description": "vertical longitudinal bars at quarter points (fixed qty=4)",
    "EvidenceText": '4-NO.6 BARS 66" LONG AT QUARTER POINTS',
    "NeedsReview": "True", "NeedsReviewReason": "placeholder_bar_mark",
}
OCT27_HOOKED = {
    **UCSB_66,
    "StructureLabel": "Light Pole Concrete Base (24in dia circular pier)", "BarSize": "#5",
    "Length": "5-8", "CutLength": "6-3.5", "CutLengthRaw": "6-5", "CutLengthFinal": "6-3.5",
    "EstimatedCutLength": "6-5", "FabricatorCutLength": "6-3.5", "JipDeduction": "0-1.5",
    "BarShape": "right_angle", "BendType": "2", "BendChartType": "1", "DimA": "0-9", "DimB": "5-8",
    "HookRight": "0-9", "Location": "pier vertical", "Description": "pier vertical (fixed qty=4)",
    "EvidenceText": "#5 VERTICAL REBAR TYPICAL OF 4; STANDARD 180 J-HOOK AT BOTTOM",
}
CUTS = ("CutLength", "CutLengthRaw", "CutLengthFinal", "EstimatedCutLength", "FabricatorCutLength")
NOTE = "Carlos 2026-10-30: customer wants 48in verticals"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from src.cnstruct_api import create_app
    from src.cnstruct_store import JobStore

    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "t.db"
        job_dir = Path(d) / "J_LEN"
        job_dir.mkdir()
        with open(job_dir / "barlist.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(UCSB_66))
            w.writeheader()
            w.writerows([UCSB_66, OCT27_HOOKED])
        make = lambda: create_app(out_root=Path(d) / "jobs", db_path=db,  # noqa: E731
                                  redis_url="local://inproc", queue_name="t")
        jobs = JobStore(db)
        jobs.create_job("J_LEN", "ucsb.pdf", str(Path(d) / "p.pdf"), str(job_dir), "m", False)
        with TestClient(make(), raise_server_exceptions=False) as c:
            yield c, jobs, make


def revise(c, row, length, note=NOTE):
    return c.post(f"/api/v1/jobs/J_LEN/rows/{row}/review",
                  json={"action": "revise", "fields": {"Length": length}, "note": note, "corrector": "dane"})


def rows(c):
    r = c.get("/api/v1/jobs/J_LEN/rows")
    assert r.status_code == 200, r.text
    body = r.json()
    return body["rows"] if isinstance(body, dict) else body


# ── UCSB 66in → 48in (straight) ────────────────────────────────────────────────

@pytest.mark.parametrize("typed", ["48", "48in", "4-0", "4ft 0in"])
def test_ucsb_straight_vertical_revised_to_48(env, typed):
    c, jobs, _ = env
    r = revise(c, 0, typed)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "revised"
    assert body["changed"] == {"Length": {"old_value": "5-6", "new_value": "4-0"}}
    assert {f: body["recalculated"][f] for f in CUTS} == {f: "4-0" for f in CUTS}
    assert body["recalculated"]["DimB"] == "4-0"                 # B described the drawn 66in bar
    row = rows(c)[0]
    assert row["Length"] == "4-0" and all(row[f] == "4-0" for f in CUTS)
    assert row["EvidenceText"] == UCSB_66["EvidenceText"]         # the drawing's words are untouched


def test_drawing_value_and_revision_provenance_are_kept(env):
    c, jobs, _ = env
    assert revise(c, 0, "48").status_code == 200
    ovs = {o["field"]: o for o in jobs.get_overrides("J_LEN") if o["row_idx"] == 0}
    assert ovs["Length"]["old_value"] == "5-6" and ovs["Length"]["new_value"] == "4-0"
    assert ovs["Length"]["note"] == NOTE
    assert all(o["override_by"] == "revision" and o["feed_to_gold"] == 0 for o in ovs.values())
    assert ovs["CutLengthFinal"]["note"] == "derived from the revised length"


def test_revision_stays_out_of_gold_triage_and_the_correction_bank(env, tmp_path):
    c, jobs, _ = env
    assert revise(c, 0, "48").json()["banked"] is False
    assert not [f for f in jobs.list_feedback_corrections() if f["job_id"] == "J_LEN"]
    bank = tmp_path / "bank" / "bank.jsonl"
    assert not bank.exists() or "J_LEN" not in bank.read_text()


# ── bent / hooked bar ──────────────────────────────────────────────────────────

def test_hooked_bar_revision_blanks_stale_cut_lengths_and_requires_review(env):
    c, _, _ = env
    r = revise(c, 1, "4-0")
    assert r.status_code == 200, r.text
    rec = r.json()["recalculated"]
    assert {f: rec[f] for f in CUTS} == {f: "" for f in CUTS}
    assert rec["NeedsReview"] == "True"
    assert "customer_revision_cut_length_pending" in rec["NeedsReviewReason"]
    assert "placeholder_bar_mark" in rec["NeedsReviewReason"]      # earlier reasons kept
    row = rows(c)[1]
    assert row["Length"] == "4-0" and not any(row[f] for f in CUTS)
    assert row["DimA"] == "0-9" and row["HookRight"] == "0-9"       # the drawn hook is not re-detailed


# ── invalid lengths are rejected and nothing is stored ────────────────────────

@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "4-15", "4ft 15in", "12ft garbage", "61-0"])
def test_invalid_length_is_rejected_without_changing_the_row(env, bad):
    c, jobs, _ = env
    r = revise(c, 0, bad)
    assert r.status_code == 400 and "invalid revised length" in r.json()["detail"]
    assert jobs.get_overrides("J_LEN") == []
    assert rows(c)[0]["Length"] == "5-6" and rows(c)[0]["CutLengthFinal"] == "5-6"
    assert 0 not in jobs.get_row_reviews("J_LEN")


# ── persistence across a restart, and the export ──────────────────────────────

def test_revision_persists_across_an_app_restart(env):
    from fastapi.testclient import TestClient

    c, _, make = env
    assert revise(c, 0, "48").status_code == 200
    with TestClient(make(), raise_server_exceptions=False) as c2:
        row = rows(c2)[0]
    assert row["Length"] == "4-0" and row["CutLengthFinal"] == "4-0"


def test_xlsx_builds_the_revision_and_shows_the_drawing_value(env):
    import openpyxl

    c, _, _ = env
    assert revise(c, 0, "48").status_code == 200
    assert revise(c, 1, "4-0").status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/v1/jobs/J_LEN/export/xlsx").content))
    bl = list(wb["Barlist"].iter_rows(values_only=True))
    h = bl[0]
    assert bl[1][h.index("Length")] == "4-0" and bl[1][h.index("CutLengthFinal")] == "4-0"
    assert bl[2][h.index("CutLengthFinal")] in (None, "")          # nobody cuts the hooked bar from 6-3.5
    ch = {(r[0], r[2]): r for r in list(wb["Changes"].iter_rows(values_only=True))[1:]}
    assert ch[(1, "Length")][3:7] == ("5-6", "4-0", "customer revision", NOTE)
    assert ch[(1, "CutLengthFinal")][3:6] == ("5-6", "4-0", "customer revision (derived)")
    blanked = ch[(2, "CutLengthFinal")]                             # xlsx stores "" as an empty cell
    assert (blanked[3], blanked[4] or "", blanked[5]) == ("6-3.5", "", "customer revision (derived)")


# ── PDF export (broken for every job by an em dash since 2026-04) ─────────────

def test_pdf_export_renders_unicode_cut_lengths_and_review_reasons(env):
    import fitz

    c, _, _ = env
    assert revise(c, 1, "4-0").status_code == 200            # hooked bar: cut length withheld
    r = c.get("/api/v1/jobs/J_LEN/export/pdf")
    assert r.status_code == 200, r.text[:300]
    text = " ".join(p.get_text() for p in fitz.open(stream=r.content, filetype="pdf"))
    assert "Cnstruct - Rebar Barlist" in text
    assert "Cut length" in text and "5-6" in text               # the straight #6 cut length is shown
    assert "Review items" in text
    assert "customer_revision_cut_length_pending" in text        # the reason, not just True/False
    assert "quarter points - typ" in text                       # an em dash in a cell no longer fails it
