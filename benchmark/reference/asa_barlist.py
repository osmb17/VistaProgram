"""Read an aSa-style estimator bar list (the table Vista's shop drawings print:
Item# | Mult | Qty | Total Qty | Size/Grade | Length | Mark | Total Lbs | Remarks)
and the bend diagrams labelled with the same marks, from one PDF page's text
layer, into a structured REFERENCE.

The result is the estimator's sheet as printed: nothing is corrected, derived
or reconciled. Section headers ("FOOTINGS", "HEADWALL", "L = 21-5") stay as
their own lines. Every value keeps the page bbox it was read from. Benchmark
use only (it is never fed to the extraction pipeline).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

COLUMNS = ("Item#", "Mult", "Qty", "Total Qty", "Size/Grade", "Length", "Mark", "Total Lbs", "Remarks")
_ITEM_RE = re.compile(r"^\d{4}$")
_LEG_RE = re.compile(r"^([A-Z]):$")
_DIM_RE = re.compile(r"^\d+-\d+(?:[½¼¾⅛⅜⅝⅞])?$|^\d+$")


def _unbold(text: str) -> str:
    """'444422222222' -> '422': bold text overprinted n times per glyph."""
    for n in (4, 3, 2):
        if len(text) % n == 0 and len(text) >= 2 * n and all(
                len(set(text[i:i + n])) == 1 for i in range(0, len(text), n)):
            return text[::n]
    return text


def _bbox(ws: List[Dict[str, Any]]) -> List[float]:
    return [round(min(w["x0"] for w in ws), 1), round(min(w["top"] for w in ws), 1),
            round(max(w["x1"] for w in ws), 1), round(max(w["bottom"] for w in ws), 1)]


def _header(words: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Column x-ranges from the header line."""
    item = next((w for w in words if w["text"] == "Item#"), None)
    if item is None:
        return None
    line = sorted([w for w in words if abs(w["top"] - item["top"]) < 3], key=lambda w: w["x0"])
    texts = [w["text"] for w in line]
    starts = {}
    i = 0
    while i < len(line):
        t = texts[i]
        if t in ("Total", "Size/Grade") and t == "Total" and i + 1 < len(line):
            name = "Total " + texts[i + 1]
            starts[name] = line[i]
            i += 2
            continue
        starts[t] = line[i]
        i += 1
    order = [c for c in COLUMNS if c in starts]
    if order != list(COLUMNS):
        return None
    # Numbers are right-aligned under their header; remark text is left-aligned
    # and starts just right of "Total Lbs". Each numeric column ends at its
    # header's right edge; Remarks starts after "Lbs" and ends near its header.
    lbs = next(w for w in line if w["text"] == "Lbs")
    edges = {c: starts[c]["x1"] for c in order}
    edges["Total Qty"] = next(w for w in line if w["text"] == "Qty" and w["x0"] > starts["Total Qty"]["x0"])["x1"]
    edges["Total Lbs"] = lbs["x1"]
    bounds = {}
    prev = starts["Item#"]["x0"] - 15
    for c in order[:-1]:
        right = edges[c] + (6 if c not in ("Length", "Mark") else 0)
        if c == "Length":       # left-aligned values: run until the Mark header
            right = starts["Mark"]["x0"] - 15
        if c == "Mark":
            right = starts["Total Lbs"]["x0"] - 4
        bounds[c] = (prev, right)
        prev = right
    bounds["Remarks"] = (prev, starts["Remarks"]["x1"] + 60)
    return {"top": item["top"], "bounds": bounds, "right": bounds["Remarks"][1]}


def read_asa_barlist(pdf_path: str, page_number: int) -> Dict[str, Any]:
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[page_number - 1]
        words = page.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
        width, height = page.width, page.height
    hdr = _header(words)
    if hdr is None:
        return {"lines": [], "shapes": {}, "problems": ["no aSa bar list header on the page"]}
    left, right = hdr["bounds"]["Item#"][0], hdr["right"]
    table = [w for w in words if w["top"] > hdr["top"] + 4 and left <= w["x0"] < right]
    items = sorted([w for w in table if _ITEM_RE.match(w["text"])
                    and hdr["bounds"]["Item#"][0] <= w["x0"] < hdr["bounds"]["Item#"][1]], key=lambda w: w["top"])
    lines = []
    for k, it in enumerate(items):
        row = [w for w in table if abs(w["top"] - it["top"]) < 3 and w is not it]
        cells: Dict[str, List[Dict[str, Any]]] = {c: [] for c in COLUMNS[1:]}
        for w in row:
            for c in COLUMNS[1:]:
                lo, hi = hdr["bounds"][c]
                if lo <= w["x0"] < hi:
                    cells[c].append(w)
                    break
        # Remarks may wrap onto the next physical line(s) before the next item.
        nxt = items[k + 1]["top"] if k + 1 < len(items) else it["top"] + 14
        lo, hi = hdr["bounds"]["Remarks"]
        extra = [w for w in table if it["top"] + 3 <= w["top"] < nxt - 1 and lo <= w["x0"] < hi]
        text = {c: " ".join(w["text"] for w in sorted(v, key=lambda w: w["x0"])).strip() for c, v in cells.items()}
        remarks = " ".join(filter(None, [text["Remarks"], " ".join(
            w["text"] for w in sorted(extra, key=lambda w: (round(w["top"]), w["x0"])))])).strip()
        used = [it] + [w for v in cells.values() for w in v] + extra
        lines.append({
            "item": it["text"],
            "mult": text["Mult"] or None, "qty": text["Qty"] or None, "total_qty": text["Total Qty"] or None,
            "size": text["Size/Grade"] or None, "length": text["Length"] or None, "mark": text["Mark"] or None,
            "total_lbs": text["Total Lbs"] or None, "remarks": remarks or None,
            "kind": "bar" if text["Size/Grade"] else ("note" if remarks else "blank"),
            "bbox": _bbox(used),
        })
    # Context: the section header / notes that precede each bar line.
    section, notes = None, []
    for ln in lines:
        if ln["kind"] == "note":
            r = ln["remarks"]
            if set(r) <= set("- "):
                continue
            if r.isupper() and not re.search(r"\d", r):
                section, notes = r, []
            else:
                notes.append(r)
        elif ln["kind"] == "bar":
            ln["section"], ln["section_notes"] = section, list(notes)

    # Bend diagrams: "X:" + value tokens grouped under the nearest mark label
    # below them. Bold labels are overprinted in the text layer ("444422222222"
    # = "422"); fused tokens ("B:22-4") are split.
    marks = {ln["mark"] for ln in lines if ln.get("mark")}
    outside = [dict(w, text=_unbold(w["text"])) for w in words
               if not (left <= w["x0"] < right and w["top"] > hdr["top"] - 5)]
    labels = [w for w in outside if w["text"] in marks and w["x0"] >= right]
    legs: List[tuple] = []
    for i, w in enumerate(outside):
        fused = re.match(r"^([A-Z]):(.+)$", w["text"])
        if fused and _DIM_RE.match(fused.group(2)):
            legs.append((fused.group(1), fused.group(2), [w]))
            continue
        m = _LEG_RE.match(w["text"])
        if not m:
            continue
        val = next((v for v in outside[i + 1:i + 3]
                    if abs(v["top"] - w["top"]) < 3 and 0 <= v["x0"] - w["x1"] < 30 and _DIM_RE.match(v["text"])), None)
        if val is not None:
            legs.append((m.group(1), val["text"], [w, val]))
    shapes: Dict[str, Dict[str, Any]] = {}
    for leg, value, ws in legs:
        cx, top = (ws[0]["x0"] + ws[-1]["x1"]) / 2, ws[0]["top"]
        below = [lb for lb in labels if 0 < lb["top"] - top < 130 and abs((lb["x0"] + lb["x1"]) / 2 - cx) < 80]
        if not below:
            continue
        lb = min(below, key=lambda lb: (lb["top"] - top) + abs((lb["x0"] + lb["x1"]) / 2 - cx))
        s = shapes.setdefault(lb["text"], {"legs": {}, "label_bbox": _bbox([lb]), "_ws": [lb]})
        if leg in s["legs"] and s["legs"][leg] != value:
            s.setdefault("conflicts", []).append({leg: [s["legs"][leg], value]})
        s["legs"][leg] = value
        s["_ws"].extend(ws)
    for s in shapes.values():
        s["bbox"] = _bbox(s.pop("_ws"))
    # Totals printed in the header block.
    weight = next((ws["text"] for k, ws in enumerate(words)
                   if words[k - 1]["text"] == "Weight:" and k), None) if words else None
    return {"page": page_number, "page_size": [width, height], "printed_weight_lbs": weight,
            "lines": lines, "shapes": shapes, "problems": []}
