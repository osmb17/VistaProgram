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

Length-defined zones (Cage Task 2) are rewritten into the reader's own wording
before it sees them, never into a new placement rule (see _rewrite_zones):

  * "REMAINING", "FIRST 9\"" / "TOP 9\"" with no "within", "PLACED EVERY 3IN OC",
    "1'-6\"", "FOUR (4)"                               → the reader's spelling
  * a count, a spacing AND a zone length ("(4) @ 3\" WITHIN TOP 12\"")
                                                       → the drawn count is kept
                                                         (the reader recounted it
                                                         from the length); a count
                                                         that cannot fit → UNRESOLVED
  * explicit positions ("@ 3\" FROM 0'-0\" TO 2'-0\"")  → counted zones, top down,
                                                         when contiguous from 0 and
                                                         each boundary lands on a
                                                         ring; otherwise UNRESOLVED
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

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


# 1'-6" / 2'-0" / 1' - 6 1/2" → inches. The reader's length pattern stops at the
# foot mark, so "WITHIN TOP 1'-6\"" counted the zone over 12".
_FT_IN = re.compile(r"(?<![\d.])(\d+)\s*'\s*-?\s*(\d+)(?:\s+(\d+)/(\d+))?\s*(?:\"|''|″)")
# A bare foot length ("TO 2'") → inches; "''" is an inch mark, not two feet marks.
_FT_ONLY = re.compile(r"(?<![\d.'])(\d+(?:\.\d+)?)\s*'(?!')")
# "PLACED EVERY 3IN OC" → "@3IN OC"; the descriptor carries no number.
_EVERY = re.compile(r"\b(?:(?:placed|located)\s+)?every\s+(?=\d)", re.I)
_PLACED = re.compile(r"\b(?:placed|located)\b\s*", re.I)
# "REMAINING #3 TIES @ 12\"": the reader's balance words are bal/balance/rest/remainder.
_REMAINING = re.compile(r"\bremaining\b", re.I)
# "@ 3\" O.C. FIRST 9\"" / "TOP 9\"": a zone length the reader only takes after
# in/for/within/over/at. Without the preposition the length must carry a unit.
_BARE_TOP = re.compile(
    r"(?<![a-z])(?<!in )(?<!for )(?<!within )(?<!over )(?<!at )(?<!the )"
    r"\b(top|first)\s+(\d+(?:\.\d+)?)\s*(\"|in\b|inch(?:es)?\b|ft\b|feet\b|foot\b)", re.I)


def _fmt_in(v: float) -> str:
    return f"{round(v, 4):g}\""


def _ft_in(m: re.Match) -> str:
    frac = int(m.group(3)) / int(m.group(4)) if m.group(3) else 0.0
    return _fmt_in(int(m.group(1)) * 12 + int(m.group(2)) + frac)


def _canon(text: str) -> str:
    """Drawing phrasing the Classic reader does not know → its own dialect.
    Wording only; no number is changed or added (a feet-inch length is
    rewritten in inches, the same length)."""
    text = _FT_IN.sub(_ft_in, text)
    text = _FT_ONLY.sub(lambda m: _fmt_in(float(m.group(1)) * 12), text)
    text = _EVERY.sub("@", text)
    text = _PLACED.sub("", text)
    text = _AT_ON_CENTER.sub(lambda m: f"@{m.group(1)}oc", text)
    text = _REMAINING.sub("rest", text)
    return _BARE_TOP.sub(lambda m: f"within {m.group(1)} {m.group(2)}{m.group(3)}", text)


# ── length-defined zones ────────────────────────────────────────────────────

BLOCK, FLAG, NOTE = "block", "flag", "note"

# Spacing rule for "N rings within the top L" (count + zone length, no spacing).
# The reader spaces them at L/N; no published standard (ACI 315 / ACI 318 /
# CRSI MSP) fixes it, and L/(N-1) is equally plausible. While this is None the
# rule still runs (counts unchanged) but the schedule is passed UNRESOLVED
# whenever another zone follows. Set to "L/N" only with a recorded engineering
# confirmation (who / when / source).
RING_COUNT_WITHIN_LENGTH_RULE: Optional[str] = None

_NUMBER_WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split(), start=1)}
# "FOUR #3 TIES" / "FOUR (4) #3 TIES" / "TWO EXTRA RINGS": a count written as a word.
_WORD_COUNT = re.compile(
    rf"\b({'|'.join(_NUMBER_WORDS)})\b(?:\s*\((\d+)\))?"
    r"(?=\s*-?\s*(?:#|rings?\b|ties?\b|hoops?\b|stirrups?\b|additional\b|extra\b|closed\b|circular\b))",
    re.I)
_UNIT = r"(\"|in\b|inch(?:es)?\b|'|ft\b|feet\b|foot\b)?"
_LEAD_COUNT = re.compile(r"^\s*\(?(\d+)\)?\s*-?\s*(?=#|\s|[a-z@])", re.I)
_AT = re.compile(r"@\s*(\d+(?:\.\d+)?)")
# The reader's own zone-length phrase (cage_rules._DEPTH_RE).
_ZONE_LEN = re.compile(rf"\b(?:in|for|within|over|at)\s+(?:the\s+)?(?:top|first)\s+(\d+(?:\.\d+)?)\s*{_UNIT}", re.I)
_DATUM_WORDS = r"(?:the\s+)?top\s+of\s+(?:the\s+)?(?:concrete|pier|caisson|shaft|pile|footing|foundation|grade)|t\.?\s*o\.?\s*c\.?"
# "FROM 0\" TO 24\"" / "FROM TOP OF CONCRETE 0\" TO 24\"" / "FROM 72\" TO BOTTOM" /
# "BETWEEN 24\" AND 72\" [BELOW T.O.C.]". Lengths are in inches by now (_canon).
_SPAN = re.compile(
    rf"\b(?:from|between)\s+(?P<datum1>(?:{_DATUM_WORDS})\s*,?\s*)?(?P<a>\d+(?:\.\d+)?)\s*(?P<au>\"|in\b|inch(?:es)?\b|'|ft\b|feet\b|foot\b)?\s*"
    rf"(?:to|thru|through|and|-)\s+"
    rf"(?:(?P<b>\d+(?:\.\d+)?)\s*(?P<bu>\"|in\b|inch(?:es)?\b|'|ft\b|feet\b|foot\b)?"
    rf"|(?P<end>bottom|bot\b|end|tip)(?:\s+of\s+(?:the\s+)?(?:cage|pier|caisson|shaft|pile))?)"
    rf"(?P<datum2>\s+(?:below|from)\s+(?:{_DATUM_WORDS}))?",
    re.I)


def _length(value: str, unit: Optional[str]) -> float:
    v = float(value)
    return v * 12.0 if (unit or "").strip().lower() in ("'", "ft", "feet", "foot") else v


def _word_counts(text: str, flags: List[Tuple[str, str]]) -> str:
    """FOUR → 4, FOUR (4) → (4). A word that disagrees with its figure is flagged
    and left as written, so the reader cannot pick one."""
    def sub(m: re.Match) -> str:
        n = _NUMBER_WORDS[m.group(1).lower()]
        if m.group(2) and int(m.group(2)) != n:
            flags.append((f"tie count written as {m.group(1).upper()} ({m.group(2)}) — the word and the figure "
                          f"disagree: \"{text.strip()}\"", BLOCK))
            return m.group(0)
        return f"({n})"
    return _WORD_COUNT.sub(sub, text)


def _keep_drawn_count(part: str, flags: List[Tuple[str, str]]) -> str:
    """A zone with a count, a spacing and a length: the drawn count governs.

    The reader turns "@3 within top 12" into floor(12/3)+1 = 5 rings even when
    the note says (4). If the counted rings fit inside the stated length the
    length is only confirming them and is dropped; if they cannot fit, the note
    contradicts itself and is flagged instead of recounted."""
    cnt, at, zl = _LEAD_COUNT.match(part), _AT.search(part), _ZONE_LEN.search(part)
    if not (cnt and at and zl):
        return part
    count, spacing, length = int(cnt.group(1)), float(at.group(1)), _length(zl.group(1), zl.group(2))
    if count >= 1 and (count - 1) * spacing <= length + 1e-6:
        return (part[:zl.start()] + part[zl.end():]).strip()
    flags.append((f"tie clause counts {count} @ {spacing:g}\" (spanning {(count - 1) * spacing:g}\") but places "
                  f"them within {length:g}\" — the count and the length contradict: \"{part.strip()}\"", BLOCK))
    return part


def _span_zones(parts: List[str], flags: List[Tuple[str, str]]) -> Optional[List[str]]:
    """Zones given by explicit start/end positions → counted zones, top down.

    Positions are read the way the reader already reads "@S within top L":
    from the top ring, the first zone holding floor(L/S)+1 rings (both ends).
    Each later zone starts at the previous zone's end, whose ring is already
    counted, so it holds L/S. That only matches the drawing when the zones are
    contiguous from 0 and each boundary falls on a ring; anything else is
    flagged and no schedule is derived. Returns None when no part has a span."""
    spans = [(_SPAN.search(p), p) for p in parts]
    if not any(m for m, _ in spans):
        return None
    zones: List[Tuple[float, Optional[float], float, str]] = []    # (start, end|None=bottom, spacing, text)
    tail: List[str] = []                                         # plain remainder clause(s)
    passthrough: List[str] = []                                  # ring text that states no zone
    concrete = False
    for m, p in spans:
        at = _AT.search(p)
        if m is None:
            counted = bool(_LEAD_COUNT.match(p) or _ZONE_LEN.search(p))
            if not counted:
                # "@ 12\" O.C. REMAINDER" is the balance; a clause with no zone at
                # all passes on to the per-clause check unchanged.
                (tail if at else passthrough).append(p)
                continue
            flags.append((f"tie note mixes a counted / top zone with zones given by position — "
                          f"no single reading: \"{p.strip()}\"", BLOCK))
            return []
        if not at:
            flags.append((f"tie zone given by position has no spacing: \"{p.strip()}\"", BLOCK))
            return []
        concrete = concrete or bool(m.group("datum1") or m.group("datum2"))
        start = _length(m.group("a"), m.group("au"))
        end = None if m.group("end") else _length(m.group("b"), m.group("bu"))
        rest = (p[:m.start()] + p[m.end():]).strip()
        zones.append((start, end, float(at.group(1)), rest))
    zones.sort(key=lambda z: z[0])
    out: List[str] = []
    pos = 0.0
    for k, (start, end, sp, rest) in enumerate(zones):
        last = k == len(zones) - 1
        if end is not None and end <= start + 1e-6:
            flags.append((f"tie zone by position has its end ({end:g}\") at or above its start ({start:g}\")", BLOCK))
            return []
        if k == 0 and abs(start) > 1e-6:
            flags.append((f"tie zones by position must start at 0 (the top ring); the first starts at {start:g}\"", BLOCK))
            return []
        if k > 0 and start < pos - 1e-6:
            flags.append((f"tie zones by position overlap: one starts at {start:g}\", the one above ends at {pos:g}\"", BLOCK))
            return []
        if k > 0 and start > pos + 1e-6:
            flags.append((f"tie zones by position leave a gap from {pos:g}\" to {start:g}\"", BLOCK))
            return []
        if end is None:
            if not last or tail:
                flags.append(("tie zone running to the bottom is not the last zone", BLOCK))
                return []
            out.append(rest)                                     # the balance
            continue
        n = (end - start) / sp
        if (not last or tail) and abs(n - round(n)) > 1e-6:
            flags.append((f"tie zone {start:g}\" to {end:g}\" is not a whole number of {sp:g}\" spaces, so where "
                          f"the next zone starts is not stated", BLOCK))
            return []
        count = int(round(n)) if abs(n - round(n)) <= 1e-6 else int(n)
        if k == 0:
            count += 1                                           # the top ring
        out.append(f"{count} {rest}")
        pos = end
    if concrete:
        flags.append(("tie zone positions are measured from the top of concrete, but the engine's first ring sits "
                      "at the top clearance; counts assume positions from the top ring", FLAG))
    else:
        # No published standard fixes this datum (ACI 318 / CRSI place ties by
        # spacing, not by the drawing's zone origin), so it is flagged, not noted.
        flags.append(("tie zone positions read from the top ring, as \"within top L\" is read (datum not "
                      "stated on the drawing); from the top of concrete the counts could differ", FLAG))
    return out + tail + passthrough


def _rewrite_zones(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Length-defined zone wording → the reader's own wording (see module doc).

    Returns (text, flags); each flag is (why, kind): BLOCK = no schedule is
    passed, FLAG = passed but UNRESOLVED, NOTE = passed with an INFERRED note.
    Non-ring clauses are passed through untouched; the reader blanks them."""
    from vistadetail.engine.rules.cage_rules import _RUNON_RE
    flags: List[Tuple[str, str]] = []
    other: List[str] = []
    parts: List[str] = []
    for chunk in _canon(text).split(","):
        if not _RINGISH.search(chunk) and not _AT.search(chunk):
            if _LEAD_COUNT.match(chunk) and _ZONE_LEN.search(chunk):
                flags.append((f"zone clause \"{chunk.strip()}\" gives a ring count and a zone length but no ring "
                              "word or spacing; the reader drops it, so its rings are not in the schedule", FLAG))
            other.append(chunk)
            continue
        for part in _RUNON_RE.split(chunk):
            if part.strip():
                parts.append(_keep_drawn_count(_word_counts(part, flags), flags))
    if any(k == BLOCK for _, k in flags):
        return text, flags
    if RING_COUNT_WITHIN_LENGTH_RULE != "L/N" and len([p for p in parts if p.strip()]) > 1:
        for p in parts:
            if _LEAD_COUNT.match(p) and _ZONE_LEN.search(p) and not _AT.search(p):
                flags.append((f"\"{p.strip()}\" gives a count but no spacing: the reader spaces N rings within "
                              "the top L at L/N (an unverified convention; L/(N-1) puts the last ring at L), so "
                              "where the next zone starts, and its ring count, depend on that convention", FLAG))
    spanned = _span_zones(parts, flags)
    if spanned is not None:
        if any(k == BLOCK for _, k in flags):
            return text, flags
        parts = spanned
    return ", ".join(c.strip() for c in other + parts if c.strip()), flags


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
    from vistadetail.engine.rules.cage_rules import _EXTRA_RE, RingScheduleError, parse_ring_lingo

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
    zone_text, zone_flags = _rewrite_zones(", ".join(zone_sources))
    for why, kind in zone_flags:
        (notes if kind == NOTE else ambiguities).append(why)
    if any(kind == BLOCK for _, kind in zone_flags):
        return {"sources": sources, "ring_schedule": None, "ring_bar_size": None,
                "ambiguities": ambiguities, "notes": notes}
    res = parse_cage_lingo(zone_text)
    f = res.get("fields") or {}
    schedule = f.get("ring_schedule")
    if not schedule:
        why = next((u for u in res.get("understood") or [] if u.startswith("rings:")), "tie note not read")
        ambiguities.append(f"tie note could not be read ({why.removeprefix('rings: ')}): \"{joined}\"")
        blocking = True
    else:
        # Every ring clause must contribute a zone; one that does not was dropped by the reader.
        for c in _ring_clauses(zone_text):
            cc = re.sub(r"\((\d+)\)\s*-?\s*", r"\1 ", c)
            cc = re.sub(r"\bo\.c\.", "oc", _canon(cc), flags=re.I)
            if _EXTRA_RE.search(cc):
                continue                        # "2 EXTRA RINGS TOP AND BOTTOM" is read, not a zone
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
