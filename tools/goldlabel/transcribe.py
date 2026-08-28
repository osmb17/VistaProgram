#!/usr/bin/env python3
"""
Draft-gold transcriber for hand-labelling the baseline set.

WHAT THIS IS
------------
The `expected_pdf` of each regression pair is a DETAILER'S BARLIST — a human
answer, not a model output. This tool transcribes that barlist into the gold
CSV schema that regression._extract_expected_signatures_from_csv() reads.

It transcribes; it does NOT interpret. Nothing here reads the input drawing or
decides what a callout means. Every value written comes from text printed on
the detailer's own barlist, positioned by its coordinates on the page.

WHY POSITIONAL
--------------
PyMuPDF's flat get_text() returns the aSa table COLUMN-MAJOR (every Item#,
then every Qty, then every Size...). Reading that in order silently pairs the
wrong qty with the wrong size. Both layouts below are reconstructed from word
bounding boxes instead.

Layout A — aSa fabricator table ("Item#" + "Total Qty" headers):
    columns located from the header words' x-centres; each row is the band of
    words sharing a y.

Layout B — flat annotated barlist:
    each row is a y-band containing "<qty> #<size>" on the left and the
    description (which carries "mk NNN") to its right.

OUTPUT CONTRACT
---------------
Columns Quantity / BarSize / BarMark are what the scorer consumes. The rest are
provenance for the human reviewer. Every file is written with
review_status=unverified_transcription and MUST be signed off by a detailer
before it is treated as gold — see tools/goldlabel/README.md.

Anything ambiguous is written to the `ambiguity` column and left unresolved.
Guessing here would poison the metric it is meant to protect.

Usage:
    python3 tools/goldlabel/transcribe.py --manifest tools/goldlabel/baseline20.csv
    python3 tools/goldlabel/transcribe.py --pdf <expected.pdf> --out draft.gold.csv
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

# Gold CSV columns. The first three are read by the regression scorer; the rest
# exist so a human can check the row against the sheet without opening the PDF.
GOLD_COLUMNS = [
    "Quantity", "BarSize", "BarMark",
    "Length", "Description", "SourceLine", "Page", "Layout",
    "ambiguity", "review_status", "reviewed_by", "reviewed_on",
]

REVIEW_STATUS_DRAFT = "unverified_transcription"

# Real ASTM bar sizes. A "size" outside this set means the row is not a barlist
# row at all — on these sheets it is nearly always a bend-dimension annotation
# ("A: 0-8  G: 0-8") whose tokens happen to sit inside the table's columns.
VALID_SIZES = {f"#{n}" for n in (3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18)}

# Leg labels used on bend annotations; their presence marks a dimension line.
LEG_LABEL_RE = re.compile(r"\b[A-GJKOR]\s*:", re.IGNORECASE)

# "6 #4", "66#10", "7#5", "77 f#4" — qty immediately followed by a bar size.
# The F prefix (epoxy / fabricated) is normalised to the plain size, which is
# the conservative normalisation CLAUDE.md sanctions and exactly what the
# regression scorer's _normalize_bar_size_token already does.
QTY_SIZE_RE = re.compile(r"^(\d{1,4})\s*[Ff]?\s*#\s*(\d{1,2})$")
MARK_RE = re.compile(r"\bmk\s*([A-Z]?\d{2,4})\b", re.IGNORECASE)
# Feet-dash-inches as printed on a barlist: "8-0", "0-10", "21-8", "5-11 3/8".
LENGTH_RE = re.compile(r"^\d{1,3}-\d{1,2}(?:[.¼½¾\d/ ]*)?$")


# Lines the validation refused, surfaced as file NOTES so a reviewer can see
# what was dropped instead of it vanishing silently.
_REJECT_LOG: Dict[int, List[str]] = {}


@dataclass
class Row:
    quantity: str = ""
    bar_size: str = ""
    bar_mark: str = ""
    length: str = ""
    description: str = ""
    source_line: str = ""
    page: int = 1
    layout: str = ""
    ambiguity: List[str] = field(default_factory=list)

    def to_csv(self) -> Dict[str, Any]:
        return {
            "Quantity": self.quantity,
            "BarSize": self.bar_size,
            "BarMark": self.bar_mark,
            "Length": self.length,
            "Description": self.description,
            "SourceLine": self.source_line,
            "Page": self.page,
            "Layout": self.layout,
            "ambiguity": "; ".join(self.ambiguity),
            "review_status": REVIEW_STATUS_DRAFT,
            "reviewed_by": "",
            "reviewed_on": "",
        }


def _words(page: "fitz.Page") -> List[Tuple[float, float, float, float, str]]:
    return [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words") if w[4].strip()]


def _bands(words, tol: float = 3.0) -> List[List[Tuple]]:
    """Group words into rows by y0, tolerant of small baseline jitter."""
    out: List[List[Tuple]] = []
    for w in sorted(words, key=lambda w: (round(w[1], 1), w[0])):
        if out and abs(w[1] - out[-1][0][1]) <= tol:
            out[-1].append(w)
        else:
            out.append([w])
    for b in out:
        b.sort(key=lambda w: w[0])
    return out


# ── Layout A: aSa fabricator table ───────────────────────────────────────────

ASA_HEADERS = ["Item#", "Mult", "Qty", "Total Qty", "Size/Grade", "Length", "Mark"]


def _is_asa(page) -> bool:
    t = page.get_text()
    return "Item#" in t and "Total Qty" in t


def _asa_is_rotated(words) -> bool:
    """
    True when the aSa table is printed sideways on the sheet.

    On these shop drawings the barlist is commonly rotated 90 deg: the column
    HEADERS then share an x and differ in y, and a data row advances along x.
    Detected from the geometry rather than page.rotation, because the rotation
    lives in how the text was placed, not in a page attribute.
    """
    heads = [w for w in words if w[4] in ("Item#", "Mult", "Size/Grade", "Length", "Mark")]
    if len(heads) < 2:
        return False
    xs = {round(w[0]) for w in heads}
    ys = {round(w[1]) for w in heads}
    # Upright: headers share a y. Rotated: headers share an x.
    return len(xs) < len(ys)


def transcribe_asa(page, page_no: int) -> List[Row]:
    """
    Reconstruct the aSa table from its column anchors.

    'Total Qty' is the column the shop fabricates to (Mult x Qty), and is the
    quantity a barlist row means. Qty alone would undercount every multiplied
    row, so Total Qty is used and Qty is preserved in the description.

    Handles the rotated printing used on these shop drawings by swapping the
    axes: reading a rotated table with upright assumptions pairs each row with
    another row's size, which is exactly the silent corruption this tool exists
    to avoid.
    """
    raw = _words(page)
    rotated = _asa_is_rotated(raw)
    if rotated:
        # Swap AND mirror so the upright logic below applies unchanged.
        # The rotation also reverses reading order (Item# ends up at the
        # highest y), so x is negated to put the first column leftmost.
        # Without the mirror, "Total Qty" joins to the wrong neighbour and the
        # standalone Qty column is read as the fabricated quantity.
        # (x0,y0,x1,y1) -> (-y1,x0,-y0,x1)
        words = [(-w[3], w[0], -w[1], w[2], w[4]) for w in raw]
    else:
        words = raw
    bands = _bands(words)

    header_band, cols = None, {}
    for b in bands:
        text = " ".join(w[4] for w in b)
        if "Item#" in text and "Qty" in text:
            header_band = b
            break
    if header_band is None:
        return []

    # Column anchor = x of each header token. "Total Qty" spans two words.
    joined = []
    i = 0
    while i < len(header_band):
        w = header_band[i]
        # "Total Qty" and "Total Lbs" each arrive as two words; join both so the
        # column sequence stays intact and Total Qty is not confused with Qty.
        if w[4] == "Total" and i + 1 < len(header_band) and header_band[i + 1][4] in ("Qty", "Lbs"):
            joined.append((f"Total {header_band[i + 1][4]}", w[0], header_band[i + 1][2]))
            i += 2
            continue
        joined.append((w[4], w[0], w[2]))
        i += 1
    for name, x0, x1 in joined:
        cols[name] = (x0, x1)

    needed = ["Total Qty", "Size/Grade", "Length", "Mark"]
    if any(n not in cols for n in needed):
        return []

    # Assign by column SPAN, where each span runs to the midpoint of the GAP
    # between neighbouring headers.
    #
    # Neither header-centre distance nor edge matching works on this table:
    # alignment is mixed. Item#/Mult/Qty/Total Qty are right-aligned to the
    # header's right edge, while Size/Grade and Length are left-aligned to its
    # left edge. Gap-midpoint spans accommodate both, and were checked against
    # every column of a real row (item 0004: 2 / 7 / 14 / 5 / 30-6 / 445).
    ordered = sorted(cols.items(), key=lambda kv: kv[1][0])
    spans: List[Tuple[str, float, float]] = []
    for i, (name, (hx0, hx1)) in enumerate(ordered):
        left = (ordered[i - 1][1][1] + hx0) / 2.0 if i > 0 else hx0 - (hx1 - hx0)
        right = (hx1 + ordered[i + 1][1][0]) / 2.0 if i + 1 < len(ordered) else hx1 + (hx1 - hx0)
        spans.append((name, left, right))

    def col_of(x: float) -> Optional[str]:
        for name, left, right in spans:
            if left <= x <= right:
                return name
        return None  # outside the table entirely (stray drawing text)

    rows: List[Row] = []
    rejected: List[str] = []
    header_y = header_band[0][1]
    for b in bands:
        if b[0][1] <= header_y + 1:
            continue
        cell: Dict[str, List[str]] = {}
        for w in b:
            c = col_of((w[0] + w[2]) / 2.0)
            if c:
                cell.setdefault(c, []).append(w[4])
        get = lambda k: " ".join(cell.get(k, [])).strip()

        qty, size, mark, length = get("Total Qty"), get("Size/Grade"), get("Mark"), get("Length")
        if not (qty and size):
            continue  # spacer / continuation line

        line = " ".join(w[4] for w in b)
        # Reject non-table lines rather than transcribing them. A bend
        # annotation drawn across the table's x-range would otherwise become a
        # bar row with a nonsense size, which is precisely the kind of quiet
        # corruption this file is meant to prevent.
        # NOTE: no leg-label check here. In the aSa layout the Remarks column
        # legitimately carries bend dimensions ("C: 0-4½ E: 0-4½"), so rejecting
        # on leg labels would throw away real rows. The resolved columns already
        # prove this is a table row.
        norm_size = size if size.startswith("#") else f"#{size}"
        if not qty.isdigit() or norm_size not in VALID_SIZES:
            rejected.append(line)
            continue
        r = Row(
            quantity=qty, bar_size=norm_size,
            bar_mark=mark, length=length,
            description=f"item={get('Item#')} mult={get('Mult')} qty={get('Qty')}",
            source_line=" ".join(w[4] for w in b), page=page_no,
            layout="asa_table_rotated" if rotated else "asa_table",
        )
        if not mark:
            r.ambiguity.append("no Mark printed on this row")
        rows.append(r)
    if rejected:
        logging_note = f"{len(rejected)} non-barlist line(s) rejected by validation"
        _REJECT_LOG.setdefault(page_no, []).extend(rejected)
    return rows


# ── Layout B: flat annotated barlist ─────────────────────────────────────────

def transcribe_flat(page, page_no: int) -> List[Row]:
    """
    Each barlist row is a y-band holding "<qty> #<size>" plus a description.

    Leg dimensions sit on their own nearby bands and are NOT assigned to a row
    here: which leg belongs to which bar is a detailing judgement, and getting
    it wrong would be invented data. Length is filled only when a single
    feet-inch token sits on the SAME band as the qty/size.
    """
    words = _words(page)
    rows: List[Row] = []
    for b in _bands(words):
        toks = [w[4] for w in b]
        qty = size = None
        idx = -1
        for i, w in enumerate(b):
            m = QTY_SIZE_RE.match(w[4])
            if m:
                qty, size, idx = m.group(1), m.group(2), i
                break
            # "6" and "#4" as separate tokens
            if w[4].isdigit() and i + 1 < len(b) and re.fullmatch(r"[Ff]?#\d{1,2}", b[i + 1][4]):
                qty, size, idx = w[4], b[i + 1][4].lstrip("fF#"), i
                break
        if qty is None:
            continue

        rest = [w[4] for w in b[idx + 2:]] if idx + 1 < len(b) else []
        desc = " ".join(rest).strip()
        mark_m = MARK_RE.search(" ".join(toks))
        lengths = [t for t in rest if LENGTH_RE.match(t)]

        line = " ".join(toks)
        norm_size = f"#{size}"
        if norm_size not in VALID_SIZES or LEG_LABEL_RE.search(line):
            _REJECT_LOG.setdefault(page_no, []).append(line)
            continue

        r = Row(
            quantity=qty, bar_size=norm_size,
            bar_mark=(mark_m.group(1).upper() if mark_m else ""),
            length=(lengths[0] if len(lengths) == 1 else ""),
            description=desc, source_line=" ".join(toks),
            page=page_no, layout="flat_barlist",
        )
        if "f#" in r.source_line.lower():
            r.ambiguity.append("source printed an F-prefixed size (F#N); normalised to #N")
        if not mark_m:
            r.ambiguity.append("no 'mk NNN' printed on this row")
        if len(lengths) > 1:
            r.ambiguity.append(f"multiple length tokens on the row: {lengths} — leg assignment needs a detailer")
        if not desc:
            r.ambiguity.append("no description text beside the qty/size")
        rows.append(r)
    return rows


# ── driver ───────────────────────────────────────────────────────────────────

def transcribe_pdf(path: Path) -> Tuple[List[Row], List[str]]:
    notes: List[str] = []
    doc = fitz.open(path)
    rows: List[Row] = []
    _REJECT_LOG.clear()
    for i, page in enumerate(doc, start=1):
        if not page.get_text().strip():
            notes.append(f"page {i}: NO TEXT LAYER — needs manual transcription from the image")
            continue
        found = transcribe_asa(page, i) if _is_asa(page) else transcribe_flat(page, i)
        if not found:
            notes.append(f"page {i}: text present but no barlist rows recognised — needs manual review")
        rows.extend(found)
    for pno, lines in sorted(_REJECT_LOG.items()):
        notes.append(
            f"page {pno}: {len(lines)} line(s) rejected as non-barlist "
            f"(bad size or bend-dimension annotation): " + " | ".join(l[:70] for l in lines[:4])
        )
    if not rows:
        notes.append("NO ROWS TRANSCRIBED — this file must be labelled by hand")
    return rows, notes


def write_gold(rows: List[Row], out: Path, notes: List[str], source: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        f.write(f"# DRAFT transcription of {source.name} — NOT yet detailer-verified.\n")
        f.write(f"# Generated by tools/goldlabel/transcribe.py. review_status must become\n")
        f.write(f"# 'verified' with reviewed_by/reviewed_on filled before use as gold.\n")
        for n in notes:
            f.write(f"# NOTE: {n}\n")
        w = csv.DictWriter(f, fieldnames=GOLD_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow(r.to_csv())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf")
    ap.add_argument("--out")
    ap.add_argument("--manifest", help="CSV with input_pdf,expected_pdf,gold_csv")
    ap.add_argument("--gold-dir", default="data/gold/clean_examples")
    args = ap.parse_args()

    if args.pdf:
        rows, notes = transcribe_pdf(Path(args.pdf))
        out = Path(args.out or Path(args.pdf).with_suffix(".gold.csv"))
        write_gold(rows, out, notes, Path(args.pdf))
        print(f"{out}: {len(rows)} row(s), {sum(1 for r in rows if r.ambiguity)} flagged")
        return 0

    if not args.manifest:
        ap.error("need --pdf or --manifest")

    gold_dir = Path(args.gold_dir)
    total = flagged = 0
    for rec in csv.DictReader(open(args.manifest)):
        if rec.get("input_pdf", "").startswith("#"):
            continue
        exp = (gold_dir / rec["expected_pdf"]).resolve()
        out = Path(rec["gold_csv"])
        rows, notes = transcribe_pdf(exp)
        write_gold(rows, out, notes, exp)
        f = sum(1 for r in rows if r.ambiguity)
        total += len(rows)
        flagged += f
        status = "OK " if rows else "MANUAL"
        print(f"  [{status}] {out.name:52s} rows={len(rows):3d} flagged={f:3d}"
              + (f"  {notes[0]}" if notes else ""))
    print(f"\n{total} rows transcribed, {flagged} flagged for detailer review")
    return 0


if __name__ == "__main__":
    sys.exit(main())
