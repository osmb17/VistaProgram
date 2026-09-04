"""
Deterministic sheet identity from the PDF text layer.

A bid set is 78-200+ sheets. Listing them as "Page 1 … Page 200" is scalable
but not scannable: you cannot tell the foundation plan from a detail sheet
without opening it. Drawings already carry their identity in the title block,
in selectable text, so we read it — no model, no API call, no extra render.

WHAT THIS IS NOT
----------------
It is a heuristic over text positions, not an understanding of the drawing. It
therefore has to be much more willing to say "I don't know" than to be clever:
a wrong sheet number sends a detailer to the wrong sheet, while "Page 47" is
merely unhelpful. Every rule below is a rejection rule first.

The single most important rejection: a detail callout like "3/S-501" is a
REFERENCE to another sheet, not this sheet's own number. A set is full of them,
they cluster in the drawing area, and mistaking one would mislabel the sheet
with a number that genuinely exists elsewhere in the set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# A sheet number is discipline letters + digits: S-501, C101, G-001, A-101,
# M-101, SD-1, S1.1, S-501A. The discipline letters are deliberately NOT an
# allow-list — sets use local conventions (SS, XS, FP, T) and inventing a
# closed list would silently drop them.
_SHEET_NUM = re.compile(r"^([A-Z]{1,3})[-.\s]?(\d{1,4}(?:\.\d{1,2})?)([A-Z])?$")

# Things shaped like a sheet number that are not one.
_DATE = re.compile(r"^\d{1,4}[-/]\d{1,2}([-/]\d{1,4})?$")
_FEET_INCHES = re.compile(r"['\"]|\bO\.?C\.?\b|@")
_PURE_NUMBER = re.compile(r"^[\d.,]+$")
# "1 OF 78", "SHEET 3 OF 12" — a position in the set, not an identity.
_X_OF_Y = re.compile(r"\b\d+\s+OF\s+\d+\b", re.I)

# Words that are labels around the identity, never the identity itself.
_LABEL_WORDS = {
    "SHEET", "SHT", "NO", "NO.", "NUMBER", "DWG", "DRAWING", "OF", "PAGE",
    "SCALE", "DATE", "PROJECT", "JOB", "REV", "REVISION", "BY", "CHK", "CHKD",
    "DRAWN", "DESIGNED", "APPROVED", "CHECKED", "FILE", "TITLE",
}

# A title is words, not a dimension string or a note. Kept deliberately tight.
_TITLE_OK = re.compile(r"^[A-Z0-9][A-Z0-9 &/().,'\-]{2,44}$")
_TITLE_REJECT = re.compile(
    r"\b(SCALE|DATE|DRAWN|CHECKED|APPROVED|REV(ISION)?|PROJECT|JOB\s*NO|"
    r"CONTRACT|SEAL|STAMP|NORTH|N\.T\.S|NTS|TYP|CONTINUED|COPYRIGHT)\b", re.I)
# A drawing note ("SEE NOTE 3", "NOTE 12") is not a title — but "GENERAL NOTES"
# and "STRUCTURAL NOTES" are among the most common sheet titles there are, so
# the word NOTE alone must not disqualify a line.
_TITLE_NOTE_REF = re.compile(r"\bSEE\b|\bNOTE[S]?\s*#?\s*\d", re.I)


@dataclass
class SheetIdentity:
    """What we could deterministically read for one page."""
    page: int
    sheet_number: Optional[str] = None
    sheet_title: Optional[str] = None
    # Always 'pdf_text' today. Never 'ai_*' — nothing here is model output.
    source: str = "pdf_text"
    # 'high' | 'medium' | 'low' | 'none'. A coarse status on purpose: a decimal
    # score would imply a precision these heuristics do not have.
    confidence: str = "none"
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page": self.page,
            "sheet_number": self.sheet_number,
            "sheet_title": self.sheet_title,
            "source": self.source if self.sheet_number else None,
            "confidence": self.confidence,
            "reason": self.reason,
        }


@dataclass
class _Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    words: List[str] = field(default_factory=list)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)


def _group_lines(words: Sequence[Dict[str, Any]], tol: float = 3.0) -> List[_Line]:
    """
    Group word boxes into visual lines.

    PyMuPDF returns words in reading order with point-space bboxes; words on the
    same baseline within `tol` points belong to one line. Working in lines is
    what lets us reject "3/S-501" (one line, has a slash prefix) and read a
    two-word title as a unit.
    """
    items = []
    for w in words:
        text = str(w.get("text") or "").strip()
        box = w.get("bbox") or []
        if not text or len(box) < 4:
            continue
        try:
            x0, y0, x1, y1 = (float(v) for v in box[:4])
        except (TypeError, ValueError):
            continue
        items.append((y0, x0, x1, y1, text))
    items.sort(key=lambda t: (round(t[0] / tol), t[1]))

    lines: List[_Line] = []
    for y0, x0, x1, y1, text in items:
        if lines and abs(lines[-1].y0 - y0) <= tol:
            ln = lines[-1]
            ln.text += " " + text
            ln.words.append(text)
            ln.x0, ln.x1 = min(ln.x0, x0), max(ln.x1, x1)
            ln.y0, ln.y1 = min(ln.y0, y0), max(ln.y1, y1)
        else:
            lines.append(_Line(text=text, x0=x0, y0=y0, x1=x1, y1=y1, words=[text]))
    return lines


def normalize_sheet_number(token: str) -> Optional[str]:
    """
    Canonical sheet number for a single token, or None if it is not one.

    Normalises separators so "S501", "S 501" and "S-501" agree, because the
    same sheet is written all three ways across a set.
    """
    t = token.strip().upper().rstrip(".,;:")
    if not t or len(t) > 10:
        return None
    if t in _LABEL_WORDS or _DATE.match(t) or _PURE_NUMBER.match(t):
        return None
    if _FEET_INCHES.search(t):
        return None
    m = _SHEET_NUM.match(t)
    if not m:
        return None
    disc, num, suffix = m.group(1), m.group(2), m.group(3) or ""
    # "OF 78" / "NO 12" parse as letters+digits but are label+value, not an
    # identity. Reachable when a PDF emits the pair as one token.
    if disc in _LABEL_WORDS:
        return None
    # A bare year-like or page-like number with one letter is too weak on its
    # own; require either a separator in the source or >=2 digits.
    if len(num.split(".")[0]) < 2 and "-" not in t and "." not in t:
        return None
    return f"{disc}-{num}{suffix}"


def _candidates_from_line(line: _Line) -> List[str]:
    """
    Sheet-number tokens in a line, with reference callouts removed.

    "3/S-501" and "1/S5" are pointers to another sheet. They are stripped
    wholesale rather than split, because taking the S-501 half is exactly the
    mistake that would mislabel the page.
    """
    text = line.text.upper()
    if _X_OF_Y.search(text):
        return []
    out: List[str] = []
    for raw in re.split(r"[\s,;|]+", text):
        if not raw:
            continue
        if "/" in raw:
            continue                      # detail callout: 3/S-501, 1/S5
        num = normalize_sheet_number(raw)
        if num:
            out.append(num)
    return out


def _score(line: _Line, page_w: float, page_h: float, occurrences: int) -> float:
    """
    How much this line looks like the page's own title-block sheet number.

    Position is a ranking signal, not a rule — title blocks are usually along
    the right edge or bottom-right, but plenty of sets put them elsewhere, so a
    candidate outside that region can still win if nothing better exists.
    """
    if page_w <= 0 or page_h <= 0:
        return 0.0
    cx = (line.x0 + line.x1) / 2 / page_w
    cy = (line.y0 + line.y1) / 2 / page_h        # 0 = top, 1 = bottom
    score = 0.0
    if cx > 0.62:
        score += 2.0                              # right side
    if cy > 0.72:
        score += 2.0                              # bottom
    if cx > 0.62 and cy > 0.72:
        score += 2.5                              # bottom-right corner
    if cy < 0.12 and cx > 0.7:
        score += 1.0                              # some sets label top-right
    # Title-block sheet numbers are set large; height is our only font proxy.
    score += min(line.height / 6.0, 2.0)
    # A number repeated all over the sheet is usually a callout family, not the
    # page's identity.
    if occurrences > 4:
        score -= 1.5
    return score


def _find_title(lines: Sequence[_Line], anchor: _Line,
                page_w: float, page_h: float) -> Optional[str]:
    """
    A sheet title near the sheet number, or None.

    Conservative by design: only lines in the same title-block neighbourhood,
    that read like a name rather than a note. When in doubt we return None and
    the sidebar shows the sheet number alone.
    """
    if page_w <= 0 or page_h <= 0:
        return None
    band_x = anchor.x0 - 0.30 * page_w
    best: Optional[Tuple[float, str]] = None
    for ln in lines:
        if ln is anchor:
            continue
        # Same title-block column, and vertically close to the number.
        if ln.x1 < band_x:
            continue
        dy = abs(((ln.y0 + ln.y1) / 2) - ((anchor.y0 + anchor.y1) / 2))
        if dy > 0.18 * page_h:
            continue
        text = " ".join(ln.text.split()).upper().strip(" .-")
        if len(text) < 3 or not _TITLE_OK.match(text) or _TITLE_REJECT.search(text):
            continue
        if _TITLE_NOTE_REF.search(text):
            continue
        if _X_OF_Y.search(text) or _DATE.search(text):
            continue
        words = [w for w in text.split() if w]
        # A title is words. Reject label rows and anything mostly numeric.
        if all(w.strip(".") in _LABEL_WORDS for w in words):
            continue
        letters = sum(c.isalpha() for c in text)
        if letters < max(3, len(text) * 0.6):
            continue
        if normalize_sheet_number(text):
            continue                       # that's another sheet number
        # Prefer the closest plausible line to the number.
        if best is None or dy < best[0]:
            best = (dy, text)
    return best[1] if best else None


def identify_sheet(
    page: int,
    words: Sequence[Dict[str, Any]],
    page_width_pt: float,
    page_height_pt: float,
) -> SheetIdentity:
    """
    Read one page's identity from its text layer.

    Returns confidence 'none' with no sheet number for an image-only page —
    there is no text to read and this deliberately adds no OCR pass.
    """
    ident = SheetIdentity(page=page)
    if not words:
        ident.reason = "no text layer"
        return ident

    lines = _group_lines(words)
    if not lines:
        ident.reason = "no text layer"
        return ident

    counts: Dict[str, int] = {}
    per_line: List[Tuple[_Line, str]] = []
    for ln in lines:
        for num in _candidates_from_line(ln):
            counts[num] = counts.get(num, 0) + 1
            per_line.append((ln, num))

    if not per_line:
        ident.reason = "no sheet-number candidate"
        return ident

    best_line, best_num, best_score = None, None, -1e9
    for ln, num in per_line:
        sc = _score(ln, page_width_pt, page_height_pt, counts.get(num, 1))
        if sc > best_score:
            best_line, best_num, best_score = ln, num, sc

    if best_line is None or best_num is None:
        ident.reason = "no sheet-number candidate"
        return ident

    ident.sheet_number = best_num
    # Banding rather than a decimal: these are heuristics, and a number like
    # 0.83 would imply a calibration nobody performed.
    if best_score >= 5.0:
        ident.confidence = "high"
    elif best_score >= 2.5:
        ident.confidence = "medium"
    else:
        ident.confidence = "low"
    ident.reason = f"title-block score {best_score:.1f}"

    # Only offer a title when the number itself is reasonably placed; a title
    # attached to a weak number compounds the guess.
    if ident.confidence in ("high", "medium"):
        ident.sheet_title = _find_title(lines, best_line, page_width_pt, page_height_pt)
    return ident


def identify_sheets(artifacts: Sequence[Any]) -> List[Dict[str, Any]]:
    """
    Identity for every rendered page, in page order.

    One linear pass over text already extracted during render — no page is
    re-rendered and the PDF is not reopened.
    """
    out: List[Dict[str, Any]] = []
    for art in artifacts:
        try:
            ident = identify_sheet(
                page=int(getattr(art, "page_number", 0) or 0),
                words=getattr(art, "words", None) or [],
                page_width_pt=float(getattr(art, "page_width_pt", 0.0) or 0.0),
                page_height_pt=float(getattr(art, "page_height_pt", 0.0) or 0.0),
            )
        except Exception:  # noqa: BLE001 - identity is optional, never fatal
            ident = SheetIdentity(page=int(getattr(art, "page_number", 0) or 0),
                                  reason="identification failed")
        out.append(ident.to_dict())
    return out
