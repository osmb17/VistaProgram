"""
Real-world cage tie/ring notes → the Classic engine's ring_schedule input.

Drawing notes are read by the Classic engine's own callout reader
(vistadetail.engine.rules.cage_lingo.parse_cage_lingo, re-vendored from
RebarGenerator), so PRO and Classic share one schedule reader and one schedule
representation (the engine's terse ring_schedule, e.g. "3@1.66667, bal@6").

This layer only decides what is safe to pass on. It keeps the original
callout text, the normalized schedule and every ambiguity, and never picks
between two readings:

  * a note the reader cannot read                      → UNRESOLVED, no schedule
  * two spacings for the remainder (conflicting notes)  → UNRESOLVED, no schedule
  * a clause carrying two bar callouts (run-on note)    → UNRESOLVED, no schedule
  * a counted/top clause with no zone length or spacing ("3 TIES TOP",
    "ADDITIONAL TIES AT TOP")                           → UNRESOLVED (flagged)
  * counted zones but no spacing for the remainder      → UNRESOLVED (flagged)
  * a spacing written as a maximum ("@ 12\" O.C. MAX")  → placed at the maximum, flagged
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

_RINGISH = re.compile(r"\b(?:rings?|ties?|hoops?|stirrups?)\b", re.I)
_SPIRAL = re.compile(r"\bspiral", re.I)
_SIZE = re.compile(r"#\s*\d{1,2}")
_MAX = re.compile(r"\bmax(?:imum)?\b", re.I)


def _texts(params: Dict[str, Any]) -> List[str]:
    """Callout texts that talk about transverse steel, in drawing order, de-duplicated."""
    out: List[str] = []
    for key in ("rings", "vertical_bars"):
        for e in params.get(key) or []:
            if not isinstance(e, dict):
                continue
            # The printed callout governs; "distribution" is the model's restatement
            # of the same callout and is read only when no verbatim was captured
            # (reading both counts one zone twice).
            fields = ("verbatim",) if str(e.get("verbatim") or "").strip() else ("distribution",)
            for f in fields:
                t = str(e.get(f) or "").strip()
                if t and (key == "rings" or _RINGISH.search(t)) and t not in out:
                    out.append(t)
    for n in params.get("notes") or []:
        t = str(n or "").strip()
        if t and _RINGISH.search(t) and t not in out:
            out.append(t)
    return out


# "AT 12" ON CENTER", "AT 12 IN. O.C.", "12" ON CENTERS" → the reader's "@12oc".
_AT_ON_CENTER = re.compile(
    r"(?:\bAT\s+|@\s*)?(\d+(?:\.\d+)?)\s*(?:\"|''|″|in\.?|inch(?:es)?)?\s*(?:ON\s+CENTERS?|O\.?\s*C\.?)(?![a-z])",
    re.I)
# An end-treatment clause (hooks / bends / extensions) with no placement words is
# not a schedule zone: Note 3 "TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK".
_END_TREATMENT = re.compile(r"\b(?:hooks?|bends?|extension|ears?)\b", re.I)
_PLACEMENT = re.compile(r"@|\bo\.?c\b|\bon\s+center|\bwithin\b|\bspac", re.I)


def _canon(text: str) -> str:
    """Drawing phrasing the Classic reader does not know → its own dialect.
    Wording only; no number is changed or added."""
    return _AT_ON_CENTER.sub(lambda m: f"@{m.group(1)}oc", text)


def _is_end_treatment(clause: str) -> bool:
    return bool(_END_TREATMENT.search(clause)) and not _PLACEMENT.search(clause)


def _ring_clauses(text: str) -> List[str]:
    return [c.strip() for c in text.split(",")
            if c.strip() and _RINGISH.search(c) and not _is_end_treatment(c)]


def normalize_tie_callouts(params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Returns None when the drawing gives no tie/ring note (or it is a spiral —
    spirals keep their existing path). Otherwise:
      {"sources": [...verbatim...], "ring_schedule": str|None,
       "ring_bar_size": str|None, "ambiguities": [why, ...], "notes": [why, ...]}
    ring_schedule is None whenever passing one would mean choosing a reading.
    """
    from vistadetail.engine.rules.cage_lingo import parse_cage_lingo
    from vistadetail.engine.rules.cage_rules import RingScheduleError, parse_ring_lingo

    sources = _texts(params)
    if not sources or any(_SPIRAL.search(t) for t in sources):
        return None
    # End-treatment notes (hooks/bends) are kept as sources but are not zones.
    zone_sources = [t for t in sources if not _is_end_treatment(t)]
    ambiguities: List[str] = []
    notes: List[str] = []

    clauses = [c for t in zone_sources for c in _ring_clauses(t)]
    for c in clauses:
        if len(_SIZE.findall(c)) > 1:
            ambiguities.append(f"tie note clause carries two bar callouts (run-on): \"{c}\"")
    blocking = bool(ambiguities)

    joined = ", ".join(sources)
    res = parse_cage_lingo(_canon(", ".join(zone_sources)))
    f = res.get("fields") or {}
    schedule = f.get("ring_schedule")
    if not schedule:
        why = next((u for u in res.get("understood") or [] if u.startswith("rings:")), "tie note not read")
        ambiguities.append(f"tie note could not be read ({why.removeprefix('rings: ')}): \"{joined}\"")
        blocking = True
    else:
        # Every ring clause must contribute a zone; one that does not was dropped by the reader.
        for c in clauses:
            cc = re.sub(r"\((\d+)\)\s*-?\s*", r"\1 ", c)
            cc = re.sub(r"\bo\.c\.", "oc", _canon(cc), flags=re.I)
            try:
                parse_ring_lingo(cc)
            except RingScheduleError:
                ambiguities.append(f"tie clause states no zone length or spacing: \"{c}\"")
        if "bal@" not in schedule:
            ambiguities.append(f"tie note gives counted zone(s) ({schedule}) but no spacing for the rest of the cage")
        if _MAX.search(joined):
            notes.append("tie spacing is stated as a maximum; ties placed at that maximum")

    return {
        "sources": sources,
        "ring_schedule": None if blocking else schedule,
        "ring_bar_size": f.get("ring_bar_size"),
        "ambiguities": ambiguities,
        "notes": notes,
    }
