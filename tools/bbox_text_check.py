"""Check that barlist evidence boxes point at their callout text.

For a vector PDF, the text layer says where each word really is. For every
barlist row with a BBox and EvidenceText, find the text-layer words that
belong to the evidence (tokens such as '#8', '810', '@12') and report whether
the row's box contains them and how far the box centre is from them.

  python tools/bbox_text_check.py RUN_OUT_DIR PDF [--dpi 300]
"""
from __future__ import annotations

import csv
import json
import re
import statistics
import sys
from pathlib import Path


def _tokens(text: str):
    return {t for t in re.findall(r"#\d+|@\s*\d+|\d+(?:'-\d+\")?|[A-Z]{3,}", str(text or "").upper()) if len(t) >= 2}


def page_words(pdf: str, page_no: int, dpi: int):
    import fitz
    doc = fitz.open(pdf)
    page = doc[page_no - 1]
    m = page.rotation_matrix
    s = dpi / 72.0
    out = []
    for x0, y0, x1, y1, w, *_ in page.get_text("words"):
        r = fitz.Rect(x0, y0, x1, y1) * m
        out.append((w.upper(), r.x0 * s, r.y0 * s, r.x1 * s, r.y1 * s))
    return out


def check(run_out: str, pdf: str, dpi: int = 300):
    rows = list(csv.DictReader(open(Path(run_out) / "barlist.csv", newline="")))
    cache, res = {}, []
    for r in rows:
        if not r.get("BBox") or not r.get("EvidenceText"):
            continue
        x, y, w, h = [float(v) for v in r["BBox"].split(",")]
        pg = int(r.get("PageNumber") or 1)
        words = cache.setdefault(pg, page_words(pdf, pg, dpi))
        toks = _tokens(r["EvidenceText"])
        hits = [wd for wd in words if any(t.replace(" ", "") in wd[0].replace(" ", "") for t in toks)]
        if not hits:
            continue
        cx, cy = x + w / 2, y + h / 2
        pad = 0.2
        inside = [wd for wd in hits if x - w * pad <= (wd[1] + wd[3]) / 2 <= x + w * (1 + pad)
                  and y - h * pad <= (wd[2] + wd[4]) / 2 <= y + h * (1 + pad)]
        nearest = min(((wd[1] + wd[3]) / 2 - cx) ** 2 + ((wd[2] + wd[4]) / 2 - cy) ** 2 for wd in hits) ** 0.5
        res.append({"evidence": r["EvidenceText"][:40], "bbox": [x, y, w, h], "contains_evidence_word": bool(inside),
                    "nearest_evidence_word_px": round(nearest)})
    if not res:
        return {"rows_checked": 0}
    return {"rows_checked": len(res), "rows_box_contains_evidence": sum(r["contains_evidence_word"] for r in res),
            "median_center_distance_px": statistics.median(r["nearest_evidence_word_px"] for r in res),
            "rows": res}


if __name__ == "__main__":
    out = check(sys.argv[1], sys.argv[2], int(sys.argv[4]) if len(sys.argv) > 4 else 300)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}))
