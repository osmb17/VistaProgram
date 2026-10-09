"""Read a circular-cage callout written the way a pier note or Dane writes it.

One box, any order, and the form fills itself:

    24" Diameter Concrete Pier, 5' Emb., (6) #5 Vertical Bars,
    #3 Rings @ 12" O.C., (3) #3 Rings @ 3" O.C. Top

    3#3 rings in top 6 inches, then after #3 rings at 12oc w/10 #5 vert bars

    36in shaft 20ft deep, 12-#8 verticals, #4 spiral @ 6" pitch, 2 rack braces

Each recognised phrase is blanked out of a working copy so it cannot be
misread by the next matcher -- in particular so the "#5" on the verticals
never becomes the ring size. Whatever is left that talks about rings, ties or
a spacing goes to the ring-schedule reader in cage_rules.

Returns the field values it understood, plus what it could not place, so the
app can say "understood: ..." and the user can see what still needs typing.
"""

from __future__ import annotations

import re

from vistadetail.engine.rules.cage_rules import (
    RingScheduleError, parse_ring_lingo,
)

_NUM = r"(\d+(?:\.\d+)?)"
_IN  = r"(?:\"|''|in\b|inch(?:es)?\b)"
_FT  = r"(?:'|ft\b|feet\b|foot\b)"

# ── diameter ──────────────────────────────────────────────────────────────
_DIA_RES = [
    # 24" dia / 24in diameter / 24" round / 24" pier / 24" shaft / 24" hole
    re.compile(rf"{_NUM}\s*{_IN}?\s*(?:dia(?:meter)?|round|ø|pier|shaft|hole|caisson|wide)\b", re.I),
    # 3ft dia / 3' hole / 3 ft wide
    re.compile(rf"{_NUM}\s*{_FT}\s*(?:dia(?:meter)?|round|hole|shaft|wide)\b", re.I),
    # dia 24 / diameter: 24" / dia = 2'
    re.compile(rf"\b(?:dia(?:meter)?)\s*[:=]?\s*{_NUM}\s*({_IN}|{_FT})?", re.I),
]
# ── depth / embedment ────────────────────────────────────────────────────
_DEPTH_RES = [
    # 5' emb / 10ft deep / 6' long / 20 ft tall
    re.compile(rf"{_NUM}\s*{_FT}\s*(?:emb\w*|deep|depth|tall|long|high|cage)\b", re.I),
    # 60" deep
    re.compile(rf"{_NUM}\s*{_IN}\s*(?:emb\w*|deep|depth|tall|long)\b", re.I),
    # depth 10' / emb: 5 / 5 embedment
    re.compile(rf"\b(?:depth|deep|emb\w*|embedment)\s*[:=]?\s*{_NUM}\s*({_IN}|{_FT})?", re.I),
    # 24" dia x 10'  (the x after a diameter)
    re.compile(rf"\bx\s*{_NUM}\s*{_FT}", re.I),
]
# ── verticals ───────────────────────────────────────────────────────────
_VERT_RES = [
    # (6) #5 vertical bars / 10 #5 vert bars / 12-#8 verticals / 6 #5 verts
    re.compile(r"\(?(\d+)\)?\s*-?\s*#\s*(\d+)\s*(?:vert\w*|long\w*|bars?\s+vert\w*)", re.I),
    # #5 x 6 verts / #5 verts x 6
    re.compile(r"#\s*(\d+)\s*(?:vert\w*|long\w*)?\s*[x×]\s*(\d+)\s*(?:vert\w*|long\w*)?", re.I),
    # 6 verts #5
    re.compile(r"\(?(\d+)\)?\s*(?:vert\w*|long\w*)\s*(?:bars?)?\s*#\s*(\d+)", re.I),
]
# ── braces / spiral / cover ─────────────────────────────────────────────
_BRACE_RE  = re.compile(r"(\d+)\s*(?:rack\s*)?braces?\b", re.I)
_SPIRAL_RE = re.compile(
    rf"#\s*(\d+)\s*spiral\s*(?:@|at)?\s*{_NUM}?\s*{_IN}?\s*(?:pitch)?", re.I)
_SPIRAL2_RE = re.compile(
    rf"spiral\s*(?:@|at)?\s*{_NUM}\s*{_IN}?\s*(?:pitch)?", re.I)
# "2 1/2\" CLR" / "2-1/2\" clear": a whole number and a fraction.
_FRAC = r"(\d+(?:\.\d+)?(?:[\s-]+\d+/\d+)?|\d+/\d+)"
_COVER_RE  = re.compile(rf"(?<![\d/]){_FRAC}\s*{_IN}?\s*(?:clr|clear(?:ance)?|cover)\b", re.I)


def _frac_value(tok: str) -> float:
    """'2 1/2' / '2-1/2' / '1/2' / '3' -> inches."""
    parts = re.split(r"[\s-]+", tok.strip())
    total = 0.0
    for p in parts:
        if "/" in p:
            n, d = p.split("/")
            total += float(n) / float(d)
        elif p:
            total += float(p)
    return total

_RINGISH = re.compile(r"rings?|ties?|hoops?|@|\boc\b|o\.c\.", re.I)


def _blank(text: str, m: re.Match) -> str:
    return text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]


def _first(res, text):
    for r in res:
        m = r.search(text)
        if m:
            return m
    return None


def parse_cage_lingo(text: str) -> dict:
    """Return {"fields": {...}, "understood": [...], "unparsed": str}.

    fields carry engine input names: hole_diameter_ft, cage_depth_ft,
    vert_count, vert_bar_size, ring_bar_size, ring_schedule, brace_count,
    transverse_type, ring_spacing_in, cover_in -- only the ones found.
    """
    raw = (text or "").strip()
    fields: dict = {}
    understood: list[str] = []
    work = raw

    # Diameter. Inches unless a foot unit is present.
    m = _first(_DIA_RES, work)
    if m:
        val = float(m.group(1))
        unit = (m.group(2) if m.re is _DIA_RES[2] and m.lastindex and m.lastindex >= 2
                else m.group(0))
        in_feet = bool(re.search(_FT, unit or "", re.I)) and not re.search(_IN, unit or "", re.I)
        dia_ft = val if in_feet else val / 12.0
        fields["hole_diameter_ft"] = round(dia_ft, 4)
        understood.append(f"{val:g}{'ft' if in_feet else chr(34)} diameter")
        work = _blank(work, m)

    # Depth. Feet unless an inch unit is present.
    m = _first(_DEPTH_RES, work)
    if m:
        val = float(m.group(1))
        seg = m.group(0)
        in_inches = bool(re.search(_IN, seg, re.I)) and not re.search(_FT, seg, re.I)
        depth_ft = val / 12.0 if in_inches else val
        fields["cage_depth_ft"] = round(depth_ft, 4)
        understood.append(f"{depth_ft:g}ft deep")
        work = _blank(work, m)

    # Verticals: count + size.
    m = _first(_VERT_RES, work)
    if m:
        if m.re is _VERT_RES[1]:
            size, count = int(m.group(1)), int(m.group(2))
        else:
            count, size = int(m.group(1)), int(m.group(2))
        fields["vert_count"] = count
        fields["vert_bar_size"] = f"#{size}"
        understood.append(f"{count} #{size} verts")
        work = _blank(work, m)

    # Rack braces.
    m = _BRACE_RE.search(work)
    if m:
        fields["brace_count"] = int(m.group(1))
        understood.append(f"{m.group(1)} braces")
        work = _blank(work, m)

    # Spiral: size and pitch.
    m = _SPIRAL_RE.search(work) or _SPIRAL2_RE.search(work)
    if m:
        fields["transverse_type"] = "Spiral"
        if m.re is _SPIRAL_RE:
            fields["ring_bar_size"] = f"#{int(m.group(1))}"
            pitch = m.group(2)
        else:
            pitch = m.group(1)
        if pitch:
            fields["ring_spacing_in"] = float(pitch)
        understood.append(f"spiral" + (f" @{float(pitch):g}\" pitch" if pitch else ""))
        work = _blank(work, m)

    # Cover.
    m = _COVER_RE.search(work)
    if m:
        cover = _frac_value(m.group(1))
        fields["cover_in"] = cover
        understood.append(f"{cover:g}\" cover")
        work = _blank(work, m)

    # Whatever is left that talks about rings goes to the ring reader.
    rest = re.sub(r"\s+", " ", work).strip(" ,;")
    if rest and _RINGISH.search(rest) and "transverse_type" not in fields:
        # Blanking leaves empty clauses and stray words ("Concrete Pier",
        # "Bars Equally Spaced"); only clauses that actually talk about rings
        # or a spacing go on to the ring reader.
        clauses = [c.strip() for c in rest.split(",")]
        clauses = [c for c in clauses if c and _RINGISH.search(c)]
        cleaned = ", ".join(clauses)
        # "(3) #3 rings" -> "3 #3 rings"; the ring reader wants a bare count.
        # "(3)-#3 hoops" -> "3 #3 hoops" as well.
        cleaned = re.sub(r"\((\d+)\)\s*-?\s*", r"\1 ", cleaned)
        cleaned = re.sub(r"\bo\.c\.", "oc", cleaned, flags=re.I)
        try:
            spec = parse_ring_lingo(cleaned)
            fields["ring_schedule"] = _terse(spec.zones, spec.extras_each_end)
            if spec.size:
                fields["ring_bar_size"] = spec.size
            understood.append(_describe(spec))
            rest = ""
        except RingScheduleError as e:
            understood.append(f"rings: could not read ({e})")

    return {"fields": fields, "understood": understood, "unparsed": rest}


def _terse(zones, extras) -> str:
    """Store the schedule in the box's own short form."""
    parts = []
    for count, sp in zones:
        sp_s = f"{sp:g}"
        parts.append(f"bal@{sp_s}" if count is None else f"{count}@{sp_s}")
    s = ", ".join(parts)
    if extras:
        s = f"{extras} extra rings top and bottom, " + s
    return s


def _describe(spec) -> str:
    bits = []
    for count, sp in spec.zones:
        bits.append(f"rest @{sp:g}\"" if count is None else f"{count} @{sp:g}\"")
    s = "rings " + ", then ".join(bits)
    if spec.size:
        s = f"{spec.size} " + s
    if spec.extras_each_end:
        s += f", +{spec.extras_each_end} each end"
    return s
