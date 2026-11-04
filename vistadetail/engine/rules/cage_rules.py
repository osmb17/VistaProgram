"""
Rule functions for the Circular Cage template (drilled pier / caisson / shaft).

Geometry:
  - Vertical bars: hole depth minus the TOP and BOTTOM clearances (inputs;
    3" and 3" default reproduces the gold "depth − 6\"")
  - Transverse steel, one of (Waldo's hand bend chart, 2026-07-14):
      T3 Rings  — plain lapped ring, no hooks (dims O = OD, K = lap)
      T13 Rings — lapped ring with 135° hooks (dims C = OD, K = lap, A/G hooks)
      Spiral    — one continuous bar (SPI: A=height, B=OD, C=pitch,
                  D/E = finishing turns top/bottom, J = total turns)
  - Rack braces: U-bars that stiffen the cage for shipping (count is an input)

GOLD — verified 2026-07-14 against VistaProgram/data/gold barlistexpected:
  cage.example.barlist.5ft.tall.3ft.wide.rings16oc.pdf
    verts 4 x #5 4'-6", rings 4 x #5 @16oc OD 2'-6" lap 3'-0", braces 2 x #4
  (gold rings are drawn lapped with no hooks -> T3 is the default)

Verified formulas:
  vert_len   = hole_depth_in − top_clear − bot_clear
  ring_OD    = hole_diameter_in − 2 × 3" cover
  ring_len   = π × OD + 36" lap
  ring_qty   = floor(vert_len / spacing) + 1
  braces     = #4 U: top = ring OD − 1", legs = 12"
               ASSUMPTION — matches all 3'-0"-hole golds (2'-5" top, 1'-0"
               legs); the OD−1/12" generalization is pending Dane.

Spiral (SPI) formulas:
  J (total turns) = ceil(vert_len / pitch) + D + E, with D = E = 2
  finishing turns each end — SETTLED (Waldo 2026-08-15) to the note carried
  on all 13 school barlists, "2 extra turns top and bottom"; the fesler
  drawing's 1 1/2 is superseded.  ACI 318-19 §25.7.3.4 permits either.
  length = J × π × OD  (helix per-turn length ≈ circumference at this pitch)
  — the length formula itself is still pending Dane's drawn chart.
T13 hook dims (A = G = 6 bar diameters, min 3") follow ACI 318-19 Table
25.3.2 seismic-hook extensions — pending Dane's drawn chart.
"""

from __future__ import annotations

import math
import re

from vistadetail.engine.hooks import bar_diameter
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches

_PI = math.pi

# Constants (gold-grounded; see docstring)
_LAP_FT       = 3.0     # GOLD — 3'-0" ring lap on every example
_COVER_IN     = 3.0     # default only — cover_in input; GOLD OD = hole − 6"
_BRACE_LEG_IN = 12.0    # default only — brace_leg_in input; Dane's cages use 24"
_BRACE_BAR    = "#4"    # GOLD — braces are #4 on every example
_SPIRAL_END_TURNS = 2.0  # finishing turns each end — Waldo 2026-08-15,
                         # matching the note on all 13 school barlists
                         # ("2 extra turns top and bottom"); supersedes the
                         # fesler drawing's 1 1/2.  ACI 318-19 §25.7.3.4
                         # allows either.

_BRACE_REVIEW  = "rack brace top=OD-1\"/legs=12\" generalized from 3ft-hole golds — pending review"


# ---------------------------------------------------------------------------
# Ring schedule — the plan note, typed as written
# ---------------------------------------------------------------------------
#
# Plans give a pier's transverse steel as a count and a spacing, top down:
#
#     1.4) (3) #3 Rings @ 3" O.C. Top
#     1.3)     #3 Rings @ 12" O.C.
#
# so the schedule box takes "3@3, bal@12" and reads in the same order.  The
# old top_zone_len_in / top_zone_spacing_in pair asked for the zone LENGTH,
# which no plan prints -- you had to work back from the count -- and it had
# room for exactly one zone.  Waldo, 2026-08-22: zones always start at the
# top and run down.
#
#   "12" / "@12"          uniform 12" oc
#   "3@3, bal@12"         3 rings @3" from the top, balance @12"
#   "3@3, 20@12, bal@6"   three zones, top to bottom
#
# "bal" (also "balance" / "rest") fills whatever run is left and must come
# last.  A schedule with no balance zone simply stops when its zones run out.

_BALANCE_WORDS = {"bal", "balance", "rest", "remainder"}

# Dane's shop lingo (2026-09-06). The terse form is what the box stores; these
# patterns let a schedule be typed the way he writes it:
#
#   "4 #4 ties in the top 8in, #4 ties @12in oc"
#   "#3 ties @2in OC in the top 6in, #3 ties @9oc"
#   "#4 rings @3in oc for top 2ft, #4 rings @12oc"
#   "2 extra rings top and bottom, rings @12oc"
#   "3 rings in top 5in, rings at 12oc after that"
#
# Ties and rings are the same bar here. A zone can be given as a count, as a
# spacing over a stated depth, or as both; a clause with a spacing and no depth
# is the balance.
_RING_WORDS = r"(?:rings?|ties?|hoops?)"
# Words that may sit in a clause without meaning anything on their own.
_FILLER_WORDS = {
    "the", "in", "on", "at", "for", "of", "top", "bottom", "bot", "and", "then",
    "after", "that", "extra", "each", "end", "oc", "o.c.", "within", "over",
    "w", "with", "first", "up", "to", "thru", "through",
    # Plan-note descriptors that name the bar, not a count (real callouts:
    # "#3 CLOSED TIES SPACED @ 6\" O.C.", "#3 CIRCULAR TIES @ 12\" O.C. MAX",
    # "#3 REBAR HOOPS 6\" OC").
    "closed", "circular", "rebar", "spaced", "bar", "bars", "max", "maximum",
}
_LEN_RE  = re.compile(r"([\d.]+)\s*(?:\'|ft|feet|foot)|([\d.]+)\s*(?:\"|in\b|inch(?:es)?)?")
_SIZE_RE = re.compile(r"#\s*(\d{1,2})")
_EXTRA_RE = re.compile(
    rf"(\d+)\s*extra\s*{_RING_WORDS}?\s*(?:top\s*(?:and|&|/)\s*bottom|each\s*end|"
    rf"top\s*(?:and|&|/)\s*bot)", re.I)
_SPACING_RE = re.compile(r"@\s*([\d.]+)\s*(?:\"|in\b|inch(?:es)?)?\s*(?:oc|o\.c\.?)?", re.I)
_AT_SPACING_RE = re.compile(r"\bat\s+([\d.]+)\s*(?:\"|in\b|inch(?:es)?)?\s*(?:oc|o\.c\.?)", re.I)
# "#3 REBAR HOOPS 6\" OC" -- a spacing written without "@" or "at": the number
# must carry an inch unit and be followed by OC.
_OC_SPACING_RE = re.compile(r"(?<![\d./])([\d.]+)\s*(?:\"|in\b|inch(?:es)?)\s*(?:oc|o\.c\.?)", re.I)
_DEPTH_RE = re.compile(
    r"(?:in|for|within|over|at)\s+(?:the\s+)?(?:top|first)\s+([\d.]+)\s*"
    r"(\'|ft|feet|foot|\"|in\b|inch(?:es)?)?", re.I)
_LEAD_COUNT_RE = re.compile(r"^\s*(\d+)\s*(?=#|\s|[a-z@])", re.I)
# A run-on clause boundary: the connective, then the start of a new zone (a
# count, a bar size, or a ring word). A bare trailing "after that" stays put.
_RUNON_RE = re.compile(
    r"\b(?:after\s+that|and\s+then|then)\s+"
    r"(?=\d|#|rings?\b|ties?\b|hoops?\b|bal\b|balance\b|rest\b|remainder\b)",
    re.I)


def _to_inches(value: str, unit: str | None) -> float:
    """A stated depth in whatever unit it was written."""
    v = float(value)
    u = (unit or "").strip().lower()
    return v * 12.0 if u in ("'", "ft", "feet", "foot") else v


class RingScheduleError(ValueError):
    """The schedule string could not be read."""


class RingSchedule:
    """A parsed schedule: zones top-down, plus anything the lingo carried."""

    def __init__(self, zones, extras_each_end: int = 0, size: str | None = None):
        self.zones = zones
        self.extras_each_end = extras_each_end   # "2 extra rings top and bottom"
        self.size = size                         # "#3 ties" -> "#3"

    def __repr__(self):                          # pragma: no cover - debugging
        return (f"RingSchedule(zones={self.zones}, "
                f"extras_each_end={self.extras_each_end}, size={self.size!r})")


def _parse_clause(tok: str, i: int) -> tuple[int | None, float] | None:
    """One comma-separated clause of shop lingo -> (count, spacing).

    Returns None when the clause carries no zone of its own (an extras clause,
    or a trailing note about vertical bars).
    """
    if _EXTRA_RE.search(tok):
        return None                              # handled by the caller
    # "w/10 #5 vert bars and 5 #4 ties" describes the cage, not the schedule.
    if re.search(r"\bvert(?:ical)?s?\b", tok, re.I):
        return None

    # A clause with a spacing must have a readable head. Without this "x@3"
    # would quietly read as a balance zone at 3" instead of being rejected.
    if "@" in tok:
        head = tok.split("@", 1)[0]
        head = _SIZE_RE.sub(" ", head)
        head = re.sub(_RING_WORDS, " ", head, flags=re.I)
        for w in head.replace("/", " ").split():
            lw = w.strip(".,'\"").lower()
            if not lw or lw.isdigit() or lw in _BALANCE_WORDS or lw in _FILLER_WORDS:
                continue
            raise RingScheduleError(f"zone {i}: '{w}' is not a ring count")

    depth_m   = _DEPTH_RE.search(tok)
    spacing_m = (_SPACING_RE.search(tok) or _AT_SPACING_RE.search(tok)
                 or _OC_SPACING_RE.search(tok))
    count_m   = _LEAD_COUNT_RE.match(tok)

    depth   = _to_inches(depth_m.group(1), depth_m.group(2)) if depth_m else None
    spacing = float(spacing_m.group(1)) if spacing_m else None
    count   = int(count_m.group(1)) if count_m else None

    if spacing is not None and spacing <= 0:
        raise RingScheduleError(f"zone {i}: spacing must be more than 0")
    if count is not None and count <= 0:
        raise RingScheduleError(f"zone {i}: ring count must be 1 or more")

    if count is not None and spacing is None and depth is not None:
        # "4 ties in the top 8in" -- the count is what the shop cares about, so
        # it stays exact and the spacing is what that count implies over the
        # stated depth.
        return (count, depth / count)
    if spacing is not None and depth is not None:
        # "@3in oc for top 2ft" -- a depth at a spacing is a counted zone.
        return (math.floor(depth / spacing) + 1, spacing)
    if count is not None and spacing is not None:
        return (count, spacing)
    if spacing is not None:
        return (None, spacing)                   # no depth given -> balance
    return None


def parse_ring_lingo(text: str) -> RingSchedule:
    """Read a ring schedule written either tersely or in Dane's shop lingo."""
    if text is None or not str(text).strip():
        raise RingScheduleError("ring schedule is empty")
    raw = str(text).strip()

    size_m = _SIZE_RE.search(raw)
    size = f"#{int(size_m.group(1))}" if size_m else None

    extras = 0
    for m in _EXTRA_RE.finditer(raw):
        extras += int(m.group(1))

    # Dane runs clauses together without a comma -- "rings at 12oc after that
    # 5 @3oc in top" -- so inside each comma-separated chunk a clause also
    # breaks at "after that" / "then" / "and then" when a new zone follows.
    # A chunk that merely STARTS with the connective (", then #3 rings") is
    # one clause, not a stray comma.
    zones: list[tuple[int | None, float]] = []
    is_top: list[bool] = []              # clause said "top" -> a top zone
    i = 0
    for chunk in raw.split(","):
        if not chunk.strip():
            raise RingScheduleError(
                f"zone {i + 1}: empty (a stray comma in \"{raw}\"?)")
        for part in _RUNON_RE.split(chunk):
            tok = part.strip()
            if not tok:
                continue                      # the connective itself
            i += 1
            z = _parse_clause(tok, i)
            if z is not None:
                zones.append(z)
                is_top.append(bool(re.search(r"\btop\b", tok, re.I)))

    if not zones:
        raise RingScheduleError(
            f"no ring spacing found in \"{raw}\" — say how far apart they go, "
            f"e.g. \"rings @12oc\"")

    bal = [i for i, (c, _) in enumerate(zones) if c is None]
    if len(bal) > 1:
        raise RingScheduleError(
            "only one balance zone is allowed (the rest need a ring count)")
    if bal and bal[0] != len(zones) - 1:
        # A plan lists the running spacing first and the tight zone after it,
        # tagged "Top" -- "#3 rings @12 oc, (3) #3 rings @3 oc top". A counted
        # zone that says top belongs at the top, so it moves ahead of the
        # balance. Without that word the order is ambiguous and is refused.
        after = [k for k in range(bal[0] + 1, len(zones))]
        if after and all(is_top[k] for k in after):
            tops  = [zones[k] for k in after]
            zones = zones[:bal[0]] + tops + [zones[bal[0]]]
        else:
            raise RingScheduleError("the balance zone has to be the last one")
    return RingSchedule(zones, extras_each_end=extras, size=size)


def _looks_terse(raw: str) -> bool:
    """True for the stored form: counts, @, spacings, and balance words only."""
    for chunk in raw.split(","):
        tok = chunk.strip().lower()
        head, _, tail = tok.partition("@") if "@" in tok else ("", "", tok)
        head = head.strip()
        if head and not head.isdigit() and head not in _BALANCE_WORDS:
            return False
        try:
            float(tail.strip())
        except ValueError:
            return False
    return True


def parse_ring_schedule(text: str) -> list[tuple[int | None, float]]:
    """Read a ring schedule into [(count, spacing), ...], top to bottom.

    count is None for the balance zone.  Raises RingScheduleError with a
    message an estimator can act on -- this string comes straight off a form.
    """
    if text is None:
        raise RingScheduleError("ring schedule is empty")
    raw = str(text).strip()
    if not raw:
        raise RingScheduleError("ring schedule is empty")

    # Anything that is not the stored terse form goes to the lingo reader, so
    # a schedule can be typed the way Dane writes it.
    if not _looks_terse(raw):
        return parse_ring_lingo(raw).zones

    zones: list[tuple[int | None, float]] = []
    for i, chunk in enumerate([c for c in raw.split(",")], start=1):
        tok = chunk.strip().lower()
        if not tok:
            raise RingScheduleError(
                f"zone {i}: empty (a stray comma in \"{raw}\"?)")

        if "@" in tok:
            head, _, tail = tok.partition("@")
            head, tail = head.strip(), tail.strip()
        else:
            head, tail = "", tok        # bare "12" = uniform spacing

        try:
            spacing = float(tail)
        except ValueError:
            raise RingScheduleError(
                f"zone {i}: '{tail or tok}' is not a spacing in inches")
        if spacing <= 0:
            raise RingScheduleError(f"zone {i}: spacing must be more than 0")

        if head == "" or head in _BALANCE_WORDS:
            count: int | None = None
        else:
            try:
                count = int(float(head))
            except ValueError:
                raise RingScheduleError(
                    f"zone {i}: '{head}' is not a ring count")
            if count <= 0:
                raise RingScheduleError(f"zone {i}: ring count must be 1 or more")

        zones.append((count, spacing))

    bal = [i for i, (c, _) in enumerate(zones) if c is None]
    if len(bal) > 1:
        raise RingScheduleError(
            "only one balance zone is allowed (the rest need a ring count)")
    if bal and bal[0] != len(zones) - 1:
        raise RingScheduleError("the balance zone has to be the last one")
    return zones


def ring_positions(zones, run_in: float) -> list[tuple[float, float, int]]:
    """Place a parsed schedule along a vertical run, top down.

    Returns one (position_from_top_in, spacing, zone_index) per ring.  The
    first ring sits at the top of the run; each later zone picks up one of its
    own spacings below the previous zone's last ring, so a ring is never
    counted twice at a zone boundary.  The balance zone takes what is left.

    Both the barlist quantity and the elevation diagram read this, so the
    drawn rings and the counted rings cannot drift apart.
    """
    out: list[tuple[float, float, int]] = []
    pos: float | None = None            # position of the last ring placed

    for zi, (count, spacing) in enumerate(zones):
        if count is None:
            if pos is None:
                count = int(math.floor(run_in / spacing)) + 1
            else:
                count = int(math.floor((run_in - pos) / spacing))
            count = max(0, count)

        if pos is None:                 # first ring sits at the top of the run
            for k in range(count):
                out.append((k * spacing, spacing, zi))
            pos = (count - 1) * spacing if count else 0.0
        else:
            for k in range(1, count + 1):
                out.append((pos + k * spacing, spacing, zi))
            pos = pos + count * spacing

    return out


def rings_from_schedule(zones, run_in: float) -> list[tuple[int, float]]:
    """Ring count per zone, as [(qty, spacing), ...] top to bottom."""
    placed = ring_positions(zones, run_in)
    return [(sum(1 for _, _, z in placed if z == zi), spacing)
            for zi, (_, spacing) in enumerate(zones)]


_T13_REVIEW    = "T13 hook dims (6db seismic hook) pending the drawn bend chart"
def _spiral_review(end_turns: float) -> str:
    """Spiral review flag naming the finishing turns this run actually used.

    The 1 1/2 vs 2 finishing-turn convention is not confirmed, so the flag
    reports the value used rather than claiming a settled convention.
    """
    return ("spiral length = J x pi x OD pending the drawn chart "
            f"(finishing turns: {end_turns:g} each end as run; "
            "1 1/2 vs 2 convention pending confirmation)")


def _vert_len_in(p: Params) -> float:
    return p.cage_depth_ft * 12 - p.top_clear_in - p.bot_clear_in


def _cover_in(p: Params) -> float:
    """Side clearance to the ring (input; 3" default reproduces the gold OD)."""
    return float(getattr(p, "cover_in", _COVER_IN))


def _ring_dims(p: Params) -> tuple[float, float]:
    OD_in = p.hole_diameter_ft * 12 - 2 * _cover_in(p)
    ring_len = _PI * OD_in + _LAP_FT * 12
    return OD_in, ring_len


# ---------------------------------------------------------------------------
# V1 — vertical bars
# ---------------------------------------------------------------------------

def _read_ring_schedule(sched_txt: str) -> RingSchedule:
    """Parse a typed ring schedule (terse or shop lingo)."""
    return (parse_ring_lingo(sched_txt) if not _looks_terse(sched_txt)
            else RingSchedule(parse_ring_schedule(sched_txt)))


def transverse_spacings(p: Params) -> list[float]:
    """The spacings that actually govern the transverse steel, top down.

    Same facts rule_cage_hoops_standard generates from, so the validator can
    never check a different spacing than the one that placed the bars:
      Spiral         -> [pitch]
      ring_schedule  -> every zone that places at least one ring
      top zone       -> [tight zone spacing, balance spacing]
      otherwise      -> [ring_spacing_in]
    """
    if str(getattr(p, "transverse_type", "T3 Rings")) == "Spiral":
        return [float(p.ring_spacing_in)]
    sched_txt = str(getattr(p, "ring_schedule", "") or "").strip()
    if sched_txt:
        placed = rings_from_schedule(_read_ring_schedule(sched_txt).zones, _vert_len_in(p))
        return [float(sp) for n, sp in placed if n > 0]
    zone = float(getattr(p, "top_zone_len_in", 0.0))
    if zone > 0:
        return [float(getattr(p, "top_zone_spacing_in", 3.0)), float(p.ring_spacing_in)]
    return [float(p.ring_spacing_in)]


def rule_cage_verticals(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Verticals run the hole depth minus the top and bottom clearances."""
    depth_in = p.cage_depth_ft * 12
    bar_len  = _vert_len_in(p)
    qty      = int(p.vert_count)

    log.step(
        f"Vert bars (V1): length = {depth_in:.1f} − {p.top_clear_in:g} top clr "
        f"− {p.bot_clear_in:g} bot clr = {bar_len:.1f} in = {fmt_inches(bar_len)}",
        detail="hole depth − top clearance − bottom clearance (gold: 3 and 3)",
        source="CageRules",
    )
    log.step(
        f"Qty V1 = {qty}  (vert_count input)",
        detail="set by drilled shaft design / detailing standard",
        source="CageRules",
    )
    log.result("V1", f"{p.vert_bar_size} × {qty} @ {fmt_inches(bar_len)} [vert]",
               detail="longitudinal cage bars", source="CageRules")

    if str(getattr(p, "vert_hook", "None")) == "180 J-hook bottom":
        return [_vert_jhook_row(p, log, bar_len, qty)]

    return [BarRow(
        mark="V1",
        size=p.vert_bar_size,
        qty=qty,
        length_in=bar_len,
        shape="Str",
        notes="Cage verts, full depth less top and bottom clearance",
        source_rule="rule_cage_verticals",
    )]


_JHOOK_SHAPE_UNCONFIRMED = (
    "bend type not assigned: chart Type 1 is a straight bar with 180° hooks at BOTH ends "
    "(A, G, J); a single bottom J-hook is not confirmed as Type 1")
_JHOOK_CUT_UNVERIFIED = (
    "cut length withheld: no confirmed 180° bend deduction (shape_1 is a 90° table) and "
    "chart note 1 says A is not out-to-out on 180° hooks")
_JHOOK_DIM_UNRESOLVED = (
    "hook dimension not on the drawing ('STANDARD 180° J-HOOK' only); CRSI A/G, ACI 4db and "
    "estimator values are not established as the same dimension")


def _vert_jhook_drawn_leg_in(p: Params) -> float | None:
    """Hook leg A as drawn, or None. No default: an undrawn leg stays unresolved."""
    drawn = float(getattr(p, "vert_hook_leg_in", 0.0) or 0.0)
    return drawn if drawn > 0 else None


def _vert_jhook_row(p: Params, log: ReasoningLogger, main_in: float, qty: int) -> BarRow:
    """V1 with a 180° J-hook at the bottom. Representation only, never fabrication-ready:

    * the hooked bar, its qty and its known straight body B (depth − clearances) are kept;
    * a drawn hook leg is recorded as A with drawing provenance, an undrawn one stays blank;
    * the cut length is WITHHELD (0.0 -> BarRow.length_withheld) on both paths until the
      180° deduction and the single-hook shape convention are confirmed;
    * no bend type is claimed (chart Type 1 is two-hook).
    """
    leg = _vert_jhook_drawn_leg_in(p)
    parts = [f"vertical 180° J-hook: {_JHOOK_CUT_UNVERIFIED}"]
    if leg is None:
        parts.append(_JHOOK_DIM_UNRESOLVED)
    parts.append(_JHOOK_SHAPE_UNCONFIRMED)
    flag = "; ".join(parts) + ". Review required before fabrication"
    a_txt = f"A(={fmt_inches(leg)}, drawing)" if leg is not None else "A unresolved"
    log.warn(flag, source="CageRules")
    log.result("V1", f"{p.vert_bar_size} × {qty} @ (withheld) [vert, 180° J-hook]",
               detail=f"B = {fmt_inches(main_in)}; {a_txt}", source="CageRules")
    return BarRow(
        mark="V1", size=p.vert_bar_size, qty=qty, length_in=0.0,
        shape="Hook", bend_type="", leg_a_in=leg, leg_b_in=main_in,
        notes=f"Cage verts, 180° J-hook bottom: B(={fmt_inches(main_in)}), {a_txt}; cut length withheld",
        source_rule="rule_cage_verticals", review_flag=flag,
    )


# ---------------------------------------------------------------------------
# H1 — transverse steel: T3 rings / T13 rings / spiral
# ---------------------------------------------------------------------------

def rule_cage_hoops_standard(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Rings (T3 plain-lap or T13 hooked-lap) or one continuous spiral."""
    vert_len = _vert_len_in(p)
    OD_in, ring_len = _ring_dims(p)
    ttype = str(getattr(p, "transverse_type", "T3 Rings"))

    if OD_in <= 0:
        # Hole smaller than 2x cover — there is no ring to build. Emitting a
        # negative-diameter bar is worse than emitting nothing.
        log.warn(
            f"Ring OD = {p.hole_diameter_ft * 12:.1f} − 2×{_cover_in(p):g} cover "
            f"= {OD_in:.1f} in ≤ 0 — no transverse steel generated; "
            f"hole diameter must exceed twice the cover",
            source="CageRules",
        )
        return []

    log.step(
        f"Transverse OD = {p.hole_diameter_ft * 12:.1f} − 2×{_cover_in(p):g} cover "
        f"= {OD_in:.1f} in = {fmt_inches(OD_in)}",
        detail="hole diameter − 2×cover (3in default = gold)",
        source="CageRules",
    )
    # Inside diameter: bar dia = bar number / 8, taken off both sides
    # (Waldo 2026-07-26: 1'-6" OD with a #4 ring -> 1'-5" ID).
    ring_size = p.ring_bar_size   # a typed schedule may state its own
    db    = bar_diameter(ring_size)
    ID_in = OD_in - 2 * db
    log.step(
        f"Transverse ID = {fmt_inches(OD_in)} OD − 2×{db:g}\" "
        f"({ring_size} = {ring_size.lstrip('#')}/8) "
        f"= {fmt_inches(ID_in)}",
        detail="inside diameter — bar number / 8, both sides",
        source="CageRules",
    )

    if ttype == "Spiral":
        pitch = p.ring_spacing_in
        end_turns = float(getattr(p, "spiral_end_turns", _SPIRAL_END_TURNS))
        body_turns = vert_len / pitch
        J = math.ceil(body_turns + 2 * end_turns)
        length = J * _PI * OD_in
        log.step(
            f"Spiral: J = ⌈{vert_len:.0f} ÷ {pitch:g} + {2 * end_turns:g} "
            f"finishing⌉ = {J} turns",
            detail=f"body turns + {end_turns:g} finishing turns each end "
                   f"(ACI 318-19 §25.7.3.4 wants 1 1/2 to 2)",
            source="CageRules",
        )
        log.step(
            f"Spiral length = {J} × π × {OD_in:.1f} = {length:.0f} in = {fmt_inches(length)}",
            detail="one continuous bar, ≈ circumference per turn",
            source="CageRules",
        )
        log.result("H1", f"{ring_size} × 1 spiral @ {fmt_inches(length)}",
                   detail=f"pitch {pitch:g}\", {J} turns", source="CageRules")
        return [BarRow(
            mark="H1",
            size=ring_size,
            qty=1,
            length_in=length,
            shape="SPI",
            bend_type="SPI",
            leg_a_in=vert_len,          # A = spiral height
            leg_b_in=OD_in,             # B = OD
            leg_c_in=pitch,             # C = pitch
            # D/E/J are TURN COUNTS, not dimensions — the leg columns format
            # feet-inches (21 would render 1'-9"), so the counts live in notes.
            notes=f"Spiral @{pitch:g}\" pitch, {J} turns "
                  f"({end_turns:g} finishing each end)",
            source_rule="rule_cage_hoops_standard",
            review_flag=_spiral_review(end_turns),
        )]

    # Rings — T3 (plain lap, gold) or T13 (hooked lap)
    sched_txt = str(getattr(p, "ring_schedule", "") or "").strip()
    zone     = float(getattr(p, "top_zone_len_in", 0.0))
    zone_sp  = float(getattr(p, "top_zone_spacing_in", 3.0))

    if sched_txt:
        # Typed schedule wins over the legacy zone fields, so saved jobs that
        # have no schedule keep generating exactly what they always did.
        spec   = _read_ring_schedule(sched_txt)
        zones  = spec.zones
        placed = rings_from_schedule(zones, vert_len)
        qty    = sum(n for n, _ in placed)
        # "2 extra rings top and bottom" is 2 at each end, the same reading the
        # spiral finishing turns already use.
        if spec.extras_each_end:
            qty += spec.extras_each_end * 2
        if spec.size:
            # "#3 ties @9oc" states the bar; the schedule wins over the picker.
            ring_size = spec.size
        parts  = " + ".join(f"{n}@{sp:g}\"" for n, sp in placed)
        log.step(
            f"Qty H1 = {parts} = {qty}",
            detail=f'schedule "{sched_txt}" read top down along the '
                   f'{fmt_inches(vert_len)} run',
            source="CageRules",
        )
        if any(n == 0 for n, _ in placed):
            log.warn(f'Ring schedule "{sched_txt}" runs past the '
                     f'{fmt_inches(vert_len)} cage — a zone placed no rings')
        sched_note = ", ".join(f"{n}@{sp:g}\" oc" for n, sp in placed)
        if spec.extras_each_end:
            sched_note += f", +{spec.extras_each_end} extra each end"
    elif zone > 0:
        # Two-tier schedule: rings @zone_sp through the tight top zone
        # (inclusive of the zone boundary), then @ring_spacing below it.
        # Gold pattern "first 6in @3oc then @12oc" (VistaProgram pier cages).
        n_tight = math.floor(zone / zone_sp) + 1
        n_rest  = math.floor((vert_len - zone) / p.ring_spacing_in)
        qty = n_tight + n_rest
        log.step(
            f"Qty H1 = (⌊{zone:g} ÷ {zone_sp:g}⌋+1) tight + "
            f"⌊({vert_len:.0f} − {zone:g}) ÷ {p.ring_spacing_in:g}⌋ below "
            f"= {n_tight} + {n_rest} = {qty}",
            detail=f"first {zone:g}\" @{zone_sp:g}oc then @{p.ring_spacing_in:g}oc — gold pier schedule",
            source="CageRules",
        )
    else:
        qty = math.floor(vert_len / p.ring_spacing_in) + 1
        log.step(
            f"Qty H1 = ⌊{vert_len:.0f} ÷ {p.ring_spacing_in:g}⌋ + 1 = {qty}",
            detail="floor(vert run / spacing) + 1 — gold (16oc example)",
            source="CageRules",
        )
    if not sched_txt:
        sched_note = (f"first {zone:g}\" @{zone_sp:g}oc then @{p.ring_spacing_in:g}\" oc"
                      if zone > 0 else f"@{p.ring_spacing_in:g}\" oc")

    if ttype == "T13 Rings":
        hook = max(6 * bar_diameter(ring_size), 3.0)
        length = ring_len + 2 * hook
        log.step(
            f"T13 ring = π×{OD_in:.1f} + {_LAP_FT * 12:.0f} lap + 2×{hook:.2f} hooks "
            f"= {length:.1f} in = {fmt_inches(length)}",
            detail="lapped ring with 135° hooks, A=G=6db (ACI Table 25.3.2)",
            source="CageRules",
        )
        log.result("H1", f"{ring_size} × {qty} @ {fmt_inches(length)} [T13 ring]",
                   detail=f"hooked rings {sched_note}", source="CageRules")
        return [BarRow(
            mark="H1",
            size=ring_size,
            qty=qty,
            length_in=length,
            shape="Rng",
            bend_type="T13",
            leg_c_in=OD_in,             # C = diameter (T13 chart)
            leg_k_in=_LAP_FT * 12,      # K = lap
            leg_a_in=hook,              # A = hook
            leg_g_in=hook,              # G = hook
            notes=f"T13 rings {sched_note}, {fmt_inches(OD_in)} OD, "
                  f"3'-0\" lap, hooked",
            source_rule="rule_cage_hoops_standard",
            review_flag=_T13_REVIEW,
        )]

    # T3 (default; matches every gold)
    log.step(
        f"T3 ring = π×{OD_in:.1f} + {_LAP_FT * 12:.0f} lap = {ring_len:.1f} in"
        f" = {fmt_inches(ring_len)}",
        detail="plain lapped ring, no hooks — gold",
        source="CageRules",
    )
    log.result("H1", f"{ring_size} × {qty} @ {fmt_inches(ring_len)} [T3 ring]",
               detail=f"rings {sched_note}", source="CageRules")
    return [BarRow(
        mark="H1",
        size=ring_size,
        qty=qty,
        length_in=ring_len,
        shape="Rng",
        bend_type="T3",
        leg_o_in=OD_in,                 # O = diameter (T3 chart)
        leg_k_in=_LAP_FT * 12,          # K = lap
        notes=f"T3 rings {sched_note}, {fmt_inches(OD_in)} OD, 3'-0\" lap",
        source_rule="rule_cage_hoops_standard",
    )]


# ---------------------------------------------------------------------------
# Z-bar rack brace (bend type 30) — shared by both cage templates
# ---------------------------------------------------------------------------

_SQRT2 = math.sqrt(2.0)

_Z_BRACE_REVIEW = ("Z-bar brace: step = factor x cage height and the 45deg "
                   "C = step x sqrt(2) are a rule of thumb (.25 or .33) "
                   "— B/D split and K tail pending a worked example")


def z_brace_dims(span: float, tail: float, height: float,
                 factor: float) -> dict[str, float]:
    """Bend-type-30 legs for an anti-racking Z brace.

    The brace crosses the cage as two flat runs joined by a 45 degree
    diagonal, so with a rise H the diagonal is H x sqrt(2) and it eats H of
    horizontal travel:

        H (step)  = factor x cage height
        C (diag)  = H x sqrt(2)            -- the a^2 + b^2 = c^2 leg
        B, D      = the two flat runs, (span - H) / 2 each
        K (tail)  = same tail the U-bar brace uses
        O         = overall span (unchanged from the U-bar top)

    Stock = B + C + D + K.
    """
    step = round(factor * height, 2)
    diag = round(step * _SQRT2, 2)
    flat = max((span - step) / 2.0, 0.0)
    return {"O": span, "H": step, "C": diag, "B": flat, "D": flat, "K": tail}


def z_brace_row(p: Params, log: ReasoningLogger, *, span: float, tail: float,
                height: float, rule: str, source: str) -> list[BarRow]:
    """Build the Z-bar (type 30) brace row for either cage template."""
    qty    = int(getattr(p, "brace_count", 2.0))
    factor = float(getattr(p, "brace_step_factor", 0.25))
    d      = z_brace_dims(span, tail, height, factor)
    stock  = d["B"] + d["C"] + d["D"] + d["K"]

    # factor x height can exceed the span the brace actually crosses, which
    # collapses both flats to zero (a pure diagonal, not a Z).  Say so rather
    # than emitting a degenerate bar.
    if d["H"] >= span:
        log.warn(
            f"Z-bar step {fmt_inches(d['H'])} ({factor:g} × {height:.0f}\") is "
            f"wider than the {fmt_inches(span)} the brace spans — the flats "
            f"collapse to zero. The step basis is unconfirmed; check it "
            f"against a worked brace before using this bar.",
            detail="Z-bar step basis pending Dane",
            source=source,
        )

    log.step(
        f"Z-bar brace (type 30): step H = {factor:g} × {height:.0f}\" cage "
        f"height = {fmt_inches(d['H'])}; 45° diagonal C = H×√2 = "
        f"{fmt_inches(d['C'])}; flats B = D = ({span:.1f} − {d['H']:.1f})/2 = "
        f"{fmt_inches(d['B'])}; tail K = {fmt_inches(d['K'])}",
        detail="anti-racking diagonal — Waldo's 45° rule, pending Dane",
        source=source,
    )
    log.result("B1", f"{_BRACE_BAR} × {qty} @ {fmt_inches(stock)} [Z brace]",
               detail=f"type 30, O = {fmt_inches(d['O'])}", source=source)

    return [BarRow(
        mark="B1",
        size=_BRACE_BAR,
        qty=qty,
        length_in=stock,
        shape="Z",
        bend_type="30",
        # Bend type 30 columns are B/C/D/H/K/O.  BarRow has no H field, so
        # the centre step rides in the notes (same dodge the spiral uses for
        # its turn counts) — add leg_h_in if Dane wants H in the chart.
        leg_b_in=d["B"], leg_c_in=d["C"], leg_d_in=d["D"],
        leg_k_in=d["K"], leg_o_in=d["O"],
        notes="Z-bar rack brace, 45° crank",
        source_rule=rule,
        review_flag=_Z_BRACE_REVIEW,
    )]


# ---------------------------------------------------------------------------
# B1 — rack braces (shipping/handling stiffeners)
# ---------------------------------------------------------------------------

def rule_cage_rack_braces(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """#4 braces stiffening the cage; count is an input (gold shows 2).

    Shape is an input: the gold-verified U-bar (bend type 2), or the
    anti-racking Z-bar (bend type 30) — a 45 degree crank whose diagonal
    C = step x sqrt(2), with the step taken as a fraction of cage height.
    """
    qty = int(getattr(p, "brace_count", 2.0))
    if qty <= 0:
        log.step("Rack braces: count 0 — skipped", source="CageRules")
        return []

    OD_in, _ = _ring_dims(p)
    if OD_in <= 1.0:
        log.warn(f"Ring OD {OD_in:.1f} in ≤ 1 in — no rack braces generated",
                 source="CageRules")
        return []
    top  = OD_in - 1.0
    legs = float(getattr(p, "brace_leg_in", _BRACE_LEG_IN))
    length = top + 2 * legs

    if str(getattr(p, "brace_type", "U-bar")) == "Z-bar":
        return z_brace_row(p, log, span=top, tail=legs,
                           height=_vert_len_in(p),
                           rule="rule_cage_rack_braces", source="CageRules")

    log.step(
        f"Rack braces (B1): top = OD − 1\" = {fmt_inches(top)}, "
        f"legs = {fmt_inches(legs)} × 2, stock = {fmt_inches(length)}",
        detail=f"{qty} per cage — shipping/handling brace (gold; OD−1 pending Dane)",
        source="CageRules",
    )
    log.result("B1", f"{_BRACE_BAR} × {qty} @ {fmt_inches(length)} [rack brace]",
               detail="U-bar cage brace", source="CageRules")

    return [BarRow(
        mark="B1",
        size=_BRACE_BAR,
        qty=qty,
        length_in=length,
        shape="U",
        bend_type="2",
        leg_a_in=legs,
        leg_b_in=top,
        leg_g_in=legs,
        notes=f"Rack braces, {fmt_inches(legs)} legs",
        source_rule="rule_cage_rack_braces",
        review_flag=_BRACE_REVIEW,
    )]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_cage(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Checks: cover, ring spacing/pitch, vert count, buildable OD."""
    OD_in, _ = _ring_dims(p)

    cover = _cover_in(p)
    if cover < 3.0:
        log.warn(
            f"Cover {cover:g} in < 3 in — ACI Table 20.6.1.3.1 wants 3\" for "
            f"concrete cast against and permanently in contact with earth",
            detail="ACI 318-19 Table 20.6.1.3.1",
            source="Validator",
        )
    else:
        log.ok(
            f"Cover {cover:g} in (cast against earth)  [ACI Table 20.6.1.3.1]",
            detail="ACI 318-19 Table 20.6.1.3.1",
            source="Validator",
        )

    # Validate the spacing(s) that actually placed the bars (CAGE_SPACING_
    # VALIDATION_STALE_DEFAULT: a typed schedule used to be checked against
    # the unused ring_spacing_in default of 16").
    spacings = transverse_spacings(p)
    shown = " / ".join(f"{s:g}" for s in spacings) if spacings else "none"
    widest = max(spacings) if spacings else 0.0
    if str(getattr(p, "transverse_type", "")) == "Spiral" and widest > 3.0:
        # ACI 25.7.3.1: clear spiral pitch <= 3" — flag anything looser.
        log.warn(
            f"Spiral pitch {widest:g} in > 3 in — check ACI §25.7.3.1 "
            f"(max 3\" clear pitch)",
            detail="ACI 318-19 §25.7.3.1",
            source="Validator",
        )
    elif widest > 18.0:
        log.warn(
            f"Ring spacing {widest:g} in > 18 in — check ACI §26.7.2 "
            f"(spacings used: {shown} in)",
            detail="ACI 318-19 §26.7.2 — stirrup/tie max spacing",
            source="Validator",
        )
    else:
        log.ok(
            f"Transverse spacing {shown} in  [ACI §26.7.2]",
            detail="ACI 318-19 §26.7.2 — spacing(s) that placed the bars",
            source="Validator",
        )

    if int(p.vert_count) < 4:
        log.warn(
            f"Vert count {int(p.vert_count)} < 4 — practical cage minimum is 4 bars",
            detail="ACI 318-19 §18.8.5 (min bars for ductility)",
            source="Validator",
        )
    else:
        log.ok(
            f"Vert count {int(p.vert_count)} ≥ 4  [ACI §18.8.5]",
            detail="ACI 318-19 §18.8.5",
            source="Validator",
        )

    if OD_in < 6.0:
        log.warn(
            f"Ring OD {OD_in:.1f} in < 6 in — cage may be too small to build",
            detail="Practical cage limit — verify hole diameter and cover",
            source="Validator",
        )
    else:
        log.ok(
            f"Ring OD {OD_in:.1f} in = {fmt_inches(OD_in)}  [geometry OK]",
            detail="OD = hole_diameter_in − 2×3in cover",
            source="Validator",
        )

    return []
