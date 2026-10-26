"""SB3126 Phase 3: the live page-2-only run after the model-image-frame fix.

Before: the page map's Detail 1 box was read in the wrong frame and the crop
showed Section B-B's "TYPICAL SLAB REINFORCEMENT NOT SHOWN"; slab #5 @ 12"
EACH WAY was never read (benchmark: missing). After: the image is sent at
2323x1549 (inside the model budget), the box maps to the Detail 1 region and
the model reads the slab bars.
"""

import copy
import csv
import json
from pathlib import Path

from benchmark.reference.compare import compare
from src.bar_takeoff import convert_barlist_to_records
from src.llm_claude import model_view_size
from src.rebar_calculator import generate_full_barlist

ROOT = Path(__file__).resolve().parents[1]
FIX = json.loads((ROOT / "tests/fixtures/sb3126/phase3_detail1_vision.json").read_text())
CASE = json.loads((ROOT / "benchmark/reference/cases/sb3126_headwall.json").read_text())
REF = json.loads((ROOT / "benchmark/expected/sb3126_reference.json").read_text())
DETAIL1_RASTER = (1026, 4158, 5076, 6264)          # Detail 1 on the 10800x7200 page raster


def test_live_page_map_was_sent_in_the_model_frame_and_the_crop_covers_detail_1():
    enc = FIX["page_map_detail1"]["encoded_size"]
    assert (enc["w"], enc["h"]) == model_view_size(10800, 7200) == (2323, 1549)
    (x, y), (w, h) = FIX["detail1_crop"]["offset"], FIX["detail1_crop"]["size"]
    ix = max(0, min(x + w, DETAIL1_RASTER[2]) - max(x, DETAIL1_RASTER[0]))
    iy = max(0, min(y + h, DETAIL1_RASTER[3]) - max(y, DETAIL1_RASTER[1]))
    covered = ix * iy / ((DETAIL1_RASTER[2] - DETAIL1_RASTER[0]) * (DETAIL1_RASTER[3] - DETAIL1_RASTER[1]))
    assert covered > 0.6                                  # before: (267, 1395) 1289x517, no overlap


def test_detail_1_slab_reinforcement_is_read_and_kept_open():
    calc = generate_full_barlist({"job_id": "SB3126", "structures": copy.deepcopy(FIX["structures"])})
    recs = [r.model_dump() for r in convert_barlist_to_records(calc, "SB3126", 1)]
    ew = [r for r in recs if r["evidence_text"] == '#5 @ 12" EACH WAY']
    assert len(ew) == 1 and ew[0]["bar_size"] == "#5" and ew[0]["spacing"] == "12in"
    assert ew[0]["quantity"] is None and ew[0]["cut_length"] is None          # slab size not on this view
    assert ew[0]["structure_ref"].startswith("Detail 1") and ew[0]["needs_review"] is True
    six = [r for r in recs if r["evidence_text"] == '#5 @ 6"']
    assert len(six) == 1 and six[0]["quantity"] is None                        # drawn; not on the shop list


def test_phase3_live_comparison():
    with open(ROOT / "tests/fixtures/sb3126/page2_only_live_barlist_phase3.csv", newline="") as f:
        preds = list(csv.DictReader(f))
    rep = compare(REF, preds, CASE)
    fam = {f["id"]: f["categories"] for f in rep["families"]}
    assert "missing" not in rep["summary"]                                     # phase 2 live: slab_ew missing
    assert fam["slab_ew"] == ["unresolved_geometry"]
    assert fam["over_culvert"] == ["unresolved_geometry", "reference_only_geometry"]
    assert "length_discrepancy" not in fam["wall_each_way"]                    # 0-4 gone
    assert [p["evidence_text"] for p in rep["prediction_only"]] == ['#5 @ 6"']
