"""
Rule functions for Caltrans D72 CIP Drainage Inlet Types G1, G3, G4, G5, G6.

Based on 2025 Standard Plans D72B, D72C, D72D.

Standard inner width W = 2'-11¾" (35.75") for all G-types (fixed per D72D).
Primary inputs:
  x_dim_ft  = L1, length of inlet box along roadway (ft)
  y_dim_ft  = H, depth from grate to flowline (ft)

Bar designations (D72C Table 2 top slab — same for all types):
  A bars  -- top slab bars spanning W direction  (#5 @ 5")
  B bars  -- top slab bars spanning L direction  (#5 @ 5")
  Hoops   -- perimeter ties at grate level       (#4 @ 5")

Wall bars by type (D72B section annotations):
  G1 -- #4 @ 12" all around    (simple box, no curb extension)
  G3 -- #4 @ 12" all around    (extended wall variant, +2ft ext bars)
  G4 -- #5 @ 5" all around     (concrete curb type; Table C, was @12")
  G5 -- #5 @ 12" all around    (detail A profile)
  G6 -- #4 @ 6" top 2', #3 @ 6" below and vert (was #4 @ 12")

Bottom mat (all types): #4 @ 12" each way
"""

from __future__ import annotations
import math
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_STD_WIDTH_IN: float = 35.75   # 2'-11¾" standard box width (D72D)
_GRATE_DED: dict[str, float] = {"Type 24": 24.0, "Type 18": 18.0}


# ---------------------------------------------------------------------------
# Shared geometry helper
# ---------------------------------------------------------------------------

def _gt_geometry(p: Params, log: ReasoningLogger, label: str = "G-type") -> None:
    """
    Compute geometry for any G-type CIP inlet and store derived attrs on p.

    Derives:
      l_in, h_in, w_in, t_in
      l_bar, w_bar, h_adj
      gut_dim, n_struct, grate_ded
    """
    l_in = p.x_dim_ft * 12.0                           # box length (variable)
    h_in = p.y_dim_ft * 12.0                           # box depth H (variable)
    w_in = _STD_WIDTH_IN                               # fixed 2'-11¾"
    t_in = max(9.0, getattr(p, "wall_thick_in", 9.0))
    n    = int(getattr(p, "num_structures", 1)) or 1

    grate_type = str(getattr(p, "grate_type", "Type 24"))
    grate_ded  = _GRATE_DED.get(grate_type, 24.0)

    # Usable bar lengths (3" clear each end)
    l_bar = l_in - 6.0
    w_bar = w_in - 6.0
    h_adj = h_in + 4.0   # height + 4" development extension into slab

    # Gut dimension (clear grate opening after wall + grate deduction)
    int_l    = l_in - 2.0 * t_in
    gut_dim  = max(0.0, int_l - grate_ded - 5.0)

    setattr(p, "l_in",     l_in)
    setattr(p, "h_in",     h_in)
    setattr(p, "w_in",     w_in)
    setattr(p, "t_in",     t_in)
    setattr(p, "l_bar",    l_bar)
    setattr(p, "w_bar",    w_bar)
    setattr(p, "h_adj",    h_adj)
    setattr(p, "gut_dim",  gut_dim)
    setattr(p, "n_struct", 1)   # rules build PER UNIT; calculator applies n
    setattr(p, "grate_ded", grate_ded)

    log.step(
        f"{label} Geometry: L={l_in/12:.2f}ft, H={h_in/12:.2f}ft, "
        f"W=2'-11¾\" (std), T={t_in:.0f}\"",
        source=f"{label}Geometry",
    )
    log.result(
        "GEOMETRY",
        f"L={l_in/12:.2f}ft, H={h_in/12:.2f}ft, W={w_in:.2f}\" std, "
        f"T={t_in:.0f}\", Gut={gut_dim:.2f}\"",
        source=f"{label}Geometry",
    )


# ---------------------------------------------------------------------------
# Shared wall bar helper
# ---------------------------------------------------------------------------

def _gt_wall_bars(
    p: Params, log: ReasoningLogger,
    bar_size: str, spacing: float, label: str, hook_in: float = 12.0,
) -> list[BarRow]:
    """
    Wall horizontal bars (both directions, both faces).

    Short bars (W-direction, 2 end walls × each face):
      qty = (floor(H/spacing)+1) × 2
      length = w_bar + 2×hook

    Long bars (L-direction, 2 side walls × each face):
      qty = (floor(H/spacing)+1) × 2
      length = l_bar + 2×hook
    """
    from vistadetail.engine.hooks import bend_reduce
    # Dane 2026-11-25 (G4): "type 17 for one foot and above" -- deduct the
    # bends like G1 and write a real U (A, B, G), so the type-17 relabel
    # (tails >= 1'-0") picks it up.  Was the full out-to-out, tail in C.
    courses = math.floor(p.h_in / spacing) + 1
    qty_ws  = courses * 2
    len_ws  = p.w_bar + 2.0 * hook_in - bend_reduce("shape_2", bar_size)

    qty_wl  = courses * 2
    len_wl  = p.l_bar + 2.0 * hook_in - bend_reduce("shape_2", bar_size)

    log.step(
        f"{label} wall horiz {bar_size}@{spacing:.0f}\": "
        f"courses={courses}, W-bars qty={qty_ws} len={fmt_inches(len_ws)}, "
        f"L-bars qty={qty_wl} len={fmt_inches(len_wl)}",
        source=f"{label}WallBars",
    )
    log.result("W1", f"{bar_size} x {qty_ws} @ {fmt_inches(len_ws)}",
               "Wall horiz short (W-dir)", source=f"{label}WallBars")
    log.result("W2", f"{bar_size} x {qty_wl} @ {fmt_inches(len_wl)}",
               "Wall horiz long (L-dir)", source=f"{label}WallBars")

    return [
        BarRow(mark="W1", size=bar_size, qty=qty_ws,
               length_in=len_ws, shape="U", bend_type="2",
               leg_a_in=hook_in, leg_b_in=p.w_bar, leg_g_in=hook_in,
               notes=f"Wall horiz short @{spacing:.0f}oc, 1ft hook EE",
               source_rule=f"rule_{label.lower()}_wall_bars"),
        BarRow(mark="W2", size=bar_size, qty=qty_wl,
               length_in=len_wl, shape="U", bend_type="2",
               leg_a_in=hook_in, leg_b_in=p.l_bar, leg_g_in=hook_in,
               notes=f"Wall horiz long @{spacing:.0f}oc, 1ft hook EE",
               source_rule=f"rule_{label.lower()}_wall_bars"),
    ]


def _gt_vert_bars(
    p: Params, log: ReasoningLogger,
    bar_size: str, spacing: float, label: str, tail_in: float = 12.0,
) -> list[BarRow]:
    """
    Wall vertical bars (all walls, both faces).

    Short-wall verticals (W-direction walls):
      qty = (floor(w_bar/spacing)+1) × 2
    Long-wall verticals (L-direction walls):
      qty = (floor(l_bar/spacing)+1) × 2
    Length = h_adj + tail
    """
    qty_vs = (math.floor(p.w_bar / spacing) + 1) * 2
    qty_vl = (math.floor(p.l_bar / spacing) + 1) * 2
    length = p.h_adj + tail_in

    log.step(
        f"{label} wall vert {bar_size}@{spacing:.0f}\": "
        f"short-wall qty={qty_vs}, long-wall qty={qty_vl}, len={fmt_inches(length)}",
        source=f"{label}VertBars",
    )
    log.result("V1", f"{bar_size} x {qty_vs} @ {fmt_inches(length)}",
               "Wall vert short walls, 1ft tail", source=f"{label}VertBars")
    log.result("V2", f"{bar_size} x {qty_vl} @ {fmt_inches(length)}",
               "Wall vert long walls, 1ft tail", source=f"{label}VertBars")

    return [
        BarRow(mark="V1", size=bar_size, qty=qty_vs,
               length_in=length, shape="L",
               leg_a_in=p.h_adj, leg_b_in=tail_in,
               notes=f"Wall vert short walls @{spacing:.0f}oc, 1ft tail",
               source_rule=f"rule_{label.lower()}_wall_bars"),
        BarRow(mark="V2", size=bar_size, qty=qty_vl,
               length_in=length, shape="L",
               leg_a_in=p.h_adj, leg_b_in=tail_in,
               notes=f"Wall vert long walls @{spacing:.0f}oc, 1ft tail",
               source_rule=f"rule_{label.lower()}_wall_bars"),
    ]


# ---------------------------------------------------------------------------
# Shared top slab (Table 2, D72C — same for all G-types)
# ---------------------------------------------------------------------------

def _gt_top_slab(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """
    Top slab A & B bars per D72C Table 2 (same for all G-types).

    A bars: #5@5" spanning across W (one bar per 5" along L)
    B bars: #5@5" spanning across L (one bar per 5" along W)
    """
    # A bars: qty along L, length = w_bar
    qty_a = max(2, math.ceil(p.l_bar / 5.0) + 1)
    len_a = p.w_bar

    # B bars: qty along W, length = l_bar
    qty_b = max(2, math.ceil(p.w_bar / 5.0) + 1)
    len_b = p.l_bar

    log.step(
        f"{label} top slab: A bars #5@5\" qty={qty_a} len={fmt_inches(len_a)}, "
        f"B bars #5@5\" qty={qty_b} len={fmt_inches(len_b)}",
        source=f"{label}TopSlab",
    )
    log.result("A1", f"#5 x {qty_a} @ {fmt_inches(len_a)}", "Top slab A bars @5oc",
               source=f"{label}TopSlab")
    log.result("B1", f"#5 x {qty_b} @ {fmt_inches(len_b)}", "Top slab B bars @5oc",
               source=f"{label}TopSlab")

    return [
        BarRow(mark="A1", size="#5", qty=qty_a,
               length_in=len_a, shape="Str",
               notes="Top slab A bars @5oc", source_rule=f"rule_{label.lower()}_top_slab"),
        BarRow(mark="B1", size="#5", qty=qty_b,
               length_in=len_b, shape="Str",
               notes="Top slab B bars @5oc", source_rule=f"rule_{label.lower()}_top_slab"),
    ]


# ---------------------------------------------------------------------------
# Shared hoops (Table 2, D72C — #4@5", same for all G-types)
# ---------------------------------------------------------------------------

def _gt_hoops(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """
    Hoops per D72C Table 2: #4@5" rectangular, at grate level along L.
    Stock length = 2×(w + t) − bend_reduce(shape_4, #4) for 4-bend closed hoop.
    """
    from vistadetail.engine.hooks import bend_reduce

    qty    = math.ceil(p.l_bar / 5.0) + 1
    perim  = 2.0 * (p.w_bar + p.t_in)
    deduct = bend_reduce("shape_4", "#4")
    stock  = perim - deduct

    log.step(
        f"{label} hoops #4@5\": qty={qty}, perim={fmt_inches(perim)}, "
        f"−{deduct}\" bend deduction = {fmt_inches(stock)}",
        source=f"{label}Hoops",
    )
    log.result("HP", f"#4 x {qty} @ {fmt_inches(stock)}", "Hoops #4@5oc",
               source=f"{label}Hoops")

    return [
        BarRow(mark="HP", size="#4", qty=qty,
               length_in=stock, shape="Rect",
               leg_a_in=p.w_bar, leg_b_in=p.t_in,
               notes="#4 hoops @5oc", source_rule=f"rule_{label.lower()}_hoops"),
    ]


# ---------------------------------------------------------------------------
# Shared bottom mat (#4@12" each way — same for all G-types)
# ---------------------------------------------------------------------------

# Dane 2026-11-25 (G2): G4 "#5 @ 5, it's a Caltrans callout and it's correct"
# (D72B, 10" slab); G6 "9'' spacing" (D72B "#4 @ 9", 8" slab).  Was #4 @ 12.
_GT_MAT: dict[str, tuple[str, float]] = {"G4": ("#5", 5.0), "G6": ("#4", 9.0)}


def _gt_bottom_mat(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """Bottom mat each way: G4 #5 @ 5, G6 #4 @ 9 (D72B, Dane 2026-11-25)."""
    size, sp = _GT_MAT.get(label, ("#4", 12.0))
    qty_1 = math.ceil(p.l_bar / sp) + 1
    qty_2 = math.ceil(p.w_bar / sp) + 1

    log.step(
        f"{label} bottom mat {size}@{sp:g}\": "
        f"BM1={qty_1} len={fmt_inches(p.w_bar)}, BM2={qty_2} len={fmt_inches(p.l_bar)}",
        source=f"{label}BottomMat",
    )
    log.result("BM1", f"{size} x {qty_1} @ {fmt_inches(p.w_bar)}", f"Bottom mat @{sp:g}oc",
               source=f"{label}BottomMat")
    log.result("BM2", f"{size} x {qty_2} @ {fmt_inches(p.l_bar)}", f"Bottom mat @{sp:g}oc",
               source=f"{label}BottomMat")

    return [
        BarRow(mark="BM1", size=size, qty=qty_1,
               length_in=p.w_bar, shape="Str",
               notes=f"Bottom mat W-dir @{sp:g}oc", source_rule=f"rule_{label.lower()}_bottom_mat"),
        BarRow(mark="BM2", size=size, qty=qty_2,
               length_in=p.l_bar, shape="Str",
               notes=f"Bottom mat L-dir @{sp:g}oc", source_rule=f"rule_{label.lower()}_bottom_mat"),
    ]


# ===========================================================================
# STANDARD G-INLET  (Dane model, from his 2026-07-16 G1/G3/G5 barlists)
#
# Types G1, G3, G5 are single-grate CIP drainage inlets with a FIXED interior
# of 3'-0" (long) x 2'-0" (short).  Per Dane: "X and Y do not change, 3ft by
# 2ft interior."  The ONLY variables are:
#     H  -- inlet height, grate to flowline  (<= 6'-6" per D72B/D72C)
#     T  -- wall thickness (6" standard; up to 10" if the inspector approves)
#
# Bar set (reproduces Dane's barlists at H=6'-6", T=6"):
#     Bottom mat  #4 @ 9"  each way, straight
#     Top 2 ft    #4 @ 6"  horiz U-bars (1'-0" corner legs), both directions
#     Below top   #3 @ 6"  horiz U-bars (1'-0" corner legs), both directions
#     Verticals   #3 @ 6"  L-bars, H+3" leg + 1'-0" foot, around perimeter
# G3/G5 add a curb (see per-type rules).  There is NO top-slab rebar (the top
# is a steel grate frame) and NO separate perimeter hoop -- the #4 top-2ft
# bars serve that role.
#
# Count generalization (single data point at H=6'-6", T=6"): the top-2ft and
# @6oc / @9oc counts scale with H and T; the small curb quantities are pinned
# to Dane's nominal values.  Open items tracked in docs/g_inlet_dane_review.md.
# ---------------------------------------------------------------------------
_STD_L_INT: float = 36.0    # 3'-0" fixed interior length
_STD_W_INT: float = 24.0    # 2'-0" fixed interior width
_CORNER_LEG: float = 12.0   # 1'-0" corner return leg on horizontal U-bars
_VERT_FOOT: float = 12.0    # 1'-0" foot on vertical L-bars
_H_MAX_IN: float = 78.0     # 6'-6" max height for standard G1/G3/G5

# Reinforcement pattern of the rebuilt fixed-interior types, from Dane's 7-16
# barlists.  Named because the plan diagram prints them as its bar callout --
# the two used to be written out separately and drifted apart.
_STD_WALL_SP: float = 6.0       # wall bars, horizontal and vertical, @6" oc
_STD_MAT_SP: float = 9.0        # bottom mat @9" oc each way
_STD_TOP_ZONE_IN: float = 24.0  # top 2'-0" carries the heavier horizontal
_STD_TOP_SIZE: str = "#4"       # top-2ft horizontals, and the bottom mat
_STD_BELOW_SIZE: str = "#3"     # horizontals below the top 2ft, and verticals


def std_bar_callout() -> str:
    """The bar note the D72B plan diagram prints for G1/G3/G5.

    Built from the constants the rules run on, so a change to the pattern
    cannot leave the drawing describing the old one.
    """
    return (f"{_STD_TOP_SIZE} @ {_STD_WALL_SP:.0f}\" "
            f"TOP {fmt_inches(_STD_TOP_ZONE_IN)}\n"
            f"{_STD_BELOW_SIZE} @ {_STD_WALL_SP:.0f}\" BELOW\n"
            f"VERT {_STD_BELOW_SIZE} @ {_STD_WALL_SP:.0f}\" ALL AROUND")


def _std_geometry(p: Params, log: ReasoningLogger, label: str) -> None:
    """Fixed-interior G-inlet geometry.  Stores h_in, t_in, l_cl, w_cl, n_struct."""
    h_in = p.y_dim_ft * 12.0
    t_in = max(6.0, getattr(p, "wall_thick_in", 6.0))
    # Bar length = interior + 2T - 6" (3" clear each end).  This coincides with
    # the older "interior + T" form at T=6" (the only thickness in Dane's 7-16
    # barlists), so both fit that data; his G1 example sheets at T=8" are the
    # discriminator and print 2'-10" / 3'-10" = interior + 2T - 6, not the
    # 2'-8" / 3'-8" the + T form gives.  Same form the GT family already uses.
    # Evidence: G1.5.0..4.0H and G1.6.6..5.6H example pairs (6 sub-examples at
    # T=8"); see docs/g_inlet_dane_review.md.
    l_cl = _STD_L_INT + 2.0 * t_in - 6.0    # long direction  (3'-6" at T=6")
    w_cl = _STD_W_INT + 2.0 * t_in - 6.0    # short direction (2'-6" at T=6")
    n    = int(getattr(p, "num_structures", 1)) or 1

    setattr(p, "h_in", h_in)
    setattr(p, "t_in", t_in)
    setattr(p, "l_cl", l_cl)
    setattr(p, "w_cl", w_cl)
    setattr(p, "n_struct", 1)   # rules build PER UNIT; calculator applies n

    log.step(
        f"{label} geometry (fixed 3'-0\"x2'-0\" interior): "
        f"H={fmt_inches(h_in)}, T={t_in:.0f}\", "
        f"ring CL long={fmt_inches(l_cl)}, short={fmt_inches(w_cl)}",
        source=f"{label}Geometry",
    )
    log.result("GEOMETRY",
               f"H={fmt_inches(h_in)}, T={t_in:.0f}\", "
               f"CL {fmt_inches(l_cl)} x {fmt_inches(w_cl)}",
               source=f"{label}Geometry")


def _std_validate(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """Validate a standard G-inlet (H cap, T range)."""
    if p.y_dim_ft * 12.0 > _H_MAX_IN + 0.01:
        log.warn(f"{label}: H={p.y_dim_ft:g}ft exceeds the 6'-6\" max for a "
                 f"standard {label} inlet (D72C).", source=f"{label}Validate")
    if p.y_dim_ft < 2.0:
        log.warn(f"{label}: H={p.y_dim_ft:g}ft is below the practical minimum.",
                 source=f"{label}Validate")
    t = getattr(p, "wall_thick_in", 6.0)
    if t > 10.0:
        log.warn(f"{label}: T={t:g}\" exceeds 10\" -- needs inspector approval per Dane.",
                 source=f"{label}Validate")
    return []


def _std_bottom_mat(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """Bottom mat #4 @ 9" each way (straight)."""
    rule = f"rule_{label.lower()}_bottom_mat"
    qty_short = math.ceil(_STD_L_INT / _STD_MAT_SP) + 1  # 5: span 2ft, along 3ft
    qty_long  = math.ceil(_STD_W_INT / _STD_MAT_SP) + 1  # 4: span 3ft, along 2ft

    log.result("BM1", f"#4 x {qty_short} @ {fmt_inches(p.w_cl)}",
               "Bottom mat @9oc (spans 2ft)", source=f"{label}BottomMat")
    log.result("BM2", f"#4 x {qty_long} @ {fmt_inches(p.l_cl)}",
               "Bottom mat @9oc (spans 3ft)", source=f"{label}BottomMat")
    return [
        BarRow(mark="BM1", size="#4", qty=qty_short, length_in=p.w_cl, shape="Str",
               notes="Bottom mat @9oc, run along 3ft length", source_rule=rule),
        BarRow(mark="BM2", size="#4", qty=qty_long, length_in=p.l_cl, shape="Str",
               notes="Bottom mat @9oc, run along 2ft width", source_rule=rule),
    ]


def _u_bar(mark: str, size: str, qty: int, mid_in: float,
           notes: str, rule: str) -> BarRow:
    """Horizontal wall U-bar: 1'-0" | mid | 1'-0" (bend type 2; legs A, B, G)."""
    from vistadetail.engine.hooks import bend_reduce
    stock = 2.0 * _CORNER_LEG + mid_in - bend_reduce("shape_2", size)
    return BarRow(mark=mark, size=size, qty=qty, length_in=stock, shape="U",
                  bend_type="2", leg_a_in=_CORNER_LEG, leg_b_in=mid_in,
                  leg_g_in=_CORNER_LEG, notes=notes, source_rule=rule)


def _vert_bar(mark: str, qty: int, leg_in: float, notes: str, rule: str) -> BarRow:
    """Vertical wall L-bar: leg + 1'-0" foot (bend type 1), #3."""
    from vistadetail.engine.hooks import bend_reduce
    stock = leg_in + _VERT_FOOT - bend_reduce("shape_1", "#3")
    return BarRow(mark=mark, size="#3", qty=qty, length_in=stock, shape="L",
                  bend_type="1", leg_a_in=leg_in, leg_b_in=_VERT_FOOT,
                  notes=notes, source_rule=rule)


def _std_wall_horiz(p: Params, log: ReasoningLogger, label: str) -> list[BarRow]:
    """Top-2ft #4 and below-top #3 horizontal U-bars, both directions."""
    rule = f"rule_{label.lower()}_wall_bars"
    top_courses   = max(0, math.floor(_STD_TOP_ZONE_IN / _STD_WALL_SP))
    below_courses = max(0, math.floor(
        (p.h_in - _STD_TOP_ZONE_IN) / _STD_WALL_SP) + 2)   # 4 / 11 at H=6'-6"
    q_top   = top_courses * 2      # x2 walls per direction
    q_below = below_courses * 2

    log.step(f"{label} wall horiz @6oc: top-2ft {top_courses} courses (#4), "
             f"below {below_courses} courses (#3), each direction x2 walls",
             source=f"{label}WallHoriz")

    # G1/G3/G5 have a fixed 3'-0" x 2'-0" box; G6 (variable L) says short / long.
    sw, lw = ("2ft walls", "3ft walls") if label in ("G1", "G3", "G5") else ("short walls", "long walls")
    rows = [
        _u_bar("TW", "#4", q_top,   p.w_cl, f"Top 2ft horiz, {sw} @6oc", rule),
        _u_bar("TL", "#4", q_top,   p.l_cl, f"Top 2ft horiz, {lw} @6oc", rule),
        _u_bar("HW", "#3", q_below, p.w_cl, f"Below top 2ft horiz, {sw} @6oc", rule),
        _u_bar("HL", "#3", q_below, p.l_cl, f"Below top 2ft horiz, {lw} @6oc", rule),
    ]
    for r in rows:
        log.result(r.mark, f"{r.size} x {r.qty} @ {fmt_inches(r.length_in)}",
                   r.notes, source=f"{label}WallHoriz")
    return rows


def _n_vert(p: Params) -> int:
    """Perimeter vertical count @6oc around the centerline ring (26 at T=6")."""
    perim = 2.0 * (p.l_cl + p.w_cl)
    return int(round(perim / _STD_WALL_SP)) + 2


def _n_curb(p: Params) -> int:
    """Curb-wall bar count @6oc along the 3ft wall (10 at T=6")."""
    return math.floor(p.l_cl / _STD_WALL_SP) + 3


# ===========================================================================
# G1  --  Standard single-grate box, no curb  (D72B)
# ===========================================================================

def rule_g1_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G1 CIP inlet geometry (fixed 3'-0"x2'-0" interior)."""
    _std_geometry(p, log, "G1")
    return []


def rule_g1_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Validate G1 inputs."""
    return _std_validate(p, log, "G1")


def rule_g1_bottom_mat(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G1 bottom mat #4 @ 9" each way."""
    return _std_bottom_mat(p, log, "G1")


def rule_g1_wall_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G1 wall bars: horizontal U-bars + vertical L-bars all around."""
    rows = _std_wall_horiz(p, log, "G1")
    n_v = _n_vert(p)
    leg = p.h_in + 3.0
    vb  = _vert_bar("VB", n_v, leg, "Verticals all around @6oc, 1ft foot",
                    "rule_g1_wall_bars")
    log.result("VB", f"#3 x {n_v} @ {fmt_inches(vb.length_in)}",
               "Verticals all around", source="G1WallBars")
    rows.append(vb)
    return rows


# ===========================================================================
# G3  --  Standard box with a curb on one 3ft wall  (D72B)
#
# "Identical to G1, only difference is the curb."  The curb-side wall verticals
# run taller (H+15") and are beveled/cut to fit the curb; the other three sides
# keep the regular H+3" verticals.  One extra course of #4 horizontal sits in
# the curb.
# ===========================================================================

def rule_g3_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G3 CIP inlet geometry (fixed interior, curb on one 3ft wall)."""
    _std_geometry(p, log, "G3")
    return []


def rule_g3_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _std_validate(p, log, "G3")


def rule_g3_bottom_mat(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G3 bottom mat #4 @ 9" each way."""
    return _std_bottom_mat(p, log, "G3")


def rule_g3_wall_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G3 wall bars: horiz U-bars, split verticals (curb-side taller), curb bar."""
    rule = "rule_g3_wall_bars"
    rows = _std_wall_horiz(p, log, "G3")

    # Verticals: curb on one 3ft wall -> non-curb (H+3") + taller curb-side (H+15")
    n_all    = _n_vert(p)
    n_curb   = _n_curb(p)              # 10 at T=6"
    n_reg    = n_all - 4               # 22 at T=6"
    leg_reg  = p.h_in + 3.0
    # Dane 2026-11-25 (F4): "a foot at most for that, not 15''" -- the curb-side
    # vertical runs H + 1'-0" (was H + 15").
    leg_curb = p.h_in + 12.0

    vb = _vert_bar("VB", n_reg, leg_reg,
                   "Verticals, not on curb side @6oc", rule)
    vc = _vert_bar("VC", n_curb, leg_curb,
                   "Verticals curb side @6oc, bevel & cut to fit curb", rule)
    ch = BarRow(mark="CH", size="#4", qty=4, length_in=p.l_cl, shape="Str",
                notes="Horizontal in curb", source_rule=rule)

    log.result("VB", f"#3 x {n_reg} @ {fmt_inches(vb.length_in)}",
               "Verticals, not curb side", source="G3WallBars")
    log.result("VC", f"#3 x {n_curb} @ {fmt_inches(vc.length_in)}",
               "Verticals, curb side (beveled)", source="G3WallBars")
    log.result("CH", f"#4 x 4 @ {fmt_inches(p.l_cl)}", "Horizontal in curb",
               source="G3WallBars")

    rows += [vb, vc, ch]
    return rows


# ===========================================================================
# G4  --  Concrete curb type, #5@12" all around  (D72B)
# ===========================================================================

def rule_g4_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G4 CIP inlet geometry."""
    _gt_geometry(p, log, "G4")
    return []


def rule_g4_wall_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G4 wall bars: #5 @ 5" all around (D72G Table C, G4 up to 8'-0", T = 9").

    Was #5 @ 12"; the plan (D72B / Table C) calls #5 @ 5 (doc answer G1,
    2026-11-24, accepted by the owner 2026-11-25)."""
    horiz = _gt_wall_bars(p, log, "#5", 5.0, "G4")
    vert  = _gt_vert_bars(p, log, "#5", 5.0, "G4")
    return horiz + vert


def rule_g4_top_slab(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_top_slab(p, log, "G4")


def rule_g4_hoops(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_hoops(p, log, "G4")


def rule_g4_bottom_mat(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_bottom_mat(p, log, "G4")


def rule_g4_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    if p.x_dim_ft < 1.0:
        log.warn("L1 < 1ft -- minimum box length per D72.Dane 08/16/2026", source="G4Validate")
    if p.y_dim_ft < 1.0:
        log.warn("H < 1ft -- minimum box depth per D72.Dane 08/16/2026", source="G4Validate")
    if p.x_dim_ft > 20.0:
        log.warn(f"L1={p.x_dim_ft}ft -- verify pipe penetration clearance (D72B Note 15).",
                 source="G4Validate")
    return []


# ===========================================================================
# G5  --  Standard box with a curb, spliced-dowel curb detail  (D72B)
#
# "Identical to G3."  Same base box, but instead of running the wall verticals
# up into the curb, G5 keeps the regular H+3" verticals all around and adds
# separate offset (crank) dowels that splice to the verticals and turn into
# the curb, plus one course of #4 horizontal in the curb.
# ===========================================================================

def rule_g5_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G5 CIP inlet geometry (fixed interior, spliced-dowel curb)."""
    _std_geometry(p, log, "G5")
    return []


def rule_g5_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _std_validate(p, log, "G5")


# Curb splice dowel detail per inlet. Both details draw the same bar -- 2"
# cover, 2" offset, 6" diagonal, live vertical leg -- against a different curb
# face: A is the stepped/square profile, B the curved one.
#
# ASSUMPTION pending confirmation: only G5 emits this dowel today, and it is
# mapped to detail A. Add an inlet here when its curb face is the curved one;
# anything unlisted falls back to A.
_CURB_DOWEL_DETAIL: dict[str, str] = {
    "G5": "0",
}


def _curb_dowel_type(p: Params) -> str:
    """Bend type for the curb splice dowel: "0" (detail A) or "0B" (detail B)."""
    inlet = str(getattr(p, "inlet_type", "") or "").upper()
    return _CURB_DOWEL_DETAIL.get(inlet, "0")


def rule_g5_bottom_mat(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G5 bottom mat #4 @ 9" each way."""
    return _std_bottom_mat(p, log, "G5")


def rule_g5_wall_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G5 wall bars: horiz U-bars, verticals all around, curb bar + splice dowels."""
    from vistadetail.engine.hooks import bend_reduce
    rule = "rule_g5_wall_bars"
    rows = _std_wall_horiz(p, log, "G5")

    # Verticals all around (same as G1)
    n_v = _n_vert(p)
    leg = p.h_in + 3.0
    vb  = _vert_bar("VB", n_v, leg, "Verticals all around @6oc, 1ft foot", rule)
    log.result("VB", f"#3 x {n_v} @ {fmt_inches(vb.length_in)}",
               "Verticals all around", source="G5WallBars")

    # Horizontal in curb
    ch = BarRow(mark="CH", size="#4", qty=4, length_in=p.l_cl, shape="Str",
                notes="Horizontal in curb", source_rule=rule)
    log.result("CH", f"#4 x 4 @ {fmt_inches(p.l_cl)}", "Horizontal in curb",
               source="G5WallBars")

    # Curb splice dowels: offset (crank) bar A=2'-6" B=6" C=1.5" D=6"
    n_cs = _n_curb(p)                        # 10 at T=6"
    # A is the live vertical leg; B/C/D belong to the bend type, not to this
    # rule -- they are the numbers printed on the detail.
    from vistadetail.engine.bend_types import BEND_TYPE_0_FIXED_IN as _T0
    a = 30.0
    b, c, d = _T0["B"], _T0["C"], _T0["D"]
    stock = a + b + c + d - bend_reduce("shape_2", "#3")
    # bend_type "0" = custom detail. Without it shape "S" resolves to bend
    # type 14 (the S-standee) and the barlist drew a trapezoid for a dowel.
    # The detail follows the curb face the inlet has (Waldo, 2026-09-05).
    cs = BarRow(mark="CS", size="#3", qty=n_cs, length_in=stock, shape="S",
                bend_type=_curb_dowel_type(p),
                leg_a_in=a, leg_b_in=b, leg_c_in=c, leg_d_in=d,
                notes="Curb splice to vertical (offset dowel) @6oc",
                source_rule=rule)
    log.result("CS", f"#3 x {n_cs} @ {fmt_inches(stock)}",
               "Curb splice dowels (A=2'-6 B=0'-6 C=0'-1½ D=0'-6)", source="G5WallBars")

    rows += [vb, ch, cs]
    return rows


# ===========================================================================
# G6  --  Same-slope gutter (no depression), #4@12" all around  (D72B)
# ===========================================================================

def rule_g6_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G6 CIP inlet geometry -- flush with gutter, no depression."""
    _gt_geometry(p, log, "G6")
    log.step("G6: SAME SLOPE AS GUTTER -- no gutter depression.", source="G6Geometry")
    return []


def rule_g6_wall_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """G6 wall bars per D72B: #4 @ 6 through the top 2'-0", #3 @ 6 below,
    verticals #3 @ 6 -- the G1/G3/G5 pattern (owner 2026-11-25: "#3 @ 6 not
    #4 @ 12, #4 @ 6 for the top 2 feet").  Was #4 @ 12 both ways."""
    setattr(p, "w_cl", p.w_bar)          # the G1 helper reads w_cl / l_cl
    setattr(p, "l_cl", p.l_bar)
    horiz = _std_wall_horiz(p, log, "G6")
    vert  = _gt_vert_bars(p, log, _STD_BELOW_SIZE, _STD_WALL_SP, "G6")
    return horiz + vert


def rule_g6_top_slab(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_top_slab(p, log, "G6")


def rule_g6_hoops(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_hoops(p, log, "G6")


def rule_g6_bottom_mat(p: Params, log: ReasoningLogger) -> list[BarRow]:
    return _gt_bottom_mat(p, log, "G6")


def rule_g6_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    if p.x_dim_ft < 2.0:
        log.warn("L1 < 2ft -- minimum box length per D72.", source="G6Validate")
    if p.y_dim_ft < 2.0:
        log.warn("H < 2ft -- minimum box depth per D72.", source="G6Validate")
    return []


# ===========================================================================
# Merged "G Inlet" family dispatcher (Waldo 2026-08-03)
#
# G1/G3/G4/G5/G6 are one picker entry with an `inlet_type` selector: the same
# questions and inputs for every type, with the diagram (and the bars below)
# switching to the type that was picked. Each type still runs exactly the rule
# sequence its own template ran, in the same order, so the barlists are
# unchanged — this only replaces five template entries with one.
# ===========================================================================

_TYPE_RULE_SEQUENCE: dict[str, tuple] = {
    # Rebuilt fixed-interior types (Dane's 7-16 barlists): only T and H vary.
    "G1": (rule_g1_validate, rule_g1_geometry, rule_g1_bottom_mat, rule_g1_wall_bars),
    "G3": (rule_g3_validate, rule_g3_geometry, rule_g3_bottom_mat, rule_g3_wall_bars),
    "G5": (rule_g5_validate, rule_g5_geometry, rule_g5_bottom_mat, rule_g5_wall_bars),
    # Legacy variable-L types, still pending Dane barlists: these also read
    # x_dim_ft (L1) and grate_type, which is why the form asks for them only
    # when one of these is picked.
    "G4": (rule_g4_validate, rule_g4_geometry, rule_g4_wall_bars,
           rule_g4_top_slab, rule_g4_bottom_mat, rule_g4_hoops),
    "G6": (rule_g6_validate, rule_g6_geometry, rule_g6_wall_bars,
           rule_g6_top_slab, rule_g6_bottom_mat, rule_g6_hoops),
}

G_INLET_TYPES: tuple[str, ...] = ("G1", "G3", "G4", "G5", "G6")

# Types whose rules need the legacy variable-length inputs (L1 + grate type).
G_VARIABLE_L_TYPES: tuple[str, ...] = ("G4", "G6")


def rule_g_inlet(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Run the picked G type's own rule sequence, in its original order."""
    inlet_type = str(getattr(p, "inlet_type", "G1")).strip().upper()
    sequence = _TYPE_RULE_SEQUENCE.get(inlet_type)
    if sequence is None:
        log.warn(f"Unknown G inlet type {inlet_type!r}; falling back to G1.",
                 source="GInlet")
        inlet_type = "G1"
        sequence = _TYPE_RULE_SEQUENCE["G1"]
    log.step(f"G inlet type {inlet_type} (Caltrans D72B/D72C)", source="GInlet")
    rows: list[BarRow] = []
    for fn in sequence:
        rows.extend(fn(p, log))
    return rows
