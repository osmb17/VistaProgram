"""Findings from the old-vs-new image-budget A/B runs (2026-10-26, same code,
model, prompts and drawings; only VISTA_MODEL_IMAGE_MAX_EDGE/_PIXELS differ).

G09 (page 2158x2362 = 5.1 MP): the old encoder sent the full page, the API
presented it at ~0.85 scale, and the evidence boxes were read in the wrong
frame (~0.85x the true position). New boxes contain the callout text (checked
visually); old/new ratio = 1/0.85.

1/S3 (old-mode run): the recall gate's remediation pass extracted the same pad
twice ("1/S3" and "Detail 1/S3"); both were engine-solved into identical rows.
Unrelated to the image budget, but a silent double count: now flagged.
"""

import csv
import json
from pathlib import Path

from src.bar_takeoff import _flag_same_callout_in_other_views
from src.llm_claude import model_view_size
from src.schema import BarRecord

FIX = Path(__file__).parent / "fixtures/coordinate_ab"


def test_g09_old_boxes_were_scaled_by_the_api_frame_and_new_boxes_are_not():
    d = json.loads((FIX / "g09_evidence_boxes.json").read_text())
    assert (d["sent_image"]["new"]["w"], d["sent_image"]["new"]["h"]) == model_view_size(2158, 2362)
    api_scale = (3.7e6 / (2158 * 2362)) ** 0.5                    # measured API area budget ~3.7 MP
    for ev, b in d["evidence_boxes"].items():
        ratio_x = b["new"][0] / b["old"][0]
        ratio_y = b["new"][1] / b["old"][1]
        assert abs(ratio_x * api_scale - 1) < 0.03 and abs(ratio_y * api_scale - 1) < 0.03, ev


def _records(path):
    out = []
    for r in csv.DictReader(open(path, newline="")):
        out.append(BarRecord(job_id=r["JobID"], page_number=int(r["PageNumber"]), structure_ref=r["StructureRef"],
                             structure_label=r["StructureLabel"], bar_mark=r["BarMark"], bar_size=r["BarSize"],
                             quantity=r["Quantity"], dim_a=r["DimA"] or None, dim_b=r["DimB"] or None,
                             dim_g=r["DimG"] or None, cut_length=r["CutLength"] or None,
                             evidence_text=r["EvidenceText"] or "", needs_review=r["NeedsReview"] == "True",
                             needs_review_reason=r["NeedsReviewReason"] or None))
    return out


def test_identical_engine_rows_from_two_views_are_flagged_not_merged():
    recs = _flag_same_callout_in_other_views(_records(FIX / "1s3_old_mode_barlist.csv"))
    assert len(recs) == 4                                              # nothing merged or dropped
    by = {(r.structure_ref, r.bar_mark): r for r in recs}
    assert "identical_row_in_other_view: Detail 1/S3" in by[("1/S3", "400")].needs_review_reason
    assert "identical_row_in_other_view: 1/S3" in by[("Detail 1/S3", "401")].needs_review_reason


def test_different_rows_in_two_views_are_not_flagged():
    recs = _records(FIX / "1s3_old_mode_barlist.csv")
    recs[1].quantity = "5"                                             # Detail 1/S3 mark 400 now differs
    out = _flag_same_callout_in_other_views(recs)
    assert "identical_row_in_other_view" not in (out[0].needs_review_reason or "")
    assert "identical_row_in_other_view" in (out[2].needs_review_reason or "")   # 401 pair still identical
