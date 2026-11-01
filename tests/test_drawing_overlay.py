"""
PRO drawing-overlay prototype (src/drawing_overlay.py, src/overlay_viewer.py).

Offline: recorded OCR words + the page raster rendered from the unchanged
customer PDF. No LLM, no network, no tesseract needed.
"""
import json
import hashlib
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
from PIL import Image

from src.drawing_overlay import (APPROXIMATE, MODEL_BBOX_ONLY, OCR_PARTIAL, OCR_VERIFIED, UNRESOLVED,
                                 CalloutSpec, PageGeom, build_annotations, find_callouts, load_barlist_csv, match_row,
                                 trace_leader)
from src.overlay_viewer import render_overlay_html

FX = Path(__file__).parent / "fixtures" / "overlay_g06_g07"
REPO = Path(__file__).resolve().parents[1]


def _load(job):
    rec = json.loads((FX / f"ocr_{job}.json").read_text())
    raster = FX / f"page_{job}.png"
    assert hashlib.sha256(raster.read_bytes()).hexdigest() == rec["raster_sha256"], "OCR fixture is for another raster"
    gray = np.array(Image.open(raster).convert("L"))
    geom = PageGeom.from_frame_json(rec["frame"])
    return rec["words"], gray, geom


def _specs(job):
    spec = json.loads((FX / "spec.json").read_text())[job]
    return [CalloutSpec(**c, model_bbox_source=spec["model_bbox_source"]) for c in spec["callouts"]]


def _rows(job):
    return load_barlist_csv(FX / f"barlist_{job}.csv")


def _ann(job):
    words, gray, geom = _load(job)
    return build_annotations(_specs(job), _rows(job), words, gray, geom)


def _near(p, q, tol):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


# --- evidence ---------------------------------------------------------------

def test_g06_two_vertical_callouts_found_by_ocr_not_by_window():
    words, _, _ = _load("G06")
    occ = find_callouts(words, ["VERTICAL", "REBAR"])
    assert len(occ) == 2                                  # TOP VIEW + section (TYP.)
    top, sec = occ
    assert top["status"] == OCR_PARTIAL and top["missing"] == ["VERTICAL"]   # scan too poor; not filled in
    assert sec["status"] == OCR_VERIFIED


def test_model_row_bbox_is_recorded_and_flagged_when_it_misses_the_callout():
    a = [x for x in _ann("G06") if x["family"] == "vertical"]
    mb = a[0]["evidence"]["model_row_bbox"]
    assert mb["xywh"] == [925, 505, 100, 40]             # Opus 5.5 r2 read, as returned
    assert mb["agrees_with_ocr"] is False                 # not in page-raster pixels (see report: ~0.65 scale)


def test_missing_ocr_gives_no_arrow():
    words, gray, geom = _load("G06")
    spec = CalloutSpec(id="X", family="x", label="x", evidence_text="NOT ON PAGE", ocr_tokens=["ZZZQQ"],
                       row_size="#4", row_shapes=["Str"], model_row_bbox=[10, 10, 5, 5])
    (a,) = build_annotations([spec], _rows("G06"), words, gray, geom)
    assert a["evidence"]["status"] == MODEL_BBOX_ONLY
    assert a["placement"]["status"] == UNRESOLVED and "point_px" not in a["placement"]


# --- placement --------------------------------------------------------------

# Where the drafter's leaders end (read off the raster when the fixture was
# recorded; tolerance ~4 pt). These pin the tracer, they do not feed it.
LEADER_ENDS = {
    "G06-VERT-1": (1350, 814),   # a vertical-bar dot on the TOP VIEW bar circle
    "G06-VERT-2": (1073, 1810),  # the left vertical bar line in the section
    "G06-SPI-1": (1344, 858),    # the spiral circle in TOP VIEW
    "G07-TIE-1": (1624, 862),    # arrowhead at the stirrup, SECTION A
}


@pytest.mark.parametrize("job", ["G06", "G07"])
def test_arrows_follow_drawn_leaders_and_are_marked_approximate(job):
    for a in _ann(job):
        pl = a["placement"]
        if a["id"] in LEADER_ENDS:
            assert pl["status"] == APPROXIMATE
            assert _near(pl["point_px"], LEADER_ENDS[a["id"]], 18), (a["id"], pl["point_px"])
            assert pl["checks"]["end"] == "thick_ink"
            assert "typical" in pl["meaning"]
        else:
            assert pl["status"] == UNRESOLVED and "point_px" not in pl


def test_turns_note_without_readable_first_line_stays_unresolved():
    spi = [a for a in _ann("G06") if a["family"] == "spiral"]
    assert [a["placement"]["status"] for a in spi] == [APPROXIMATE, UNRESOLVED]


def test_trace_refuses_blank_area():
    _, gray, _ = _load("G06")
    assert trace_leader(gray, (200, 3000, 400, 3040))["status"] == UNRESOLVED


def test_evidence_and_placement_coordinates_are_separate_and_in_pdf_points():
    for a in _ann("G06") + _ann("G07"):
        ev, pl = a["evidence"], a["placement"]
        if "point_pt" not in pl:
            continue
        x0, y0, x1, y1 = ev["box_pt"]
        px, py = pl["point_pt"]
        assert not (x0 <= px <= x1 and y0 <= py <= y1)      # arrow ends off the text
        assert 0 < px < 595.3 and 0 < py < 841.9


# --- links ------------------------------------------------------------------

def test_each_family_links_to_exactly_one_barlist_row():
    for job in ("G06", "G07"):
        rows = _rows(job)
        for a in _ann(job):
            assert a["barlist_link"]["status"] == "LINKED"
            r = rows[a["barlist_link"]["row_index"]]
            assert a["barlist_link"]["row"]["size"] == r["BarSize"]


def test_ambiguous_row_match_is_not_resolved():
    rows = [{"BarSize": "#4", "BarShape": "straight"}, {"BarSize": "#4", "BarShape": "straight"}]
    assert match_row(rows, "#4", ["straight"])["status"] == UNRESOLVED


def test_expected_rows_are_the_linked_ones():
    marks = {a["family"]: a["barlist_link"]["row"]["mark"] for a in _ann("G06") + _ann("G07")}
    assert marks == {"vertical": "S400", "spiral": "400", "closed_tie": "400"}
    assert {a["barlist_link"]["row"]["qty"] for a in _ann("G06") if a["family"] == "vertical"} == {"18"}


def test_rows_are_displayed_not_recomputed():
    from src.drawing_overlay import _CSV_VIEW
    rows = _rows("G06")
    for a in _ann("G06"):
        r = rows[a["barlist_link"]["row_index"]]
        for k, col in _CSV_VIEW:
            assert a["barlist_link"]["row"][k] == r[col]


# --- original PDF + viewer --------------------------------------------------

@pytest.mark.parametrize("job", ["G06", "G07"])
def test_viewer_embeds_original_pdf_unchanged(job, tmp_path):
    import base64
    import re
    pdf = REPO.parent / "blind_tests" / job / "drawing.pdf"
    if not pdf.exists():
        pytest.skip("blind_tests package not next to the repo")
    before = hashlib.sha256(pdf.read_bytes()).hexdigest()
    words, gray, geom = _load(job)
    doc = {"job": job, "source_pdf": {"page_size_pt": [geom.pdf_w, geom.pdf_h]}, "annotations": _ann(job),
           "barlist": {"path": "barlist.csv", "rows": []}}
    html = render_overlay_html([doc], {job: pdf.read_bytes()}, {job: (FX / f"page_{job}.png").read_bytes()})
    m = re.search(r'"pdf_b64": "([^"]+)"', html)
    assert hashlib.sha256(base64.b64decode(m.group(1))).hexdigest() == before
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == before
