"""
Generate the SYNTHETIC drawing-overlay fixtures (tests/fixtures/overlay_synthetic/).

The overlay tests used to run on real customer drawings (G06/G07 page rasters and
their OCR). Those are confidential and live only in the private backup. This
script draws two invented sheets that exercise the same code paths:

  SYN_ROUND   round cage: a top view (bar ring with vertical-bar dots inside a heavy
              spiral, the spiral broken where a leader crosses it, as drafters do)
              and a section (two heavy vertical bars inside a thin outline).
              * a top-view "VERTICAL REBAR" callout whose first word is printed too
                faint to read (lighter than the tracer's dark threshold), so OCR
                records only REBAR -> OCR_PARTIAL, and the word is never filled in;
              * the same callout in the section, fully readable -> OCR_VERIFIED;
              * a "SPIRAL #4" callout with a leader to the spiral, and a turns note
                that mentions SPIRAL but has no leader -> UNRESOLVED.
  SYN_SQUARE  square cage: a thin closed tie with corner bars and a
              "#4 CLOSED STIRRUPS" callout whose leader ends in an arrowhead.

OCR words are written from the exact text boxes drawn, in the recorded-OCR format
(text, box xyxy page px, conf), so the tests need no tesseract. Nothing here comes
from a real drawing: every word, dimension, mark and coordinate is invented.

    python tools/make_synthetic_overlay_fixtures.py        # rewrites the fixtures
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "tests" / "fixtures" / "overlay_synthetic"

W, H = 2481, 3508                          # A4 at 300 dpi, the PRO page-raster size
PDF_W, PDF_H = 595.2760009765625, 841.8900146484375
INK, FAINT = 0, 205                        # tracer treats gray < 140 as ink
FONT = ImageFont.load_default(size=34)
LEADER = 3                                 # thin: never "thick ink" to the tracer

FRAME = {"frame_id": "page_1:raster", "width": W, "height": H, "space": "PAGE_RASTER_PIXELS",
         "parent": {"frame_id": "page_1:pdf", "width": PDF_W, "height": PDF_H, "space": "PAGE_PDF_POINTS",
                    "parent": None, "scale_x": 1.0, "scale_y": 1.0, "offset_x": 0.0, "offset_y": 0.0, "source": ""},
         "scale_x": PDF_W / W, "scale_y": PDF_H / H, "offset_x": 0.0, "offset_y": 0.0, "source": ""}

# PRO barlist.csv columns (docs/OUTPUT_CONTRACT.md). Values below are invented.
COLUMNS = ["JobID", "PageNumber", "StructureKey", "StructureLabel", "BarMark", "BarSize", "Quantity",
           "BarShape", "BendChartType", "Length", "Location", "Description", "NeedsReview",
           "NeedsReviewReason", "EvidenceText", "BBox"]


class Sheet:
    def __init__(self) -> None:
        self.img = Image.new("L", (W, H), 255)
        self.d = ImageDraw.Draw(self.img)
        self.words: list[dict] = []

    def text(self, x: int, y: int, s: str, *, record: bool = True, faint: bool = False) -> list[int]:
        """Draw one word at (x, y); record it as an OCR word unless the scan 'lost' it."""
        self.d.text((x, y), s, font=FONT, fill=FAINT if faint else INK)
        box = list(self.d.textbbox((x, y), s, font=FONT))
        if record and not faint:
            self.words.append({"text": s, "box": box, "conf": 91.0})
        return box

    def line(self, x: int, y: int, words: list, **kw) -> list[list[int]]:
        """Words left to right on one text line; each item is a word or (word, {kwargs})."""
        boxes = []
        for item in words:
            s, opts = (item, {}) if isinstance(item, str) else item
            b = self.text(x, y, s, **{**kw, **opts})
            boxes.append(b)
            x = b[2] + 18
        return boxes

    def leader(self, *pts, width: int = LEADER) -> None:
        self.d.line(list(pts), fill=INK, width=width, joint="curve")

    def dot(self, cx: int, cy: int, r: int = 12) -> None:
        self.d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=INK)

    def save(self, job: str) -> dict:
        png = OUT / f"page_{job}.png"
        self.img.save(png, optimize=False)
        return {"ocr_engine": "synthetic (exact drawn text boxes; no OCR engine)", "ocr_args": "n/a",
                "raster": png.name, "raster_sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
                "frame": FRAME, "words": self.words}


def _mid(b: list[int]) -> int:
    return (b[1] + b[3]) // 2


def round_cage() -> tuple[dict, dict]:
    s = Sheet()
    cx, cy = 1300, 1000
    s.line(1180, 700, ["TOP", "VIEW"])
    s.d.ellipse([cx - 160, cy - 160, cx + 160, cy + 160], outline=INK, width=2)        # bar ring (thin)
    for k in range(8):                                                                  # vertical bars
        import math
        a = math.radians(45 * k)
        s.dot(int(round(cx + 160 * math.cos(a))), int(round(cy + 160 * math.sin(a))))
    box = [cx - 216, cy - 216, cx + 216, cy + 216]                                      # heavy spiral,
    s.d.arc(box, 200, 360, fill=INK, width=12)                                          # broken on the left
    s.d.arc(box, 0, 160, fill=INK, width=12)                                            # where a leader crosses

    # Top-view verticals: "VERTICAL" too faint to read; leader leaves REBAR to the left bar dot.
    v1 = s.line(620, 968, [("VERTICAL", {"faint": True}), "REBAR"])
    s.line(760, 1020, ["12#4"])
    rebar = v1[1]
    s.leader((rebar[2] + 4, _mid(rebar)), (1040, _mid(rebar)), (1132, 1000))

    # Spiral callout, leader to the spiral (upper right).
    sp = s.line(1650, 830, ["SPIRAL", "#4"])
    s.line(1650, 880, ["@", "3\"", "PITCH"])
    s.leader((sp[0][0] - 4, _mid(sp[0])), (1550, _mid(sp[0])), (1466, 858))

    # Section: thin outline, two heavy vertical bars; readable callout, leader through the outline.
    s.line(1060, 1620, ["SECTION"])
    s.d.rectangle([950, 1700, 1450, 2300], outline=INK, width=3)
    for x0 in (990, 1398):
        s.d.rectangle([x0, 1720, x0 + 12, 2280], fill=INK)
    v2 = s.line(1560, 1985, ["VERTICAL", "REBAR"])
    s.line(1560, 2035, ["(TYP.)"])
    s.leader((v2[0][0] - 4, _mid(v2[0])), (1404, _mid(v2[0])))

    # Turns note: mentions SPIRAL, no leader, far from any heavy ink.
    s.line(420, 2700, ["1", "1/2", "TURNS", "TOP", "AND", "BOTTOM", "OF", "SPIRAL"])
    rows = [
        _row("SYN_ROUND", "100", "#4", "1", "spiral", "SPIRAL #4 @ 3\" PITCH"),
        _row("SYN_ROUND", "101", "#4", "2", "u_bar", "synthetic lifting hoop"),
        _row("SYN_ROUND", "S100", "#4", "12", "straight", "VERTICAL REBAR 12#4"),
    ]
    return s.save("SYN_ROUND"), {"rows": rows}


def square_cage() -> tuple[dict, dict]:
    s = Sheet()
    s.line(1360, 1020, ["SECTION", "A"])
    s.d.rectangle([1200, 1100, 1800, 1700], outline=INK, width=3)                       # closed tie (thin)
    for x, y in ((1225, 1125), (1775, 1125), (1225, 1675), (1775, 1675)):
        s.dot(x, y)                                                                      # corner bars
    t = s.line(560, 1380, ["#4", "CLOSED", "STIRRUPS"])
    s.line(560, 1430, ["@", "12\"", "O.C."])
    y = _mid(t[0])
    s.leader((t[-1][2] + 4, y), (1150, y))
    s.d.polygon([(1150, y - 15), (1150, y + 15), (1196, y)], fill=INK)                  # arrowhead at the tie
    rows = [
        _row("SYN_SQUARE", "200", "#4", "9", "closed_tie", "#4 CLOSED STIRRUPS @ 12\" O.C."),
        _row("SYN_SQUARE", "201", "#4", "2", "u_bar", "synthetic lifting hoop"),
        _row("SYN_SQUARE", "S200", "#6", "8", "straight", "8 #6 VERT (synthetic)"),
    ]
    return s.save("SYN_SQUARE"), {"rows": rows}


def _row(job: str, mark: str, size: str, qty: str, shape: str, evidence: str) -> dict:
    return {"JobID": job, "PageNumber": "1", "StructureKey": "page_1", "StructureLabel": "Synthetic cage",
            "BarMark": mark, "BarSize": size, "Quantity": qty, "BarShape": shape, "BendChartType": "",
            "Length": "", "Location": "synthetic", "Description": "synthetic test row", "NeedsReview": "False",
            "NeedsReviewReason": "", "EvidenceText": evidence, "BBox": ""}


SPEC = {
    "SYN_ROUND": {
        "model_bbox_source": "synthetic: a model row_bbox deliberately off the callout",
        "callouts": [
            {"id": "SYN_ROUND-VERT", "family": "vertical", "label": "Vertical cage bars",
             "evidence_text": "VERTICAL REBAR 12#4", "ocr_tokens": ["VERTICAL", "REBAR"], "row_size": "#4",
             "row_shapes": ["straight"], "model_row_bbox": [600, 300, 100, 40]},
            {"id": "SYN_ROUND-SPI", "family": "spiral", "label": "Continuous spiral",
             "evidence_text": "SPIRAL #4 @ 3\" PITCH; 1 1/2 TURNS TOP AND BOTTOM OF SPIRAL",
             "ocr_tokens": ["SPIRAL", "#4"], "anchor_tokens": ["SPIRAL"], "row_size": "#4",
             "row_shapes": ["spiral"], "model_row_bbox": [620, 360, 85, 40]},
        ]},
    "SYN_SQUARE": {
        "model_bbox_source": "synthetic: a model row_bbox deliberately off the callout",
        "callouts": [
            {"id": "SYN_SQUARE-TIE", "family": "closed_tie", "label": "Closed stirrups (ties)",
             "evidence_text": "#4 CLOSED STIRRUPS @ 12\" O.C.", "ocr_tokens": ["#4", "CLOSED", "STIRRUPS"],
             "anchor_tokens": ["CLOSED", "STIRRUPS"], "row_size": "#4", "row_shapes": ["closed_tie"],
             "model_row_bbox": [300, 300, 362, 30]},
        ]},
}

README = """Synthetic drawing-overlay fixtures — generated by tools/make_synthetic_overlay_fixtures.py.

Every word, mark, quantity, dimension and coordinate here is INVENTED. Nothing comes from a
customer drawing. The real G06/G07 fixtures these replace are confidential and kept only in the
private backup (never in Git); see .gitignore.

- page_SYN_*.png  invented sheets drawn so the leader tracer meets the same cases it met on the
                  real scans: a callout word too faint to read, a leader to a bar dot, a leader
                  through a thin outline to a heavy bar, a leader to a heavy spiral, an arrowhead
                  at a tie, and a note with no leader.
- ocr_SYN_*.json  the exact boxes of the drawn words (conf 91), plus the raster sha256 and frame.
- barlist_SYN_*.csv, spec.json  invented rows and callout specs.

Regenerate with:  python tools/make_synthetic_overlay_fixtures.py
"""


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for job, make in (("SYN_ROUND", round_cage), ("SYN_SQUARE", square_cage)):
        ocr, extra = make()
        (OUT / f"ocr_{job}.json").write_text(json.dumps(ocr, indent=1) + "\n")
        with open(OUT / f"barlist_{job}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(extra["rows"])
    (OUT / "spec.json").write_text(json.dumps(SPEC, indent=1) + "\n")
    (OUT / "README.md").write_text(README)
    print(f"wrote {sorted(p.name for p in OUT.iterdir())}")


if __name__ == "__main__":
    main()
