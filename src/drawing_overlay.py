"""
drawing_overlay.py — PRO drawing-overlay prototype (read-only annotation layer)
==============================================================================

Shows where barlist rows live on the customer's ORIGINAL drawing, shop-drawing
style, without touching extraction, engines, calculations or barlist outputs.

Everything here is a separate layer computed AFTER a run:

    customer PDF (never modified) ──► page raster + coordinate frame (existing)
    barlist rows (existing classic_barlist.json / barlist.csv, read-only)
    OCR word boxes (deterministic, recorded)        ──► EVIDENCE location
    the drawing's own leader line from that callout ──► PLACEMENT location
                                   │
                                   ▼
                    overlay_annotations.json  (vista_overlay.v0)
                    overlay_viewer.html       (PDF background + SVG layer)

Two coordinate kinds are kept apart on every annotation:

  evidence   where the CALLOUT TEXT is (the words that justify the row).
             status OCR_VERIFIED / OCR_PARTIAL / MODEL_BBOX_ONLY / NONE.
             The model's ``row_bbox`` is recorded and compared, never trusted
             on its own (the G06 Opus 5.5 boxes do not land on the callouts).

  placement  where the BAR is drawn, found by following the callout's leader
             line to the ink it ends on. A leader marks ONE typical bar, not
             every bar position, and the trace is automatic, so placements
             are always APPROXIMATE in v0. A callout with no traceable leader
             gets no arrow (status UNRESOLVED) — nothing is placed by guess.

No LLM calls. No engineering values are computed here; row text is displayed
exactly as the barlist file states it.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "vista_overlay.v0"
TRACER_VERSION = "leader_trace.v0"

# Evidence status
OCR_VERIFIED = "OCR_VERIFIED"        # every required token found, one tight cluster
OCR_PARTIAL = "OCR_PARTIAL"          # some required tokens found (scan too poor for all)
MODEL_BBOX_ONLY = "MODEL_BBOX_ONLY"  # only the model's row_bbox; not verified
NO_EVIDENCE = "NONE"

# Placement status
APPROXIMATE = "APPROXIMATE"
UNRESOLVED = "UNRESOLVED"


# ---------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _union(boxes: Iterable[Sequence[float]]) -> Tuple[int, int, int, int]:
    bs = list(boxes)
    return (int(min(b[0] for b in bs)), int(min(b[1] for b in bs)),
            int(max(b[2] for b in bs)), int(max(b[3] for b in bs)))


def _overlap(a: Sequence[float], b: Sequence[float]) -> float:
    """Intersection area / area of the smaller box (0..1)."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1.0
    return ix * iy / small


@dataclass(frozen=True)
class PageGeom:
    """Raster pixel ↔ PDF point mapping, taken from the run's own frame
    (src/coordinate_frames.py ``page_NNN.png.frame.json``). Nothing guessed."""
    raster_w: int
    raster_h: int
    pdf_w: float
    pdf_h: float

    @property
    def sx(self) -> float:
        return self.pdf_w / self.raster_w

    @property
    def sy(self) -> float:
        return self.pdf_h / self.raster_h

    def pt(self, x: float, y: float) -> List[float]:
        # PDF user space here is top-left origin, matching how the viewer
        # draws the page (pdf.js viewport) — y is NOT flipped.
        return [round(x * self.sx, 2), round(y * self.sy, 2)]

    def box_pt(self, b: Sequence[float]) -> List[float]:
        return self.pt(b[0], b[1]) + self.pt(b[2], b[3])

    @classmethod
    def from_frame_json(cls, frame: Dict[str, Any]) -> "PageGeom":
        parent = frame.get("parent") or {}
        if frame.get("space") != "PAGE_RASTER_PIXELS" or parent.get("space") != "PAGE_PDF_POINTS":
            raise ValueError("overlay needs a PAGE_RASTER_PIXELS frame with a PAGE_PDF_POINTS parent")
        return cls(int(frame["width"]), int(frame["height"]), float(parent["width"]), float(parent["height"]))


# ---------------------------------------------------------------------------
# Evidence: OCR word boxes
# ---------------------------------------------------------------------------

def load_tesseract_tsv(path: Path, scale: float = 1.0, min_conf: float = 0.0) -> List[Dict[str, Any]]:
    """Words from a ``tesseract --psm 11 tsv`` file as {text, box (xyxy page px), conf}."""
    import csv
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            t = (r.get("text") or "").strip()
            if not t:
                continue
            conf = float(r.get("conf") or -1)
            if conf <= min_conf:
                continue
            x, y, w, h = (float(r[k]) / scale for k in ("left", "top", "width", "height"))
            out.append({"text": t, "box": [round(x), round(y), round(x + w), round(y + h)], "conf": conf})
    return out


def _norm_tok(t: str) -> str:
    return re.sub(r"[^A-Z0-9#]", "", t.upper())


def find_callouts(words: List[Dict[str, Any]], required: Sequence[str], anchors: Optional[Sequence[str]] = None,
                  max_gap_px: float = 140.0) -> List[Dict[str, Any]]:
    """
    Every place on the page where a callout's words appear. ``required`` are the
    normalised tokens of the callout (e.g. ["VERTICAL", "REBAR"]); hits of those
    tokens are grouped by proximity (single linkage, ``max_gap_px``) and each
    group that holds at least one ``anchors`` token (default: all required
    tokens) is one occurrence — so two "VERTICAL REBAR 18#4" callouts (top view
    and section) give two occurrences. No search windows, no authored positions.

    Each occurrence: {"status", "box", "tokens", "found", "missing", "ocr_text"}.
    A token OCR could not read stays in ``missing`` (status OCR_PARTIAL); it is
    never filled in.
    """
    req = [_norm_tok(r) for r in required]
    anc = {_norm_tok(r) for r in (anchors or required)}
    hits = [w for w in words if _norm_tok(w["text"]) in req]
    groups: List[List[Dict[str, Any]]] = []
    for w in hits:
        near = [g for g in groups if min(_gap(w["box"], o["box"]) for o in g) <= max_gap_px]
        merged = [w]
        for g in near:
            merged.extend(g)
            groups.remove(g)
        groups.append(merged)
    out = []
    for g in groups:
        found = [r for r in req if any(_norm_tok(w["text"]) == r for w in g)]
        if not anc.intersection(found):
            continue
        toks = sorted(g, key=lambda w: (round(w["box"][1] / 20), w["box"][0]))
        out.append({"status": OCR_VERIFIED if len(found) == len(req) else OCR_PARTIAL,
                    "box": list(_union(w["box"] for w in g)),
                    "tokens": [{"text": w["text"], "box": w["box"], "conf": w["conf"]} for w in toks],
                    "found": found, "missing": [r for r in req if r not in found],
                    "ocr_text": " ".join(w["text"] for w in toks)})
    out.sort(key=lambda o: (o["box"][1], o["box"][0]))
    return out


def _gap(a: Sequence[float], b: Sequence[float]) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


# ---------------------------------------------------------------------------
# Placement: follow the callout's own leader line
# ---------------------------------------------------------------------------

def _run(blk, x: int, y: int, dx: int, dy: int, cap: int = 40) -> int:
    H, W = blk.shape
    n = 1
    for s in (1, -1):
        cx, cy = x, y
        for _ in range(cap):
            cx += s * dx
            cy += s * dy
            if not (0 <= cx < W and 0 <= cy < H) or not blk[cy, cx]:
                break
            n += 1
    return n


def _is_blob(blk, x: int, y: int, t: int) -> bool:
    """Ink at least ``t`` px thick in all four directions: a bar dot, a heavy bar
    line or an arrowhead — not a thin leader or a thin crossing line."""
    H, W = blk.shape
    if not (0 <= y < H and 0 <= x < W) or not blk[y, x]:
        return False
    return min(_run(blk, x, y, 1, 0), _run(blk, x, y, 0, 1),
               _run(blk, x, y, 1, 1), _run(blk, x, y, 1, -1)) >= t


def _track(blk, start, direction, step=4.0, cone=50, max_steps=500, blob_t=9):
    H, W = blk.shape
    px, py = start
    ang = math.atan2(direction[1], direction[0])
    path = [(float(px), float(py))]
    end = "no_ink_ahead"
    for i in range(max_steps):
        ks = []
        for k in range(-cone, cone + 1, 2):
            a = ang + math.radians(k)
            for r in (step - 1, step, step + 1):
                x = int(round(px + r * math.cos(a)))
                y = int(round(py + r * math.sin(a)))
                if 0 <= x < W and 0 <= y < H and blk[y, x]:
                    ks.append(k)
        if not ks:
            break
        best = min(set(ks), key=abs)                      # ink closest to straight ahead
        cl = [k for k in ks if abs(k - best) <= 10]
        ang += math.radians(sum(cl) / len(cl)) * 0.8
        px += step * math.cos(ang)
        py += step * math.sin(ang)
        path.append((px, py))
        x, y = int(round(px)), int(round(py))
        if i > 2 and any(_is_blob(blk, x + ox, y + oy, blob_t) for ox in (-2, 0, 2) for oy in (-2, 0, 2)):
            end = "thick_ink"
            break
    return path, end


def trace_leader(gray, text_box: Sequence[int], dark: int = 140, gap: int = 35, blob_t: int = 9,
                 min_len: float = 30.0, line_h: Optional[int] = None,
                 first_line: Optional[Sequence[int]] = None) -> Dict[str, Any]:
    """
    Follow the leader that leaves a callout's text block horizontally (drafting
    convention) to the ink it ends on. Seeds are dark pixels just left/right of
    the text block, in its own rows plus one line-height above (an OCR-unread
    first line). Accepted only if the trace is ≥ ``min_len`` px and ends on
    thick ink; otherwise status UNRESOLVED and no tip is returned.

    ``gray`` is a 2-D uint8 numpy array of the page raster.
    """
    blk = gray < dark
    # Seeds come from the FIRST text line only (a leader leaves the first or the
    # only line of a callout), plus one line-height above for an unread line.
    x0, _, x1, _ = (int(v) for v in text_box)
    y0, y1 = (int(first_line[1]), int(first_line[3])) if first_line else (int(text_box[1]), int(text_box[3]))
    lh = max(12, int(line_h or (y1 - y0)))
    cands = []
    for side, xs, dx in (("left", range(max(0, x0 - gap), x0 - 2), -1),
                         ("right", range(x1 + 2, min(blk.shape[1], x1 + gap)), 1)):
        tried = set()
        for y in range(max(0, y0 - lh), y1 + 1, 2):
            for x in xs:
                if not blk[y, x] or (x // 6, y // 6) in tried:
                    continue
                tried.add((x // 6, y // 6))
                path, end = _track(blk, (x, y), (dx, 0), blob_t=blob_t)
                length = sum(math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])
                             for i in range(len(path) - 1))
                cands.append({"side": side, "seed": [x, y], "path": path, "end": end, "length_px": round(length, 1)})
    ok = sorted((c for c in cands if c["end"] == "thick_ink" and c["length_px"] >= min_len),
                key=lambda c: -c["length_px"])
    if not ok:
        return {"status": UNRESOLVED, "tip": None, "path": [], "candidates": len(cands),
                "why": "no leader from the callout text ends on bar ink"}
    best = ok[0]
    # Agreement among the accepted seeds: how many reach (nearly) the same tip.
    tip = best["path"][-1]
    agree = sum(1 for c in ok if math.hypot(c["path"][-1][0] - tip[0], c["path"][-1][1] - tip[1]) <= 12)
    return {"status": APPROXIMATE, "tip": [round(tip[0], 1), round(tip[1], 1)],
            "path": [[round(x, 1), round(y, 1)] for x, y in best["path"][::3]] + [[round(tip[0], 1), round(tip[1], 1)]],
            "side": best["side"], "length_px": best["length_px"], "end": best["end"],
            "accepted_traces": len(ok), "agreeing_traces": agree, "candidates": len(cands)}


# ---------------------------------------------------------------------------
# Barlist rows (read-only) and linking
# ---------------------------------------------------------------------------

# Display columns taken verbatim from PRO's barlist.csv (docs/OUTPUT_CONTRACT.md).
_CSV_VIEW = (("mark", "BarMark"), ("qty", "Quantity"), ("size", "BarSize"), ("shape", "BarShape"),
             ("chart", "BendChartType"), ("length", "Length"), ("location", "Location"),
             ("description", "Description"), ("needs_review", "NeedsReview"),
             ("review_reason", "NeedsReviewReason"), ("row_evidence_text", "EvidenceText"), ("row_bbox", "BBox"))


def load_barlist_csv(path: Path) -> List[Dict[str, Any]]:
    """Rows of an existing PRO ``barlist.csv``, read-only, values as written."""
    import csv
    with open(path, newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def match_row(rows: List[Dict[str, Any]], size: str, shapes: Sequence[str]) -> Dict[str, Any]:
    """Exactly one row with this BarSize and one of these BarShape values, or an
    unresolved link. Never picks between several candidates."""
    want = {x.lower() for x in shapes}
    hits = [i for i, r in enumerate(rows)
            if str(r.get("BarSize") or "").replace(" ", "") == size and str(r.get("BarShape") or "").lower() in want]
    if len(hits) == 1:
        return {"status": "LINKED", "row_index": hits[0]}
    return {"status": UNRESOLVED, "row_index": None,
            "why": f"{len(hits)} rows match BarSize {size} BarShape {sorted(want)}"}


def _row_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """Display copy of the row's own values (no recomputation, no reformatting)."""
    return {k: row.get(col, "") for k, col in _CSV_VIEW}


# ---------------------------------------------------------------------------
# Annotation layer
# ---------------------------------------------------------------------------

@dataclass
class CalloutSpec:
    """One drawing callout to annotate (data, not code: see the prototype spec JSON)."""
    id: str
    family: str
    label: str
    evidence_text: str                 # as recorded by the extraction (model evidence_text)
    ocr_tokens: List[str]
    row_size: str
    row_shapes: List[str]
    anchor_tokens: List[str] = field(default_factory=list)  # occurrence must hold one of these
    model_row_bbox: Optional[List[int]] = None   # xywh as returned by the model
    model_bbox_source: str = ""
    trace: bool = True
    notes: List[str] = field(default_factory=list)


def build_annotations(specs: List[CalloutSpec], rows: List[Dict[str, Any]], words: List[Dict[str, Any]],
                      gray, geom: PageGeom, page: int = 1) -> List[Dict[str, Any]]:
    """One annotation per OCR occurrence of each family's callout (see find_callouts).
    A family whose callout OCR cannot find at all gets one annotation with no
    evidence box and no arrow — still linked to its row, shown as UNRESOLVED."""
    out = []
    for s in specs:
        link = match_row(rows, s.row_size, s.row_shapes)
        row = rows[link["row_index"]] if link["row_index"] is not None else None
        occ = find_callouts(words, s.ocr_tokens, s.anchor_tokens or None)
        model = None
        if s.model_row_bbox:
            x, y, w, h = s.model_row_bbox
            mb = [x, y, x + w, y + h]
            model = {"xywh": s.model_row_bbox, "box_px": mb, "box_pt": geom.box_pt(mb), "source": s.model_bbox_source,
                     "agrees_with_ocr": any(_overlap(mb, o["box"]) > 0.25 for o in occ) if occ else None}
        for n, ev in enumerate(occ or [None], 1):
            evidence: Dict[str, Any] = {"extraction_text": s.evidence_text, "model_row_bbox": model}
            if ev:
                evidence.update({"status": ev["status"], "ocr_text": ev["ocr_text"], "ocr_found": ev["found"],
                                 "ocr_missing": ev["missing"], "box_px": ev["box"],
                                 "box_pt": geom.box_pt(ev["box"]), "ocr_tokens": ev["tokens"]})
                toks = sorted(ev["tokens"], key=lambda t: t["box"][1])
                first = [t["box"] for t in toks if t["box"][1] <= toks[0]["box"][3] - 4]
                heights = sorted(t["box"][3] - t["box"][1] for t in toks)
                tr = trace_leader(gray, ev["box"], line_h=heights[len(heights) // 2], first_line=_union(first)) \
                    if s.trace else {"status": UNRESOLVED, "tip": None, "path": [], "why": "tracing disabled"}
            else:
                evidence.update({"status": MODEL_BBOX_ONLY if model else NO_EVIDENCE, "ocr_missing": s.ocr_tokens})
                tr = {"status": UNRESOLVED, "tip": None, "path": [],
                      "why": "callout text not found by OCR; no verified start for a leader trace"}
            placement: Dict[str, Any] = {"status": tr["status"], "method": TRACER_VERSION,
                                         "meaning": "end of the drawing's own leader line: ONE typical bar of the "
                                                    "family, not every bar position"}
            if tr.get("tip"):
                placement.update({"point_px": tr["tip"], "point_pt": geom.pt(*tr["tip"]),
                                  "path_pt": [geom.pt(x, y) for x, y in tr["path"]],
                                  "side": tr["side"],
                                  "checks": {k: tr[k] for k in ("length_px", "end", "accepted_traces",
                                                                "agreeing_traces", "candidates")}})
            else:
                placement["why"] = tr.get("why")
            out.append({
                "id": f"{s.id}-{n}", "page": page, "family": s.family, "label": s.label,
                "barlist_link": {**link, "row": _row_view(row) if row else None},
                "evidence": evidence, "placement": placement, "notes": list(s.notes),
            })
    return out


def overlay_document(job: str, pdf_path: Path, raster_path: Path, geom: PageGeom, rows_path: Path,
                     rows: List[Dict[str, Any]], annotations: List[Dict[str, Any]], ocr_source: str) -> Dict[str, Any]:
    linked = {a["barlist_link"]["row_index"] for a in annotations if a["barlist_link"]["row_index"] is not None}
    return {
        "schema": SCHEMA,
        "job": job,
        "source_pdf": {"path": str(pdf_path), "sha256": sha256_file(pdf_path), "page": 1,
                       "page_size_pt": [geom.pdf_w, geom.pdf_h], "modified": False},
        "raster": {"path": str(raster_path), "sha256": sha256_file(raster_path),
                   "size_px": [geom.raster_w, geom.raster_h]},
        "barlist": {"path": str(rows_path), "sha256": sha256_file(rows_path), "rows": [_row_view(r) for r in rows],
                    "rows_without_drawing_location": sorted(set(range(len(rows))) - linked)},
        "ocr_source": ocr_source,
        "coordinate_note": "box_pt / point_pt are PDF points with a top-left origin (pdf.js viewport space); "
                           "box_px / point_px are page-raster pixels of the run's frame.",
        "annotations": annotations,
    }
