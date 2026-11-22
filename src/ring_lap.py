"""
Ring / tie lap provenance for cages: who says how long the lap is.

A lapped ring's cut length is pi x OD + lap. The lap is a fabrication fact,
not geometry: the drawing may state it, a verified shop rule may supply it, or
nobody has said. Only the first two may produce a fabrication-ready cut length.

    OBSERVED          the drawing states the lap ("3FT MINIMUM LAP", "LAP 12\"",
                      "48 BAR DIAMETERS LAP")           -> used as given
    COMPANY_STANDARD  no lap on the drawing, but a VERIFIED shop rule covers
                      this ring (VERIFIED_SHOP_LAP_RULES, each with who / when /
                      source)                           -> used, labelled
    UNRESOLVED        neither (or the drawing states two different laps, or
                      defers laps to a detail not in hand)
                                                        -> the cut length is withheld;
                      the engine's own number is shown only as a provisional estimate

There is deliberately no universal default here: not 3'-0", not 1'-0", not
48 db. The registry starts empty; a rule enters it only once someone with
authority has confirmed it, and every rule records that confirmation.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

OBSERVED = "OBSERVED"
COMPANY_STANDARD = "COMPANY_STANDARD"
UNRESOLVED = "UNRESOLVED"

LAP_FIELD = "ring_lap_in"
RING_LAP_TOKEN = "ring_lap_unconfirmed"

_BAR_DB_IN = {"#3": 0.375, "#4": 0.5, "#5": 0.625, "#6": 0.75, "#7": 0.875, "#8": 1.0,
              "#9": 1.128, "#10": 1.27, "#11": 1.41}


@dataclass(frozen=True)
class ShopLapRule:
    """One confirmed shop lap rule. Exactly one of lap_in / lap_db is set."""
    rule_id: str
    verified_by: str
    verified_on: str              # ISO date
    source: str                   # where the confirmation lives (note, email, job)
    bar_sizes: Tuple[str, ...] = ()          # empty = any size
    min_od_in: float = 0.0
    max_od_in: float = math.inf
    lap_in: Optional[float] = None
    lap_db: Optional[float] = None

    def __post_init__(self) -> None:
        if not (self.rule_id and self.verified_by and self.verified_on and self.source):
            raise ValueError("a shop lap rule needs rule_id, verified_by, verified_on and source")
        if (self.lap_in is None) == (self.lap_db is None):
            raise ValueError("a shop lap rule sets exactly one of lap_in / lap_db")

    def applies(self, bar_size: str, od_in: float) -> bool:
        return (not self.bar_sizes or bar_size in self.bar_sizes) and self.min_od_in <= od_in <= self.max_od_in

    def lap_for(self, bar_size: str) -> Optional[float]:
        if self.lap_in is not None:
            return float(self.lap_in)
        db = _BAR_DB_IN.get(bar_size)
        if db is None or self.lap_db is None:
            return None
        return float(self.lap_db) * db


# Confirmed 2026-11-18 on two pole-base cages (#3 ring, 1'-6" OD): "Make lap
# 2-0"; "2 foot lap". Scoped to what was confirmed: #3 rings up to 2'-0" OD.
# Not confirmed for any other bar size or for drilled-shaft rings.
_POLE_BASE_SOURCE = "answers in Dane_cage_jobs_and_questions_2026-11-15.docx, returned 2026-11-18"
_POLE_BASE_BY = "Dane (Vista Steel estimator)"
VERIFIED_SHOP_LAP_RULES: Tuple[ShopLapRule, ...] = (
    ShopLapRule(rule_id="VISTA-LAP-001", verified_by=_POLE_BASE_BY, verified_on="2026-11-18",
                source=_POLE_BASE_SOURCE, bar_sizes=("#3",), max_od_in=24.0, lap_in=24.0),
)


@dataclass(frozen=True)
class ShopBottomRingRule:
    """One confirmed "a ring at the bottom of the cage, always" practice.

    When the spaced rings stop short of the bottom of the vertical run, one
    closing ring is placed at the bottom. It never moves or removes a ring the
    drawing's own spacing placed."""
    rule_id: str
    verified_by: str
    verified_on: str              # ISO date
    source: str
    bar_sizes: Tuple[str, ...] = ()
    min_od_in: float = 0.0
    max_od_in: float = math.inf

    def __post_init__(self) -> None:
        if not (self.rule_id and self.verified_by and self.verified_on and self.source):
            raise ValueError("a shop bottom-ring rule needs rule_id, verified_by, verified_on and source")

    def applies(self, bar_size: str, od_in: float) -> bool:
        return (not self.bar_sizes or bar_size in self.bar_sizes) and self.min_od_in <= od_in <= self.max_od_in


# Same two pole-base cages: "a ring at the bottom always"; "Rings is always at
# the bottom" (sheets: 8 and 9 rings where plain spacing gives 7 and 8). A #5
# ring cage in the same answer set stops 6" short and has no closing ring, so
# this is not a rule for every cage.
VERIFIED_BOTTOM_RING_RULES: Tuple[ShopBottomRingRule, ...] = (
    ShopBottomRingRule(rule_id="VISTA-RING-BOTTOM-001", verified_by=_POLE_BASE_BY, verified_on="2026-11-18",
                       source=_POLE_BASE_SOURCE, bar_sizes=("#3",), max_od_in=24.0),
)


def verified_bottom_ring_rule(bar_size: str, od_in: float) -> Optional[ShopBottomRingRule]:
    """The verified bottom-ring rule covering this ring, or None."""
    return next((r for r in VERIFIED_BOTTOM_RING_RULES if r.applies(bar_size, od_in)), None)


# ── reading a stated lap ────────────────────────────────────────────────────

_LEN = (r"(?:\d+\s*(?:'|ft\.?|feet|foot)\s*-?\s*(?:\d+(?:\s+\d/\d)?\s*(?:\"|''|in\.?|inch(?:es)?)?)?"
        r"|\d+(?:\.\d+)?\s*(?:\"|''|in\.?|inch(?:es)?)"
        r"|\d+-\d+(?:\s+\d/\d)?)")
_DB = r"(?P<db>\d+(?:\.\d+)?)\s*(?:x\s*)?(?:db|d\.b\.|bar\s+dia(?:meter)?s?|dia(?:meter)?s?)\b"
_LAP_WORD = r"(?:ring\s+|tie\s+|hoop\s+)?lap(?:\s+splice)?s?\b"
# "<len> [MIN] LAP" / "<n> DB LAP"
_BEFORE = re.compile(rf"(?:(?P<len>{_LEN})|{_DB})\s*(?:min(?:imum)?\.?\s+)?{_LAP_WORD}", re.I)
# "LAP [SPLICE] [LENGTH] [=:] [OF] [MIN] <len>" / "LAP ... <n> DB"
_AFTER = re.compile(rf"\blap(?:\s+splice)?s?(?:\s+length)?\s*[:=]?\s*(?:of\s+)?(?:min(?:imum)?\.?\s*)?"
                    rf"(?:(?P<len>{_LEN})|{_DB})", re.I)
_LAP_MENTION = re.compile(r"\blap(?:s|ped|\s+splices?)?\b", re.I)
# A lap note about a different member is not the ring's lap.
_OTHER_MEMBER = re.compile(r"\b(?:vert(?:ical)?s?|longitudinal|long\s+bars?|main\s+bars?|column\s+bars?|dowels?)\b", re.I)
_RING_WORDS = re.compile(r"\b(?:rings?|ties?|hoops?|stirrups?|spirals?)\b", re.I)


def _len_in(text: str) -> Optional[float]:
    t = text.strip().lower().replace("''", '"')
    m = re.fullmatch(r"(\d+)\s*(?:'|ft\.?|feet|foot)\s*-?\s*(?:(\d+)(?:\s+(\d)/(\d))?\s*(?:\"|in\.?|inch(?:es)?)?)?", t)
    if m:
        frac = int(m.group(3)) / int(m.group(4)) if m.group(3) else 0.0
        return int(m.group(1)) * 12 + int(m.group(2) or 0) + frac
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:\"|in\.?|inch(?:es)?)", t)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(\d+)-(\d+)(?:\s+(\d)/(\d))?", t)          # feet-inches "3-0"
    if m:
        frac = int(m.group(3)) / int(m.group(4)) if m.group(3) else 0.0
        return int(m.group(1)) * 12 + int(m.group(2)) + frac
    return None


def stated_laps(texts: Iterable[str], ring_bar_size: str = "") -> Tuple[List[Tuple[float, str]], List[str]]:
    """Laps the given drawing texts state for the rings/ties.

    Returns (values, unvalued): values = [(lap_in, verbatim)], unvalued = texts
    that talk about a ring lap but give no usable number (e.g. "LAP PER DETAIL
    5"). A note naming another member ("VERTICALS LAP 30 DB") without naming
    the ties is ignored. A lap in bar diameters is converted with the ring
    bar's diameter; with no ring size it is reported as unvalued."""
    values: List[Tuple[float, str]] = []
    unvalued: List[str] = []
    for raw in texts:
        t = str(raw or "").strip()
        if not t or not _LAP_MENTION.search(t):
            continue
        if _OTHER_MEMBER.search(t) and not _RING_WORDS.search(t):
            continue
        found = False
        for rx in (_BEFORE, _AFTER):
            for m in rx.finditer(t):
                if m.group("len"):
                    v = _len_in(m.group("len"))
                else:
                    db = _BAR_DB_IN.get(ring_bar_size)
                    v = float(m.group("db")) * db if db else None
                if v and v > 0:
                    values.append((round(v, 3), t))
                    found = True
            if found:
                break
        if not found:
            unvalued.append(t)
    return values, unvalued


# ── deciding the lap ────────────────────────────────────────────────────────

def resolve_ring_lap(stated: Sequence[Tuple[float, str]], ring_bar_size: str, od_in: float, *,
                     unvalued: Sequence[str] = (), deferred_to: Optional[str] = None,
                     rules: Optional[Sequence[ShopLapRule]] = None) -> Dict[str, Any]:
    """The ring lap and where it came from.

    {"class": OBSERVED|COMPANY_STANDARD|UNRESOLVED, "lap_in": float|None,
     "origin": "drawing"|"verified_shop_rule"|"unconfirmed", "rule_id", "evidence", "why"}
    lap_in is None whenever class is UNRESOLVED: nothing here picks a number."""
    rules = VERIFIED_SHOP_LAP_RULES if rules is None else rules
    distinct = sorted({v for v, _ in stated})
    if len(distinct) == 1:
        return {"class": OBSERVED, "lap_in": distinct[0], "origin": "drawing", "rule_id": None,
                "evidence": " | ".join(dict.fromkeys(e for _, e in stated)), "why": "lap stated on the drawing"}
    if len(distinct) > 1:
        return {"class": UNRESOLVED, "lap_in": None, "origin": "unconfirmed", "rule_id": None,
                "evidence": " | ".join(dict.fromkeys(e for _, e in stated)),
                "why": "the drawing states different ring laps: " + ", ".join(f'{v:g}"' for v in distinct)}
    if deferred_to:
        return {"class": UNRESOLVED, "lap_in": None, "origin": "unconfirmed", "rule_id": None,
                "evidence": None, "why": f"laps are deferred to {deferred_to}, which is not in hand"}
    if unvalued:
        return {"class": UNRESOLVED, "lap_in": None, "origin": "unconfirmed", "rule_id": None,
                "evidence": " | ".join(unvalued),
                "why": "the drawing mentions the ring lap but gives no usable length"}
    for rule in rules:
        if rule.applies(ring_bar_size, od_in):
            lap = rule.lap_for(ring_bar_size)
            if lap:
                return {"class": COMPANY_STANDARD, "lap_in": round(lap, 3), "origin": "verified_shop_rule",
                        "rule_id": rule.rule_id, "evidence": f"{rule.source} (verified by {rule.verified_by}, "
                                                             f"{rule.verified_on})",
                        "why": f"lap not on the drawing; verified shop rule {rule.rule_id}"}
    return {"class": UNRESOLVED, "lap_in": None, "origin": "unconfirmed", "rule_id": None, "evidence": None,
            "why": "ring lap not on the drawing and no verified shop rule covers a "
                   f"{ring_bar_size or 'ring'} on a {od_in:g}\" OD"}


def provisional_note(length_in: Optional[float], lap_in: Optional[float], od_in: Optional[float]) -> str:
    """Human wording for a withheld ring's provisional estimate (the engine's
    own number, with the lap it assumed named)."""
    from vistadetail.engine.schema import fmt_inches
    if not length_in:
        return "no provisional estimate"
    parts = [f"provisional {fmt_inches(length_in)}"]
    if lap_in is not None:
        base = f"pi x {fmt_inches(od_in)} OD ring" if od_in else "ring"
        parts.append(f"= {base} + the engine's {fmt_inches(lap_in)} placeholder lap")
    return " ".join(parts) + " (estimate only, not for fabrication)"
