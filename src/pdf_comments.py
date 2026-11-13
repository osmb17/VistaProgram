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

Binding a length dispute to a bar (2026-11-12, ``bind_length_disputes``). Both joins above
need the READ to carry the printed length the comment rejects: the generic one compares the
row's parsed length, the cage one the length on the cage's own vertical callout. A read that
omits the length, files it on another view, or misreads it (66" read as 6'-6") left the
comment tied to nothing, and a cage vertical could leave cut-ready beside it. A comment that
rejects a bar length is now tied to a row by evidence, strongest first, or reported as tied
to nothing:

  1. the row's own quoted callout prints the rejected length          -> withheld
  2. a straight row on the same page with the same bar size and the same stated quantity
     as a row from (1) or a row whose length is the rejected one, and whose own callout
     prints no bar length (the same bars read from another view)      -> withheld
  3. nothing was tied by (1) or (2), and the page has a detected cage whose longitudinal
     straight bars (circular verticals, rectangular longs) the comment could mean
                                                                      -> those rows withheld as
     CANDIDATES (``pdf_comment_candidate``): the reason says the target is not established.
     A bar is ruled out, never ruled in by nearness: a tie / ring / spiral / brace, a bar
     whose own callout prints a length, a bar of another size when the comment names one,
     and every bar when the comment is about ties, hoops, stirrups, rings or spirals.
     Several cages that pass are all candidates; generic rows never are.
  4. no row tied and no candidate                                     -> every row on the page
     is flagged ``pdf_comment_unassociated`` for a person; nothing is withheld on that basis

Neither the printed nor the commented length is applied or preferred anywhere.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

REASON_TOKEN = "pdf_comment_pending"
CANDIDATE_TOKEN = "pdf_comment_candidate"           # restriction: a plausible target, not an established one
UNASSOCIATED_TOKEN = "pdf_comment_unassociated"     # review flag only: never a restriction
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


# ── Tying a length dispute to a bar by evidence (module docstring, 2026-11-12) ─────────────

# The comment must be about reinforcement or a bar length; "use 2\" conduit NOT 1\"" is not.
_BAR_WORD = re.compile(r"\b(?:re-?bars?|bars?|verts?|verticals?|dowels?|ties?|stirrups?|hoops?|reinforc\w*|long|lg|length)\b"
                       r"|#\s*\d|\bNO\.?\s*\d", re.I)
# A bar length a callout prints: 66" LONG, 5'-6" LG.
_PRINTED_LONG = re.compile(r"((?:\d+\s*'\s*-?\s*)?\d+(?:\.\d+)?\s*(?:\"|''|in\b\.?))\s*(?:LONG|LG\.?)\b", re.I)
_TOL_IN = 0.5


# Longitudinal straight families of a detected cage (src/cage_engine._VERTS, src/rect_cage_engine._LONGS).
_CAGE_LONGITUDINAL_RULES = ("rule_cage_verticals", "rule_rect_cage_longs")
_TRANSVERSE_WORD = re.compile(r"\b(?:ties?|stirrups?|hoops?|rings?|spirals?)\b", re.I)
_SIZE_IN_TEXT = re.compile(r"(?:#\s*|\bNO\.?\s*)(\d{1,2})\b", re.I)


def _is_candidate(bar: Any, comment: Dict[str, Any]) -> bool:
    """Could an untied length dispute mean this row? Only a detected cage's longitudinal
    straight bar, and only when nothing rules it out (module docstring, tier 3)."""
    payload = _get(bar, "classic_engine_row")
    if not isinstance(payload, dict):
        return False
    if str((payload.get("row") or {}).get("source_rule") or "") not in _CAGE_LONGITUDINAL_RULES:
        return False
    if not _is_straight(bar) or _printed_lengths(bar):
        return False
    pv = ((payload.get("provenance") or {}).get("vert_length_in") or {})
    if pv.get("printed_in") not in (None, ""):
        return False                # its own callout prints a length the comment does not reject
    text = str(comment.get("text") or "")
    if _TRANSVERSE_WORD.search(text):
        return False
    sizes = set(_SIZE_IN_TEXT.findall(text))
    m = re.search(r"(\d{1,2})", str(_get(bar, "bar_size") or ""))
    return not sizes or bool(m and m.group(1) in sizes)


def length_disputes(comments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Comments that reject a bar length: each with ``rejected_in`` and ``proposed_in`` (may be
    empty: "NOT 66\" long" alone still disputes the printed value)."""
    out = []
    for c in comments or []:
        text = str(c.get("text") or "")
        if not _BAR_WORD.search(text):
            continue
        hits = list(_REJECTS.finditer(text))
        rejected = sorted({_inches(m.group(1)) for m in hits} - {0.0})
        if not rejected:
            continue
        spans = [m.span(1) for m in hits]
        proposed = sorted({_inches(m.group(1)) for m in _ANY_LEN.finditer(text)
                           if not any(a <= m.start(1) < b for a, b in spans)} - set(rejected) - {0.0})
        out.append({**c, "rejected_in": rejected, "proposed_in": proposed})
    return out


def _get(bar: Any, key: str) -> Any:
    return bar.get(key) if isinstance(bar, dict) else getattr(bar, key, None)


def _set(bar: Any, key: str, value: Any) -> None:
    if isinstance(bar, dict):
        bar[key] = value
    else:
        setattr(bar, key, value)


def _quoted_texts(bar: Any) -> List[str]:
    """What the row quotes from the drawing: its evidence text and every source callout."""
    import json
    texts = [str(_get(bar, "evidence_text") or "")]
    raw = _get(bar, "source_evidence_json")
    try:
        items = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or [])
    except ValueError:
        items = []
    texts += [str(i.get("text") or "") for i in items if isinstance(i, dict)]
    return [t for t in texts if t.strip()]


def _printed_lengths(bar: Any) -> List[float]:
    return [v for t in _quoted_texts(bar) for v in (_inches(m.group(1)) for m in _PRINTED_LONG.finditer(t)) if v]


def _row_length_in(bar: Any) -> float:
    """The row's own DRAWN length. A cage row's Length is the engine's computed cut, not a
    printed value, so it is never read as one."""
    if isinstance(_get(bar, "classic_engine_row"), dict):
        return 0.0
    from .rebar_calculator import parse_dimension
    raw = _get(bar, "length")
    try:
        return float(parse_dimension(str(raw)) or 0) if raw else 0.0
    except (TypeError, ValueError):
        return 0.0


def _size_qty(bar: Any) -> tuple:
    m = re.search(r"(\d{1,2})", str(_get(bar, "bar_size") or ""))
    q = re.fullmatch(r"\s*(\d+)\s*", str(_get(bar, "quantity") or ""))
    return (m.group(1), q.group(1)) if m and q else ()


def _is_straight(bar: Any) -> bool:
    payload = _get(bar, "classic_engine_row")
    if isinstance(payload, dict):
        return str((payload.get("row") or {}).get("shape") or "").strip().lower() in ("str", "straight")
    return str(_get(bar, "bar_shape") or "").strip().lower() in ("", "str", "straight")


def _add_reason(bar: Any, token: str, note: str) -> None:
    reason = str(_get(bar, "needs_review_reason") or "")
    if token not in reason.replace("|", " ").replace(":", " ").split():
        # cage rows join clauses with " | " and may end without one; a bare token still parses
        reason = f"{reason} | {token}" if " | " in reason else " ".join(x for x in (reason, token) if x)
        _set(bar, "needs_review_reason", reason)
    _set(bar, "needs_review", True)
    summary = str(_get(bar, "conflict_summary") or "")
    if note not in summary:
        _set(bar, "conflict_summary", "; ".join(x for x in (summary, note) if x))
        _set(bar, "conflict_count", int(_get(bar, "conflict_count") or 0) + 1)
    payload = _get(bar, "classic_engine_row")
    if isinstance(payload, dict):
        payload["needs_review"] = True


def _names_comment(bar: Any, comment: Dict[str, Any]) -> bool:
    text = str(comment.get("text") or "")
    return bool(text) and text in f"{_get(bar, 'needs_review_reason') or ''} {_get(bar, 'conflict_summary') or ''}"


def bind_length_disputes(bars: List[Any], comments: List[Dict[str, Any]]) -> Dict[str, int]:
    """Tie each length-disputing comment to rows by evidence (module docstring); run after
    ``flag_rows_named_by_comments`` and before the fabrication gate. Returns counts.

    Values are never changed. ``pdf_comment_pending`` (a restriction: the gate withholds the
    cut) is added only on quoted-callout or same-bars evidence. A comment tied to nothing
    withholds, as ``pdf_comment_candidate``, only a detected cage's longitudinal straight bars
    that nothing rules out; with no such bar it adds the review-only
    ``pdf_comment_unassociated`` to the page's rows."""
    counts = {"quoted": 0, "same_bars": 0, "candidates": 0, "unassociated_comments": 0, "unassociated_rows": 0}
    for c in length_disputes(comments):
        page = [b for b in bars if _get(b, "page_number") == c.get("page_number")]
        if not page:
            continue
        rejected = c["rejected_in"]

        def is_rejected(v: float) -> bool:
            return any(abs(v - r) <= _TOL_IN for r in rejected)

        said = ", ".join(f'{r:g}"' for r in rejected)
        anchors = []
        for b in page:
            quoted = any(is_rejected(v) for v in _printed_lengths(b))
            if quoted and not _names_comment(b, c):
                _add_reason(b, REASON_TOKEN, f"{describe(c)} not applied: this row's callout prints the {said} "
                                             f"the comment rejects; which length governs is not established")
                counts["quoted"] += 1
            if quoted or is_rejected(_row_length_in(b)):
                anchors.append(b)
        keys = {_size_qty(a): a for a in anchors if _size_qty(a)}
        for b in page:
            a = keys.get(_size_qty(b))
            if a is None or b is a or any(b is x for x in anchors) or _names_comment(b, c):
                continue
            if not _is_straight(b) or _printed_lengths(b) or _row_length_in(b):
                continue            # a tie, or a bar with its own printed length: not the disputed bar
            where = _get(a, "structure_ref") or _get(a, "structure_label") or "another read on this page"
            _add_reason(b, REASON_TOKEN,
                        f"{describe(c)} not applied: the same bars ({_get(b, 'bar_size')} x {_get(b, 'quantity')}) are "
                        f"called out with the rejected {said} under \"{where}\" (\"{_quoted_texts(a)[0] if _quoted_texts(a) else ''}\"); "
                        f"this row's own callout prints no length; which length governs is not established")
            counts["same_bars"] += 1
        if any(_names_comment(b, c) for b in page):
            continue
        candidates = [b for b in page if _is_candidate(b, c)]
        if candidates:
            cages = sorted({str(_get(b, "structure_ref") or _get(b, "structure_label") or "") for b in candidates})
            for b in candidates:
                _add_reason(b, CANDIDATE_TOKEN,
                            f"{describe(c)} not applied: it disputes a bar length ({said}) and no bar on this page was "
                            f"read with that length. This cage's longitudinal bars are a possible target"
                            + (f" (so are those of {len(cages)} cages on the page: {', '.join(cages)})" if len(cages) > 1 else "")
                            + "; the target is NOT established — cut withheld until a person says which bar the "
                              "comment means; ties, rings and other bars are not affected")
                counts["candidates"] += 1
            continue
        note = (f"{describe(c)} disputes a bar length ({said}) but no bar on this page was read with that length "
                f"and no detected cage has a longitudinal bar it could mean: the comment is not tied to any bar and "
                f"nothing is changed or withheld because of it — a person must decide which bar it means")
        for b in page:
            _add_reason(b, UNASSOCIATED_TOKEN, note)
            counts["unassociated_rows"] += 1
        counts["unassociated_comments"] += 1
    return counts
