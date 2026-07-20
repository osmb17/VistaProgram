"""
Rule functions for the unified Caltrans Box Culvert Wingwall template (A-E).

Types A/B/C (straight, D84) are GOLD-DERIVED from Dane Rios's B3-1A barlists
(H=4/6/8/10/12, see WINGWALL_GOLD.md in VistaProgram); scope is the stem +
footing ONLY — no parapet, footing dowel, cutoff wall, or box ties. The stem
back-face c-bar is one continuous Type-13 (2-leg L) bar whose bend IS the
footing anchorage. Bar SIZES / SPACINGS / COUNTS are exact from the verified
B3-1 and D85 tables (wingwall_tables.py).

Dispatch model: the template runs a fixed ordered rule list; each rule checks
p.wingwall_type and returns [] when it does not apply.

Type map
  A / B / C  STRAIGHT wingwall (D84). The stem is a Retaining Wall Type 1; per
             D84 the TYPE selects the B3-1 design case (A->1 level/surcharge
             B3-1A, B->2 2:1 slope B3-1B, C->3 1.5:1 slope B3-1C). Cantilever
             stem on a toe/heel footing (stem + footing only).
  D          STRAIGHT wingwall (D85). Wall panel founded on the RCB bottom slab
             (D85 Note 1) -- NO separate spread footing.
  E          STEPPED wingwall (D85), Type E "k"/"L" table; also slab-founded.

Detailing assumptions (lengths/laps/shapes not dimensioned on the sheet) are
tagged with review_flag for the detailer.
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bar_diameter
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine.wingwall_tables import (
    lookup_case_row,
    lookup_type_e_row,
)

# ── Cover / lap constants ──────────────────────────────────────────────────
_COVER = 3.0                # footing clear cover (in) used in the dim formulas
_HOOK = 18.0                # standard hook/development leg (1'-6") in dim formulas
_BOX_LAP = 24.0             # "extend longitudinal bars 2'-0" into box" (D85; used by D/E)
_CUTOFF_LEG = 36.0          # "k" bars to cutoff wall, 3'-0" leg (D85; used by D/E)
_ABC = ("A", "B", "C")

# D84: "For Design Notes on Type A/B/C wingwalls, see Standard Plans B3-1A/B/C."
# Per the plan, the wingwall TYPE (A/B/C flare geometry) and the stem design
# LOAD CASE (1/2/3 surcharge condition, B3-1A/B/C) are independent axes: a
# straight wingwall of any flare can be designed for any load case. The flare
# letter does not change the stem reinforcement — the load case does. So the
# user picks the load case directly; it is no longer derived from the letter.


def _case_for(p: Params) -> int:
    """B3-1 design load case (1/2/3) for an A/B/C wingwall, chosen by the user."""
    try:
        case = int(getattr(p, "load_case", 1) or 1)
    except (TypeError, ValueError):
        case = 1
    return case if case in (1, 2, 3) else 1


def _parse_zone(spec: str) -> tuple[str, int]:
    """'#5@18' -> ('#5', 18)."""
    size, _, sp = spec.partition("@")
    return size, int(sp)


def _batter_ratio(spec: str | None) -> float:
    """Numeric stem batter slope from the table string: '0.5:12' -> 0.5/12."""
    try:
        rise, _, run = str(spec or "").partition(":")
        return float(rise) / float(run or 12.0)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _vert_lap_in(case: int, h_ft: float, size: str) -> tuple[int, int]:
    """Stem vertical splice lap (2025 B3-1 sheets), per case height threshold:
    Case 1: 35db (H<=18') else 45db.  Cases 2/3: 35db (H<=14') else 45db.
    Returns (db multiplier, lap length in inches)."""
    db = (35 if h_ft <= 18 else 45) if case == 1 else (35 if h_ft <= 14 else 45)
    return db, math.ceil(db * bar_diameter(size))


def _bundle_d(case: int, design_h_ft: float) -> bool:
    """B3-1 Note 4 d-bar bundling range: A H>=22', B H>=26', C H=36' only."""
    return ((case == 1 and design_h_ft >= 22)
            or (case == 2 and design_h_ft >= 26)
            or (case == 3 and design_h_ft >= 36))


def _panels(lol_ft: float) -> int:
    """Number of 10-ft estimating panels in a wall of length lol_ft."""
    return max(1, round(lol_ft / 10.0))


def _along_count(lol_in: float, spacing_in: float, lol_ft: float) -> int:
    """Count of bars spaced @spacing along the wall length (gold convention:
    ceil(LOL/S) + panels — reproduces the estimator's per-10-ft-panel count)."""
    return math.ceil(lol_in / spacing_in) + _panels(lol_ft)


def _nstruct(p: Params) -> int:
    """Number of identical wingwalls (barlist multiplier, template input)."""
    return int(getattr(p, "num_structures", 1) or 1)


def _mult(bars: list[BarRow], n: int) -> list[BarRow]:
    """Scale every bar's quantity by the structure count (n identical walls)."""
    if n != 1:
        for b in bars:
            b.qty *= n
    return bars


# ===========================================================================
# Shared validate + geometry
# ===========================================================================

def rule_ww_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    t = p.wingwall_type
    if p.wall_height_ft <= 0:
        log.warn("H must be > 0", source="WingwallValidate")
    if p.wall_length_ft <= 0:
        log.warn("LOW must be > 0", source="WingwallValidate")
    if t in _ABC and p.wall_height_ft > 36.0:
        log.warn(f"H={p.wall_height_ft}ft exceeds B3-1 table max (36ft) — special design",
                 source="WingwallValidate")
    if t in ("D", "E") and p.wall_height_ft > 14.0:
        log.warn(f"H={p.wall_height_ft}ft exceeds D85 table max (14ft) — extrapolating",
                 source="WingwallValidate")
    return []


def rule_ww_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    t = p.wingwall_type
    if t in _ABC:
        case = _case_for(p)
        row = lookup_case_row(case, p.wall_height_ft)
        log.step(
            f"Wingwall Type {t} (straight, D84) — stem = Retaining Wall Type 1 "
            f"(B3-1{'ABC'[case-1]}), Case {case}. "
            f"H={p.wall_height_ft}ft -> design H={row['design_h_ft']}ft. "
            f"c={row['c']}@{row['S']}\" d={row['d']} W={fmt_inches(row['W'])} "
            f"T={fmt_inches(row['T'])} F={fmt_inches(row['F'])}",
            source="WingwallGeometry",
        )
    elif t == "D":
        log.step(f"Wingwall Type D (straight, D85, slab-founded). "
                 f"H={p.wall_height_ft}ft LOW={p.wall_length_ft}ft", source="WingwallGeometry")
    else:
        e = lookup_type_e_row(p.wall_height_ft)
        log.step(f"Wingwall Type E (stepped, D85, slab-founded). H={p.wall_height_ft}ft -> "
                 f"table H={e['design_h_ft']}ft. k={e['k_bar']}@{e['k_spacing_in']}\" "
                 f"L={e['L_bar']}x{e['L_num_each_wall']}/wall", source="WingwallGeometry")
    return []


# ===========================================================================
# Types A / B / C — straight wingwall, stem + footing only (B3-1A/B/C + D84)
# Gold-derived (Dane Rios B3-1A barlists). See WINGWALL_GOLD.md (VistaProgram).
# Confirmed formulas (5 gold cases, H=4/6/8/10/12):
#   along-qty = ceil(LOL/S)+panels ; O = H+F+7 (c-bar) ;
#   ftg transverse: heel-top B-3+18, heel-bottom B-3-18, toe-top C-3+18 ;
#   ftg longitudinal round(W/5)+1 ; distribution H_ft+8 ;
#   standees (floor(W/30)+1)x(floor(LOL/4)+1) ; spreaders 6 x panels per row.
# Type 13 c-bar = 2-leg 90° L (B=H+F-3 long leg, K=1'-0" hook foot, R=9").
# SCOPE = stem + footing ONLY — no parapet / dowel / cutoff / box ties.
# ===========================================================================

def rule_ww_abc_footing_transverse(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Three footing transverse bars (bars run across the footing width, spaced @S
    along the wall), in gold order. Footing mat = heel side (B) + toe side (C):
      1. main D-bar = heel TOP, size = table d, length = B - 3 + 18
      2. bottom transverse = heel BOTTOM, #5, length = B - 3 - 18
      3. top toe transverse = toe TOP, #5, length = C - 3 + 18
    The +18/-18 is the standard hook (top bars hook up, bottom bars hook down);
    heel bars key off B, the toe bar off C. Row-1 = B-3+18 is Dane's written
    formula on the H=10 sheet (2026-06-27), matching A3/H10/A4 exactly.
    The heel top-mat bar carries mark "D" — it IS the plan's d-bar (Dane
    2026-06-28). Note 4 bundles the d bars on the tallest walls (note only;
    qty is NOT doubled — detailer to confirm).
    """
    if p.wingwall_type not in _ABC:
        return []

    case = _case_for(p)
    row = lookup_case_row(case, p.wall_height_ft)
    B, C, S, d = row["B"], row["C"], row["S"], row["d"]
    lol_in = p.wall_length_ft * 12.0
    qty = _along_count(lol_in, S, p.wall_length_ft)

    len_main = (B or 0.0) - _COVER + _HOOK
    len_bot = (B or 0.0) - _COVER - _HOOK
    len_toe = (C or 0.0) - _COVER + _HOOK
    bundle = ("  (2) bundle d bars per Note 4 — verify"
              if _bundle_d(case, row["design_h_ft"]) else "")

    bars = [
        BarRow(mark="D", size=d, qty=qty, length_in=len_main, shape="Str",
               notes=f"D-bar: footing transverse, top mat (heel) @{S}\" oc{bundle}",
               source_rule="rule_ww_abc_footing_transverse"),
        BarRow(mark="WF2", size="#5", qty=qty, length_in=len_bot, shape="Str",
               notes=f"Footing transverse, bottom mat (heel) @{S}\" oc",
               source_rule="rule_ww_abc_footing_transverse"),
        BarRow(mark="WF3", size="#5", qty=qty, length_in=len_toe, shape="Str",
               notes=f"Footing transverse, top mat (toe) @{S}\" oc",
               source_rule="rule_ww_abc_footing_transverse"),
    ]
    log.step(f"Footing transverse: D-bar {d} x{qty} @{fmt_inches(len_main)} (B-3+18), "
             f"bottom #5 @{fmt_inches(len_bot)} (B-3-18), toe #5 @{fmt_inches(len_toe)} (C-3+18)",
             source="WingwallFooting")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_verticals(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Stem verticals, both faces (stem = Retaining Wall Type 1, B3-1A/B/C).
      * front face: #5 straight, spaced @12" oc (NOT table S)
      * back face : full vertical family from the case table, spaced @S:
          WV2   c-bar (size c), Type 13, footing hook to h2 (or full H)
          WV2S  short-c (size c), Type 13, footing hook to h1 (where listed) —
                interleaves with c, doubling the verticals in the low zone
          WV2B  b splice bar (size b), STRAIGHT, laps c at h2, runs to h3/top
          WV2A  a splice bar (size a), STRAIGHT, laps at h3, runs to top

    Type 13 geometry (Dane Rios 2026-06-28):
      C = 1'-3" hook foot into the footing (FIXED, for R=9")
      K = batter offset at top of bar = batter x sloped-leg run (NOT fixed)
      B = long sloped leg = rise + (F - cover)
      O = rise + F + 7  (gold-confirmed developed length — DO NOT regress)
    Splice laps: 35db/45db per case height threshold (2025 sheets).
    """
    if p.wingwall_type not in _ABC:
        return []

    case = _case_for(p)
    row = lookup_case_row(case, p.wall_height_ft)
    c, S, F = row["c"], row["S"], (row["F"] or 12.0)
    h_in = p.wall_height_ft * 12.0
    lol_in = p.wall_length_ft * 12.0
    slope = _batter_ratio(row["batter"])

    qty_front = _along_count(lol_in, 12.0, p.wall_length_ft)
    qty_back = _along_count(lol_in, S, p.wall_length_ft)

    k_flag = "K per batter x height — Dane to confirm exact"
    splice_flag = "splice tier length / lap position pending Dane's detailer"

    def _type13(mark: str, rise: float, label: str) -> BarRow:
        # rise = the bar's vertical extent above top of footing (h2/h1/full H)
        O = rise + F + 7.0                    # gold: O = rise + F + 7
        leg_b = rise + (F - _COVER)           # long sloped leg incl footing embed
        leg_k = float(round(slope * leg_b))   # batter offset at top of bar
        return BarRow(mark=mark, size=c, qty=qty_back, length_in=O,
                      shape="L13", bend_type="13",
                      leg_o_in=O, leg_b_in=leg_b, leg_c_in=15.0,
                      leg_k_in=leg_k, leg_r_in=9.0,
                      notes=f"{label}, back face, Type 13 (C=1'-3\" foot, "
                            f"K={fmt_inches(leg_k)}, R=9\"), @{S}\" oc "
                            f"(RW Type 1, B3-1{'ABC'[case-1]})",
                      source_rule="rule_ww_abc_verticals", review_flag=k_flag)

    # h2 can tabulate above top of wall (B3-1B H=20': h2=20'-3" vs H=20'-0");
    # a bar cannot extend above the wall, so the rise clamps to H.
    c_rise = min(row["h2"], h_in) if row["h2"] is not None else h_in
    c_label = (f"Stem vertical c-bar to h2(={fmt_inches(row['h2'])})"
               if row["h2"] is not None else "Stem vertical c-bar, full H")
    wv2 = _type13("WV2", c_rise, c_label)
    if row["a"] is not None:
        # Elevation "BUNDLE c BARS" range (tallest walls, where a is listed).
        # Note only — qty NOT doubled (anti-over-quantification; detailer to set).
        wv2.notes += "  (2) bundle c per elevation — verify"

    bars = [
        BarRow(mark="WV1", size="#5", qty=qty_front, length_in=h_in + F + 7.0,
               shape="Str", notes="Stem vertical, front face @12\" oc",
               source_rule="rule_ww_abc_verticals"),
        wv2,
    ]

    if row["h1"] is not None:
        # Short-c doubles the verticals in the low zone (Dane ask 5).
        bars.append(_type13("WV2S", row["h1"],
                            f"Stem vertical short-c to h1(={fmt_inches(row['h1'])})"))

    if row["b"] is not None and row["h2"] is not None:
        db, lap = _vert_lap_in(case, p.wall_height_ft, row["b"])
        b_top = row["h3"] if row["h3"] is not None else h_in
        b_len = max(b_top - min(row["h2"], h_in), 0.0) + lap   # body >= 0, never < lap
        bars.append(BarRow(
            mark="WV2B", size=row["b"], qty=qty_back, length_in=b_len, shape="Str",
            notes=f"b splice bar: laps c at h2(={fmt_inches(row['h2'])}), to "
                  f"{'h3(='+fmt_inches(row['h3'])+')' if row['h3'] is not None else 'top of wall'} "
                  f"+ {db}db lap(={fmt_inches(lap)}); no splice within H/4 of "
                  f"footing (Note 3)",
            source_rule="rule_ww_abc_verticals", review_flag=splice_flag))

    if row["a"] is not None:
        db, lap = _vert_lap_in(case, p.wall_height_ft, row["a"])
        a_bot = row["h3"] if row["h3"] is not None else (row["h2"] or 0.0)
        a_len = h_in - a_bot + lap
        bars.append(BarRow(
            mark="WV2A", size=row["a"], qty=qty_back, length_in=a_len, shape="Str",
            notes=f"a splice bar: laps b/c at h3(={fmt_inches(a_bot)}), runs to "
                  f"top of wall + {db}db lap(={fmt_inches(lap)}); no splice "
                  f"within H/4 of footing (Note 3)",
            source_rule="rule_ww_abc_verticals", review_flag=splice_flag))

    log.step(f"Stem verticals (RW Type 1, B3-1{'ABC'[case-1]}): front #5 x{qty_front} "
             f"@12\" + back family x{qty_back} @{S}\": c={c} to {fmt_inches(c_rise)}"
             + (f", short-c to {fmt_inches(row['h1'])}" if row["h1"] is not None else "")
             + (f", b={row['b']}" if row["b"] is not None else "")
             + (f", a={row['a']}" if row["a"] is not None else ""),
             source="WingwallStem")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_footing_long(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Footing longitudinal #5 (runs along LOL). Count is W-driven (round(W/5)+1)."""
    if p.wingwall_type not in _ABC:
        return []

    row = lookup_case_row(_case_for(p), p.wall_height_ft)
    W = row["W"] or 0.0
    lol_in = p.wall_length_ft * 12.0
    qty = round(W / 5.0) + 1
    length = lol_in - 2 * _COVER

    log.result("WFL", f"#5 x {qty} @ {fmt_inches(length)}",
               "Footing longitudinal (W-driven count)", source="WingwallFooting")
    return _mult([BarRow(mark="WFL", size="#5", qty=qty, length_in=length, shape="Str",
                   notes="Footing longitudinal #5",
                   source_rule="rule_ww_abc_footing_long")],
                 _nstruct(p))


def rule_ww_abc_distribution(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Wall horizontal distribution #5 (runs along LOL, stacked up the height @18").
    Total count = H_ft + 8 (gold H=4/6/8/10). Split by zone bar size: when zone 1
    and zone 2 differ (table zone1_S/zone2_S), emit two rows of half each;
    otherwise one lumped row.
    """
    if p.wingwall_type not in _ABC:
        return []

    row = lookup_case_row(_case_for(p), p.wall_height_ft)
    lol_in = p.wall_length_ft * 12.0
    length = lol_in - 2 * _COVER
    total = int(round(p.wall_height_ft)) + 8
    z1_size, _ = _parse_zone(row["zone1_S"])
    z2_size, _ = _parse_zone(row["zone2_S"])

    if z1_size == z2_size:
        log.result("WH1", f"{z1_size} x {total} @ {fmt_inches(length)}",
                   "Wall distribution zones 1&2", source="WingwallDistribution")
        return _mult([BarRow(mark="WH1", size=z1_size, qty=total, length_in=length, shape="Str",
                       notes="Wall distribution, zones 1 & 2 @18\" oc",
                       source_rule="rule_ww_abc_distribution")], _nstruct(p))

    half = total // 2
    bars = [
        BarRow(mark="WH1", size=z1_size, qty=half, length_in=length, shape="Str",
               notes="Wall distribution, Zone 1 @18\" oc", source_rule="rule_ww_abc_distribution"),
        BarRow(mark="WH2", size=z2_size, qty=total - half, length_in=length, shape="Str",
               notes="Wall distribution, Zone 2 @18\" oc", source_rule="rule_ww_abc_distribution"),
    ]
    log.result("WH1/WH2", f"{z1_size} x{half} + {z2_size} x{total-half} @ {fmt_inches(length)}",
               "Wall distribution split by zone size", source="WingwallDistribution")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_standees(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Footing standees (chairs supporting the top mat). Count is a grid:
      across (footing width) = floor(W/30) + 1
      along  (wall length)   = floor(LOL_ft/4) + 1   (standees @4' oc)
    Standee leg height tracks footing thickness: vertical leg = F - 8.
    """
    if p.wingwall_type not in _ABC:
        return []

    row = lookup_case_row(_case_for(p), p.wall_height_ft)
    W = row["W"] or 0.0
    F = row["F"] or 16.0
    across = math.floor(W / 30.0) + 1
    along = math.floor(p.wall_length_ft / 4.0) + 1
    qty = across * along

    leg = max(F - 8.0, 4.0)          # vertical legs (0-8 at F=16, 0-10 at F=18)
    top = 5.0                        # top span (0-5)
    foot = 18.0                      # bottom feet (1-6)
    length = top + 2 * leg + 2 * foot

    log.result("WST", f"#4 x {qty}", f"Standees ({across} across x {along} along @4')",
               source="WingwallStandees")
    # Same standee shape the Straight Headwall uses (shape "S" / Type 27,
    # symmetric: E=C, F=B) so it renders identically in the app.
    return _mult([BarRow(mark="WST", size="#4", qty=qty, length_in=length, shape="S",
                   bend_type="27", leg_d_in=top, leg_c_in=leg, leg_b_in=foot,
                   notes="Standees @4' oc",
                   source_rule="rule_ww_abc_standees")],
                 _nstruct(p))


def rule_ww_abc_spreaders(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Wall spreaders (U-bars holding the two faces apart at several elevations).
    Each row qty = 6 x panels. Number of rows grows with height; the "top" span
    of each = battered wall gap, stepping up from 6":
        step = 1" if H<=6 else 2"
        N rows = max(3, floor(H_ft/4)+1)
        top_i = 6 + step*i
    """
    if p.wingwall_type not in _ABC:
        return []

    qty_each = 6 * _panels(p.wall_length_ft)
    step = 1.0 if p.wall_height_ft <= 6 else 2.0
    n_rows = max(3, math.floor(p.wall_height_ft / 4.0) + 1)

    bars: list[BarRow] = []
    for i in range(n_rows):
        top = 6.0 + step * i
        leg = 6.0
        length = top + 2 * leg
        bars.append(BarRow(mark=f"WSP{i+1}", size="#4", qty=qty_each, length_in=length,
                           shape="U", bend_type="2", leg_b_in=top, leg_a_in=leg, leg_g_in=leg,
                           notes=f"Wall spreader (gap {fmt_inches(top)})",
                           source_rule="rule_ww_abc_spreaders"))
    log.step(f"Spreaders: {n_rows} rows x {qty_each} ea, gaps {fmt_inches(6.0)}.."
             f"{fmt_inches(6.0 + step*(n_rows-1))} (step {fmt_inches(step)})",
             source="WingwallSpreaders")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_stirrups(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Footing support pins — B3-1B/C only (Cases 2 & 3). Type A / Case 1 takes
    none (0 rows in the table). Dane (2026-06-28): for RW Type 1 Cases 2/3
    take Type T9 bend support bars in the footing — B = footing F minus 6"
    clearance for the height, A = G = 5". Hooked around the transverse bars
    and spaced at 2 x S (Note 5), first pin adjacent to the stem; the number
    of toe and heel ROWS comes from the case table.
    """
    if p.wingwall_type not in _ABC:
        return []

    case = _case_for(p)
    row = lookup_case_row(case, p.wall_height_ft)
    toe = int(row.get("toe_stirrups", 0) or 0)
    heel = int(row.get("heel_stirrups", 0) or 0)
    if toe + heel == 0:
        return []   # Case 1 (Type A) and short B/C walls carry no support pins

    S = row["S"]
    F = row["F"] or 12.0
    lol_in = p.wall_length_ft * 12.0
    along = math.floor(lol_in / (2 * S)) + 1          # @ 2 x S (Note 5)
    leg_b = F - 6.0                                    # B = F - 6" clearance (Dane)
    length = leg_b + 10.0                              # A(5) + B + G(5), developed
    flag = "T9 support pin size #5 assumed — confirm"

    def _pin(mark: str, rows: int, where: str) -> BarRow:
        return BarRow(mark=mark, size="#5", qty=rows * along, length_in=length,
                      shape="T9", bend_type="T9",
                      leg_a_in=5.0, leg_b_in=leg_b, leg_g_in=5.0,
                      notes=f"T9 support pins, {where}: B = F(={fmt_inches(F)}) - 6\" "
                            f"= {fmt_inches(leg_b)}, A=G=5\", @{2*S}\" oc (Note 5)",
                      source_rule="rule_ww_abc_stirrups", review_flag=flag)

    bars: list[BarRow] = []
    if toe:
        bars.append(_pin("WSS1", toe, "footing toe"))
    if heel:
        bars.append(_pin("WSS2", heel, "footing heel"))
    log.step(f"Footing T9 support pins (Case {case}): {toe} toe + {heel} heel row(s) "
             f"x {along} along @2S, #5, B={fmt_inches(leg_b)}", source="WingwallStirrups")
    return _mult(bars, _nstruct(p))


# ===========================================================================
# Type D — straight wingwall (D85), founded on RCB bottom slab
# ===========================================================================

# D85 Type D limits (Elevation): box clear span S <= 5'-0" and "H" <= 5'-0";
# wall plan length each side = 1.5 x "H" max (Section C-C; 3'-6" min);
# wall thickness 1'-0", base 2'-0" wide, T3 >= 10" (Section B-B).
_D_WALL_T = 12.0
_D_BASE_W = 24.0


def rule_ww_type_d(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D85 Type D straight wingwall (Sections B-B / C-C + Elevation):
      #4 @ 9± both faces both ways; #5 Tot 6 at the base; 2-#5 additional +
      #4 Tot 2 in the top (parapet) zone with #4 hoops @9; verticals lap into
      the RCB bottom slab. Box longitudinal bars extend 2'-0" into the
      wingwall and hook into parapet and footing (carried on the box list).
    """
    if p.wingwall_type != "D":
        return []

    h_in = p.wall_height_ft * 12.0
    lol = p.wall_length_ft * 12.0

    if p.wall_height_ft > 5.0:
        log.warn("Type D is limited to \"H\" 5'-0\" Max (D85 Elevation) — "
                 "use Type E or special design", source="WingwallTypeD")
    if lol > 1.5 * h_in:
        log.warn(f"LOW={fmt_inches(lol)} exceeds 1.5 x H = "
                 f"{fmt_inches(1.5 * h_in)} (D85 Section C-C max)",
                 source="WingwallTypeD")

    sp = 9.0
    horiz_pf = math.floor(h_in / sp) + 1
    vert_pf = math.floor(lol / sp) + 1
    vert_len = h_in + _BOX_LAP

    bars = [
        BarRow(mark="WDH", size="#4", qty=horiz_pf * 2, length_in=lol, shape="Str",
               notes="#4 @9± horizontal, both faces (D85 Type D Elevation)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WDV", size="#4", qty=vert_pf * 2, length_in=vert_len, shape="Str",
               notes="#4 @9± vertical, both faces, incl lap into RCB slab (D85 Type D)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WDB", size="#5", qty=6, length_in=lol, shape="Str",
               notes="#5 Tot 6 at base of wall (D85 Type D Section B-B)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WDA", size="#5", qty=2, length_in=lol, shape="Str",
               notes="2-#5 additional bars, top zone (D85 Type D Section B-B)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WD2", size="#4", qty=2, length_in=lol, shape="Str",
               notes="#4 Tot 2, top zone (D85 Type D Section B-B)",
               source_rule="rule_ww_type_d"),
        # Top-zone hoops around the 2-#5 + #4 Tot 2 (Section B-B "#4 [] @ 9").
        # Hoop legs: wall T - 2x2" cover = 8" wide; depth assumed 12" (parapet
        # detail per D82, Note 3) — flagged.
        BarRow(mark="WDO", size="#4", qty=math.floor(lol / sp) + 1,
               length_in=2 * (8.0 + 12.0), shape="Rect", leg_a_in=12.0, leg_b_in=8.0,
               notes="#4 hoops @9, top zone (D85 Type D Section B-B)",
               source_rule="rule_ww_type_d",
               review_flag="top hoop depth assumed 12\" — parapet per D82 (Note 3)"),
    ]
    log.step(f"Type D (D85): #4@9± EF BW (h/face={horiz_pf}, v/face={vert_pf}), "
             f"#5 Tot 6 base, 2-#5 + #4 Tot 2 top, #4 top hoops @9",
             source="WingwallTypeD")
    log.step("Box longitudinal bars extend 2'-0\" into wingwalls and hook into "
             "parapet/footing (D85 Section C-C) — carried on the box barlist.",
             source="WingwallTypeD")
    return bars


# ===========================================================================
# Type E — stepped wingwall (D85 Type E table), founded on RCB bottom slab
# ===========================================================================

# D85 Type E step geometry: "SLOPE 1 1/2:1 OR AS DIRECTED BY ENGINEER.
# STEPS VARIABLE 1'-0" TO 1'-6"." We model DISCRETE steps: the fewest risers
# that keep each riser <= 18" (so risers land in the plan's 12"-18" range),
# tread = 1.5 x riser (the 1.5:1 slope). Bars within the same step share a
# cut length, exactly as they would be detailed.
_E_SLOPE = 1.5          # horizontal run per 1 vertical drop
_E_MIN_BAR = 12.0       # drop bars shorter than this (top of the envelope)


def _e_steps(h_in: float) -> tuple[float, float]:
    """(riser, tread) for a wall of height h: n = ceil(h/18"), tread = 1.5R."""
    n = max(1, math.ceil(h_in / 18.0))
    riser = h_in / n
    return riser, _E_SLOPE * riser


def _e_env_x(y_in: float, h_in: float, low_in: float) -> float:
    """Horizontal wall extent at elevation y (discrete-step envelope)."""
    riser, tread = _e_steps(h_in)
    if y_in >= h_in:
        return 0.0
    return min(low_in, tread * (math.floor((h_in - y_in) / riser) + 1))


def _e_env_h(x_in: float, h_in: float) -> float:
    """Wall height at distance x from the box face (discrete-step envelope)."""
    riser, tread = _e_steps(h_in)
    return max(0.0, h_in - riser * math.floor(x_in / tread))


def _e_stepped_rows(mark: str, size: str, sp: float, h_in: float, low_in: float,
                    *, horizontal: bool, end_lap: float, note: str,
                    rule: str) -> list[BarRow]:
    """
    Emit step-cut bars on one face as BarRows, aggregating equal lengths
    (bars within the same step share a cut length).

    horizontal=True  -> bars at elevations i*sp, length = envelope x + end_lap
    horizontal=False -> bars at offsets i*sp from box face, length = envelope
                        height + end_lap (lap into the RCB bottom slab)
    """
    counts: dict[float, int] = {}
    n = math.floor((h_in if horizontal else low_in) / sp) + 1
    for i in range(n):
        if horizontal:
            raw = _e_env_x(i * sp, h_in, low_in)
        else:
            raw = _e_env_h(i * sp, h_in)
        if raw < _E_MIN_BAR:
            continue
        length = math.ceil(raw + end_lap)
        counts[length] = counts.get(length, 0) + 1
    rows = []
    for j, (length, qty) in enumerate(sorted(counts.items(), reverse=True), 1):
        rows.append(BarRow(
            mark=f"{mark}{j}" if len(counts) > 1 else mark,
            size=size, qty=qty, length_in=float(length), shape="Str",
            notes=note, source_rule=rule,
            review_flag="step-cut length (risers <=18\", 1.5:1) — verify vs step layout",
        ))
    return rows


def rule_ww_type_e(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D85 Type E stepped wingwall (single box culvert), per the plan views:

      Outside face: 'k' horizontal bars (Type E table size/spacing) cut to the
                    1.5:1 step envelope, + #4 @12 verticals.
      Inside face:  'e' horizontal bars @12 max (first two steps continued from
                    the box at the RCB e-bar spacing), + 'm' verticals matching
                    the RCB 'a' bars (spans 4-8: same size+spacing; spans
                    10-14: same size, HALF spacing).
      'L' bars:     concentrated along the 1.5:1 slope diagonal (table).
      Plus: #5 along top, extra #4 @12 Tot 3 into the adjoining box,
            #4 hoops @12 max, 2-#4 L at the cutoff wall.
    """
    if p.wingwall_type != "E":
        return []

    from vistadetail.engine.rules.box_culvert_rules import _bc_lookup

    e = lookup_type_e_row(p.wall_height_ft)
    h_in = p.wall_height_ft * 12.0
    lol = p.wall_length_ft * 12.0
    k_size, k_sp = e["k_bar"], float(e["k_spacing_in"])
    L_size, L_cnt = e["L_bar"], e["L_num_each_wall"]

    single = str(getattr(p, "box_config", "Single")).lower() != "multiple"
    span = int(p.box_span_ft)
    rcb = _bc_lookup(span, int(p.box_height_ft), int(p.max_earth_cover_ft), log)
    nm_name = "n" if single else "m"          # single box -> 'n', multiple -> 'm'
    nm_size = rcb["a_s"]
    nm_sp = float(rcb["a_sp"]) if span <= 8 else float(rcb["a_sp"]) / 2.0
    e_sp_box = float(rcb["e_sp"])

    bars: list[BarRow] = []

    # Outside face: 'k' horizontals (table), step-cut, 2'-0" into the box
    bars += _e_stepped_rows("WEk", k_size, k_sp, h_in, lol,
                            horizontal=True, end_lap=_BOX_LAP,
                            note=f"outside-face 'k' bars @{k_sp:g}\" oc, step-cut, "
                                 f"incl 2'-0\" box lap (D85 Type E)",
                            rule="rule_ww_type_e")

    # Outside face: #4 @12 verticals, step-cut, lap into RCB bottom slab
    bars += _e_stepped_rows("WEV", "#4", 12.0, h_in, lol,
                            horizontal=False, end_lap=_BOX_LAP,
                            note="outside-face #4 @12 verticals, step-cut, lap into "
                                 "RCB slab (D85 Type E; extended for 10'-14' spans)",
                            rule="rule_ww_type_e")

    # Inside face horizontals @12 max, step-cut. Single box: 'b' AND 'e' bars
    # continued from the box in the first two steps; multiple box: 'e' bars.
    horiz_lbl = "'b' and 'e' bars" if single else "'e' bars"
    bars += _e_stepped_rows("WEe", "#4", 12.0, h_in, lol,
                            horizontal=True, end_lap=_BOX_LAP,
                            note=f"inside-face {horiz_lbl} @12\" max, step-cut; first two "
                                 f"steps continued from box @{e_sp_box:g}\" (D85 Type E)",
                            rule="rule_ww_type_e")

    # Inside face verticals: 'n' (single) / 'm' (multiple) = RCB 'a' bars
    # (same size+spacing for spans 4-8; same size, HALF spacing for 10-14)
    bars += _e_stepped_rows("WEn" if single else "WEm", nm_size, nm_sp, h_in, lol,
                            horizontal=False, end_lap=_BOX_LAP,
                            note=f"inside-face '{nm_name}' bars {nm_size}@{nm_sp:g}\" "
                                 f"(= RCB 'a' bars{', half spacing' if span >= 10 else ''}), "
                                 f"step-cut, lap into RCB slab (D85 Type E)",
                            rule="rule_ww_type_e")

    # 'L' bars — concentrated along the 1.5:1 slope diagonal
    drop = h_in - _e_env_h(lol, h_in)
    diag = drop * math.sqrt(1.0 + _E_SLOPE ** 2)
    L_len = math.ceil(diag + 2 * _BOX_LAP)
    bars.append(BarRow(mark="WEL", size=L_size, qty=L_cnt, length_in=float(L_len), shape="Str",
                       notes=f"concentrated 'L' bars along 1.5:1 slope, {L_cnt}/wall "
                             f"(D85 Type E table)",
                       source_rule="rule_ww_type_e",
                       review_flag="L-bar diagonal length from slope geometry — verify"))

    # Top bars (Tot 2 per plan)
    bars.append(BarRow(mark="WET", size="#5", qty=2, length_in=lol, shape="Str",
                       notes="#5 along top of wall, Tot 2 (D85 Type E)",
                       source_rule="rule_ww_type_e"))

    # Extra #4 @12 Tot 3 into the adjoining box — MULTIPLE box only
    if not single:
        bars.append(BarRow(mark="WEX", size="#4", qty=3, length_in=lol + _BOX_LAP, shape="Str",
                           notes="extra #4 @12 Tot 3, extend 2'-0\" into adjoining box "
                                 "section (D85 Type E, multiple box)",
                           source_rule="rule_ww_type_e"))

    # Hoops + cutoff 2-#4 L-bars @12 max (cutoff extends back 2 steps)
    bars.append(BarRow(mark="WEO", size="#4", qty=math.floor(lol / 12.0) + 1,
                       length_in=2 * (h_in + 9.0), shape="Rect", leg_a_in=h_in, leg_b_in=9.0,
                       notes="#4 hoops @12 max (D85 Type E End Elevation)",
                       source_rule="rule_ww_type_e"))
    _, tread = _e_steps(h_in)
    cutoff_run = 2 * tread                      # "EXTEND CUTOFF BACK 2 STEPS"
    wcl_qty = 2 * (math.floor(cutoff_run / 12.0) + 1)
    bars.append(BarRow(mark="WCL", size="#4", qty=wcl_qty, length_in=_CUTOFF_LEG + 12.0,
                       shape="L", bend_type="1", leg_a_in=_CUTOFF_LEG, leg_b_in=12.0,
                       notes="2-#4 @12 max at cutoff wall (D85 Type E; cutoff back 2 steps)",
                       source_rule="rule_ww_type_e",
                       review_flag="cutoff 2-#4 leg dims / run assumed — verify"))

    log.step(f"Type E (D85, {'single' if single else 'multiple'} box): "
             f"k={k_size}@{k_sp:g}\" step-cut, #4@12 verts, {horiz_lbl}@12max, "
             f"{nm_name}={nm_size}@{nm_sp:g}\" (RCB a-bars, span={span}'), "
             f"L={L_size}x{L_cnt} diag {fmt_inches(L_len)}, hoops @12",
             source="WingwallTypeE")
    return bars


# ===========================================================================
# Types D / E shared — cutoff wall (slab-founded, no spread footing)
# ===========================================================================

def rule_ww_de_common(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Shared D/E: toe-of-slope cutoff wall. Per D85 Note 1 the wingwall steel
    connects to the RCB bottom slab, so there is NO separate spread footing mat.
    'k' bars run to the cutoff wall with a 3'-0" leg.
    """
    if p.wingwall_type not in ("D", "E"):
        return []

    lol = p.wall_length_ft * 12.0
    qty = math.floor(lol / 12.0) + 1
    log.result("WCK", f"#4 x {qty} @ {fmt_inches(_CUTOFF_LEG)}",
               "Cutoff wall 'k' bars", source="WingwallDECommon")
    log.step("D/E founded on RCB bottom slab (D85 Note 1) — no separate footing mat; "
             "cutoff wall only.", source="WingwallDECommon")
    return [BarRow(mark="WCK", size="#4", qty=qty, length_in=_CUTOFF_LEG, shape="Str",
                   notes="#4 @12± 'k' bars to cutoff wall, 3'-0\" (D85; omit if paved channel)",
                   source_rule="rule_ww_de_common",
                   review_flag="verify cutoff wall bars vs D85 / footing step")]
