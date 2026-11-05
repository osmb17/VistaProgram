"""
Drawing evidence for one barlist row, classified for the PRO review view.

The review UI highlights a row's evidence on the rendered sheet and, the other
way round, finds the barlist row(s) behind a spot the estimator clicks. This
module is the single place that decides how much the UI may claim about that
link. It reads only what the pipeline already wrote (``PageNumber``, ``BBox``,
``EvidenceText``, ``SourceEvidenceJson``, ``NeedsReviewReason``) and never
invents a coordinate.

Evidence status (independent of the human review status):

* ``confirmed``   - at least one valid drawing box on a known page, and the
                    pipeline did not flag the link as ambiguous or mislocated.
                    The UI may draw an exact highlight.
* ``approximate`` - drawing text and/or a page is known, but no trustworthy
                    box: no bbox was produced, the link is ambiguous, or the
                    box was dropped for a page mismatch. The UI may point to
                    the page but must not draw an exact highlight. Boxes of an
                    ambiguous row are returned as ``exact=False`` candidates.
* ``missing``     - nothing drawing-read supports the row (engine row with no
                    defensible link, or only synthesized placeholder text).

The original drawing is never altered: everything here is an overlay
description in page-pixel coordinates (``x, y, w, h`` on ``pages/page_NNN.png``).
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

CONFIRMED = "confirmed"
APPROXIMATE = "approximate"
MISSING = "missing"
EVIDENCE_STATUSES = (CONFIRMED, APPROXIMATE, MISSING)

# NeedsReviewReason tokens (src/engine_evidence.py) that say a box or text may
# not be the row's own evidence. Matched as substrings so "coordinate frame
# unresolved: ..." free-text reasons are caught too.
_AMBIGUOUS_TOKENS = ("engine_row_evidence_ambiguous",)
_UNAVAILABLE_TOKENS = ("engine_row_evidence_unavailable",)
_MISLOCATED_TOKENS = (
    "engine_row_evidence_page_mismatch",
    "engine_row_evidence_location_unavailable",
    "coordinate frame unresolved",
)


def _cell(row: Dict[str, Any], key: str) -> str:
    v = row.get(key)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v).strip()


def _page(raw: Any) -> Optional[int]:
    try:
        p = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None
    return p if p >= 1 else None


def parse_bbox(raw: Any) -> Optional[List[float]]:
    """``[x, y, w, h]`` from "x,y,w,h" or a 4-sequence; None unless finite,
    non-negative origin and positive size. Never repairs a bad box."""
    if raw is None:
        return None
    if isinstance(raw, str):
        parts: Sequence[Any] = [p for p in re.split(r"[,\s]+", raw.strip().strip("[]()")) if p]
    elif isinstance(raw, (list, tuple)):
        parts = raw
    else:
        return None
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (float(p) for p in parts)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)) or x < 0 or y < 0 or w <= 0 or h <= 0:
        return None
    return [x, y, w, h]


def _is_placeholder_text(row: Dict[str, Any], text: str) -> bool:
    """bar_takeoff falls back to ``f"{qty} {bar_size} {location}"`` when the
    model gave no evidence text. That string is generated, not read."""
    synth = " ".join(_cell(row, k) for k in ("Quantity", "BarSize", "Location")).strip()
    return bool(text) and " ".join(text.split()) == " ".join(synth.split())


def _source_entries(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = _cell(row, "SourceEvidenceJson")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _has(reasons: str, tokens: Iterable[str]) -> bool:
    return any(t in reasons for t in tokens)


def row_evidence(row: Dict[str, Any]) -> Dict[str, Any]:
    """Classify one barlist row's drawing evidence.

    Returns ``{"status", "reason", "page", "text", "locations"}``. Each
    location is ``{"page", "bbox", "exact", "source", "text"}``; ``exact`` is
    True only for boxes the UI may highlight as the row's own evidence.
    Locations are de-duplicated and may span several pages/sheets.
    """
    page = _page(row.get("PageNumber"))
    reasons = _cell(row, "NeedsReviewReason")
    text = _cell(row, "EvidenceText")
    if _is_placeholder_text(row, text):
        text = ""

    ambiguous = _has(reasons, _AMBIGUOUS_TOKENS)
    mislocated = _has(reasons, _MISLOCATED_TOKENS)
    unavailable = _has(reasons, _UNAVAILABLE_TOKENS)

    locations: List[Dict[str, Any]] = []
    seen: set = set()

    def add(pg: Optional[int], bbox: Optional[List[float]], source: str, txt: str) -> None:
        if pg is None or bbox is None:
            return
        key = (pg, tuple(round(v, 1) for v in bbox))
        if key in seen:
            return
        seen.add(key)
        locations.append({"page": pg, "bbox": bbox, "exact": not (ambiguous or mislocated),
                          "source": source, "text": txt})

    add(page, parse_bbox(row.get("BBox")), "row_bbox", text)
    for e in _source_entries(row):
        # Entries are written in the row's page frame (region_splitter) unless
        # they state their own page.
        pg = _page(e.get("page") or e.get("page_number")) or page
        add(pg, parse_bbox(e.get("bbox_xywh") or e.get("bbox")),
            str(e.get("source_kind") or "source_evidence"), str(e.get("text") or "").strip())
        if not text and e.get("chosen") and str(e.get("text") or "").strip():
            text = str(e.get("text")).strip()

    exact = [loc for loc in locations if loc["exact"]]
    if unavailable and not locations:
        status, why = MISSING, "pipeline found no defensible drawing link"
    elif exact:
        status, why = CONFIRMED, "drawing box recorded for this row"
    elif locations:
        status = APPROXIMATE
        why = ("several drawing locations could govern this row" if ambiguous
               else "drawing box could not be placed reliably on this page")
    elif text and page is not None:
        status, why = APPROXIMATE, "drawing text known; no box was recorded (page only)"
    elif text:
        status, why = APPROXIMATE, "drawing text known; page unknown"
    else:
        status, why = MISSING, "no drawing evidence recorded for this row"
    return {"status": status, "reason": why, "page": page, "text": text,
            "locations": locations}


def _contains(bbox: Sequence[float], x: float, y: float, pad: float) -> bool:
    bx, by, bw, bh = bbox
    return bx - pad <= x <= bx + bw + pad and by - pad <= y <= by + bh + pad


def rows_at_point(rows: Sequence[Dict[str, Any]], page: int, x: float, y: float,
                  pad: float = 0.0) -> Dict[str, Any]:
    """Reverse link: which rows have evidence at ``(x, y)`` on ``page``.

    ``rows`` are barlist rows in order (index = row_idx). ``hits`` are rows
    whose exact box contains the point, smallest box first (the most specific
    callout wins the tie visually, but all are returned). ``candidates`` are
    rows with a non-exact box there. ``page_only`` lists rows on that page
    whose evidence has no box at all, so the UI can say "these may also be
    here" rather than pretending to know.
    """
    hits: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    page_only: List[int] = []
    for idx, row in enumerate(rows):
        ev = row_evidence(row)
        on_page = [loc for loc in ev["locations"] if loc["page"] == page]
        inside = [loc for loc in on_page if _contains(loc["bbox"], x, y, pad)]
        exact = [loc for loc in inside if loc["exact"]]
        if exact:
            area = min(loc["bbox"][2] * loc["bbox"][3] for loc in exact)
            hits.append({"row_idx": idx, "evidence_status": ev["status"], "area": area})
        elif inside:
            candidates.append({"row_idx": idx, "evidence_status": ev["status"]})
        elif not ev["locations"] and ev["page"] == page and ev["status"] != MISSING:
            page_only.append(idx)
    hits.sort(key=lambda h: (h["area"], h["row_idx"]))
    return {"page": page, "x": x, "y": y, "hits": hits,
            "candidates": candidates, "page_only": page_only}


def evidence_summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts per evidence status plus the pages that carry evidence."""
    counts = {s: 0 for s in EVIDENCE_STATUSES}
    pages: set = set()
    for row in rows:
        ev = row_evidence(row)
        counts[ev["status"]] += 1
        pages.update(loc["page"] for loc in ev["locations"])
        if ev["page"] is not None and ev["status"] != MISSING:
            pages.add(ev["page"])
    return {"counts": counts, "pages": sorted(pages)}
