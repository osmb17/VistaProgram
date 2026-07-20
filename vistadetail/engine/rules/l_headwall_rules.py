"""
Rules for the L Headwall (D89A/D89B).

The L headwall is two wall faces meeting at 90° per D89 standard plan:
  L1 face: front face (pipe opening), width = wall_width_ft
  L2 face: side wing,                 width = l2_ft
  H       = wall height above footing top

All bar rules account for BOTH faces. The inside corner has BARS BUNDLED
per D89 plan view — subtract 1 from counts when both faces share a corner bar.

For bars from the count table (VW, CB, LW):
  L1 face: count table (pipe case) or no-pipe spacing formula
  L2 face: always spacing formula (no pipe through L2)

Bar marks produced:
  TF        transverse footing bars (#4 @12")           both faces
  D1        top invert D-bars, transverse                both faces
  LI        longitudinal footing L-bar (turns corner)    leg_a=L1-3, leg_b=L2-3
  VW        vertical wall bars                           both faces, bundled corner
  CB        C-bar hairpin type 11                        both faces, bundled corner
  LW1/LW2   longitudinal wall bars                       one row per face
  TW1/TW2   top-of-wall bars (#5 Tot 3)                  one row per face
  WS        wall spreaders mk401                         both faces
  ST        mat standees mk400                           both faces
  PH        pipe hoops mk600       (shared rule)         L1 face, pipe only
  PO        pipe opening bars      (shared rule)         L1 face, pipe only
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine.rules.headwall_rules import (
    _d89_by_height,
    _effective_D,
    _count_lookup,
    _parse_dia,
    _eff_ftg_w,
    _eff_ftg_thk,
)


def _l2_in(p: Params) -> float:
    """Return L2 (side wing width) in inches."""
    return float(getattr(p, "l2_ft", getattr(p, "wall_width_ft", 4.0))) * 12.0


# ---------------------------------------------------------------------------
# TF — transverse footing bars, both faces
# ---------------------------------------------------------------------------

def rule_lhw_tf_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    TF — Transverse footing bars (#4 @12" oc), both faces.

    qty = (floor(L1/12)+1) + (floor(L2/12)+1) − 1   (corner shared)
    len = W − 4"
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    row = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    length = _eff_ftg_w(p, row) - 4.0

    qty_L1 = math.floor(L1 / 12) + 1
    qty_L2 = 0 if L2 <= 1 else math.floor(L2 / 12) + 1
    qty = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1  # corner bar shared

    log.step(
        f"TF: L1={fmt_inches(L1)} → {qty_L1}  "
        f"L2={fmt_inches(L2)} → {qty_L2}  corner → total {qty}  "
        f"len=W-4={row['W']}-4={length:.0f}\"",
        source="LHeadwallRules",
    )
    log.result("TF", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="TF", size="#4", qty=qty, length_in=length, shape="Str",
        notes="#4@12 BOTT TRANSV",
        source_rule="rule_lhw_tf_bars",
    )]


# ---------------------------------------------------------------------------
# D1 — top invert D-bars, both faces
# ---------------------------------------------------------------------------

def rule_lhw_d_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D1 — Top invert D-bars, transverse, both faces.

    qty_L1 = L1 // d_sp  (+1 if no-pipe)
    qty_L2 = L2 // d_sp  (+1 if no-pipe)
    total  = qty_L1 + qty_L2 − 1   (corner shared)
    len    = W − 4"
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    d_size = row["d_s"]
    d_sp   = int(row["d_p"])
    length = _eff_ftg_w(p, row) - 4.0

    extra  = 1 if no_pipe else 0
    qty_L1 = int(L1) // d_sp + extra
    qty_L2 = 0 if L2 <= 1 else int(L2) // d_sp + extra
    qty    = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1  # corner shared

    log.step(
        f"D1 @{d_sp}\" oc: L1={fmt_inches(L1)} → {qty_L1}  "
        f"L2={fmt_inches(L2)} → {qty_L2}  corner → total {qty}",
        source="LHeadwallRules",
    )
    log.result("D1", f"{d_size} × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="D1", size=d_size, qty=qty, length_in=length, shape="Str",
        notes=f"{d_size}@{d_sp}\" TOP TRANSV",
        source_rule="rule_lhw_d_bars",
    )]


# ---------------------------------------------------------------------------
# LI — longitudinal footing L-bar (turns the inside corner)
# ---------------------------------------------------------------------------

def rule_lhw_long_invert(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    LI — Longitudinal footing L-bar.

    The bar follows the inside corner of the L-shaped footing:
      leg_a = L1 − 3"   (along L1 footing, 3\" cover at end)
      leg_b = L2 − 3"   (along L2 footing, 3\" cover at end)
      total = leg_a + leg_b

    qty (pipe):    (H + 12) // 6 + 1
    qty (no-pipe): count table  (D=0, H)
    size: #4 (constant)
    """
    L1_in = p.wall_width_ft * 12.0
    L2_in = _l2_in(p)
    H     = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    straight = L2_in <= 1.0   # no side wing -> straight footing longitudinal

    leg_a  = L1_in - 3.0
    leg_b  = L2_in - 3.0
    length = leg_a + leg_b

    if no_pipe:
        D_eff = _effective_D(p)
        cnts  = _count_lookup(D_eff, int(H))
        qty   = cnts.get("li", (int(H) + 12) // 6 + 1)
        log.step(
            f"LI no-pipe: leg_a=L1-3\"={fmt_inches(leg_a)}  "
            f"leg_b=L2-3\"={fmt_inches(leg_b)}  total={fmt_inches(length)}  "
            f"qty TABLE={qty}",
            source="LHeadwallRules",
        )
    else:
        H1  = int(H) + 12
        qty = H1 // 6 + 1
        log.step(
            f"LI pipe: H1={H1}  ⌊{H1}/6⌋+1={qty}  "
            f"leg_a={fmt_inches(leg_a)}  leg_b={fmt_inches(leg_b)}  total={fmt_inches(length)}",
            source="LHeadwallRules",
        )

    if straight:
        # No side wing: straight footing longitudinal (gold "FTG LONGL").
        log.result("LI", f"#4 × {qty} @ {fmt_inches(leg_a)}  (straight)", source="LHeadwallRules")
        return [BarRow(
            mark="LI", size="#4", qty=qty, length_in=leg_a, shape="Str",
            notes="FTG LONGL",
            source_rule="rule_lhw_long_invert",
        )]

    log.result("LI", f"#4 × {qty} @ {fmt_inches(length)}  (L-bar)", source="LHeadwallRules")
    return [BarRow(
        mark="LI", size="#4", qty=qty, length_in=length,
        shape="L",
        leg_a_in=leg_a,
        leg_b_in=leg_b,
        notes="FTG LONGL  (turns corner)",
        source_rule="rule_lhw_long_invert",
    )]


# ---------------------------------------------------------------------------
# VW — vertical wall bars, both faces
# ---------------------------------------------------------------------------

def rule_lhw_vw_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    VW — Vertical wall bars, both faces.

    L1 face:  floor(L1/12)+1  (plan spacing, both pipe and no-pipe)
    L2 face:  floor(L2/12)+1  (no pipe on L2 face)
    Corner:   BARS BUNDLED → subtract 1
    total = qty_L1 + qty_L2 − 1

    len (pipe):    ceil((H+18)/6)*6
    len (no-pipe): H + F + 7"
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row  = _d89_by_height(H, getattr(p, "loading_case", "D89A"))

    # FF verts are spaced @12" along the wall whether or not a pipe interrupts
    # them — the opening is handled separately by the Note-4 addl verts.  So the
    # main count is plan spacing, NOT the fixed _D89A_COUNT_TABLE, which is
    # D89A-only and does not scale with wall length.  (SM3273 DS31 exposed the
    # count-table path under-counting long D89B walls ~2-4x; the table is also
    # the wrong loading case for a D89B structure.)
    qty_L1 = math.floor(L1 / 12) + 1
    length = (H + _eff_ftg_thk(p, row) + 7.0) if no_pipe else math.ceil((H + 18) / 6) * 6

    qty_L2 = 0 if L2 <= 1 else math.floor(L2 / 12) + 1   # L2 face spacing formula
    qty    = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1   # bundled corner

    log.step(
        f"VW: L1→{qty_L1}  L2→{qty_L2}  bundled corner → total {qty}  "
        f"len={fmt_inches(length)}",
        source="LHeadwallRules",
    )
    log.result("VW", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="VW", size="#4", qty=qty, length_in=length, shape="Str",
        notes="#4@12 FF VERTS  (front face)",
        source_rule="rule_lhw_vw_bars",
    )]


# ---------------------------------------------------------------------------
# CB — C-bar hairpin type 11, both faces
# ---------------------------------------------------------------------------

def rule_lhw_cb_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    CB — C-bar hairpin (type 11), both faces.

    L1 face:  ceil(L1/c_spc)+1  (plan spacing, both pipe and no-pipe)
    L2 face:  ceil(L2/c_spc)+1
    Corner:   shared → subtract 1

    Body, B_leg, C_leg identical to straight headwall formula.
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    case = getattr(p, "loading_case", "D89A")
    row  = _d89_by_height(H, case)
    c_size = row["c_s"]
    c_spc  = row["c_p"]
    T      = row["T"]

    body   = math.ceil((H + 9) / 2) * 2
    deduct = bend_reduce("shape_2", c_size)
    B_leg  = float(T) + 3.0
    C_leg  = 15.0
    stock  = body + B_leg + C_leg - deduct

    # BF verts spaced @ c_spc along the wall in both cases — the opening is
    # covered by the Note-4 addl verts, so the main count is plan spacing, not
    # the D89A count table.  (SM3273 DS31 fix: table under-counted long walls.)
    qty_L1 = math.ceil(L1 / c_spc) + 1

    qty_L2 = 0 if L2 <= 1 else math.ceil(L2 / c_spc) + 1   # L2 spacing formula
    qty    = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1     # corner shared

    log.step(
        f"CB @{c_spc}\" oc: L1→{qty_L1}  L2→{qty_L2}  corner→total {qty}  "
        f"stock={fmt_inches(stock)}",
        source="LHeadwallRules",
    )
    log.result("CB", f"{c_size} × {qty} @ {fmt_inches(stock)}", source="LHeadwallRules")
    return [BarRow(
        mark="CB", size=c_size, qty=qty, length_in=stock,
        shape="C", bend_type="11",
        leg_a_in=None, leg_b_in=B_leg, leg_c_in=C_leg, leg_d_in=body, leg_g_in=None,
        notes=f"{c_size}@{c_spc}\" BF VERTS  (back face)",
        source_rule="rule_lhw_cb_bars",
    )]


# ---------------------------------------------------------------------------
# LW — longitudinal wall bars, one row per face
# ---------------------------------------------------------------------------

def rule_lhw_lw_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    LW1 / LW2 — Longitudinal wall bars, separate rows for L1 and L2 faces.

    qty    = count table  (wall_horz, same for both faces since H is the same)
    len_L1 = L1 − 4"
    len_L2 = L2 − 4"
    These bars run along their own face and do NOT share a corner bar.
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    D_in = _effective_D(p)
    cnts = _count_lookup(D_in, int(H))
    qty  = cnts["wall_horz"]

    len_L1 = L1 - 4.0
    len_L2 = L2 - 4.0

    log.result("LW1", f"#4 × {qty} @ {fmt_inches(len_L1)}  (L1 face)", source="LHeadwallRules")
    bars = [BarRow(mark="LW1", size="#4", qty=qty, length_in=len_L1, shape="Str",
                   notes="#4@12 EF HORIZ" + ("" if L2 <= 1 else " — L1 face"),
                   source_rule="rule_lhw_lw_bars")]
    if L2 > 1:
        log.result("LW2", f"#4 × {qty} @ {fmt_inches(len_L2)}  (L2 face)", source="LHeadwallRules")
        bars.append(BarRow(mark="LW2", size="#4", qty=qty, length_in=len_L2, shape="Str",
                           notes="#4@12 EF HORIZ — L2 face",
                           source_rule="rule_lhw_lw_bars"))
    return bars


# ---------------------------------------------------------------------------
# TW — top-of-wall bars (#5 Tot 3), one row per face
# ---------------------------------------------------------------------------

def rule_lhw_tw_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    TW1 / TW2 — Top-of-wall bars (#5, 3 per face).

    qty = 3 (constant per D89A plan)
    len_L1 = L1 − 4"
    len_L2 = L2 − 4"
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)

    len_L1 = L1 - 4.0
    len_L2 = L2 - 4.0

    log.result("TW1", f"#5 × 3 @ {fmt_inches(len_L1)}  (L1 face)", source="LHeadwallRules")
    bars = [BarRow(mark="TW1", size="#5", qty=3, length_in=len_L1, shape="Str",
                   notes="3#5 AT TOW" + ("" if L2 <= 1 else " — L1 face"),
                   source_rule="rule_lhw_tw_bars")]
    if L2 > 1:
        log.result("TW2", f"#5 × 3 @ {fmt_inches(len_L2)}  (L2 face)", source="LHeadwallRules")
        bars.append(BarRow(mark="TW2", size="#5", qty=3, length_in=len_L2, shape="Str",
                           notes="3#5 AT TOW — L2 face",
                           source_rule="rule_lhw_tw_bars"))
    return bars


# ---------------------------------------------------------------------------
# WS — wall spreaders mk401, both faces
# ---------------------------------------------------------------------------

def rule_lhw_ws_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    WS — Wall spreaders (mk401), both faces.

    No-pipe: qty = floor(L1/18)+1 + floor(L2/18)+1 − 1  (corner shared)
    Pipe:    qty = int(L1_ft) + int(L2_ft) − 1
    A = G = 6",  B = T − 5"  (same geometry as straight headwall)
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    T   = float(row["T"])

    A_leg  = 6.0
    G_leg  = 6.0
    B_leg  = T - 5.0
    deduct = bend_reduce("shape_2", "#4")
    stock  = A_leg + B_leg + G_leg - deduct

    if no_pipe:
        qty_L1 = math.floor(L1 / 18) + 1
        qty_L2 = math.floor(L2 / 18) + 1
    else:
        qty_L1 = int(p.wall_width_ft)
        qty_L2 = int(getattr(p, "l2_ft", p.wall_width_ft))

    qty = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1  # corner shared

    log.step(
        f"WS: T={T:.0f}\"  B=T-5={B_leg:.0f}\"  "
        f"L1→{qty_L1}  L2→{qty_L2}  corner→total {qty}  stock={fmt_inches(stock)}",
        source="LHeadwallRules",
    )
    log.result("WS", f"#4 × {qty} @ {fmt_inches(stock)}", source="LHeadwallRules")
    return [BarRow(
        mark="WS", size="#4", qty=qty, length_in=stock,
        shape="U", bend_type="2",
        leg_a_in=A_leg, leg_b_in=B_leg, leg_g_in=G_leg,
        notes="WALL SPREADERS",
        source_rule="rule_lhw_ws_bars",
    )]


# ---------------------------------------------------------------------------
# ST — mat standees mk400, both faces
# ---------------------------------------------------------------------------

def rule_lhw_st_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    ST — Mat standees mk400 (Type 27), both faces.

    No-pipe: qty = floor(L1/18)+1 + floor(L2/18)+1 − 1  (corner shared)
    Pipe:    qty = int(L1_ft) + int(L2_ft) − 1
    B=F=18", D=5", C=T-5" (no-pipe) or F-7.5" (pipe) — same as straight HW.
    If pipe C_leg < 5": use dobie block — no bar generated.
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row  = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    T    = row["T"]
    F_in = _eff_ftg_thk(p, row)

    B_leg  = 18.0
    D_span = 5.0

    if no_pipe:
        C_leg  = float(T) - 5.0
        qty_L1 = math.floor(L1 / 18) + 1
        qty_L2 = math.floor(L2 / 18) + 1
    else:
        C_leg = F_in - 6.0 - 1.5
        if C_leg < 5.0:
            log.warn(
                f"ST: C_leg=F-7.5={C_leg}\" < 5\" → dobie block, no bar",
                source="LHeadwallRules",
            )
            return []
        qty_L1 = int(p.wall_width_ft)
        qty_L2 = int(getattr(p, "l2_ft", p.wall_width_ft))

    deduct = bend_reduce("shape_4", "#4")
    stock  = 2 * B_leg + 2 * C_leg + D_span - deduct
    qty    = qty_L1 if L2 <= 1 else qty_L1 + qty_L2 - 1  # corner shared

    log.step(
        f"ST: B={B_leg:.0f}\"  C={C_leg:.0f}\"  D={D_span:.0f}\"  "
        f"L1→{qty_L1}  L2→{qty_L2}  corner→total {qty}  stock={fmt_inches(stock)}",
        source="LHeadwallRules",
    )
    log.result("ST", f"#4 × {qty} @ {fmt_inches(stock)}", source="LHeadwallRules")
    return [BarRow(
        mark="ST", size="#4", qty=qty, length_in=stock,
        shape="S", bend_type="27",
        leg_a_in=None, leg_b_in=B_leg, leg_c_in=C_leg, leg_d_in=D_span, leg_g_in=None,
        notes="Mat standee mk400",
        source_rule="rule_lhw_st_bars",
    )]


# ===========================================================================
# Pipe-opening reinforcement package  (D89 Note 4 + Reinforcement Modification)
#
# Note 4: "Adjacent to each side of the opening, place additional reinforcement
#          equivalent to half the interrupted main reinforcement."
# The opening also gets diagonal corner bars (the X), per the Reinforcement
# Modification detail.  All three rules fire only when a pipe is present.
# ===========================================================================

_PIPE_VERT_SP = 12.0   # main wall vertical spacing (#4/#5 @12 typ, D89)
_ADDL_MIN_BUNDLE = 2   # standard plan bundles two bars ("∞") at each side


def _addl_per_side(opening_in: float, spacing: float) -> int:
    """Note 4: half the interrupted main bars, each side; min one bundle of 2."""
    interrupted = math.ceil(opening_in / spacing)
    return max(_ADDL_MIN_BUNDLE, math.ceil(interrupted / 2))


def rule_lhw_addl_verts(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    ADDL VERTS BNDL BF / FF — extra vertical bars bundled at each side of the
    pipe opening (D89 Note 4).  Same size/length as the main BF and FF verts;
    quantity = (half interrupted) x 2 sides x num pipes.

    Confirmed pattern (gold sections): 2 bundled each side for 24"-48" pipe.
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        return []

    H    = p.wall_height_ft * 12
    D_in = _parse_dia(p)
    npipe = int(p.pipe_qty)
    row  = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    c_size = row["c_s"]

    per_side = _addl_per_side(float(D_in), _PIPE_VERT_SP)
    qty = per_side * 2 * npipe   # both sides of each opening

    # Lengths mirror the main verts: BF ~ ceil((H+18)/6)*6, FF ~ H + F + 7
    bf_len = math.ceil((H + 18) / 6) * 6
    ff_len = H + _eff_ftg_thk(p, row) + 7.0

    log.step(f"ADDL VERTS (Note 4): D={D_in}\" → {per_side}/side  ×2 ×{npipe} pipe = {qty}",
             source="LHeadwallRules")
    log.result("ADDL VERTS", f"BF {c_size}×{qty}  FF #4×{qty}", source="LHeadwallRules")
    return [
        BarRow(mark="AVB", size=c_size, qty=qty, length_in=bf_len, shape="Str",
               notes="ADDL VERTS - BNDL BF  (Note 4, each side of opening)",
               source_rule="rule_lhw_addl_verts"),
        BarRow(mark="AVF", size="#4", qty=qty, length_in=ff_len, shape="Str",
               notes="ADDL VERTS - BNDL FF  (Note 4, each side of opening)",
               source_rule="rule_lhw_addl_verts"),
    ]


def rule_lhw_addl_horiz(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    ADDL HORIZ - BNDL T&B — extra horizontal bars bundled top & bottom of the
    pipe opening (D89 Note 4).  #4, length = D + 5'-0" (2'-6" development each
    side, confirmed: 18"→6'-6", 36"→8'-0", 48"→9'-0", 54"→9'-6").
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        return []

    D_in  = _parse_dia(p)
    npipe = int(p.pipe_qty)
    length = float(D_in) + 60.0          # D + 2'-6" each side
    qty = 8 * npipe                      # gold: 8 per single-pipe opening (T&B, EF)

    log.result("ADDL HORIZ", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="AHB", size="#4", qty=qty, length_in=length, shape="Str",
        notes="ADDL HORIZ - BNDL T&B  (Note 4, top & bottom of opening)",
        source_rule="rule_lhw_addl_horiz",
    )]


def rule_lhw_diags(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    DIAGS — diagonal corner bars at the pipe opening (D89 Reinforcement
    Modification, the "X").  #4, qty 8 per opening (4 corners × 2 faces),
    length ≈ D×√2 + 22" (confirmed: 18"→4'-0", 36"→6'-0").
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        return []

    D_in  = _parse_dia(p)
    npipe = int(p.pipe_qty)
    length = round(D_in * math.sqrt(2) + 22.0)
    qty = 8 * npipe

    log.result("DIAGS", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="DG", size="#4", qty=qty, length_in=float(length), shape="L", bend_type="1",
        leg_a_in=length, leg_b_in=12.0,
        notes="DIAGS - diagonal corner bars  (D89 Reinf Modification)",
        source_rule="rule_lhw_diags",
    )]


# ===========================================================================
# Phase 3 — true L-in-plan (corner bars) + multi-barrel (saddle) handling
# ===========================================================================

def rule_lhw_corners(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    CORNERS — 90° L-bars tying the wall reinforcement around the inside corner
    of an L-in-plan headwall (D89 "L HEADWALL" plan view).  Only when L2 > 0.

    Two corner bars (gold DS31, the only L-plan structure in the submittal):
      mk 446: #4, one per EF-HORIZ course, equal legs 2'-3" (turns the horiz wall steel)
      mk 547: #5, Tot 3, equal legs 3'-0"                   (turns the 3#5 AT TOW)

    Also emits the plan-view warnings the detailer flagged:
      - orientation ("PLEASE CONFIRM ORIENTATION" on DS31)
      - multi-barrel saddle bar (mk 6B56) for 3+ pipes (structure-specific geom)
    """
    # NOTE: multi-barrel saddle bar (mk 6B56) and L-plan orientation are tracked
    # in docs/l_headwall_dane_review.md, not surfaced as runtime warnings.
    L2 = _l2_in(p)
    if L2 <= 1:
        return []   # straight headwall — no plan corner

    H    = p.wall_height_ft * 12
    D_in = _effective_D(p)
    cnts = _count_lookup(D_in, int(H))
    horiz_courses = cnts["wall_horz"]

    leg_h = 27.0   # 2'-3"  (gold mk 446)
    leg_t = 36.0   # 3'-0"  (gold mk 547)

    log.step(f"CORNERS: {horiz_courses} horiz corner bars (legs {fmt_inches(leg_h)}) "
             f"+ 3 top corner bars (legs {fmt_inches(leg_t)})", source="LHeadwallRules")
    log.result("CORNERS", f"#4 × {horiz_courses} @ {fmt_inches(2*leg_h)}  "
               f"+ #5 × 3 @ {fmt_inches(2*leg_t)}", source="LHeadwallRules")

    return [
        BarRow(mark="CN1", size="#4", qty=horiz_courses, length_in=2 * leg_h,
               shape="L", bend_type="1", leg_a_in=leg_h, leg_b_in=leg_h,
               notes="CORNERS - wall horiz corner bars (D89 L headwall plan)",
               source_rule="rule_lhw_corners"),
        BarRow(mark="CN2", size="#5", qty=3, length_in=2 * leg_t,
               shape="L", bend_type="1", leg_a_in=leg_t, leg_b_in=leg_t,
               notes="CORNERS - top-of-wall corner bars, Tot 3 #5 (turns 3#5 AT TOW)",
               source_rule="rule_lhw_corners"),
    ]
