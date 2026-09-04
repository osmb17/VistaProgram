"""
Mine Vista/Atlas shop-drawing PDFs for their embedded fabricator barlist.

Vista's shop drawings (e.g. "SB3126 - P1 - SLAB & HEADWALL DETAILS.pdf") are
self-contained gold pairs: the drawing, the full line-item barlist (Item#,
Mult, Qty, Total Qty, Size/Grade, Length, Mark, Total Lbs, Remarks) and the
bend chart all live on one vector page. The barlist rows encode the shop
conventions we cannot read off customer drawings — STANDEES, TOP SUPPORT,
BURY BARS, CURB DWLS, spreaders — which are exactly the open questions in
docs/DANE_QUESTIONS.md (A7-A10, B13-15).

This tool reconstructs the table (the text is often ROTATED 90 degrees, so
naive text extraction scrambles it), emits the rows as CSV, and highlights
the shop-convention rows.

Usage:
    python -m tools.mine_shop_drawings <pdf-or-directory> [--out-dir DIR] [--gold-csv PATH]

  --out-dir    write <stem>.rows.csv per PDF (default: print only)
  --gold-csv   also write a regression-style gold CSV
               (Quantity,BarSize,BarMark,Location,Description) for ONE input

No LLM, no API — pure text-layer geometry.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF

REPO_ROOT = Path(__file__).resolve().parent.parent

# Header anchor labels, in left-to-right table order. "Total Qty" and
# "Total Lbs" are two words each; we anchor on the distinctive first tokens.
_HEADERS = ["Item#", "Mult", "Qty", "Size/Grade", "Length", "Mark", "Remarks"]

# Shop-convention keywords: rows whose remarks match these encode conventions
# that never appear on customer drawings.
_CONVENTION_RE = re.compile(
    r"STANDEE|TOP SUPPORT|BURY|SPREADER|DWLS|DOWEL|CHAIR|RACK BRACE|SUPPORT",
    re.IGNORECASE,
)


@dataclass
class BarlistRow:
    item: str = ""
    mult: str = ""
    qty: str = ""
    total_qty: str = ""
    size: str = ""
    length: str = ""
    mark: str = ""
    total_lbs: str = ""
    remarks: str = ""
    section: str = ""
    # Union of the word rects that formed this row, in PAGE coordinates
    # (PDF points, as returned by page.get_text("words")). Present for rows
    # reconstructed from the table body; None for rows built any other way.
    # Kept out of the CSV writers so existing row CSVs stay byte-compatible.
    bbox: Optional[Tuple[float, float, float, float]] = None

    def is_line_item(self) -> bool:
        return bool(self.total_qty and self.size)

    def is_convention(self) -> bool:
        return bool(_CONVENTION_RE.search(self.remarks or ""))


@dataclass
class MinedSheet:
    pdf: Path
    page_number: int
    job_name: str = ""
    weight_lbs: str = ""
    rows: List[BarlistRow] = field(default_factory=list)
    # section name -> the dimension/context lines printed under it in Remarks
    # (e.g. FOOTINGS -> ["2-9 X 2-0 X 31-0"], HEADWALL -> ["L = 21-5", "H = 8-8"])
    section_dims: Dict[str, List[str]] = field(default_factory=dict)

    def weight_check(self) -> Tuple[Optional[int], Optional[int]]:
        """(sum of parsed Total Lbs, stated sheet weight) — both None-safe."""
        total = 0
        seen = False
        for r in self.rows:
            v = r.total_lbs.replace(",", "").strip()
            if v.isdigit():
                total += int(v)
                seen = True
        stated = int(self.weight_lbs) if self.weight_lbs.isdigit() else None
        return (total if seen else None), stated


def _find_headers(words) -> Optional[Dict[str, Tuple[float, float]]]:
    """Locate header anchor words; return {label: (x, y)} or None."""
    found: Dict[str, Tuple[float, float]] = {}
    for x0, y0, x1, y1, w, *_ in words:
        if w in _HEADERS and w not in found:
            found[w] = (x0, y0)
    # Qty appears twice ("Qty" and "Total Qty"'s second token is also Qty);
    # accept when we have the distinctive anchors.
    need = {"Item#", "Size/Grade", "Length", "Mark", "Remarks"}
    return found if need.issubset(found) else None


def _detect_rotation(headers: Dict[str, Tuple[float, float]]) -> bool:
    """True when the table text is rotated 90° (headers share x, differ in y)."""
    xs = [p[0] for p in headers.values()]
    ys = [p[1] for p in headers.values()]
    spread_x = max(xs) - min(xs)
    spread_y = max(ys) - min(ys)
    return spread_x < spread_y


def _cell_span(page: fitz.Page, anchor: Tuple[float, float],
               rotated: bool) -> Optional[Tuple[float, float]]:
    """
    Column-space (lo, hi) of the ruled table cell containing `anchor`.

    Vista's sheets rule every header cell, and using those rulings is the only
    reliable way to band the columns: header labels are CENTRED in their cells
    while the data under them is left-aligned, so bands derived from midpoints
    between header words sit too far right and each column steals the next
    one's values (Size/Grade lands in Total Qty, and so on down the row).

    Picks the SMALLEST rect containing the anchor — the tightest cell — so a
    page-sized background rect can never stand in for a column.
    """
    x, y = anchor
    best_area: Optional[float] = None
    best_span: Optional[Tuple[float, float]] = None
    for dr in page.get_drawings():
        r = dr["rect"]
        if not (r.x0 - 2 <= x <= r.x1 + 2 and r.y0 - 2 <= y <= r.y1 + 2):
            continue
        area = (r.x1 - r.x0) * (r.y1 - r.y0)
        if area <= 0:
            continue
        # Rotated: col = -y, so the cell spans (-y1, -y0).
        span = (-r.y1, -r.y0) if rotated else (r.x0, r.x1)
        if best_area is None or area < best_area:
            best_area, best_span = area, span
    return best_span


def _extract_table(page: fitz.Page) -> Tuple[List[BarlistRow], Dict[str, List[str]]]:
    words = page.get_text("words")
    headers = _find_headers(words)
    if not headers:
        return [], {}
    rotated = _detect_rotation(headers)

    # Unify axes: `col` runs along the table's columns, `row` along its rows.
    # Normal page: col = x, row = y. Rotated: col = -y (y decreases to the
    # right of the table), row = x.
    def col_of(x: float, y: float) -> float:
        return -y if rotated else x

    def row_of(x: float, y: float) -> float:
        return x if rotated else y

    hdr_row = row_of(*headers["Item#"])

    # Re-derive ALL header tokens on the header row (within tolerance) so the
    # two-word columns ("Total Qty", "Total Lbs") get their own anchors and
    # the bands stay true to this sheet's actual layout.
    _LABEL_WORDS = {"Item#", "Mult", "Qty", "Total", "Lbs",
                    "Size/Grade", "Length", "Mark", "Remarks"}
    hdr_tokens: List[Tuple[float, str, float, float]] = []
    for x0, y0, x1, y1, w, *_ in words:
        # Only known header labels: other words can share the header line's
        # row coordinate (drawing text elsewhere on the sheet) and would
        # otherwise inject junk anchors that fragment the column bands.
        if w in _LABEL_WORDS and abs(row_of(x0, y0) - hdr_row) <= 4:
            hdr_tokens.append((col_of(x0, y0), w, x0, y0))
    hdr_tokens.sort()
    anchors: List[Tuple[str, float, Tuple[float, float]]] = []
    skip_next = False
    for i, (c, w, ax, ay) in enumerate(hdr_tokens):
        if skip_next:
            skip_next = False
            continue
        if w == "Total" and i + 1 < len(hdr_tokens):
            anchors.append((f"Total{hdr_tokens[i + 1][1]}", c, (ax, ay)))
            skip_next = True
        elif w in ("Item#", "Mult", "Qty", "Size/Grade", "Length", "Mark", "Remarks"):
            anchors.append((w, c, (ax, ay)))

    # Table extent in the column direction: from just before the first column
    # to the far edge of the drawn Remarks header cell. Everything outside
    # (bend chart, title block) is not table text.
    #
    # The right edge MUST come from the sheet's own ruling. Estimating it as a
    # multiple of the column gap overshoots by ~1000 units on these sheets and
    # swallows the bend chart, which then lands in Remarks and destroys the
    # column assignment for every row.
    gaps = [b[1] - a[1] for a, b in zip(anchors, anchors[1:])]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 100.0

    # Band each column by its ruled cell; fall back to midpoints between
    # header anchors only where a cell can't be found (unruled sheet).
    # Cells are padded by a hair: body text is left-aligned flush against the
    # cell border while the ruling itself is the boundary, so digits can land
    # a fraction of a unit outside the drawn cell (observed: 0.09 units on
    # SB3126, which silently dropped 43 of 47 rows).
    PAD = 2.0
    spans = [_cell_span(page, a[2], rotated) for a in anchors]
    bounds: List[Tuple[str, float, float]] = []
    for i, (label, c, _anchor) in enumerate(anchors):
        span = spans[i]
        if span is not None:
            bounds.append((label, span[0] - PAD, span[1] + PAD))
            continue
        lo = (anchors[i - 1][1] + c) / 2 if i > 0 else c - median_gap
        hi = (c + anchors[i + 1][1]) / 2 if i + 1 < len(anchors) else c + 3 * median_gap
        bounds.append((label, lo, hi))

    col_lo = min(b[1] for b in bounds)
    col_hi = max(b[2] for b in bounds)

    def column_for(c: float) -> str:
        # Inside a band wins; otherwise nearest band edge — words in the
        # hairline gaps between ruled cells must not all default to Remarks.
        best, bestd = "Remarks", float("inf")
        for label, lo, hi in bounds:
            if lo <= c < hi:
                return label
            d = min(abs(c - lo), abs(c - hi))
            if d < bestd:
                best, bestd = label, d
        return best

    # Collect words below (in row-direction) the header line, inside the
    # table's column extent, and cluster into rows.
    body = []
    for x0, y0, x1, y1, w, *_ in words:
        r, c = row_of(x0, y0), col_of(x0, y0)
        if r > hdr_row + 4 and col_lo <= c <= col_hi:
            body.append((r, c, w, (x0, y0, x1, y1)))
    body.sort(key=lambda t: (t[0], t[1]))

    ROW_TOL = 7.0
    clusters: List[List[Tuple[float, float, str, Tuple[float, float, float, float]]]] = []
    for entry in body:
        if clusters and abs(entry[0] - clusters[-1][0][0]) <= ROW_TOL:
            clusters[-1].append(entry)
        else:
            clusters.append([entry])

    rows: List[BarlistRow] = []
    section = ""
    section_dims: Dict[str, List[str]] = {}
    for cluster in clusters:
        cells: Dict[str, List[str]] = {}
        for r, c, w, _rect in sorted(cluster, key=lambda t: t[1]):
            cells.setdefault(column_for(c), []).append(w)
        rects = [t[3] for t in cluster]
        row_bbox = (min(q[0] for q in rects), min(q[1] for q in rects),
                    max(q[2] for q in rects), max(q[3] for q in rects))
        row = BarlistRow(
            item=" ".join(cells.get("Item#", [])),
            mult=" ".join(cells.get("Mult", [])),
            qty=" ".join(cells.get("Qty", [])),
            total_qty=" ".join(cells.get("TotalQty", [])),
            size=" ".join(cells.get("Size/Grade", [])),
            length=" ".join(cells.get("Length", [])),
            mark=" ".join(cells.get("Mark", [])),
            total_lbs=" ".join(cells.get("TotalLbs", [])),
            remarks=" ".join(cells.get("Remarks", [])),
            bbox=row_bbox,
        )
        if not row.total_qty and row.qty:
            # Sheet without a distinct Total Qty anchor: derive it.
            row.total_qty = row.qty
            if row.mult.isdigit() and row.qty.isdigit():
                row.total_qty = str(int(row.mult) * int(row.qty))
        # Section headers ("FOOTINGS", "HEADWALL", "SLAB") are item rows with
        # remark text but no size/qty — track and attach to following items.
        # Only ALL-CAPS word remarks become the section NAME; the dimension
        # context lines beneath them ("2-9 X 2-0 X 31-0", "L = 21-5",
        # "H = 8-8") accumulate as section_dims instead of overwriting it.
        if row.remarks and not row.size and not row.qty and re.match(r"^\d{4}$", row.item or ""):
            cleaned = row.remarks.strip("- ")
            if re.fullmatch(r"[A-Z][A-Z &/]{2,}", cleaned):
                section = cleaned
                section_dims.setdefault(section, [])
            elif section and cleaned:
                section_dims.setdefault(section, []).append(cleaned)
            continue
        row.section = section
        if re.match(r"^\d{4}$", row.item or ""):
            rows.append(row)
    return rows, section_dims


def _job_meta(page: fitz.Page) -> Tuple[str, str]:
    t = page.get_text()
    job = ""
    m = re.search(r"Job Name:\s*\n?([^\n]+)", t)
    if m:
        job = m.group(1).strip()
    weight = ""
    m = re.search(r"Weight:\s*\n?([\d,]+)\s*Lbs", t)
    if m:
        weight = m.group(1).replace(",", "")
    return job, weight


def mine_pdf(path: Path) -> List[MinedSheet]:
    sheets: List[MinedSheet] = []
    doc = fitz.open(path)
    for i, page in enumerate(doc, 1):
        rows, section_dims = _extract_table(page)
        if not rows:
            continue
        job, weight = _job_meta(page)
        sheets.append(MinedSheet(pdf=path, page_number=i, job_name=job,
                                 weight_lbs=weight, rows=rows,
                                 section_dims=section_dims))
    return sheets


def _write_rows_csv(sheet: MinedSheet, out: Path) -> None:
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Item", "Mult", "Qty", "TotalQty", "Size", "Length",
                    "Mark", "Section", "Remarks", "IsConvention"])
        for r in sheet.rows:
            w.writerow([r.item, r.mult, r.qty, r.total_qty, r.size, r.length,
                        r.mark, r.section, r.remarks,
                        "yes" if r.is_convention() else ""])


def _write_gold_csv(sheet: MinedSheet, out: Path) -> None:
    """Regression-style gold CSV (same columns as existing .gold.csv files)."""
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Quantity", "BarSize", "BarMark", "Location", "Description"])
        for r in sheet.rows:
            if not r.is_line_item():
                continue
            size = r.size if r.size.startswith("#") else f"#{r.size}"
            w.writerow([r.total_qty, size, r.mark, r.section.lower(),
                        (r.remarks or "").strip()])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", help="PDF file or directory to scan")
    ap.add_argument("--out-dir", help="write <stem>.rows.csv per mined sheet")
    ap.add_argument("--gold-csv", help="write a regression gold CSV (single-PDF runs)")
    args = ap.parse_args()

    target = Path(args.target)
    pdfs = sorted(target.rglob("*.pdf")) if target.is_dir() else [target]

    mined: List[MinedSheet] = []
    for pdf in pdfs:
        try:
            mined.extend(mine_pdf(pdf))
        except Exception as exc:
            print(f"!! {pdf.name}: {exc}", file=sys.stderr)

    if not mined:
        print("No embedded barlist tables found.")
        return

    for sheet in mined:
        items = [r for r in sheet.rows if r.is_line_item()]
        conv = [r for r in sheet.rows if r.is_convention()]
        print(f"\n=== {sheet.pdf.name} p{sheet.page_number} — "
              f"{sheet.job_name or '?'} ({sheet.weight_lbs or '?'} lbs) ===")
        gen_lbs, stated_lbs = sheet.weight_check()
        if gen_lbs is not None and stated_lbs:
            pct = 100.0 * gen_lbs / stated_lbs
            ok = "OK" if abs(pct - 100.0) <= 2.0 else "MISMATCH"
            wtxt = f"weight check: parsed {gen_lbs} vs stated {stated_lbs} lbs ({pct:.1f}%) {ok}"
        else:
            wtxt = "weight check: n/a"
        print(f"    {len(items)} line items, {len(conv)} shop-convention row(s) | {wtxt}")
        for sec, dims in sheet.section_dims.items():
            print(f"    section {sec}: {'; '.join(dims) if dims else '(no dims line)'}")
        for r in conv:
            print(f"    [CONVENTION] {r.section:<10} mult={r.mult or '-'} "
                  f"qty={r.qty or '-'} total={r.total_qty or '-'} #{r.size} "
                  f"x {r.length}  mk={r.mark or '-'}  {r.remarks}")
        if args.out_dir:
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{sheet.pdf.stem}.p{sheet.page_number}.rows.csv"
            _write_rows_csv(sheet, out)
            print(f"    rows -> {out}")

    if args.gold_csv:
        if len(mined) != 1:
            print("--gold-csv expects exactly one mined sheet", file=sys.stderr)
        else:
            _write_gold_csv(mined[0], Path(args.gold_csv))
            print(f"\ngold CSV -> {args.gold_csv}")


if __name__ == "__main__":
    main()
