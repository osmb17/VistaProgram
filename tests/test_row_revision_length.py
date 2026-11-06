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
# PR #3: a J-hook pier vertical the cage engine cannot bend. Classic writes it
# as a straight `Str` row with every cut length (and DimB) withheld.
JHOOK_WITHHELD = {
    **UCSB_66,
    "StructureLabel": "Circular pier cage", "BarSize": "#5", "Length": "", "CutLength": "",
    "CutLengthRaw": "", "CutLengthFinal": "", "EstimatedCutLength": "", "FabricatorCutLength": "",
    "DimB": "", "Location": "pier vertical", "Description": "pier vertical (fixed qty=8)",
    "EvidenceText": "(8) #5 VERT W/ 180 J-HOOK",
    "NeedsReviewReason": "printed_bend_not_modelled: vertical_end_hook: the drawing prints a bend on "
                         "this bar that the engine's shape does not include, so the engine length is "
                         "short of the fabricated bar — cut length withheld until the bend is detailed",
}
# A shop-default row (no drawing evidence) and a markup row, withheld the same
# way; the markup reason is combined with an unrelated earlier reason.
SHOP_DEFAULT_WITHHELD = {
    **JHOOK_WITHHELD, "StructureLabel": "Circular pier cage", "Location": "cage stiffener ring",
    "EvidenceText": "", "NeedsReviewReason": "shop_default_not_on_drawing: stiffener_ring is a shop "
    "default, not on the drawing — cut length withheld until an estimator accepts the shop practice for this job",
}
MARKUP_WITHHELD = {
    **JHOOK_WITHHELD, "Location": "added dowel (handwritten)", "EvidenceText": "4 #5 DOWELS (markup)",
    "NeedsReviewReason": "placeholder_bar_mark markup_not_drawing_evidence",
}
WITHHELD = {2: "printed_bend_not_modelled", 3: "shop_default_not_on_drawing", 4: "markup_not_drawing_evidence"}
CUTS = ("CutLength", "CutLengthRaw", "CutLengthFinal", "EstimatedCutLength", "FabricatorCutLength")
# What something could cut steel from. On a restricted row EstimatedCutLength is
# the labelled ESTIMATE instead (owner decision, 2026-11-06), so it is not here.
FAB = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")
LABEL = "ESTIMATE / NOT FOR FABRICATION"


def _unlabelled(pdf_text, value):
    """True if `value` appears in the PDF anywhere other than as a marked estimate."""
    return value in pdf_text.replace(f"EST {value}", "")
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
            w.writerows([UCSB_66, OCT27_HOOKED, JHOOK_WITHHELD, SHOP_DEFAULT_WITHHELD, MARKUP_WITHHELD])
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


# ── withheld cut length (PR #3) ────────────────────────────────────────────────

def _assert_still_withheld(c, idx, rec, length="6-0"):
    token = WITHHELD[idx]
    assert not any(rec.get(f) for f in FAB) and not rec.get("DimB")
    assert rec.get("EstimatedCutLength") == length             # the revised length is the estimate
    assert rec["NeedsReview"] == "True"
    assert "customer_revision_cut_length_pending" in rec["NeedsReviewReason"]
    assert token in rec["NeedsReviewReason"]                  # the restriction is not cleared
    row = rows(c)[idx]
    assert row["Length"] == length                             # the customer's length is recorded
    assert not any(row[f] for f in FAB) and not row["DimB"]    # ...but is never a cut length
    assert row["EstimatedCutLength"] == length                 # ...only an estimate
    assert row["_fabrication"] == {"status": "restricted", "label": LABEL, "estimate": length}
    assert str(row["NeedsReview"]).lower() == "true" and token in row["NeedsReviewReason"]


@pytest.mark.parametrize("idx", sorted(WITHHELD))
def test_withheld_row_revision_never_ships_a_cut_length(env, idx):
    """These rows look straight (Str, BarShape "straight"), but their cut length
    was withheld on purpose. A revised length must not become it."""
    c, _, _ = env
    r = revise(c, idx, "6-0")
    assert r.status_code == 200, r.text
    _assert_still_withheld(c, idx, r.json()["recalculated"])


@pytest.mark.parametrize("idx", sorted(WITHHELD))
def test_accept_flagged_then_revision_still_withholds(env, idx):
    """'Accept flagged' clears NeedsReview but leaves the reason; the bar is still
    unresolved, so a later revision withholds again and re-flags the row."""
    c, _, _ = env
    assert c.post("/api/v1/jobs/J_LEN/accept").status_code == 200
    assert str(rows(c)[idx]["NeedsReview"]).lower() == "false"
    r = revise(c, idx, "6-0")
    assert r.status_code == 200, r.text
    _assert_still_withheld(c, idx, r.json()["recalculated"])


def test_markup_reason_combined_with_another_reason_keeps_both():
    from src.derived_recalc import derived_after_revision
    out = derived_after_revision({**MARKUP_WITHHELD, "Length": "6-0"},
                                 {"Length": {"old_value": "", "new_value": "6-0"}})
    assert out["NeedsReviewReason"].startswith("placeholder_bar_mark markup_not_drawing_evidence")
    assert not any(out.get(f) for f in FAB) and out["EstimatedCutLength"] == "6-0"


def test_bar_size_correction_never_revives_a_withheld_cut_length():
    """`recalculate_after_correction` is a SECOND entry point: the review
    endpoint calls it unconditionally, one line before `derived_after_revision`.

    Today a withheld row reaches it with every cut length already blank
    (rebar_calculator blanks all six when it withholds), so `recompute_derived`
    finds no raw length and returns {}. This test pins the guarantee to the
    WITHHOLDING itself rather than to that upstream blanking: a withheld row
    that still carries a raw cut length must not get one back either.
    """
    from src.derived_recalc import recalculate_after_correction

    stale = {**JHOOK_WITHHELD, "CutLengthRaw": "10-0", "EstimatedCutLength": "10-0",
             "JipDeduction": ""}
    out = recalculate_after_correction(stale, {"BarSize": {"old_value": "#5", "new_value": "#6"}})
    assert not any(out.get(f) for f in CUTS), f"a withheld row got a cut length back: {out}"


_RAW_ONLY = {"CutLengthRaw": "10-0", "EstimatedCutLength": "10-0", "JipDeduction": "",
             "CutLength": "", "CutLengthFinal": "", "FabricatorCutLength": ""}


@pytest.mark.parametrize("withheld", [JHOOK_WITHHELD, SHOP_DEFAULT_WITHHELD, MARKUP_WITHHELD],
                         ids=list(WITHHELD.values()))
def test_recompute_derived_never_derives_a_withheld_cut_length(withheld):
    """Direct call at the computation boundary: raw length present, finals blank
    (the realistic leftover shape). Nothing derived — not FabricatorCutLength,
    CutLengthFinal or JipDeduction — and {} rather than blank overrides."""
    from src.derived_recalc import recompute_derived

    assert recompute_derived({**withheld, **_RAW_ONLY}) == {}


def test_recompute_derived_still_works_with_the_same_raw_length_when_not_withheld():
    """Control for the test above: the identical raw-only row without a
    withholding token does derive a cut length, so the {} is the guard's doing."""
    from src.derived_recalc import recompute_derived

    out = recompute_derived({**UCSB_66, **_RAW_ONLY})
    assert out.get("FabricatorCutLength") == "10-0" and out.get("CutLengthFinal") == "10-0"


def test_bar_size_correction_still_refreshes_a_normal_bent_bar():
    """The guard must not freeze ordinary rows: the hooked pier bar still has its
    deduction and final cut length refreshed after a bar-size correction."""
    from src.derived_recalc import recalculate_after_correction

    out = recalculate_after_correction({**OCT27_HOOKED, "BarSize": "#6"},
                                       {"BarSize": {"old_value": "#5", "new_value": "#6"}})
    assert out.get("CutLengthFinal") and out.get("JipDeduction")


def test_straight_bar_with_unrelated_reason_still_takes_the_revised_length():
    """The fix keys on withholding tokens only; a straight bar flagged for an
    unrelated reason (here placeholder_bar_mark) is unaffected."""
    from src.derived_recalc import derived_after_revision
    out = derived_after_revision({**UCSB_66, "Length": "4-0"},
                                 {"Length": {"old_value": "5-6", "new_value": "4-0"}})
    assert {f: out[f] for f in CUTS} == {f: "4-0" for f in CUTS} and out["DimB"] == "4-0"
    assert "NeedsReview" not in out and "NeedsReviewReason" not in out


def test_withheld_revisions_stay_blank_in_every_export(env):
    import openpyxl
    import fitz

    c, _, _ = env
    for idx in WITHHELD:
        assert revise(c, idx, "6-0").status_code == 200
    # XLSX: the Barlist sheet carries every column, merged with the overrides.
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/v1/jobs/J_LEN/export/xlsx").content))
    bl = list(wb["Barlist"].iter_rows(values_only=True))
    h = bl[0]
    for idx, token in WITHHELD.items():
        r = bl[idx + 1]
        assert r[h.index("Length")] == "6-0"
        assert all(r[h.index(f)] in (None, "") for f in FAB) and r[h.index("DimB")] in (None, "")
        assert r[h.index("EstimatedCutLength")] == "6-0" and r[h.index("Fabrication")] == LABEL
        assert token in r[h.index("NeedsReviewReason")]
        assert str(r[h.index("NeedsReview")]).lower() == "true"
    # PDF: the Cut length column never prints the revised length, and each row is a review item.
    text = " ".join(p.get_text() for p in fitz.open(stream=c.get("/api/v1/jobs/J_LEN/export/pdf").content,
                                                     filetype="pdf"))
    assert not _unlabelled(text, "6-0")                        # only ever printed as "EST 6-0"
    assert "EST 6-0" in text and "NOT FOR FAB" in text
    for token in WITHHELD.values():
        assert token in text
    # Raw barlist.csv artifact: unchanged by the revision, cut lengths still blank.
    raw = list(csv.DictReader(io.StringIO(c.get("/api/v1/jobs/J_LEN/download/barlist.csv").text)))
    for idx in WITHHELD:
        assert not any(raw[idx][f] for f in CUTS)              # the raw artifact predates any revision


# ── overrides v20 already stored for withheld rows ─────────────────────────────
# Before PR #9, a Revise of a withheld row took the straight-bar branch and
# stored the revised length in every cut-length column (and DimB) as
# system-owned overrides. Deploying code does not touch those rows, so every
# output that merges overrides must refuse to serve them.

V20_STORED = {"Length": "6-0", **{f: "6-0" for f in CUTS}, "DimB": "6-0"}


def _plant_v20_revision(jobs, idx):
    src = {2: JHOOK_WITHHELD, 3: SHOP_DEFAULT_WITHHELD, 4: MARKUP_WITHHELD}[idx]
    for field, value in V20_STORED.items():
        jobs.upsert_override(job_id="J_LEN", row_idx=idx, field=field, old_value=str(src.get(field, "")),
                             new_value=value, feed_to_gold=False, note="as v20 stored it",
                             override_by="revision")


def _served(c, idx):
    """What each fabrication output shows for row idx: /rows, XLSX, PDF text."""
    import fitz
    import openpyxl

    row = rows(c)[idx]
    bl = list(openpyxl.load_workbook(io.BytesIO(c.get("/api/v1/jobs/J_LEN/export/xlsx").content))
              ["Barlist"].iter_rows(values_only=True))
    xl = dict(zip(bl[0], bl[idx + 1]))
    pdf = " ".join(p.get_text() for p in fitz.open(stream=c.get("/api/v1/jobs/J_LEN/export/pdf").content,
                                                   filetype="pdf"))
    return row, xl, pdf


def _assert_nothing_fabricable(c, idx):
    row, xl, pdf = _served(c, idx)
    for f in (*FAB, "DimB"):
        assert not row.get(f), f"/rows serves {f}={row.get(f)!r}"
        assert xl.get(f) in (None, ""), f"XLSX serves {f}={xl.get(f)!r}"
    assert not _unlabelled(pdf, "6-0"), "the PDF prints the stale length as a cut length"
    assert row["_fabrication"]["status"] == "restricted" and xl["Fabrication"] == LABEL
    assert str(row["NeedsReview"]).lower() == "true" and WITHHELD[idx] in row["NeedsReviewReason"]


@pytest.mark.parametrize("idx", sorted(WITHHELD))
def test_v20_cut_length_overrides_are_not_served_for_a_withheld_row(env, idx):
    c, jobs, _ = env
    _plant_v20_revision(jobs, idx)
    _assert_nothing_fabricable(c, idx)
    assert rows(c)[idx]["Length"] == "6-0"     # the customer's length is still recorded


def test_new_revise_on_withheld_jhook_clears_a_stale_dimb(env):
    """A fresh Revise blanks the cut lengths; it must blank the stale DimB too —
    on a Str row DimB is the bar length restated, not a bend leg."""
    c, jobs, _ = env
    _plant_v20_revision(jobs, 2)
    assert revise(c, 2, "7-0").status_code == 200
    _assert_nothing_fabricable(c, 2)
    assert rows(c)[2]["Length"] == "7-0"


def test_bar_size_correction_after_withholding_serves_no_stale_cut_length(env):
    c, jobs, _ = env
    _plant_v20_revision(jobs, 2)
    r = c.post("/api/v1/jobs/J_LEN/rows/2/review",
               json={"action": "correct", "fields": {"BarSize": "#6"}, "corrector": "dane"})
    assert r.status_code == 200, r.text
    _assert_nothing_fabricable(c, 2)
    assert rows(c)[2]["BarSize"] == "#6"       # the correction itself still lands


def test_ordinary_straight_and_bent_bars_still_serve_their_overrides(env):
    """Normal rows are untouched: a straight revision is served everywhere, and a
    bent bar's DimB is a real leg that a revision does not clear."""
    c, _, _ = env
    assert revise(c, 0, "4-0").status_code == 200
    row, xl, pdf = _served(c, 0)
    assert all(row[f] == "4-0" for f in CUTS) and row["DimB"] == "4-0"
    assert all(xl[f] == "4-0" for f in CUTS) and xl["DimB"] == "4-0"
    assert "4-0" in pdf
    assert revise(c, 1, "6-0").status_code == 200
    assert rows(c)[1]["DimB"] == "5-8"          # the hooked bar's leg survives


def test_withheld_bent_row_keeps_its_dimb_leg():
    """Only a STRAIGHT row's DimB restates the length. A withheld bent row's DimB
    is a drawn leg: neither the revision nor the output mask may clear it."""
    from src.derived_recalc import derived_after_revision, withheld_override_fields

    bent = {**JHOOK_WITHHELD, "BarShape": "right_angle", "BendChartType": "1", "DimB": "5-8"}
    out = derived_after_revision({**bent, "Length": "6-0"}, {"Length": {"old_value": "", "new_value": "6-0"}})
    assert "DimB" not in out
    assert "DimB" not in withheld_override_fields(bent)
    assert "DimB" in withheld_override_fields(JHOOK_WITHHELD)
    assert withheld_override_fields(UCSB_66) == frozenset()


# ── estimation vs fabrication: two separate states ────────────────────────────
# A restricted row shows its best ESTIMATE in estimator views and is withheld
# from everything that cuts steel. Accept flagged acknowledges the uncertainty
# (NeedsReview) but never lifts the restriction; a Revise can only change
# Length, never geometry or bend rules, so it never lifts it either.

def _vista_sheet(c, idx):
    import openpyxl
    vs = list(openpyxl.load_workbook(io.BytesIO(c.get("/api/v1/jobs/J_LEN/export/xlsx").content))
              ["Vista Steel"].iter_rows(values_only=True))
    return dict(zip(vs[0], vs[idx + 1]))


@pytest.mark.parametrize("idx", sorted(WITHHELD))
def test_accept_flagged_acknowledges_but_never_releases_for_fabrication(env, idx):
    c, _, _ = env
    assert revise(c, idx, "6-0").status_code == 200
    assert c.post("/api/v1/jobs/J_LEN/accept").status_code == 200
    row, xl, pdf = _served(c, idx)
    assert str(row["NeedsReview"]).lower() == "false"           # uncertainty acknowledged
    assert row["_fabrication"]["status"] == "restricted"        # ...restriction unchanged
    assert WITHHELD[idx] in row["NeedsReviewReason"]
    assert not any(row[f] for f in FAB) and xl["Fabrication"] == LABEL
    # the PDF still itemises it as not for fabrication, although NeedsReview is now False
    assert "NOT FOR FABRICATION  Row" in pdf and not _unlabelled(pdf, "6-0")


@pytest.mark.parametrize("idx", sorted(WITHHELD))
def test_repeated_revisions_update_the_estimate_and_never_lift_the_restriction(env, idx):
    c, _, _ = env
    for length in ("6-0", "7-6", "5-0"):
        assert revise(c, idx, length).status_code == 200
        row = rows(c)[idx]
        assert row["EstimatedCutLength"] == length and not any(row[f] for f in FAB)
        assert row["_fabrication"]["status"] == "restricted"


def test_estimator_views_label_the_estimate_and_fabrication_views_withhold_it(env):
    c, _, _ = env
    assert revise(c, 2, "6-0").status_code == 200
    row, xl, pdf = _served(c, 2)
    # estimator-oriented views: the estimate, prominently labelled
    assert row["_fabrication"]["estimate"] == "6-0" and row["_fabrication"]["label"] == LABEL
    assert xl["EstimatedCutLength"] == "6-0" and xl["Fabrication"] == LABEL
    assert "EST 6-0" in pdf and "Estimate-NOT FOR FAB" in pdf
    assert "row(s) carry an ESTIMATE / NOT FOR FABRICATION length" in pdf
    # fabrication-oriented views: nothing to cut from
    vs = _vista_sheet(c, 2)
    assert vs["FabCutLength"] in (None, "") and vs["Fabrication"] == LABEL
    assert row["CutLengthFinal"] == "" and row["CutLength"] == ""   # what Classic reads


def test_normal_rows_are_unrestricted_and_carry_no_estimate_label(env):
    c, _, _ = env
    assert revise(c, 0, "4-0").status_code == 200
    for idx in (0, 1):
        row, xl, _ = _served(c, idx)
        assert row["_fabrication"] == {"status": "unrestricted", "label": None, "estimate": None}
        assert xl["Fabrication"] in (None, "") and _vista_sheet(c, idx)["Fabrication"] in (None, "")
    assert rows(c)[0]["CutLengthFinal"] == "4-0"                    # still fabricable


def test_a_populated_estimate_never_becomes_a_cut_length_through_a_correction():
    """With the estimate now stored, recompute_derived must not turn it into a
    FabricatorCutLength: that is what 100b353's guard is for."""
    from src.derived_recalc import recalculate_after_correction

    row = {**JHOOK_WITHHELD, "EstimatedCutLength": "5-6"}
    assert recalculate_after_correction(row, {"BarSize": {"old_value": "#5", "new_value": "#6"}}) == {}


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
