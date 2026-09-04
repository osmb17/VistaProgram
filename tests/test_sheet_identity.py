"""
Deterministic sheet identity from the PDF text layer.

Most of these are rejection tests. A wrong sheet number sends a detailer to the
wrong sheet; "Page 47" only fails to help. The heuristic must prefer silence.
"""

from __future__ import annotations

import time

import pytest

from src.sheet_identity import (
    SheetIdentity,
    identify_sheet,
    identify_sheets,
    normalize_sheet_number,
)

# A D-size sheet in points.
W, H = 1224.0, 792.0


def word(text: str, x: float, y: float, w: float = 40.0, h: float = 10.0):
    """One word box in PDF point space (origin top-left, as PyMuPDF emits)."""
    return {"text": text, "bbox": [x, y, x + w, y + h], "source": "pdf", "conf": 1.0}


def title_block(number: str, title: str | None = None, extra=()):
    """A realistic bottom-right title block."""
    words = [
        word("PROJECT", 980, 600, 60, 8),
        word("SOMETHING", 980, 615, 80, 8),
        word("SCALE", 980, 700, 40, 8), word('1/4"=1\'-0"', 1030, 700, 60, 8),
        word("DATE", 980, 715, 30, 8), word("12/9/24", 1020, 715, 50, 8),
    ]
    if title:
        for i, w in enumerate(title.split()):
            words.append(word(w, 980 + i * 62, 735, 60, 11))
    words.append(word(number, 1090, 758, 70, 18))     # large, bottom-right
    words.extend(extra)
    return words


class TestTokenGrammar:
    @pytest.mark.parametrize("raw,expect", [
        ("S-501", "S-501"), ("S501", "S-501"), ("S 501", "S-501"),  # some PDFs emit the pair as one token
        ("C-101", "C-101"), ("G-001", "G-001"), ("A-101", "A-101"),
        ("M-101", "M-101"), ("P-101", "P-101"), ("E-101", "E-101"),
        ("SD-1", "SD-1"), ("S1.1", "S-1.1"), ("S-501A", "S-501A"),
        ("XS-12", "XS-12"),                                       # not a fixed list
    ])
    def test_accepts_real_sheet_numbers(self, raw, expect):
        assert normalize_sheet_number(raw) == expect

    @pytest.mark.parametrize("raw", [
        "12/9/24", "2024-01-15", "1/4", "8", "78", "1.5",
        '8\'-6"', '12"', "@12", "O.C.", "SHEET", "OF", "SCALE", "DATE",
        "REVISION", "", "   ", "ABCDEFGHIJK-1234567",
        "OF 78", "NO 12", "SHEET 3",     # label + value, not an identity
    ])
    def test_rejects_everything_that_merely_looks_numeric(self, raw):
        assert normalize_sheet_number(raw) is None


class TestTitleBlock:
    def test_reads_a_clear_S_501_title_block(self):
        ident = identify_sheet(47, title_block("S-501", "STRUCTURAL DETAILS"), W, H)
        assert ident.sheet_number == "S-501"
        assert ident.sheet_title == "STRUCTURAL DETAILS"
        assert ident.confidence in ("high", "medium")
        assert ident.source == "pdf_text"

    def test_reads_a_clear_C_101_title_block(self):
        ident = identify_sheet(3, title_block("C-101", "GRADING PLAN"), W, H)
        assert ident.sheet_number == "C-101"
        assert ident.sheet_title == "GRADING PLAN"

    def test_sheet_number_with_no_defensible_title(self):
        ident = identify_sheet(9, title_block("S-201"), W, H)
        assert ident.sheet_number == "S-201"
        assert ident.sheet_title is None

    def test_a_title_alone_never_becomes_a_sheet_number(self):
        words = [word(w, 980 + i * 62, 735, 60, 11)
                 for i, w in enumerate("FOUNDATION PLAN".split())]
        ident = identify_sheet(5, words, W, H)
        assert ident.sheet_number is None
        assert ident.sheet_title is None          # nothing to anchor it to


class TestFalsePositives:
    def test_a_detail_callout_is_not_the_pages_own_number(self):
        """3/S-501 points at another sheet. Taking the S-501 half would label
        this page with a number that really belongs elsewhere in the set."""
        words = [word("3/S-501", 300, 300, 60, 10),
                 word("2/S-502", 500, 420, 60, 10)]
        assert identify_sheet(12, words, W, H).sheet_number is None

    def test_the_title_block_wins_over_callouts_elsewhere(self):
        words = title_block("S-101", "FOUNDATION PLAN", extra=[
            word("3/S-501", 300, 300, 60, 10),
            word("7/S-902", 420, 380, 60, 10),
        ])
        assert identify_sheet(4, words, W, H).sheet_number == "S-101"

    def test_dimensions_and_dates_are_not_sheet_numbers(self):
        words = [word('8\'-6"', 300, 300), word("12/9/24", 400, 320),
                 word('1/4"=1\'-0"', 500, 340), word("#5", 600, 360)]
        assert identify_sheet(1, words, W, H).sheet_number is None

    def test_sheet_x_of_y_is_a_position_not_an_identity(self):
        words = [word("SHEET", 1000, 758, 40, 12), word("1", 1045, 758, 10, 12),
                 word("OF", 1060, 758, 16, 12), word("78", 1080, 758, 20, 12)]
        assert identify_sheet(1, words, W, H).sheet_number is None

    def test_a_number_repeated_all_over_the_sheet_is_deprioritised(self):
        # A callout family scattered across the drawing must not outrank a
        # genuine title-block number.
        scattered = [word("S-900", 100 + i * 90, 120 + i * 40, 45, 9) for i in range(8)]
        words = title_block("S-301", "FRAMING PLAN", extra=scattered)
        assert identify_sheet(6, words, W, H).sheet_number == "S-301"

    def test_label_rows_do_not_become_titles(self):
        ident = identify_sheet(2, title_block("S-101"), W, H)
        assert ident.sheet_title not in ("SCALE", "DATE", "PROJECT", "SHEET")

    def test_a_note_is_not_a_title(self):
        words = title_block("S-101", extra=[
            word("SEE", 985, 740, 30, 11), word("NOTE", 1020, 740, 40, 11),
            word("3", 1065, 740, 12, 11)])
        assert identify_sheet(2, words, W, H).sheet_title is None


class TestFallbacks:
    def test_an_image_only_page_stays_unidentified(self):
        ident = identify_sheet(30, [], W, H)
        assert ident.sheet_number is None
        assert ident.confidence == "none"
        assert "no text" in ident.reason

    def test_a_blank_page_stays_unidentified(self):
        assert identify_sheet(31, [word("   ", 10, 10)], W, H).sheet_number is None

    def test_unknown_page_size_does_not_crash(self):
        ident = identify_sheet(1, title_block("S-501", "DETAILS"), 0.0, 0.0)
        assert isinstance(ident, SheetIdentity)

    def test_malformed_word_boxes_are_skipped(self):
        words = [{"text": "S-501"}, {"text": "X", "bbox": ["a", "b", "c", "d"]},
                 {"bbox": [1, 2, 3, 4]}]
        assert identify_sheet(1, words, W, H).sheet_number is None


class TestWholeSet:
    def test_duplicate_sheet_numbers_are_reported_per_page_not_merged(self):
        class Art:
            def __init__(self, n, words):
                self.page_number, self.words = n, words
                self.page_width_pt, self.page_height_pt = W, H
        # A continuation sheet legitimately repeats its number.
        arts = [Art(1, title_block("S-501", "DETAILS")),
                Art(2, title_block("S-501", "DETAILS"))]
        out = identify_sheets(arts)
        assert [s["page"] for s in out] == [1, 2]
        assert all(s["sheet_number"] == "S-501" for s in out)

    def test_a_page_that_raises_is_reported_as_unidentified(self):
        class Bad:
            page_number = 5
            @property
            def words(self):
                raise RuntimeError("boom")
        out = identify_sheets([Bad()])
        assert out[0]["sheet_number"] is None

    @pytest.mark.parametrize("n", [78, 200])
    def test_stays_cheap_on_a_large_set(self, n):
        class Art:
            def __init__(self, i):
                self.page_number = i
                self.words = title_block(f"S-{i:03d}", "STRUCTURAL DETAILS", extra=[
                    word(f"{j}/S-9{j:02d}", 100 + j * 70, 150 + j * 30, 55, 9)
                    for j in range(12)
                ])
                self.page_width_pt, self.page_height_pt = W, H
        arts = [Art(i) for i in range(1, n + 1)]
        t0 = time.perf_counter()
        out = identify_sheets(arts)
        elapsed = time.perf_counter() - t0
        assert len(out) == n
        assert out[46]["sheet_number"] == "S-047" if n > 46 else True
        # Linear and fast: this runs inside render, so it must not be felt.
        assert elapsed < 2.0, f"{n} sheets took {elapsed:.2f}s"

    def test_the_manifest_shape_is_stable(self):
        class Art:
            page_number, page_width_pt, page_height_pt = 1, W, H
            words = title_block("S-501", "STRUCTURAL DETAILS")
        [rec] = identify_sheets([Art()])
        assert set(rec) == {"page", "sheet_number", "sheet_title",
                            "source", "confidence", "reason"}
        assert rec["source"] == "pdf_text"
        # Never presented as model output.
        assert "ai" not in str(rec["source"]).lower()


class TestNotesInTitles:
    """"GENERAL NOTES" is a sheet title; "SEE NOTE 3" is a drawing note."""

    @pytest.mark.parametrize("title", [
        "GENERAL NOTES", "STRUCTURAL NOTES", "GENERAL NOTES AND ABBREVIATIONS",
    ])
    def test_notes_sheets_keep_their_real_title(self, title):
        ident = identify_sheet(1, title_block("G-001", title), W, H)
        assert ident.sheet_title == title

    @pytest.mark.parametrize("noise", ["SEE NOTE 3", "NOTE 12", "SEE SHEET S-2"])
    def test_note_references_are_still_rejected(self, noise):
        words = title_block("S-101", extra=[
            word(w, 985 + i * 40, 740, 38, 11) for i, w in enumerate(noise.split())])
        assert identify_sheet(2, words, W, H).sheet_title != noise
