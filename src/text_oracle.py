"""
Text-layer oracle: verbatim claims from Vision extraction must exist in the
PDF's own text layer, or the row gets review-flagged.

Why (research-backed): extraction errors are document-caused, so the model
cannot see its own failures — logprobs and self-consistency fail as review
signals. A deterministic "does the claimed token exist on the page at all"
check is the single cheapest hallucination detector on vector sheets. The
text layer is used ONLY as a verifier, never as prompt input (feeding raw
extracted text into the vision prompt measurably degrades quality).

Conservative rules:
  * Vector pages only — a page with almost no text layer (scan) is skipped,
    because absence there proves nothing.
  * Mismatch flags the callout for review with a named reason. Nothing is
    ever auto-corrected or dropped.
  * Engine-computed rows (parametric/imported) are exempt: their values come
    from deterministic math, not from a claimed read of the page.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

# Below this many characters of text layer the page is treated as a scan and
# the oracle stays silent.
MIN_PAGE_TEXT_CHARS = 200

_QUOTE_MAP = str.maketrans({"“": '"', "”": '"', "″": '"', "‟": '"',
                            "‘": "'", "’": "'", "′": "'", "`": "'"})


def _canon(s: str) -> str:
    """Uppercase, unify quote glyphs, drop ALL whitespace and dots — so
    `#8 @ 10" O.C.` and `#8@10"OC` compare equal."""
    return re.sub(r"[\s.]+", "", str(s).translate(_QUOTE_MAP).upper())


def page_canon_text(words: List[Any]) -> str:
    """Canonical concatenation of the page's text-layer words. Accepts the
    pipeline's word dicts ({"text": ...}) or plain strings."""
    parts = []
    for w in words or []:
        t = w.get("text") if isinstance(w, dict) else w
        if t:
            parts.append(str(t))
    return _canon(" ".join(parts))


def _is_engine_row(callout: Dict[str, Any]) -> bool:
    src = str(callout.get("source") or "")
    return bool(callout.get("parametric_plan")) or src.startswith(("parametric", "imported"))


def callout_oracle_problems(callout: Dict[str, Any], page_canon: str) -> List[str]:
    """Tokens this callout claims to have read that do NOT exist anywhere in
    the page's text layer. Checks the low-noise claims only: bar size and
    spacing. Quantities are often computed, not printed — never checked."""
    problems: List[str] = []
    size = str(callout.get("bar_size") or "").strip()
    if size:
        if not size.startswith("#"):
            size = f"#{size}"
        if _canon(size) not in page_canon:
            problems.append(f"bar size {size!r} not in page text layer")
    spacing = str(callout.get("spacing") or "")
    m = re.search(r"(\d+(?:\.\d+)?)", spacing)
    if m:
        num = m.group(1)
        # Spacings are written as "@ 12" / "@12"" / "12" O.C." — accept any.
        if f"@{num}" not in page_canon and f"{num}\"OC" not in page_canon \
                and f"{num}'OC" not in page_canon and f"{num}OC" not in page_canon:
            problems.append(f"spacing {spacing!r} not in page text layer")
    return problems


def apply_text_oracle(extracted_data: Dict[str, Any], words: List[Any]) -> int:
    """Flag Vision callouts whose claimed tokens are absent from the text
    layer. Returns the number of callouts flagged. Mutates in place."""
    page_canon = page_canon_text(words)
    if len(page_canon) < MIN_PAGE_TEXT_CHARS:
        logger.debug("text_oracle: page text layer too small (%d chars) — skipped",
                     len(page_canon))
        return 0
    flagged = 0
    for struct in extracted_data.get("structures") or []:
        for callout in struct.get("rebar_callouts") or []:
            if not isinstance(callout, dict) or _is_engine_row(callout):
                continue
            problems = callout_oracle_problems(callout, page_canon)
            if not problems:
                continue
            callout["needs_review"] = True
            reason = "; ".join(problems)
            prior = str(callout.get("review_reason") or "").strip()
            callout["review_reason"] = f"{prior}; {reason}" if prior else reason
            flagged += 1
    return flagged
