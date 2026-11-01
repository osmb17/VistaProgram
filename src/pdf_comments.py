"""
PDF reviewer comments (sticky notes / text boxes) → pending-revision review flags.

A comment layered on a drawing ("Please make the Bars 48\" long and NOT 66\"
long" — UCSB pole base, 2020) is not part of the drawn design, and the vision
pass only sees its icon. It is never applied to a bar. A row whose drawn
length is named in a comment keeps its drawn values and is flagged
`pdf_comment_pending`, with the comment text, author and date carried in
ConflictSummary so an estimator can accept it through row review.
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
                out.append({"page_number": pno, "text": text, "author": info.get("title") or "",
                            "date": info.get("modDate") or info.get("creationDate") or ""})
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
