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
    length = row["W"] - 4.0

    qty_L1 = math.floor(L1 / 12) + 1
    qty_L2 = math.floor(L2 / 12) + 1
    qty = qty_L1 + qty_L2 - 1  # corner bar shared

    log.step(
        f"TF: L1={fmt_inches(L1)} → {qty_L1}  "
        f"L2={fmt_inches(L2)} → {qty_L2}  corner → total {qty}  "
        f"len=W-4={row['W']}-4={length:.0f}\"",
        source="LHeadwallRules",
    )
    log.result("TF", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="TF", size="#4", qty=qty, length_in=length, shape="Str",
        notes="Trans footing @12\" oc  (L1+L2 faces)",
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
    length = row["W"] - 4.0

    extra  = 1 if no_pipe else 0
    qty_L1 = int(L1) // d_sp + extra
    qty_L2 = int(L2) // d_sp + extra
    qty    = qty_L1 + qty_L2 - 1  # corner shared

    log.step(
        f"D1 @{d_sp}\" oc: L1={fmt_inches(L1)} → {qty_L1}  "
        f"L2={fmt_inches(L2)} → {qty_L2}  corner → total {qty}",
        source="LHeadwallRules",
    )
    log.result("D1", f"{d_size} × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="D1", size=d_size, qty=qty, length_in=length, shape="Str",
        notes=f"D bars @{d_sp}\" oc  (L1+L2 faces)",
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

    log.result("LI", f"#4 × {qty} @ {fmt_inches(length)}  (L-bar)", source="LHeadwallRules")
    return [BarRow(
        mark="LI", size="#4", qty=qty, length_in=length,
        shape="L",
        leg_a_in=leg_a,
        leg_b_in=leg_b,
        notes="Long footing L-bar  (turns corner)",
        source_rule="rule_lhw_long_invert",
    )]


# ---------------------------------------------------------------------------
# VW — vertical wall bars, both faces
# ---------------------------------------------------------------------------

def rule_lhw_vw_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    VW — Vertical wall bars, both faces.

    L1 face:  count table (pipe) or floor(L1/12)+1 (no-pipe)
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
    D_in = _effective_D(p)
    row  = _d89_by_height(H, getattr(p, "loading_case", "D89A"))

    if no_pipe:
        qty_L1 = math.floor(L1 / 12) + 1
        length = H + row["F"] + 7.0
    else:
        cnts   = _count_lookup(D_in, int(H))
        qty_L1 = cnts["vert"]
        length = math.ceil((H + 18) / 6) * 6

    qty_L2 = math.floor(L2 / 12) + 1   # L2 face always spacing formula
    qty    = qty_L1 + qty_L2 - 1       # bundled corner

    log.step(
        f"VW: L1→{qty_L1}  L2→{qty_L2}  bundled corner → total {qty}  "
        f"len={fmt_inches(length)}",
        source="LHeadwallRules",
    )
    log.result("VW", f"#4 × {qty} @ {fmt_inches(length)}", source="LHeadwallRules")
    return [BarRow(
        mark="VW", size="#4", qty=qty, length_in=length, shape="Str",
        notes="Vert wall bars  (L1+L2 faces, bundled corner)",
        source_rule="rule_lhw_vw_bars",
    )]


# ---------------------------------------------------------------------------
# CB — C-bar hairpin type 11, both faces
# ---------------------------------------------------------------------------

def rule_lhw_cb_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    CB — C-bar hairpin (type 11), both faces.

    L1 face:  count table (pipe) or ceil(L1/c_spc)+1 (no-pipe)
    L2 face:  ceil(L2/c_spc)+1  (always no-pipe formula for L2)
    Corner:   shared → subtract 1

    Body, B_leg, C_leg identical to straight headwall formula.
    """
    L1 = p.wall_width_ft * 12
    L2 = _l2_in(p)
    H  = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    D_in = _effective_D(p)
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

    if no_pipe:
        qty_L1 = math.ceil(L1 / c_spc) + 1
    else:
        cnts   = _count_lookup(D_in, int(H))
        qty_L1 = cnts["c_bar"]

    qty_L2 = math.ceil(L2 / c_spc) + 1   # L2 always spacing formula
    qty    = qty_L1 + qty_L2 - 1          # corner shared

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
        notes=f"C-bar @{c_spc}\" oc  (L1+L2 faces)",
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
    log.result("LW2", f"#4 × {qty} @ {fmt_inches(len_L2)}  (L2 face)", source="LHeadwallRules")
    return [
        BarRow(mark="LW1", size="#4", qty=qty, length_in=len_L1, shape="Str",
               notes="Long wall — L1 face",
               source_rule="rule_lhw_lw_bars"),
        BarRow(mark="LW2", size="#4", qty=qty, length_in=len_L2, shape="Str",
               notes="Long wall — L2 face",
               source_rule="rule_lhw_lw_bars"),
    ]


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
    log.result("TW2", f"#5 × 3 @ {fmt_inches(len_L2)}  (L2 face)", source="LHeadwallRules")
    return [
        BarRow(mark="TW1", size="#5", qty=3, length_in=len_L1, shape="Str",
               notes="Top wall #5 Tot 3 — L1 face",
               source_rule="rule_lhw_tw_bars"),
        BarRow(mark="TW2", size="#5", qty=3, length_in=len_L2, shape="Str",
               notes="Top wall #5 Tot 3 — L2 face",
               source_rule="rule_lhw_tw_bars"),
    ]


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

    qty = qty_L1 + qty_L2 - 1  # corner shared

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
        notes="Wall spreader  (L1+L2 faces)",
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
    F_in = float(row["F"])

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
    qty    = qty_L1 + qty_L2 - 1  # corner shared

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
        notes="Mat standee mk400  (L1+L2 faces)",
        source_rule="rule_lhw_st_bars",
    )]
