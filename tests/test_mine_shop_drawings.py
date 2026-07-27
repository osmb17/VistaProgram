"""
Regression tests for tools/mine_shop_drawings.py against SB3126 P1 — the
Vista shop drawing whose barlist table was verified by eye (and whose parsed
weight sums exactly to the sheet's stated total).

Pins the three failure modes that produced silent garbage during development:
  - unbounded Remarks band swallowing the bend chart,
  - header-centred column bands stealing the neighbouring column's values,
  - ruled-cell bands clipping left-flush body text by a hairline (0.09 units),
    which dropped 43 of 47 rows.

Skips when the local-only Box PDF is absent (data/ is gitignored; the corpus
lives on Oswaldo's machine like the rest of data/gold).
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SB3126_P1 = REPO_ROOT / "data/gold/box_fullplan_examples/Bella Vista/SB3126 - P1 - SLAB & HEADWALL DETAILS.pdf"

pytestmark = pytest.mark.skipif(
    not SB3126_P1.exists(), reason="local-only Box corpus PDF not present"
)


@pytest.fixture(scope="module")
def sheet():
    from tools.mine_shop_drawings import mine_pdf
    sheets = mine_pdf(SB3126_P1)
    assert len(sheets) == 1
    return sheets[0]


def test_line_item_count_and_weight_gate(sheet):
    items = [r for r in sheet.rows if r.is_line_item()]
    assert len(items) == 30
    parsed, stated = sheet.weight_check()
    # The strongest possible parse validation: every row's Total Lbs summed
    # equals the sheet's own stated job weight exactly.
    assert stated == 10315
    assert parsed == stated


def test_sections_and_dims(sheet):
    assert set(sheet.section_dims) == {"FOOTINGS", "HEADWALL", "SLAB"}
    assert sheet.section_dims["FOOTINGS"] == ["2-9 X 2-0 X 31-0"]
    assert sheet.section_dims["HEADWALL"] == ["L = 21-5", "H = 8-8"]


def test_standee_convention_row_exact(sheet):
    standees = [r for r in sheet.rows if "STANDEE" in r.remarks.upper()]
    assert len(standees) == 1
    s = standees[0]
    # 9 support runs x 5 standees = 45, #4 x 3-7, mk 422 — the empirical
    # answer candidate for DANE_QUESTIONS A7 (slab 21-8 x 32-4 => ~4' x 5' grid).
    assert (s.mult, s.qty, s.total_qty, s.size, s.length, s.mark) == (
        "9", "5", "45", "4", "3-7", "422"
    )
    assert s.section == "SLAB"


def test_convention_rows_detected(sheet):
    conv = {r.remarks for r in sheet.rows if r.is_convention()}
    assert any("BURY" in c for c in conv)
    assert any("TOP SUPPORT" in c for c in conv)
    assert any("DWLS" in c for c in conv)


def test_slab_mat_rows_match_span_over_spacing_plus_one(sheet):
    """The mat quantities on this sheet all follow span/spacing + 1 — recorded
    here as evidence for the B14 counting-rule question."""
    by_remark = {r.remarks: r for r in sheet.rows if r.is_line_item()}
    assert by_remark["#10@6 BOTT TRANSV"].total_qty == "66"   # 32-4 span @6
    assert by_remark["#5@12 BOTT LONGL"].total_qty == "23"    # 21-8 span @12
    assert by_remark["#5@12 TOP TRANSV"].total_qty == "34"    # 32-4 span @12... (sheet)
    assert by_remark["#5@12 TOP LONGL"].total_qty == "23"


def test_gold_csv_round_trip(tmp_path, sheet):
    from tools.mine_shop_drawings import _write_gold_csv
    out = tmp_path / "gold.csv"
    _write_gold_csv(sheet, out)
    import csv
    rows = list(csv.DictReader(open(out)))
    assert len(rows) == 30
    assert rows[0]["Quantity"] == "14" and rows[0]["BarSize"] == "#5"
    # Regression-scorer compatibility: same header as existing .gold.csv files.
    assert list(rows[0].keys()) == ["Quantity", "BarSize", "BarMark", "Location", "Description"]
