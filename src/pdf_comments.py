"""
PDF reviewer comments (sticky notes / text boxes) → pending-revision review flags.

A comment layered on a drawing ("Please make the Bars 48\" long and NOT 66\"
long" — UCSB pole base, 2020) is not part of the drawn design, and the vision
pass only sees its icon. It is never applied to a bar. A row whose drawn
length is named in a comment keeps its drawn values and is flagged
`pdf_comment_pending`, with the comment text, author and date carried in
ConflictSummary so an estimator can accept it through row review.

Cages (2026-11-09): a cage's rows carry the ENGINE's length (depth less clearances), not
the printed "66\" LONG", so the row flag above never met them, and a refused cage has no
rows at all. The page-level cage pass therefore hands the page's comments to every cage
read as ``cage_params["_markup_notes"]`` (MARKUP authority). ``markup_bar_length`` names a
comment that explicitly replaces the printed vertical length ("48\" ... NOT 66\""); the
cage contract shows it beside the printed and computed lengths and withholds the cut. The
comment is still never applied.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

REASON_TOKEN = "pdf_comment_pending"
_COMMENT_TYPES = {"Text", "FreeText"}
# 66" LONG / 5'-6" / 5'-6" LONG — lengths a comment can name.
_INCH_LEN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:\"|''|in\.?|inch(?:es)?)\s*(?:long|lg|length)", re.I)
_FT_IN = re.compile(r"(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)\s*\"")


def read_pdf_comments(pdf_path: Path) -> List[Dict[str, Any]]:
    """Text-bearing reviewer annotations, per page (1-based). Never raises."""
    try:
        import fitz
        doc = fitz.open(str(pdf_path))
    except Exception as exc:  # unreadable PDF: no comments, not a failed run
        logger.warning("pdf comments: could not open %s (%s)", pdf_path, exc)
        return []
    out: List[Dict[str, Any]] = []
    for pno in range(1, doc.page_count + 1):
        page = doc[pno - 1]
        for annot in page.annots() or []:
            if annot.type[1] not in _COMMENT_TYPES:
                continue
            info = annot.info or {}
            text = " ".join(str(info.get("content") or "").split())
            if text:
                r = annot.rect * page.rotation_matrix   # displayed (rotated) page frame
                out.append({"page_number": pno, "text": text, "author": info.get("title") or "",
                            "date": info.get("modDate") or info.get("creationDate") or "",
                            "rect_page_pt": [round(v, 1) for v in (r.x0, r.y0, r.x1, r.y1)]})
    return out


def comment_lengths_in(text: str) -> List[float]:
    """Every bar length (inches) the comment names, e.g. [48.0, 66.0]."""
    vals = [float(m.group(1)) for m in _INCH_LEN.finditer(text)]
    vals += [int(m.group(1)) * 12 + float(m.group(2)) for m in _FT_IN.finditer(text)]
    return vals


def flag_rows_named_by_comments(bars: List[Any], comments: List[Dict[str, Any]]) -> int:
    """Flag bars whose drawn length a same-page comment names. Values are untouched."""
    from .rebar_calculator import parse_dimension
    flagged = 0
    for c in comments:
        lengths = comment_lengths_in(c["text"])
        if not lengths:
            continue
        for bar in bars:
            if getattr(bar, "page_number", None) != c["page_number"]:
                continue
            raw = getattr(bar, "length", None) or getattr(bar, "cut_length_final", None)
            row_in = parse_dimension(str(raw)) if raw else 0
            if not row_in or not any(abs(row_in - v) < 0.01 for v in lengths):
                continue
            note = f"PDF comment ({c['author']}, {c['date'][2:10]}) not applied: \"{c['text']}\""
            tokens = (bar.needs_review_reason or "").split()
            if REASON_TOKEN not in tokens:
                bar.needs_review_reason = " ".join(tokens + [REASON_TOKEN])
            bar.needs_review = True
            bar.conflict_summary = "; ".join(s for s in (bar.conflict_summary, note) if s)
            bar.conflict_count = (bar.conflict_count or 0) + 1
            flagged += 1
    return flagged


def describe(comment: Dict[str, Any]) -> str:
    """'PDF comment by zavalac (2022-08-16): "…"'."""
    who = comment.get("author") or "unknown author"
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", str(comment.get("date") or ""))
    when = f" ({m.group(1)}-{m.group(2)}-{m.group(3)})" if m else ""
    return f"PDF comment by {who}{when}: \"{comment.get('text')}\""


# A length the comment rejects: "NOT 66\" long", "instead of 66\"", "in lieu of 5'-6\"", "(was 66\")".
_REJECTS = re.compile(r"\b(?:not|instead\s+of|in\s+lieu\s+of|rather\s+than|was|from)\s+"
                      r"((?:\d+\s*'\s*-?\s*)?\d+(?:\.\d+)?\s*(?:\"|''|in\b\.?))", re.I)
_ANY_LEN = re.compile(r"((?:\d+\s*'\s*-?\s*)?\d+(?:\.\d+)?\s*(?:\"|''|in\b\.?))", re.I)


def _inches(text: str) -> float:
    m = _FT_IN.search(text)
    if m:
        return int(m.group(1)) * 12 + float(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else 0.0


def markup_bar_length(comments: List[Dict[str, Any]], printed_in: float) -> Dict[str, Any]:
    """The comment that replaces the printed bar length, with ``value_in``; {} when none.

    Only a comment that rejects the printed length explicitly ("NOT 66\"", "instead of
    66\"") and names exactly one other length qualifies. Two such comments naming
    different lengths: {} (a detailer decides). Never applied to a bar."""
    found: Dict[float, Dict[str, Any]] = {}
    for c in comments or []:
        text = str(c.get("text") or "")
        rejected = [m for m in _REJECTS.finditer(text) if abs(_inches(m.group(1)) - printed_in) <= 0.5]
        if not rejected:
            continue
        spans = [m.span(1) for m in _REJECTS.finditer(text)]
        others = {_inches(m.group(1)) for m in _ANY_LEN.finditer(text)
                  if not any(a <= m.start(1) < b for a, b in spans)}
        others = {v for v in others if v and abs(v - printed_in) > 0.5}
        if len(others) == 1:
            v = round(others.pop(), 2)
            found.setdefault(v, {**c, "value_in": v, "replaces_in": printed_in})
    return next(iter(found.values())) if len(found) == 1 else {}
