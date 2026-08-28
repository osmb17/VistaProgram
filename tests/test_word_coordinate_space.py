"""
Coordinate-space tests for word bboxes (src/ingest.words_to_pixel_space).

Background
----------
ingest emits word bboxes in two spaces:
  - PDF POINTS  ("pdf", "pdfplumber")  — bounded by page.rect
  - PAGE PIXELS ("ocr", "surya")       — measured on the rendered PNG

region_propose.propose_regions() measures against the rendered page size and
its output goes straight to pipeline.crop() on the page IMAGE, so it needs
pixel-space boxes. Feeding it point-space boxes confines every region to the
top-left corner of the sheet (a 576x792pt page renders to 2400x3300px, so
every box lands inside the first ~24% x ~18% of the image).

These tests pin the transform and prove a word in the BOTTOM-RIGHT of a page
produces a crop that actually contains it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.ingest import (
    PIXEL_SPACE_WORD_SOURCES,
    POINT_SPACE_WORD_SOURCES,
    render_pdf_to_pages,
    words_to_pixel_space,
)
from src.pipeline import crop
from src.region_propose import propose_regions

fitz = pytest.importorskip("fitz", reason="PyMuPDF required")
Image = pytest.importorskip("PIL.Image", reason="Pillow required")


# US Letter at 72 pt/in; rendered at 300 DPI this is exactly 2400 x 3300 px.
LETTER_W_PT, LETTER_H_PT = 576.0, 792.0
LETTER_W_PX, LETTER_H_PX = 2400, 3300
SCALE = LETTER_W_PX / LETTER_W_PT  # 4.1666…


def _word(text: str, bbox, source: str = "pdf") -> dict:
    return {"text": text, "bbox": list(bbox), "source": source, "conf": 1.0}


# ── the transform itself ─────────────────────────────────────────────────────

def test_point_space_word_is_scaled_by_measured_ratio():
    words = [_word("HEADWALL", [100.0, 200.0, 180.0, 212.0])]
    out = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)
    assert out[0]["bbox"] == pytest.approx([
        100.0 * SCALE, 200.0 * SCALE, 180.0 * SCALE, 212.0 * SCALE
    ])


def test_bottom_right_word_stays_bottom_right():
    """The defect this fixes: a word near the page corner must not move to the top-left."""
    words = [_word("FOOTING", [560.0, 770.0, 574.0, 785.0])]
    out = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)
    x0, y0, x1, y1 = out[0]["bbox"]
    # Lands in the far corner of the IMAGE, not inside the first 800px.
    assert x1 > LETTER_W_PX * 0.95
    assert y1 > LETTER_H_PX * 0.95
    assert x0 > LETTER_W_PX * 0.9 and y0 > LETTER_H_PX * 0.9


def test_scale_is_derived_not_hardcoded_to_300_dpi():
    """A 150 DPI render of the same page must scale by half as much."""
    words = [_word("SLAB", [100.0, 200.0, 180.0, 212.0])]
    at150 = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, 1200, 1650)
    at300 = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, 2400, 3300)
    assert at150[0]["bbox"] == pytest.approx([b / 2 for b in at300[0]["bbox"]])


def test_x_and_y_scale_independently():
    """_enhance_low_dpi_page can substitute a raster that changes aspect ratio."""
    words = [_word("SLAB", [100.0, 100.0, 200.0, 200.0])]
    out = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, 1152, 7920)  # 2x, 10x
    assert out[0]["bbox"] == pytest.approx([200.0, 1000.0, 400.0, 2000.0])


@pytest.mark.parametrize("source", sorted(POINT_SPACE_WORD_SOURCES))
def test_every_point_source_is_converted(source):
    out = words_to_pixel_space(
        [_word("SLAB", [10.0, 10.0, 20.0, 20.0], source=source)],
        LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX,
    )
    assert out[0]["bbox"][0] == pytest.approx(10.0 * SCALE)


# ── pass-through: already-pixel coordinates must not move ────────────────────

@pytest.mark.parametrize("source", sorted(PIXEL_SPACE_WORD_SOURCES))
def test_pixel_space_sources_are_untouched(source):
    """OCR/surya boxes were measured on the PNG — rescaling them would break them."""
    original = [1000.0, 2000.0, 1100.0, 2020.0]
    out = words_to_pixel_space(
        [_word("SLAB", original, source=source)],
        LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX,
    )
    assert out[0]["bbox"] == original


def test_unknown_source_is_left_alone():
    out = words_to_pixel_space(
        [_word("SLAB", [1.0, 2.0, 3.0, 4.0], source="something_new")],
        LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX,
    )
    assert out[0]["bbox"] == [1.0, 2.0, 3.0, 4.0]


def test_conversion_is_idempotent():
    words = [_word("SLAB", [100.0, 200.0, 180.0, 212.0])]
    once = words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)
    twice = words_to_pixel_space(once, LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)
    assert twice[0]["bbox"] == once[0]["bbox"]


def test_input_is_not_mutated():
    words = [_word("SLAB", [100.0, 200.0, 180.0, 212.0])]
    words_to_pixel_space(words, LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)
    assert words[0]["bbox"] == [100.0, 200.0, 180.0, 212.0]
    assert "bbox_space" not in words[0]


# ── degenerate inputs fall back to pass-through, never to a bad transform ────

@pytest.mark.parametrize("pw,ph,iw,ih", [
    (0.0, 792.0, 2400, 3300),      # unknown page width
    (576.0, 0.0, 2400, 3300),      # unknown page height
    (576.0, 792.0, 0, 3300),       # invalid image width
    (576.0, 792.0, 2400, 0),       # invalid image height
    (-1.0, 792.0, 2400, 3300),     # negative
])
def test_unusable_dimensions_return_words_unchanged(pw, ph, iw, ih):
    words = [_word("SLAB", [100.0, 200.0, 180.0, 212.0])]
    assert words_to_pixel_space(words, pw, ph, iw, ih)[0]["bbox"] == [100.0, 200.0, 180.0, 212.0]


def test_malformed_bbox_is_passed_through():
    for bad in ([], [1.0, 2.0], None):
        w = {"text": "SLAB", "bbox": bad, "source": "pdf"}
        assert words_to_pixel_space([w], LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX)[0] is w


def test_empty_word_list():
    assert words_to_pixel_space([], LETTER_W_PT, LETTER_H_PT, LETTER_W_PX, LETTER_H_PX) == []


# ── end-to-end: a real rendered PDF ──────────────────────────────────────────

def _make_pdf(path: Path, text: str, x_pt: float, y_pt: float) -> None:
    """One Letter page with `text` drawn at (x_pt, y_pt) from the top-left."""
    doc = fitz.open()
    page = doc.new_page(width=LETTER_W_PT, height=LETTER_H_PT)
    page.insert_text((x_pt, y_pt), text, fontsize=24)
    doc.save(str(path))
    doc.close()


def test_render_records_the_source_page_size_in_points(tmp_path):
    pdf = tmp_path / "p.pdf"
    _make_pdf(pdf, "HEADWALL", 60, 100)
    art = render_pdf_to_pages(pdf, tmp_path / "out")[0]
    assert art.page_width_pt == pytest.approx(LETTER_W_PT)
    assert art.page_height_pt == pytest.approx(LETTER_H_PT)
    assert (art.width, art.height) == (LETTER_W_PX, LETTER_H_PX)


def test_bottom_right_keyword_yields_a_crop_that_contains_it(tmp_path):
    """
    The end-to-end proof. A keyword is drawn in the BOTTOM-RIGHT quadrant.
    With point-space words the region lands in the top-left and the crop is
    blank; with the conversion the crop must actually contain the ink.
    """
    # Baseline of the same page with no text, to identify "ink" reliably.
    word_x_pt, word_y_pt = 430.0, 700.0   # bottom-right quadrant
    pdf = tmp_path / "br.pdf"
    _make_pdf(pdf, "HEADWALL", word_x_pt, word_y_pt)

    art = render_pdf_to_pages(pdf, tmp_path / "out")[0]
    page_img = Image.open(art.image_path).convert("L")

    # The word really is where we put it, in point space.
    hits = [w for w in art.words if "HEADWALL" in w["text"].upper()]
    assert hits, "expected the keyword in the PDF text layer"
    assert hits[0]["source"] == "pdf"
    assert hits[0]["bbox"][0] > LETTER_W_PT * 0.5
    assert hits[0]["bbox"][1] > LETTER_H_PT * 0.5

    expected_px = (word_x_pt * SCALE, word_y_pt * SCALE)

    converted = words_to_pixel_space(
        art.words, art.page_width_pt, art.page_height_pt, art.width, art.height
    )
    regions = propose_regions(converted, art.width, art.height, page_number=1)
    assert regions, "keyword should propose at least one region"

    # Some region must cover the keyword's true pixel location.
    def covers(r, pt):
        x, y, w, h = r.bbox_xywh
        return x <= pt[0] <= x + w and y <= pt[1] <= y + h

    covering = [r for r in regions if covers(r, expected_px)]
    assert covering, (
        f"no region covers the keyword at {expected_px}; "
        f"regions={[r.bbox_xywh for r in regions]}"
    )

    # And the crop taken from that region must contain actual ink.
    crop_img = crop(page_img, covering[0].bbox_xywh)
    assert crop_img.width > 0 and crop_img.height > 0
    assert crop_img.getextrema()[0] < 128, "crop should contain dark text pixels"


def test_uncorrected_words_would_miss_the_bottom_right_word(tmp_path):
    """Guard on the bug itself: without conversion the crop misses the word."""
    word_x_pt, word_y_pt = 430.0, 700.0
    pdf = tmp_path / "br2.pdf"
    _make_pdf(pdf, "HEADWALL", word_x_pt, word_y_pt)
    art = render_pdf_to_pages(pdf, tmp_path / "out")[0]

    expected_px = (word_x_pt * SCALE, word_y_pt * SCALE)
    raw_regions = propose_regions(art.words, art.width, art.height, page_number=1)

    def covers(r, pt):
        x, y, w, h = r.bbox_xywh
        return x <= pt[0] <= x + w and y <= pt[1] <= y + h

    assert not any(covers(r, expected_px) for r in raw_regions), (
        "point-space words should NOT reach the true pixel location — "
        "if this fails the premise of the fix has changed"
    )


def test_real_gold_pdf_regions_reach_the_lower_page(tmp_path):
    """On a real drawing the corrected regions must extend past the top-left corner."""
    pdf = Path("data/gold/clean_examples/1.s3.concrete.pad.plans.pdf")
    if not pdf.exists():
        pytest.skip("gold PDF not available")

    art = render_pdf_to_pages(pdf, tmp_path / "out")[0]
    converted = words_to_pixel_space(
        art.words, art.page_width_pt, art.page_height_pt, art.width, art.height
    )
    regions = propose_regions(converted, art.width, art.height, page_number=1)
    assert regions

    lowest = max(r.bbox_xywh[1] + r.bbox_xywh[3] for r in regions)
    # Point-space words on this page bottom out around y=682 of a 3300px image.
    assert lowest > art.height * 0.5, (
        f"regions only reach y={lowest} of {art.height}px — still corner-bound"
    )
