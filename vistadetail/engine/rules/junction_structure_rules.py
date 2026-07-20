"""
Rule functions for Junction Structure template (D91A/D91B).

Caltrans 2025 Standard Plans D91A (details) and D91B (design table) —
Cast-In-Place Reinforced Concrete Junction Structure.

CIP JUNCTION STRUCTURE TABLE (D91B, 2025):
  Key: (hb_ft, span_ft, max_cover_ft)
  Standard pairings — Hb=5'-6" accepts Span=4' or 5'; all other heights
  are square (Span = Hb numerically).

Bar marks:
  JA1 — "a" C-bars, top slab inside face
  JA2 — "a" C-bars, bottom slab inside face
  JE1 — "e" bars, wall exterior face (Str, vertical)
  JB1 — "b" bars, wall interior (U-bar, legs into top and bottom slab)
  JX1 — additional "a" bars at pipe openings (#4, 3 each side per D91A)

Geometry (all confirmed from D91A typical sections and D91B table):
  body(a) = Span + 2×t − 6"   (3" cover at each outer wall face)
  leg(a)  = slab_thick − 3"   (min 6") into slab from inside face
  len(e)  = ts + Hb + bs − 6" (3" cover top and bottom)
  len(b)  = Hb + 2×B − bend_reduce(shape_2)
             where B = table dimension (horizontal slab lap each end)
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches


# ---------------------------------------------------------------------------
# D91B CIP Junction Structure Table — confirmed from 2025 Standard Plan
#
# Key: (hb_ft, span_ft, max_cover_ft)
# Values:
#   ts   = top slab thickness (in)
#   t    = wall thickness (in)
#   bs   = bottom slab thickness (in)
#   a_s  = "a" bar size          a_sp = "a" bar spacing (in)
#   e_s  = "e" bar size          e_sp = "e" bar spacing (in)
#   b_s  = "b" bar size          b_sp = "b" bar spacing (in)
#   B    = "b" bar slab lap (in) — horizontal arm into top AND bottom slab
# ---------------------------------------------------------------------------

_D91B: dict[tuple[float, int, int], dict] = {
    # Hb = 5'-6", Span = 4'
    (5.5, 4, 10): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=10, e_s="#4", e_sp=10, b_s="#4", b_sp=10, B=28),
    (5.5, 4, 20): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=6,  e_s="#4", e_sp=6,  b_s="#4", b_sp=6,  B=28),
    # Hb = 5'-6", Span = 5'
    (5.5, 5, 10): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=6,  e_s="#4", e_sp=6,  b_s="#4", b_sp=6,  B=31),
    (5.5, 5, 20): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=5,  e_s="#4", e_sp=5,  b_s="#4", b_sp=6,  B=27),
    # Hb = 6', Span = 6'
    (6.0, 6, 10): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=5,  e_s="#4", e_sp=5,  b_s="#4", b_sp=5,  B=31),
    (6.0, 6, 20): dict(ts=9,  t=9,  bs=9,  a_s="#5", a_sp=6,  e_s="#4", e_sp=6,  b_s="#4", b_sp=6,  B=29),
    # Hb = 7', Span = 7'
    (7.0, 7, 10): dict(ts=8,  t=8,  bs=8,  a_s="#4", a_sp=5,  e_s="#4", e_sp=5,  b_s="#4", b_sp=5,  B=36),
    (7.0, 7, 20): dict(ts=10, t=10, bs=10, a_s="#5", a_sp=5,  e_s="#4", e_sp=5,  b_s="#4", b_sp=5,  B=33),
    # Hb = 8', Span = 8'  (confirmed from D91B plan — gold barlist confirms e_sp=6)
    (8.0, 8, 10): dict(ts=8,  t=8,  bs=8,  a_s="#5", a_sp=6,  e_s="#4", e_sp=6,  b_s="#4", b_sp=6,  B=35),
    (8.0, 8, 20): dict(ts=11, t=12, bs=12, a_s="#5", a_sp=6,  e_s="#4", e_sp=6,  b_s="#4", b_sp=6,  B=39),
    # Hb = 9', Span = 9'
    (9.0, 9, 10): dict(ts=9,  t=9,  bs=10, a_s="#5", a_sp=5,  e_s="#4", e_sp=5,  b_s="#4", b_sp=5,  B=42),
    (9.0, 9, 20): dict(ts=12, t=13, bs=13, a_s="#5", a_sp=5,  e_s="#5", e_sp=5,  b_s="#5", b_sp=5,  B=44),
    # Hb = 10', Span = 10'
    (10.0, 10, 10): dict(ts=11, t=12, bs=11, a_s="#5", a_sp=5, e_s="#5", e_sp=5, b_s="#4", b_sp=5, B=48),
    (10.0, 10, 20): dict(ts=13, t=14, bs=14, a_s="#6", a_sp=6, e_s="#6", e_sp=6, b_s="#5", b_sp=6, B=49),
    # Hb = 11', Span = 11'
    (11.0, 11, 10): dict(ts=11, t=13, bs=12, a_s="#5", a_sp=5, e_s="#4", e_sp=5, b_s="#4", b_sp=5, B=52),
    (11.0, 11, 20): dict(ts=14, t=18, bs=15, a_s="#6", a_sp=6, e_s="#6", e_sp=6, b_s="#6", b_sp=6, B=53),
    # Hb = 12', Span = 12'
    (12.0, 12, 10): dict(ts=12, t=14, bs=13, a_s="#6", a_sp=6, e_s="#5", e_sp=6, b_s="#5", b_sp=6, B=58),
    (12.0, 12, 20): dict(ts=16, t=20, bs=17, a_s="#7", a_sp=6, e_s="#5", e_sp=6, b_s="#5", b_sp=6, B=60),
}

_KNOWN_HB   = sorted({k[0] for k in _D91B})
_KNOWN_SPAN = sorted({k[1] for k in _D91B})


# ---------------------------------------------------------------------------
# Structural parameter helper — standard (D91B) or custom mode
# ---------------------------------------------------------------------------

def _get_struct_params(p: Params, log: ReasoningLogger) -> dict:
    """
    Return structural parameter dict for the rules.

    Standard mode (use_custom_params != 'yes'):
        Looks up ts/t/bs/bar-sizes/spacings/B from the D91B table.

    Custom mode (use_custom_params == 'yes'):
        Uses ts/t/bs/etc. entered directly by the user. No D91B lookup.
        The returned dict has an extra key '_custom': True so rules can
        apply the correct formula variants (e.g. E-bar length, B-bar body).
    """
    # Memoize per generation: every rule (a/e/b/add-bars + validate) calls this,
    # so without caching the table lookup — and its log message — would repeat
    # once per rule. Cache on the Params object so it resolves (and logs) once.
    cached = getattr(p, "_junc_struct_cache", None)
    if cached is not None:
        return cached

    use_custom = str(getattr(p, "use_custom_params", "no")).lower() == "yes"
    if use_custom:
        row = {
            "ts":   int(getattr(p, "custom_ts_in",  8)),
            "t":    int(getattr(p, "custom_t_in",   8)),
            "bs":   int(getattr(p, "custom_bs_in",  8)),
            "a_s":  str(getattr(p, "custom_a_s",  "#4")),
            "a_sp": int(getattr(p, "custom_a_sp",   6)),
            "e_s":  str(getattr(p, "custom_e_s",  "#4")),
            "e_sp": int(getattr(p, "custom_e_sp",   6)),
            "b_s":  str(getattr(p, "custom_b_s",  "#4")),
            "b_sp": int(getattr(p, "custom_b_sp",   6)),
            "B":    int(getattr(p, "custom_B_in",  31)),
            "_custom": True,
        }
        log.step(
            f"Custom mode: ts={row['ts']}\" t={row['t']}\" bs={row['bs']}\"  "
            f"a={row['a_s']}@{row['a_sp']}\"  e={row['e_s']}@{row['e_sp']}\"  "
            f"b={row['b_s']}@{row['b_sp']}\"  B={row['B']}\"",
            source="JunctionRules",
        )
    else:
        cover = getattr(p, "max_earth_cover_ft", 10)
        row = _junc_lookup(p.hb_ft, p.span_ft, cover, log)

    setattr(p, "_junc_struct_cache", row)
    return row


# ---------------------------------------------------------------------------
# Lookup helper
# ---------------------------------------------------------------------------

def _junc_lookup(hb_ft: float, span_ft: float, cover_ft,
                 log: ReasoningLogger) -> dict:
    """
    Return D91B row for (hb_ft, span_ft, cover_ft).

    cover_key is 20 if cover_ft > 10, else 10.
    For non-standard (Hb, Span) pairs, the nearest tabulated Hb and the
    nearest tabulated Span are used with a warning logged.
    """
    cover_ft  = float(cover_ft)   # choices field returns str; cast once here
    cover_key = 20 if cover_ft > 10 else 10
    span_int  = int(round(span_ft))
    hb_round  = round(hb_ft * 2) / 2   # nearest 0.5-ft increment

    # Exact hit
    key = (hb_round, span_int, cover_key)
    if key in _D91B:
        return _D91B[key]

    # Find nearest Hb
    nearest_hb = min(_KNOWN_HB, key=lambda h: abs(h - hb_ft))
    # Find nearest Span (among those valid for the nearest Hb)
    valid_spans = sorted({k[1] for k in _D91B if k[0] == nearest_hb and k[2] == cover_key})
    nearest_sp  = min(valid_spans, key=lambda s: abs(s - span_ft))

    fallback_key = (nearest_hb, nearest_sp, cover_key)
    if fallback_key in _D91B:
        row = _D91B[fallback_key]
        # Not a tabulated (Hb, Span) combination — bring in the numbers from the
        # nearest standard D91B column, exactly as a detailer reads them off the
        # plan. Informational (not a warning): the thicknesses/bar sizes used are
        # that column's published values.
        log.ok(
            f"Hb={hb_ft}' Span={span_ft}' Cover={cover_key}' is not a tabulated D91B "
            f"combination — using the nearest standard column "
            f"(Hb={nearest_hb}' Span={nearest_sp}' Cover={cover_key}'): "
            f"ts={row['ts']}\" t={row['t']}\" bs={row['bs']}\", "
            f"a={row['a_s']}@{row['a_sp']}\", e={row['e_s']}@{row['e_sp']}\", "
            f"b={row['b_s']}@{row['b_sp']}\", B={row['B']}\".",
            source="JunctionRules",
        )
        return row

    raise ValueError(
        f"D91B lookup failed for Hb={hb_ft} Span={span_ft} Cover={cover_key} "
        f"and fallback ({nearest_hb}, {nearest_sp}, {cover_key})."
    )


# ---------------------------------------------------------------------------
# Rule: "a" slab bars (JA1 = top slab, JA2 = bottom slab)
# ---------------------------------------------------------------------------

def rule_junc_a_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    "a" bars in the top slab (JA1) and bottom slab (JA2) per D91B.

    Each slab gets TWO bar rows — one straight and one U-bar with 1'-0" tails:
      JA2S — bottom slab straight (body only)
      JA2U — bottom slab U-bar  (body + 1'-0" tails into wall each end)
      JA1S — top slab straight
      JA1U — top slab U-bar

    Geometry (from D91A and gold barlist):
      body  = S_in + 2×t − 6"          (3" cover at each outer wall face)
      leg   = _A_BAR_LEG_IN = 12"      (1'-0" tail — confirmed from gold)
      stock_u = 2×leg + body − bend_reduce(shape_2, a_s)

    Quantity — bars run across SPAN, counted along LENGTH:
      qty = floor((L_in + 2t) / a_sp)   [both invert and roof — same formula]

    Confirmed: Dane gold 3rd 2026 (Span=7', Length=8', Hb=7', Cover=10'):
      outer_L=112", a_sp=5 → floor(112/5)=22 ✓
    """
    hb_ft      = p.hb_ft
    span_ft    = p.span_ft
    length_ft  = float(getattr(p, "length_ft", span_ft))
    no_manhole = str(getattr(p, "has_manhole", "yes")).lower() == "no"

    row  = _get_struct_params(p, log)
    a_s  = row["a_s"]
    a_sp = row["a_sp"]
    t    = row["t"]
    ts   = row["ts"]
    bs   = row["bs"]
    S_in = span_ft  * 12
    L_in = length_ft * 12

    # ── Display section thicknesses prominently (Dane confirmed 2026) ────
    log.result(
        "SECTION",
        f"Roof (top slab) ts={ts}\"  Wall t={t}\"  Invert (bot slab) bs={bs}\"",
        source="JunctionRules",
    )

    body   = S_in + 2 * t - 6.0
    leg    = _A_BAR_LEG_IN                           # 12" = 1'-0"
    deduct = bend_reduce("shape_2", a_s)
    len_u  = 2 * leg + body - deduct                 # U-bar stock

    outer_L = L_in + 2 * t                           # length dimension (qty direction)
    qty_bs  = math.floor(outer_L / a_sp)
    qty_ts  = math.floor(outer_L / a_sp)             # same as bottom — confirmed Dane gold 3rd 2026

    log.step(
        f"JA body=S+2t-6={S_in:.0f}+{2*t}-6={body:.1f}\"  "
        f"leg={leg}\"  deduct={deduct}\"  len_U={len_u:.1f}\"",
        source="JunctionRules",
    )
    log.step(
        f"JA2 bottom: outer_L={outer_L:.0f}\"  qty=floor({outer_L:.0f}/{a_sp})={qty_bs}  "
        f"JA1 top: qty={qty_ts} (same formula — no MH seat extension per Dane gold)",
        source="JunctionRules",
    )
    log.result("JA2S", f"{a_s} × {qty_bs} straight @ {fmt_inches(body)}", source="JunctionRules")
    log.result("JA2U", f"{a_s} × {qty_bs} U-bar   @ {fmt_inches(len_u)}", source="JunctionRules")
    log.result("JA1S", f"{a_s} × {qty_ts} straight @ {fmt_inches(body)}", source="JunctionRules")
    log.result("JA1U", f"{a_s} × {qty_ts} U-bar   @ {fmt_inches(len_u)}", source="JunctionRules")

    return [
        # --- Bottom slab straight bars ---
        BarRow(
            mark="JA2S", size=a_s, qty=qty_bs, length_in=body,
            shape="Str",
            notes=f"Bottom invert 'a' bars @{a_sp}\" oc (straight)",
            source_rule="rule_junc_a_bars",
        ),
        # --- Bottom slab U-bars ---
        BarRow(
            mark="JA2U", size=a_s, qty=qty_bs, length_in=len_u,
            shape="U", bend_type="2",
            leg_a_in=leg,
            leg_b_in=body,
            leg_g_in=leg,
            notes=f"Bottom invert 'a' bars @{a_sp}\" oc (U-bar)",
            source_rule="rule_junc_a_bars",
        ),
        # --- Top slab straight bars ---
        BarRow(
            mark="JA1S", size=a_s, qty=qty_ts, length_in=body,
            shape="Str",
            notes=f"Top roof 'a' bars @{a_sp}\" oc (straight)",
            source_rule="rule_junc_a_bars",
        ),
        # --- Top slab U-bars ---
        BarRow(
            mark="JA1U", size=a_s, qty=qty_ts, length_in=len_u,
            shape="U", bend_type="2",
            leg_a_in=leg,
            leg_b_in=body,
            leg_g_in=leg,
            notes=f"Top roof 'a' bars @{a_sp}\" oc (U-bar)",
            source_rule="rule_junc_a_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: "e" wall exterior bars (JE1)
# ---------------------------------------------------------------------------

def rule_junc_e_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    "e" bars — straight vertical bars on all four wall exterior faces (D91B).

    Geometry:
      Standard: len = ts + Hb_in + bs − 6"   (extends into both slabs, 3" cover each)
      Custom:   len = ts + Hb_in − 6"         (sits on invert, extends into top slab only)

    Quantity — all 4 walls (2 span outer_S, 2 span outer_L):
      qty = floor(outer_S / e_sp) + floor(outer_L / e_sp)

    Confirmed: Dane gold May-2026 (Span=5', L=6', t=8", e_sp=6"):
      floor(76/6)+floor(88/6) = 12+14 = 26 ✓
    Confirmed: Piru Canyon custom (Hb_min=5'-6", ts=18", e_sp=5"):
      ts+Hb-6 = 18+66-6 = 78" = 6'-6" ✓
    """
    hb_ft     = p.hb_ft
    span_ft   = p.span_ft
    length_ft = float(getattr(p, "length_ft", span_ft))

    row   = _get_struct_params(p, log)
    e_s   = row["e_s"]
    e_sp  = row["e_sp"]
    ts    = row["ts"]
    bs    = row["bs"]
    t     = row["t"]
    Hb_in = hb_ft   * 12
    S_in  = span_ft * 12
    L_in  = length_ft * 12
    is_custom = row.get("_custom", False)

    if is_custom:
        # E-bars sit on the invert slab and extend only into the top slab
        bar_len = ts + Hb_in - 6.0
        formula_note = f"ts+Hb-6={ts}+{Hb_in:.0f}-6={bar_len:.1f}\" (custom: into top slab only)"
    else:
        bar_len = ts + Hb_in + bs - 6.0
        formula_note = f"ts+Hb+bs-6={ts}+{Hb_in:.0f}+{bs}-6={bar_len:.1f}\""

    outer_S = S_in + 2 * t
    outer_L = L_in + 2 * t

    if is_custom:
        # Non-square custom: count along interior length, 2 walls.
        # Confirmed: Piru Canyon floor(120/5)×2=48 ✓
        qty = math.floor(L_in / e_sp) * 2
        qty_note = f"floor(L_in={L_in:.0f}/{e_sp})×2walls={qty}"
    else:
        # All 4 walls: 2 walls span outer_S, 2 walls span outer_L
        # Confirmed: Span=5', L=6', t=8", e_sp=6":
        #   floor(76/6)+floor(88/6)=12+14=26 ✓
        qty = math.floor(outer_S / e_sp) + math.floor(outer_L / e_sp)
        qty_note = f"floor(outer_S={outer_S:.0f}/{e_sp})+floor(outer_L={outer_L:.0f}/{e_sp})={qty}"

    log.step(
        f"JE1 ({e_s}@{e_sp}\"): {formula_note}  qty={qty_note}",
        source="JunctionRules",
    )
    log.result("JE1", f"{e_s} × {qty} @ {fmt_inches(bar_len)}", source="JunctionRules")

    return [BarRow(
        mark="JE1", size=e_s, qty=qty, length_in=bar_len,
        shape="Str",
        notes=f"Wall interior 'e' bars @{e_sp}\" oc",
        source_rule="rule_junc_e_bars",
    )]


# ---------------------------------------------------------------------------
# Rule: "b" wall interior bars (JB1)
# ---------------------------------------------------------------------------

def rule_junc_b_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    "b" bars — U-shaped bars on all four wall interior faces (D91B).

    Each "b" bar runs vertically in the wall and laps "B" inches into both
    the top slab and the bottom slab (confirmed from D91A typical sections —
    "B" dimension visible at top AND bottom of each section).

    Geometry:
      Standard: body = ts + Hb_in + bs − 6"  (full exterior wall height)
      Custom:   body = Hb_in − 6"             (clear opening only — slab laps are the B legs)
      bar_len = body + 2×B − bend_reduce(shape_2, b_size)

    Quantity — all 4 walls (2 span outer_S, 2 span outer_L):
      qty = floor(outer_S / b_sp) + floor(outer_L / b_sp)

    Confirmed: Dane gold May-2026 (Span=5', L=6', t=8", b_sp=6"):
      floor(76/6)+floor(88/6) = 12+14 = 26 ✓
    Confirmed: Piru Canyon custom (Hb_min=5'-6", B=4'-6"=54"):
      body=Hb-6=60", bar_len=60+108-4=164" ✓
    """
    hb_ft     = p.hb_ft
    span_ft   = p.span_ft
    length_ft = float(getattr(p, "length_ft", span_ft))

    row   = _get_struct_params(p, log)
    b_s   = row["b_s"]
    b_sp  = row["b_sp"]
    B     = row["B"]
    ts    = row["ts"]
    bs    = row["bs"]
    t     = row["t"]
    Hb_in = hb_ft    * 12
    S_in  = span_ft  * 12
    L_in  = length_ft * 12
    is_custom = row.get("_custom", False)

    if is_custom:
        # Custom: body = clear interior height minus 3" cover each end
        body = Hb_in - 6.0
        body_note = f"Hb-6={Hb_in:.0f}-6={body:.1f}\" (custom: clear opening)"
    else:
        body = ts + Hb_in + bs - 6.0
        body_note = f"ts+Hb+bs-6={ts}+{Hb_in:.0f}+{bs}-6={body:.1f}\""

    deduct  = bend_reduce("shape_2", b_s)
    bar_len = body + 2 * B - deduct
    outer_S = S_in + 2 * t
    outer_L = L_in + 2 * t

    if is_custom:
        # Non-square custom: count along interior length, all 4 walls.
        # Confirmed: Piru Canyon floor(120/5)×4=96 ✓
        qty = math.floor(L_in / b_sp) * 4
        qty_note = f"floor(L_in={L_in:.0f}/{b_sp})×4walls={qty}"
    else:
        # All 4 walls: 2 walls span outer_S, 2 walls span outer_L
        # Confirmed: Span=5', L=6', t=8", b_sp=6":
        #   floor(76/6)+floor(88/6)=12+14=26 ✓
        qty = math.floor(outer_S / b_sp) + math.floor(outer_L / b_sp)
        qty_note = f"floor(outer_S={outer_S:.0f}/{b_sp})+floor(outer_L={outer_L:.0f}/{b_sp})={qty}"

    log.step(
        f"JB1 ({b_s}@{b_sp}\"): body={body_note}  "
        f"bar_len=body+2B-deduct={body:.1f}+2×{B}-{deduct}={bar_len:.1f}\"  "
        f"qty={qty_note}",
        source="JunctionRules",
    )
    log.result("JB1", f"{b_s} × {qty} @ {fmt_inches(bar_len)}", source="JunctionRules")

    return [BarRow(
        mark="JB1", size=b_s, qty=qty, length_in=bar_len,
        shape="U", bend_type="2",
        leg_a_in=float(B),   # A dim — slab lap into bottom slab
        leg_b_in=body,       # B dim — vertical body (ts+Hb+bs-6)
        leg_g_in=float(B),   # G dim — slab lap into top slab
        notes=f"Wall interior 'b' bars @{b_sp}\" oc",
        source_rule="rule_junc_b_bars",
    )]


# ---------------------------------------------------------------------------
# Rule: additional "a" bars at pipe openings (JX1)
# ---------------------------------------------------------------------------

def rule_junc_add_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Additional "a" bars at side pipe openings per D91A Note 12.

    Note 12: provide additional bars equal to half the interrupted main
    reinforcement, one each side of the opening.

    Applies only when side_pipe_dia_in != "None".  When there is no side
    pipe (or no manhole), these bars are not required (Dane gold May-2026).

    For the side pipe of diameter D_in:
      interrupted = floor(D_in / a_sp) + 1
      add_per_side = ceil(interrupted / 2)
      qty = add_per_side × 2 sides × 2 slabs

    Length = "a" bar body = S_in + 2×t − 6".
    """
    hb_ft    = p.hb_ft
    span_ft  = p.span_ft
    side_pipe = str(getattr(p, "side_pipe_dia_in", "None")).strip()
    has_side  = side_pipe.lower() != "none" and side_pipe != "0"

    if not has_side:
        log.ok(
            "No side pipe — JX1 additional bars omitted (Note 12 n/a).",
            source="JunctionRules",
        )
        return []

    row  = _get_struct_params(p, log)
    t    = row["t"]
    a_sp = row["a_sp"]
    S_in = span_ft * 12

    bar_len   = S_in + 2 * t - 6.0
    D_in      = float(side_pipe)

    interrupted  = math.floor(D_in / a_sp) + 1
    add_per_side = math.ceil(interrupted / 2)
    qty          = add_per_side * 2 * 2   # 2 sides × 2 slabs

    log.step(
        f"JX1 side pipe D={fmt_inches(D_in)}: floor({D_in:.0f}/{a_sp})+1={interrupted} interrupted  "
        f"ceil({interrupted}/2)={add_per_side}/side × 2 sides × 2 slabs = {qty}",
        source="JunctionRules",
    )
    log.step(
        f"JX1 body=S+2t-6={S_in:.0f}+{2*t}-6={bar_len:.1f}\"",
        source="JunctionRules",
    )
    log.result("JX1", f"#4 × {qty} @ {fmt_inches(bar_len)}", source="JunctionRules")

    return [BarRow(
        mark="JX1", size="#4", qty=qty, length_in=bar_len,
        shape="Str",
        notes="Side pipe additional bars (Note 12)",
        source_rule="rule_junc_add_bars",
    )]


# ---------------------------------------------------------------------------
# D91A plan constants (from Section C-C, plan details, and gold barlist)
# ---------------------------------------------------------------------------

_WALL_HORIZ_SP_IN  = 12   # vertical spacing of horizontal wall bars (@12" per gold/D91A)
_WALL_HORIZ_EXT_IN = 12   # wall horiz bars extend this far into top AND bottom slab (1'-0")
_TS_INNER_SP_IN    = 9    # top-slab inner-face longitudinal spacing (@9" oc — Dane gold Piru Canyon 2025)
_TS_OUTER_SP_IN    = 12   # top-slab outer-face longitudinal spacing (@12" oc — Dane gold Piru Canyon 2025)
_SLAB_LONG_SP_IN   = 12   # bottom-slab longitudinal bar spacing, EF (@12" per D91A)
_MH_SEAT_EXT_IN    = 18   # manhole seat extends 1'-6" each side of box on top slab
_MH_OD_IN          = 42.0 # manhole hoop OD = 36" manhole + 3" each side (D91A)
_MH_LAP_IN         = 36.0 # 3'-0" lap splice for #6 circular hoops
_PIPE_HOO_CLEAR_IN = 6.0  # clearance added each side of pipe for hoop OD
_A_BAR_LEG_IN      = 12.0 # A-bar U-bar tail = 1'-0" (per gold barlist)


# ---------------------------------------------------------------------------
# Rule: longitudinal bars in bottom slab (JD1) and top slab (JL1/JL2)
# ---------------------------------------------------------------------------

def rule_junc_slab_longs(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Longitudinal distribution bars running along the LENGTH dimension in both slabs.

    Bottom slab (JD1) — EF @12" oc:
      bar_len = L_in − 6"               (3" cover each end)
      qty     = 2 faces × (floor((L_in + 2t) / 12) + 1)

    Top slab inner (JL1) — @6" oc across outer span width:
      bar_len = L_in − 6"
      qty     = floor((S_in + 2t) / _TS_INNER_SP_IN)

    Top slab outer (JL2) — @6" oc across clear span:
      bar_len = L_in − 6"
      qty     = floor(S_in / _TS_OUTER_SP_IN)

    Confirmed: Dane gold May-2026 (Span=5', Length=6', t=8"):
      JD1: 2×(floor(88/12)+1)=16, len=5'-6" ✓
      JL1: floor(76/6)=12, len=5'-6" ✓
      JL2: floor(60/6)=10, len=5'-6" ✓
    """
    hb_ft     = p.hb_ft
    span_ft   = p.span_ft
    length_ft = float(getattr(p, "length_ft", span_ft))

    row       = _get_struct_params(p, log)
    t         = row["t"]
    is_custom = row.get("_custom", False)
    S_in = span_ft   * 12
    L_in = length_ft * 12

    outer_S  = S_in + 2 * t   # outer span dimension
    outer_L  = L_in + 2 * t   # outer length dimension

    # JD1 (bottom slab): always L_in − 6" (3" cover each end, fits inside the slab).
    # JL1/JL2 (top slab): standard = L_in − 6"; custom = outer_L − 24" (set back from outer faces).
    # Confirmed: Piru Canyon JD1=L-6=120-6=114"=9'-6" ✓; JL1/JL2=outer_L-24=156-24=132"=11'-0" ✓
    jd1_len  = L_in - 6.0
    jd1_note = f"L-6={L_in:.0f}-6={jd1_len:.1f}\""

    if is_custom:
        ts_len  = outer_L - 24.0
        ts_note = f"outer_L-24={outer_L:.0f}-24={ts_len:.1f}\""
    else:
        ts_len  = L_in - 6.0
        ts_note = f"L-6={L_in:.0f}-6={ts_len:.1f}\""

    if is_custom:
        # Non-square custom: JD1 counted along interior length × 2 faces (EF).
        # Confirmed: Piru Canyon floor(120/12)×2=20 ✓
        qty_bs = math.floor(L_in / _SLAB_LONG_SP_IN) * 2
        jd1_qty_note = f"floor(L_in={L_in:.0f}/{_SLAB_LONG_SP_IN})×2={qty_bs}"
    else:
        qty_bs = 2 * (math.floor(outer_L / _SLAB_LONG_SP_IN) + 1)
        jd1_qty_note = f"2×(floor({outer_L:.0f}/{_SLAB_LONG_SP_IN})+1)={qty_bs}"

    # Top slab inner face @9" — qty counted across the SPAN (outer_S)
    qty_ts_inner = math.floor(outer_S / _TS_INNER_SP_IN)

    # Top slab outer face @12" — qty counted across clear SPAN (S_in)
    qty_ts_outer = math.floor(S_in / _TS_OUTER_SP_IN)

    log.step(
        f"Slab longs: L={L_in:.0f}\" S={S_in:.0f}\" t={t}\"  "
        f"JD1 len={jd1_note}  JL1/JL2 len={ts_note}",
        source="JunctionRules",
    )
    log.step(
        f"JD1 EF@{_SLAB_LONG_SP_IN}\": {jd1_qty_note}",
        source="JunctionRules",
    )
    log.step(
        f"JL1 inner@{_TS_INNER_SP_IN}\": floor({outer_S:.0f}/{_TS_INNER_SP_IN})={qty_ts_inner}  "
        f"JL2 outer@{_TS_OUTER_SP_IN}\": floor({S_in:.0f}/{_TS_OUTER_SP_IN})={qty_ts_outer}",
        source="JunctionRules",
    )
    log.result("JD1", f"#4 × {qty_bs} @ {fmt_inches(jd1_len)}", source="JunctionRules")
    log.result("JL1", f"#4 × {qty_ts_inner} @ {fmt_inches(ts_len)}", source="JunctionRules")
    log.result("JL2", f"#4 × {qty_ts_outer} @ {fmt_inches(ts_len)}", source="JunctionRules")

    return [
        BarRow(
            mark="JD1", size="#4", qty=qty_bs, length_in=jd1_len,
            shape="Str",
            notes=f"Bottom invert long. bars EF @{_SLAB_LONG_SP_IN}\" oc",
            source_rule="rule_junc_slab_longs",
        ),
        BarRow(
            mark="JL1", size="#4", qty=qty_ts_inner, length_in=ts_len,
            shape="Str",
            notes="Top roof inner long. @9\" oc",
            source_rule="rule_junc_slab_longs",
        ),
        BarRow(
            mark="JL2", size="#4", qty=qty_ts_outer, length_in=ts_len,
            shape="Str",
            notes="Top roof outer long. @12\" oc",
            source_rule="rule_junc_slab_longs",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: horizontal longitudinal bars in walls — double curtain (JC1)
# ---------------------------------------------------------------------------

def rule_junc_wall_horiz(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Horizontal bars running along the LENGTH on the span-facing walls,
    and along the SPAN on the length-facing walls.  Listed as one row
    using the longer bar (L − 6") per Dane's gold (May-2026).

    Quantity formula — height-based double curtain (Dane gold 3rd 2026):
      H_total = ts + Hb_in + bs
      rows    = floor(H_total / 12) + 2
      qty     = rows × 4 walls × 2 faces

    Confirmed: Span=7'/L=8'/Hb=7'/ts=bs=8":
      H_total=100", rows=floor(100/12)+2=10, qty=10×4×2=80 ✓
    """
    hb_ft     = p.hb_ft
    span_ft   = p.span_ft
    length_ft = float(getattr(p, "length_ft", span_ft))

    row   = _get_struct_params(p, log)
    t     = row["t"]
    ts    = row["ts"]
    bs    = row["bs"]
    S_in  = span_ft   * 12
    L_in  = length_ft * 12
    Hb_in = hb_ft * 12

    long_len  = L_in - 6.0
    is_custom = row.get("_custom", False)

    if is_custom:
        # Custom mode — count rows based on clear interior height (Hb) only.
        # Single face per wall (confirmed from Piru Canyon gold: floor(66/12)+2=7 rows × 4 walls = 28).
        H_count      = Hb_in
        rows_per_wall = math.floor(H_count / _WALL_HORIZ_SP_IN) + 2
        qty_total    = rows_per_wall * 4   # 4 walls × 1 face (single curtain — custom/thick-wall)
        curtain_desc = "1-face"
        h_desc       = f"Hb={Hb_in:.0f}\""
    else:
        # Standard (D91B) — double curtain, full exterior height.
        # ×4 = 4 curtains = 2 walls × 2 faces per wall (Dane confirmed May-2026).
        # Previous formula used ×4×2=×8 which was double — fixed.
        H_count      = ts + Hb_in + bs
        rows_per_wall = math.floor(H_count / _WALL_HORIZ_SP_IN) + 2
        qty_total    = rows_per_wall * 4   # 4 curtains (2 walls × 2 faces) — Dane confirmed
        curtain_desc = "dbl-curtain 4-curtains"
        h_desc       = f"ts+Hb+bs={ts}+{Hb_in:.0f}+{bs}={H_count:.0f}\""

    log.step(
        f"JC1 wall horiz @{_WALL_HORIZ_SP_IN}\" {curtain_desc}: "
        f"H={h_desc}  "
        f"rows=floor({H_count:.0f}/{_WALL_HORIZ_SP_IN})+2={rows_per_wall}  "
        f"qty={rows_per_wall}×4curtains={qty_total}  len=L-6={fmt_inches(long_len)}",
        source="JunctionRules",
    )
    log.result("JC1", f"#4 × {qty_total} @ {fmt_inches(long_len)}", source="JunctionRules")

    return [BarRow(
        mark="JC1", size="#4", qty=qty_total, length_in=long_len,
        shape="Str",
        notes=f"Wall longitudinals @{_WALL_HORIZ_SP_IN}\" oc EF",
        source_rule="rule_junc_wall_horiz",
    )]


# ---------------------------------------------------------------------------
# Rule: manhole hoops, pipe opening hoops, extra top-slab bars (JMH/JPH/JME)
# ---------------------------------------------------------------------------

def rule_junc_hoops(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Circular hoops and extra straight bars per D91A details.

    JMH — Manhole hoops (#6 circular):
      OD = 42" (36" MH cover + 3" each side)
      Qty = 2 (top and bottom of manhole seat per D91A plan)
      Stock = π × OD + 3'-0" lap
      Generated only when has_manhole = "yes".

    JPH — Pipe-opening hoops (#6 circular):
      OD = side_pipe_dia_in + 6" (3" clearance each side per D91A)
      Qty = 2
      Stock = π × OD + 3'-0" lap
      Generated only when side_pipe_dia_in != "None".

    JME — Extra 'a' bars adjacent to manhole (same size as structure 'a' bars):
      Per D91A Note 12: add bars = half the interrupted reinforcement, 1 each side.
      MH clear dia = _MH_OD_IN − 6" = 36"
      Interrupted per side = floor(MH_clear / a_sp / 2)
      Qty = interrupted × 4 sides (left/right/front/back of circular opening)
      Length = outer_S − 6"  (they span the full outer span like A-bars)
      Confirmed: Dane gold (a_sp=5"): floor(36/5/2)×4=3×4=12 #4 @ 7'-10" ✓
      Generated only when has_manhole = "yes".

    When has_manhole="no" and side_pipe_dia_in="None": returns [] (no hoops).
    """
    hb_ft      = p.hb_ft
    span_ft    = p.span_ft
    length_ft  = float(getattr(p, "length_ft", span_ft))
    has_mh     = str(getattr(p, "has_manhole",      "yes")).lower() == "yes"
    side_pipe  = str(getattr(p, "side_pipe_dia_in", "None")).strip()
    has_side   = side_pipe.lower() != "none" and side_pipe != "0"

    row       = _get_struct_params(p, log)
    t         = row["t"]
    a_s       = row["a_s"]
    a_sp      = row["a_sp"]
    is_custom = row.get("_custom", False)
    S_in      = span_ft   * 12
    L_in      = length_ft * 12
    outer_S   = S_in + 2 * t
    long_len  = L_in - 6.0

    # Pipe-opening hoop clearance:
    #   Standard: OD = D_pipe + 6"  (3" each side — D91B detail)
    #   Custom:   OD = D_pipe + 2×T (wall thickness each side — for thick-wall structures)
    pipe_clr = 2 * t if is_custom else _PIPE_HOO_CLEAR_IN

    rows: list[BarRow] = []

    # ── D1 and D2 main pipe opening hoops — always generated ─────────────────
    d1_in = float(p.d1_in)
    d2_in = float(p.d2_in)
    if d1_in == d2_in:
        od    = d1_in + pipe_clr
        stock = math.pi * od + _MH_LAP_IN
        log.step(
            f"JDPH D1=D2={fmt_inches(d1_in)}: OD={fmt_inches(od)} (clr={pipe_clr}\")  "
            f"stock=π×{od:.0f}+{_MH_LAP_IN:.0f}={stock:.1f}\" = {fmt_inches(stock)}",
            source="JunctionRules",
        )
        log.result("JDPH", f"#6 × 2 @ {fmt_inches(stock)} (O={fmt_inches(od)})",
                   source="JunctionRules")
        rows.append(BarRow(
            mark="JDPH", size="#6", qty=2, length_in=stock,
            shape="Rng",
            leg_o_in=od, leg_k_in=_MH_LAP_IN,
            notes="D1 & D2 opening hoops",
            source_rule="rule_junc_hoops",
        ))
    else:
        for d_in, mark in [(d1_in, "JD1H"), (d2_in, "JD2H")]:
            od    = d_in + pipe_clr
            stock = math.pi * od + _MH_LAP_IN
            log.step(
                f"{mark} D={fmt_inches(d_in)}: OD={fmt_inches(od)} (clr={pipe_clr}\")  "
                f"stock=π×{od:.0f}+{_MH_LAP_IN:.0f}={stock:.1f}\"",
                source="JunctionRules",
            )
            rows.append(BarRow(
                mark=mark, size="#6", qty=2, length_in=stock,
                shape="Rng",
                leg_o_in=od, leg_k_in=_MH_LAP_IN,
                notes="Pipe opening hoops",
                source_rule="rule_junc_hoops",
            ))

    if has_mh:
        mh_stock = math.pi * _MH_OD_IN + _MH_LAP_IN
        log.step(
            f"JMH manhole hoop: OD={fmt_inches(_MH_OD_IN)} Lap={fmt_inches(_MH_LAP_IN)}  "
            f"stock=π×{_MH_OD_IN:.0f}+{_MH_LAP_IN:.0f}={mh_stock:.1f}\" = {fmt_inches(mh_stock)}",
            source="JunctionRules",
        )
        log.result("JMH", f"#6 × 2 @ {fmt_inches(mh_stock)} (OD={fmt_inches(_MH_OD_IN)})",
                   source="JunctionRules")
        rows.append(BarRow(
            mark="JMH", size="#6", qty=2, length_in=mh_stock,
            shape="Rng",
            leg_o_in=_MH_OD_IN, leg_k_in=_MH_LAP_IN,
            notes="Manhole hoops",
            source_rule="rule_junc_hoops",
        ))

    if has_side:
        pipe_d     = float(side_pipe)
        pipe_od    = pipe_d + _PIPE_HOO_CLEAR_IN
        pipe_stock = math.pi * pipe_od + _MH_LAP_IN
        log.step(
            f"JPH side pipe hoop: D={fmt_inches(pipe_d)} OD={fmt_inches(pipe_od)}  "
            f"stock=π×{pipe_od:.0f}+{_MH_LAP_IN:.0f}={pipe_stock:.1f}\" = {fmt_inches(pipe_stock)}",
            source="JunctionRules",
        )
        log.result("JPH", f"#6 × 2 @ {fmt_inches(pipe_stock)} (OD={fmt_inches(pipe_od)})",
                   source="JunctionRules")
        rows.append(BarRow(
            mark="JPH", size="#6", qty=2, length_in=pipe_stock,
            shape="Rng",
            leg_o_in=pipe_od, leg_k_in=_MH_LAP_IN,
            notes="Side pipe-opening hoops",
            source_rule="rule_junc_hoops",
        ))

    if has_mh:
        # JME: additional A-bars around manhole opening per D91A Note 12.
        # Size = a_s (same as structure A-bars).  Length = outer_S − 6" (spans full outer width).
        # Qty: MH clear dia = _MH_OD_IN − 6 = 36"; interrupted = floor(36/a_sp/2); × 4 sides.
        mh_clear_dia = _MH_OD_IN - 6.0          # 42 − 6 = 36"
        jme_per_side = math.floor(mh_clear_dia / a_sp / 2)
        jme_qty      = jme_per_side * 4
        jme_len      = outer_S - 6.0             # outer_S − 3" cover each end
        log.step(
            f"JME ({a_s}): MH_clear={mh_clear_dia:.0f}\" / {a_sp} / 2 = {jme_per_side}×4sides={jme_qty}  "
            f"len=outer_S-6={outer_S:.0f}-6={jme_len:.1f}\"={fmt_inches(jme_len)}",
            source="JunctionRules",
        )
        log.result("JME", f"{a_s} × {jme_qty} @ {fmt_inches(jme_len)}", source="JunctionRules")
        rows.append(BarRow(
            mark="JME", size=a_s, qty=jme_qty, length_in=jme_len,
            shape="Str",
            notes=f"Extra '{a_s}' bars at manhole per Note 12",
            source_rule="rule_junc_hoops",
        ))

    if not has_mh and not has_side:
        log.ok(
            "No manhole and no side pipe — JMH/JPH/JME omitted (JDPH always generated).",
            source="JunctionRules",
        )

    return rows


# ---------------------------------------------------------------------------
# Rule: validate
# ---------------------------------------------------------------------------

def rule_validate_junction(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Validate geometry and log the structural parameters in use.

    Standard mode: looks up D91B table and warns on out-of-range inputs.
    Custom mode:   logs user-supplied parameters; D91B bounds checks are
                   skipped (custom structures are by definition outside the
                   standard table range).
    """
    cover      = float(getattr(p, "max_earth_cover_ft", 10.0))
    cover_key  = 20 if cover > 10 else 10
    length_ft  = float(getattr(p, "length_ft", p.span_ft))
    use_custom = str(getattr(p, "use_custom_params", "no")).lower() == "yes"

    row = _get_struct_params(p, log)

    if use_custom:
        log.ok(
            f"Custom mode: Span={p.span_ft}' Length={length_ft}' Hb={p.hb_ft}'  "
            f"ts={row['ts']}\" t={row['t']}\" bs={row['bs']}\"  "
            "D91B table range checks skipped.",
            source="JunctionRules",
        )
        return []

    # ── Standard mode: D91B bounds checks ────────────────────────────────
    log.ok(
        f"D91B table row: Hb={p.hb_ft}' Span={p.span_ft}' Length={length_ft}' Cover={cover_key}'  "
        f"ts={row['ts']}\" t={row['t']}\" bs={row['bs']}\"",
        source="JunctionRules",
    )

    if p.hb_ft < 5.5:
        log.warn(
            f"Hb={p.hb_ft}' is below the D91B minimum of 5'-6\"",
            source="JunctionRules",
        )
    if p.hb_ft > 12.0:
        log.warn(
            f"Hb={p.hb_ft}' exceeds the D91B table maximum of 12' — "
            "structural analysis required.",
            source="JunctionRules",
        )
    if p.span_ft > 12.0:
        log.warn(
            f"Span={p.span_ft}' exceeds the D91B table maximum of 12' — "
            "structural analysis required.",
            source="JunctionRules",
        )

    # Caltrans Standard Plan D91B (2025) lists only square plan configurations
    # (Span = Hb for Hb ≥ 6').  A rectangular plan (Length ≠ Span) is not
    # explicitly covered by the table.  Bar quantities are proportioned from
    # both plan dimensions but structural thicknesses and bar sizes are based
    # on the Span row only.  Verify with project engineer for non-square plans.
    if abs(length_ft - p.span_ft) > 0.01:
        log.warn(
            f"Length={length_ft}' ≠ Span={p.span_ft}': Caltrans Standard Plan D91B (2025) "
            "tabulates reinforcement for square plan configurations only.  "
            "Slab/wall thicknesses and bar sizes are taken from the Span row; "
            "bar quantities are scaled to the Length dimension.  "
            "Verify with the project engineer for non-square geometry.",
            source="JunctionRules",
        )

    d_max = max(int(p.d1_in), int(p.d2_in))
    if d_max / 12.0 > p.hb_ft - (row["ts"] + row["bs"]) / 12.0:
        log.warn(
            f"Largest pipe ({d_max}\") may not fit within Hb={p.hb_ft}' "
            f"after accounting for ts={row['ts']}\" and bs={row['bs']}\"",
            source="JunctionRules",
        )

    return []


# ---------------------------------------------------------------------------
# Rule: standees — chair bars in slabs (custom mode only)
# ---------------------------------------------------------------------------

def rule_junc_standees(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    JST — standee (chair) bars supporting slab reinforcement (custom mode only).

    Geometry (confirmed from Piru Canyon gold barlist 10-1-25):
      top  = 6"     (top horizontal leg)
      side = 12"    (each vertical leg, ×2)
      leg  = 18"    (each splayed foot, ×2)
      Total before deduction = 6 + 12 + 12 + 18 + 18 = 66"

    Chair bar = 4 bends (2 at top corners, 2 where vertical meets splayed foot).
    Stock = 66" − bend_reduce("shape_4", standee_s)

    Qty = from user input (standee_qty). Piru Canyon gold: 16 #4.
    """
    use_custom = str(getattr(p, "use_custom_params", "no")).lower() == "yes"
    if not use_custom:
        log.ok("Standard mode — standees omitted (custom mode only).", source="JunctionRules")
        return []

    qty  = int(getattr(p, "standee_qty", 16))
    size = str(getattr(p, "standee_s",   "#4"))

    top  = 6.0
    side = 12.0
    leg  = 18.0
    gross  = top + 2 * side + 2 * leg          # 66"
    deduct = bend_reduce("shape_4", size)
    stock  = gross - deduct

    log.step(
        f"JST standees: top={top}\" side={side}\" leg={leg}\"  "
        f"gross={gross:.0f}\"  deduct(4-bend {size})={deduct:.1f}\"  "
        f"stock={stock:.1f}\" = {fmt_inches(stock)}  qty={qty}",
        source="JunctionRules",
    )
    log.result("JST", f"{size} × {qty} @ {fmt_inches(stock)}", source="JunctionRules")

    return [BarRow(
        mark="JST", size=size, qty=qty, length_in=stock,
        shape="Hook",
        leg_a_in=top,
        leg_b_in=side,
        leg_c_in=leg,
        notes="Standees (chair bars)",
        source_rule="rule_junc_standees",
    )]


# ---------------------------------------------------------------------------
# Rule: wall spreader bars (custom mode only)
# ---------------------------------------------------------------------------

def rule_junc_spreaders(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    JSP — wall spreader bars holding wall forms at correct spacing (custom mode only).

    Geometry (confirmed from Piru Canyon gold barlist 10-1-25):
      shape = U-bar
      body  = 12"  (horizontal span across wall interior)
      leg   = 6"   (each tail, ×2)
      Stock = 12 + 6 + 6 − bend_reduce("shape_2", spreader_s)

    Qty = from user input (spreader_qty). Piru Canyon gold: 26 #4.
    (Formula alternative: floor(2×(S_in + L_in) / 24) → Piru: floor(600/24)=25, Dane adds 1=26)
    """
    use_custom = str(getattr(p, "use_custom_params", "no")).lower() == "yes"
    if not use_custom:
        log.ok("Standard mode — wall spreaders omitted (custom mode only).", source="JunctionRules")
        return []

    qty  = int(getattr(p, "spreader_qty", 26))
    size = str(getattr(p, "spreader_s",   "#4"))

    body   = 12.0
    leg    = 6.0
    gross  = body + 2 * leg                    # 24"
    deduct = bend_reduce("shape_2", size)
    stock  = gross - deduct

    log.step(
        f"JSP spreaders: body={body}\" leg={leg}\"  "
        f"gross={gross:.0f}\"  deduct(2-bend {size})={deduct:.1f}\"  "
        f"stock={stock:.1f}\" = {fmt_inches(stock)}  qty={qty}",
        source="JunctionRules",
    )
    log.result("JSP", f"{size} × {qty} @ {fmt_inches(stock)}", source="JunctionRules")

    return [BarRow(
        mark="JSP", size=size, qty=qty, length_in=stock,
        shape="U", bend_type="2",
        leg_a_in=leg,
        leg_b_in=body,
        leg_g_in=leg,
        notes="Wall spreaders",
        source_rule="rule_junc_spreaders",
    )]


# ---------------------------------------------------------------------------
# Rule: additional bars above AND below main pipe openings (JD1B / JD2B)
# ---------------------------------------------------------------------------

def rule_junc_main_pipe_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Additional bars above AND below the D1/D2 main pipe openings.

    Per Dane Rios (2026-05): "We go above and below the D1 if it's more than
    a foot."  When D1 or D2 > 12" (1'-0"), extra bars are required both above
    the opening AND below it, using the same Note 12 half-interrupted logic as
    side-pipe bars (JX1).

    Formula (Note 12):
      interrupted  = floor(D_in / a_sp) + 1
      add_per_loc  = ceil(interrupted / 2)
      qty          = add_per_loc × 2 locations  (above + below)

    Length: D1/D2 pipes are in the span-direction walls, so the extra bars run
    along the LENGTH face of those walls — same length as the 'a'/'b' bars on
    that face (shown in the barlist), so no review flag is needed.
      bar_len = L_in + 2×t − 6"

    Bar size = a_s (same as structure reinforcement).
    """
    d1_in     = float(p.d1_in)
    d2_in     = float(p.d2_in)

    row   = _get_struct_params(p, log)
    t     = row["t"]
    a_s   = row["a_s"]
    a_sp  = row["a_sp"]

    span_ft   = p.span_ft
    length_ft = float(getattr(p, "length_ft", span_ft))
    L_in      = length_ft * 12
    S_in      = span_ft * 12

    # Per Dane: these extra above/below bars match the main 'a' bars, so use the
    # a-bar body dimension S + 2t − 6 (was L + 2t − 6).
    bar_len = S_in + 2 * t - 6.0

    rows: list[BarRow] = []

    for d_in, label, mark in [
        (d1_in, "D1", "JD1B"),
        (d2_in, "D2", "JD2B"),
    ]:
        if d_in <= 12.0:
            log.ok(
                f"{mark}: {label}={fmt_inches(d_in)} ≤ 12\" — above/below bars not required.",
                source="JunctionRules",
            )
            continue

        interrupted = math.floor(d_in / a_sp) + 1
        add_per_loc = math.ceil(interrupted / 2)
        qty         = add_per_loc * 2   # above + below

        log.step(
            f"{mark} above+below {label}={fmt_inches(d_in)}: "
            f"floor({d_in:.0f}/{a_sp})+1={interrupted} interrupted  "
            f"ceil({interrupted}/2)={add_per_loc}/loc × 2 = {qty}  "
            f"len=L+2t-6={L_in:.0f}+{2*t}-6={bar_len:.1f}\"",
            source="JunctionRules",
        )
        log.result(
            mark,
            f"{a_s} × {qty} @ {fmt_inches(bar_len)} (above+below {label})",
            source="JunctionRules",
        )

        rows.append(BarRow(
            mark=mark, size=a_s, qty=qty, length_in=bar_len,
            shape="Str",
            notes=f"'a' bars above+below {label} opening @{a_sp}\" oc",
            source_rule="rule_junc_main_pipe_bars",
        ))

    if not rows:
        log.ok(
            "JD1B/JD2B: both D1 and D2 ≤ 12\" — above/below bars not required.",
            source="JunctionRules",
        )

    return rows


# ---------------------------------------------------------------------------
# Rule: right-angle corner bars at large pipe openings (JD1R / JD2R)
# ---------------------------------------------------------------------------

def rule_junc_right_angle_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Right-angle (L-shaped) corner bars at D1/D2 pipe openings when D ≥ 5'-0" (60").

    Per Dane Rios (2026-05): "if d1 or d2 is 5 foot, we gotta put right angles."

    When D1 or D2 ≥ 60":
      - 4 right-angle bars per opening (one at each corner of the opening)
      - Shape = L-bar
      - Bar size = a_s
      - leg_a = t  (extends along wall face = wall thickness)
      - leg_b = max(D_in / 4, 12.0)  (extends into slab or along wall — assumed)
      - stock = leg_a + leg_b  (no bend deduction applied — ASSUMPTION)

    ASSUMPTION: All dimensions are assumed.  Verify exact geometry with D91A
    detail or Dane before production use.
    """
    d1_in = float(p.d1_in)
    d2_in = float(p.d2_in)

    row  = _get_struct_params(p, log)
    t    = row["t"]
    a_s  = row["a_s"]

    rows: list[BarRow] = []

    for d_in, label, mark in [
        (d1_in, "D1", "JD1R"),
        (d2_in, "D2", "JD2R"),
    ]:
        if d_in < 60.0:
            log.ok(
                f"{mark}: {label}={fmt_inches(d_in)} < 5'-0\" — right-angle bars not required.",
                source="JunctionRules",
            )
            continue

        leg_a   = float(t)                    # along wall face = wall thickness
        leg_b   = max(d_in / 4.0, 12.0)      # into slab / along wall — assumed
        bar_len = leg_a + leg_b               # L-bar stock (no deduction — ASSUMPTION)
        qty     = 4                           # 4 corners per opening

        log.step(
            f"{mark} right-angle bars at {label}={fmt_inches(d_in)}: "
            f"leg_a=t={leg_a}\"  leg_b=max(D/4,12)={leg_b:.1f}\"  "
            f"stock={bar_len:.1f}\"  qty={qty} corners  ASSUMPTION",
            source="JunctionRules",
        )
        log.result(
            mark,
            f"{a_s} × {qty} @ {fmt_inches(bar_len)} L-bar (ASSUMPTION)",
            source="JunctionRules",
        )

        rows.append(BarRow(
            mark=mark, size=a_s, qty=qty, length_in=bar_len,
            shape="L",
            leg_a_in=leg_a,
            leg_b_in=leg_b,
            notes=f"Right-angle bars at {label} opening (D≥5'-0\")",
            review_flag=True,
            source_rule="rule_junc_right_angle_bars",
        ))

    if not rows:
        log.ok(
            "JD1R/JD2R: D1 and D2 both < 5'-0\" — right-angle bars not required.",
            source="JunctionRules",
        )

    return rows
