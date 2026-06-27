"""
Rule functions for the unified Caltrans Box Culvert Wingwall template (A-E).

Types A/B/C (straight, D84) — the stem is a Retaining Wall Type 1 (B3-1A/B/C
by design load case). These rules are derived from gold barlists supplied by
Dane Rios (Vista Steel) for B3-1A across H=4/6/8/12 ft and LOL=10/20 ft (see
WINGWALL_GOLD.md). SCOPE for A/B/C is the **stem + footing only** — NO parapet,
box-connection ties, or cutoff wall (those belong to a separate D84 layer).

Confirmed formulas (gold-verified, 4 cases):
  * along-wall qty (bars spaced @S along LOL) = ceil(LOL_in/S) + panels,
    panels = round(LOL_ft/10)   (estimator counts in 10-ft panels)
  * footing geometry identity: B + C = W  (B heel, C toe)
  * footing transverse bottom (heel)  = B - 3 - 18      (#5)
  * footing transverse top toe        = C - 3 + 18      (#5)
  * footing transverse main "D-bar"   = W - 3 - 18      (size = table d) [*]
  * c-bar overall length O            = H + F + 7       (Type 13 bend)
  * front-face #5 straight vertical    = O, spaced @12" (not table S)
  * footing longitudinal #5 count     = round(W/5) + 1  (W-driven) [empirical]
  * wall distribution #5 count total  = H_ft + 8        (split by zone size) [*]
  * standees                          = (floor(W/30)+1) x (floor(LOL_ft/4)+1)
  * wall spreaders (each row)         = 6 x panels

[*] WORKING ASSUMPTIONS pending Dane's correction (flagged on the bars):
  - the main "D-bar" length W-3-18 fits H6 exactly but not the other recorded
    sheets (suspected hand-input error); no written formula on the sheets.
  - distribution H_ft+8 matches H=4/6/8; the H=12 sheet shows 32 (suspected
    input error — Dane re-verifying).
  - the c-bar bend B-leg is under detailer review (Dane); the bar LENGTH (=O)
    is solid, the interior bend legs are best-effort.

Type D (straight, D85) and Type E (stepped, D85) rules are unchanged.
"""

from __future__ import annotations

import math

from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine.wingwall_tables import (
    lookup_case_row,
    lookup_type_e_row,
)

# ── Constants ──────────────────────────────────────────────────────────────
_COVER = 3.0                # footing clear cover (in) used in the dim formulas
_HOOK = 18.0                # standard hook/development leg (1'-6") in dim formulas
_BOX_LAP = 24.0             # "extend longitudinal bars 2'-0" into box" (D85)
_CUTOFF_LEG = 36.0          # "k" bars to cutoff wall, 3'-0" leg (D85)
_ABC = ("A", "B", "C")

# D84: "For Design Notes on Type A, Type B and Type C wingwalls, see Standard
# Plans B3-1A, B3-1B and B3-1C." So the wingwall type selects the B3-1 load case
# (A->1 level/surcharge, B->2 2:1 slope, C->3 1.5:1 slope). The separate
# load_case input is a legacy override only.
_TYPE_CASE = {"A": 1, "B": 2, "C": 3}


def _case_for(p: Params) -> int:
    """B3-1 design load case for an A/B/C wingwall (from the D84 type mapping)."""
    return _TYPE_CASE.get(p.wingwall_type, getattr(p, "load_case", 1))


def _parse_zone(spec: str) -> tuple[str, int]:
    """'#5@18' -> ('#5', 18)."""
    size, _, sp = spec.partition("@")
    return size, int(sp)


def _panels(lol_ft: float) -> int:
    """Number of 10-ft estimating panels in a wall of length lol_ft."""
    return max(1, round(lol_ft / 10.0))


def _along_count(lol_in: float, spacing_in: float, lol_ft: float) -> int:
    """
    Count of bars spaced @spacing along the wall length.

    Gold convention: ceil(LOL/S) + panels. The "+panels" reproduces the
    estimator's per-10-ft-panel count (the bar at each panel joint is counted
    in both panels) — e.g. @12" over 20' = 20 + 2 = 22, @9" over 20' = 27 + 2.
    """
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
        log.warn("LOL must be > 0", source="WingwallValidate")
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
            f"Wingwall Type {t} (straight, D84) — Case {case}/B3-1"
            f"{'ABC'[case-1]}. H={p.wall_height_ft}ft -> design H={row['design_h_ft']}ft. "
            f"c={row['c']}@{row['S']}\" d={row['d']} W={fmt_inches(row['W'])} "
            f"T={fmt_inches(row['T'])} F={fmt_inches(row['F'])}",
            source="WingwallGeometry",
        )
    elif t == "D":
        log.step(f"Wingwall Type D (straight, D85, slab-founded). "
                 f"H={p.wall_height_ft}ft LOL={p.wall_length_ft}ft", source="WingwallGeometry")
    else:
        e = lookup_type_e_row(p.wall_height_ft)
        log.step(f"Wingwall Type E (stepped, D85, slab-founded). H={p.wall_height_ft}ft -> "
                 f"table H={e['design_h_ft']}ft. k={e['k_bar']}@{e['k_spacing_in']}\" "
                 f"L={e['L_bar']}x{e['L_num_each_wall']}/wall", source="WingwallGeometry")
    return []


# ===========================================================================
# Types A / B / C — straight wingwall, stem + footing only (B3-1A/B/C + D84)
# Gold-derived (Dane Rios B3-1A barlists). See WINGWALL_GOLD.md.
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
    """
    if p.wingwall_type not in _ABC:
        return []

    row = lookup_case_row(_case_for(p), p.wall_height_ft)
    B, C, S, d = row["B"], row["C"], row["S"], row["d"]
    lol_in = p.wall_length_ft * 12.0
    qty = _along_count(lol_in, S, p.wall_length_ft)

    len_main = (B or 0.0) - _COVER + _HOOK
    len_bot = (B or 0.0) - _COVER - _HOOK
    len_toe = (C or 0.0) - _COVER + _HOOK

    bars = [
        BarRow(mark="WF1", size=d, qty=qty, length_in=len_main, shape="Str",
               notes=f"footing transverse main D-bar (heel top mat) @{S}\" oc, B-3+18",
               source_rule="rule_ww_abc_footing_transverse"),
        BarRow(mark="WF2", size="#5", qty=qty, length_in=len_bot, shape="Str",
               notes=f"footing transverse bottom (heel) @{S}\" oc, B-3-18",
               source_rule="rule_ww_abc_footing_transverse"),
        BarRow(mark="WF3", size="#5", qty=qty, length_in=len_toe, shape="Str",
               notes=f"footing transverse top toe @{S}\" oc, C-3+18",
               source_rule="rule_ww_abc_footing_transverse"),
    ]
    log.step(f"Footing transverse: D-bar {d} x{qty} @{fmt_inches(len_main)} (B-3+18), "
             f"bottom #5 @{fmt_inches(len_bot)} (B-3-18), toe #5 @{fmt_inches(len_toe)} (C-3+18)",
             source="WingwallFooting")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_verticals(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Stem verticals, both faces. Overall bar length O = H + F + 7 (gold-verified).
      * front face: #5 straight, spaced @12" oc (NOT table S)
      * back face : c-bar (size = table c), Type 13 bend, spaced @S
        The Type 13 bend is the footing anchorage (no separate dowel). Interior
        bend legs are best-effort and under detailer review (Dane); the bar
        LENGTH (=O) is gold-confirmed.
    """
    if p.wingwall_type not in _ABC:
        return []

    row = lookup_case_row(_case_for(p), p.wall_height_ft)
    c, S, F = row["c"], row["S"], (row["F"] or 12.0)
    h_in = p.wall_height_ft * 12.0
    lol_in = p.wall_length_ft * 12.0
    O = h_in + F + 7.0

    qty_front = _along_count(lol_in, 12.0, p.wall_length_ft)
    qty_back = _along_count(lol_in, S, p.wall_length_ft)

    # Type 13 = 2-leg 90° L-bend (Dane Rios, 2026-06-26 — supersedes the earlier
    # B/C/D/K interior-leg guess):
    #   B = long sloped leg up the stem = H + F - cover
    #   K = 90° hook foot into footing = 12" (1'-0", same as Dane's #6 dowel detail)
    #   O = overall = B + K - 2" bend deduction = H + F + 7   (gold-confirmed)
    #   R = 9" inside radius
    leg_b = h_in + F - _COVER          # long leg up the stem
    leg_k = 12.0                       # 90° hook foot into footing (1'-0")
    bars = [
        BarRow(mark="WV1", size="#5", qty=qty_front, length_in=O, shape="Str",
               notes="stem vertical, front face (length = O = H+F+7), @12\" oc",
               source_rule="rule_ww_abc_verticals"),
        BarRow(mark="WV2", size=c, qty=qty_back, length_in=O, shape="L", bend_type="13",
               leg_o_in=O, leg_b_in=leg_b, leg_k_in=leg_k, leg_r_in=9.0,
               notes=f"stem vertical c-bar, back face, Type 13 bend (2-leg L: B={fmt_inches(leg_b)} "
                     f"long leg, K=1'-0\" hook foot, R=9\", O=H+F+7), @{S}\" oc; "
                     "footing anchorage included (no separate dowel)",
               source_rule="rule_ww_abc_verticals"),
    ]
    log.step(f"Stem verticals: front #5 x{qty_front} @12\" + back c-bar {c} x{qty_back} @{S}\", "
             f"O={fmt_inches(O)} (=H+F+7)", source="WingwallStem")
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
                   notes="footing longitudinal #5 (count round(W/5)+1, W-driven; distributed "
                         "steel — Caltrans B3-1A/D84 plan minimum is '#5 Tot 4')",
                   source_rule="rule_ww_abc_footing_long",
                   review_flag="footing-long uses Vista distributed count round(W/5)+1 (gold "
                               "17@W~80, 21@W=99); plan minimum is #5 Tot 4 — intentional per Dane")],
                 _nstruct(p))


def rule_ww_abc_distribution(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Wall horizontal distribution #5 (runs along LOL, stacked up the height @18").
    Total count = H_ft + 8 (gold H=4/6/8). Split by zone bar size: when zone 1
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
    flag = ("distribution count uses H_ft+8 (gold H=4/6/8); the H=12 sheet shows 32 "
            "— suspected input error, pending Dane")

    if z1_size == z2_size:
        log.result("WH1", f"{z1_size} x {total} @ {fmt_inches(length)}",
                   "Wall distribution zones 1&2 (H_ft+8)", source="WingwallDistribution")
        return _mult([BarRow(mark="WH1", size=z1_size, qty=total, length_in=length, shape="Str",
                       notes="wall distribution, zones 1&2 @18\" oc (count = H_ft+8)",
                       source_rule="rule_ww_abc_distribution", review_flag=flag)], _nstruct(p))

    half = total // 2
    bars = [
        BarRow(mark="WH1", size=z1_size, qty=half, length_in=length, shape="Str",
               notes="wall distribution, Zone 1 @18\" oc", source_rule="rule_ww_abc_distribution",
               review_flag=flag),
        BarRow(mark="WH2", size=z2_size, qty=total - half, length_in=length, shape="Str",
               notes="wall distribution, Zone 2 @18\" oc", source_rule="rule_ww_abc_distribution",
               review_flag=flag),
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
    return _mult([BarRow(mark="WST", size="#4", qty=qty, length_in=length, shape="Standee",
                   bend_type="26", leg_d_in=top, leg_c_in=leg, leg_e_in=leg,
                   leg_b_in=foot, leg_f_in=foot,
                   notes=f"standees @4' oc ({across} across x {along} along); leg=F-8",
                   source_rule="rule_ww_abc_standees",
                   review_flag="standee detail dims approximate (leg=F-8); count gold-verified")],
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
                           notes=f"wall spreader (gap {fmt_inches(top)}), U-bar",
                           source_rule="rule_ww_abc_spreaders",
                           review_flag="spreader row count / gap steps derived from limited gold"))
    log.step(f"Spreaders: {n_rows} rows x {qty_each} ea, gaps {fmt_inches(6.0)}.."
             f"{fmt_inches(6.0 + step*(n_rows-1))} (step {fmt_inches(step)})",
             source="WingwallSpreaders")
    return _mult(bars, _nstruct(p))


def rule_ww_abc_stirrups(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Footing toe/heel shear stirrups — B3-1B/C only (Cases 2 & 3). Type A / Case 1
    has none. Per B3-1B/C Note 5: hook stirrups around the transverse bars and
    space at 2 x S (alternating with the transverse @S bars). The required number
    of toe and heel stirrup ROWS comes from the case table; stirrup size is #4 for
    H<=24', #5 for H>=26' (plan callout).

    NO B/C gold barlist exists yet, so the count formula (rows x along-positions)
    and the stirrup length are PLAN-DERIVED and flagged — to be verified when Dane
    supplies B3-1B/C barlists.
    """
    if p.wingwall_type not in _ABC:
        return []

    case = _case_for(p)
    row = lookup_case_row(case, p.wall_height_ft)
    toe = int(row.get("toe_stirrups", 0) or 0)
    heel = int(row.get("heel_stirrups", 0) or 0)
    if toe + heel == 0:
        return []   # Case 1 (Type A) and short B/C walls carry no footing stirrups

    S = row["S"]
    F = row["F"] or 12.0
    lol_in = p.wall_length_ft * 12.0
    along = math.floor(lol_in / (2 * S)) + 1          # @ 2 x S (Note 5)
    size = "#4" if p.wall_height_ft <= 24 else "#5"   # plan: #4 H<=24', #5 H>=26'
    leg = max(F - 2 * _COVER, 4.0)                     # legs through footing depth
    length = 2 * leg + 12.0                            # U-stirrup, approx
    flag = (f"B3-1 Case {case} footing stirrups are PLAN-DERIVED (count = rows x "
            f"along@2S, length approx) — no B/C gold yet, verify with Dane")

    bars: list[BarRow] = []
    if toe:
        bars.append(BarRow(mark="WSS1", size=size, qty=toe * along, length_in=length,
                           shape="U", bend_type="2", leg_a_in=leg, leg_b_in=12.0, leg_g_in=leg,
                           notes=f"footing TOE shear stirrups, {toe} row(s) @2S={2*S}\" oc "
                                 f"(B3-1 Case {case} Note 5)",
                           source_rule="rule_ww_abc_stirrups", review_flag=flag))
    if heel:
        bars.append(BarRow(mark="WSS2", size=size, qty=heel * along, length_in=length,
                           shape="U", bend_type="2", leg_a_in=leg, leg_b_in=12.0, leg_g_in=leg,
                           notes=f"footing HEEL shear stirrups, {heel} row(s) @2S={2*S}\" oc "
                                 f"(B3-1 Case {case} Note 5)",
                           source_rule="rule_ww_abc_stirrups", review_flag=flag))
    log.step(f"Footing stirrups (Case {case}): {toe} toe + {heel} heel row(s) x {along} "
             f"along @2S, {size}", source="WingwallStirrups")
    return _mult(bars, _nstruct(p))


# ===========================================================================
# Type D — straight wingwall (D85), founded on RCB bottom slab
# ===========================================================================

def rule_ww_type_d(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D85 Type D straight wingwall: #4 @ 9 both faces both ways; #5 along top Tot 6;
    2-#5 additional; #4 Tot 2; #4 hoops @ 9. Vertical bars lap into the RCB slab.
    """
    if p.wingwall_type != "D":
        return []

    h_in = p.wall_height_ft * 12.0
    lol = p.wall_length_ft * 12.0
    sp = 9.0
    horiz_pf = math.floor(h_in / sp) + 1
    vert_pf = math.floor(lol / sp) + 1
    vert_len = h_in + _BOX_LAP

    bars = [
        BarRow(mark="WDH", size="#4", qty=horiz_pf * 2, length_in=lol, shape="Str",
               notes="#4 @9 horizontal, both faces (D85 Type D)", source_rule="rule_ww_type_d"),
        BarRow(mark="WDV", size="#4", qty=vert_pf * 2, length_in=vert_len, shape="Str",
               notes="#4 @9 vertical, both faces, incl lap into RCB slab (D85 Type D)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WDT", size="#5", qty=6, length_in=lol, shape="Str",
               notes="#5 along top of wall, Tot 6 (D85 Type D Section B-B)",
               source_rule="rule_ww_type_d"),
        BarRow(mark="WDA", size="#5", qty=2, length_in=lol, shape="Str",
               notes="2-#5 additional bars (D85 Type D Section B-B)", source_rule="rule_ww_type_d"),
        BarRow(mark="WD2", size="#4", qty=2, length_in=lol, shape="Str",
               notes="#4 Tot 2 (D85 Type D)", source_rule="rule_ww_type_d"),
        BarRow(mark="WDO", size="#4", qty=math.floor(lol / sp) + 1,
               length_in=2 * (h_in + 9.0), shape="Rect", leg_a_in=h_in, leg_b_in=9.0,
               notes="#4 hoops @9 (D85 Type D Section B-B)", source_rule="rule_ww_type_d"),
    ]
    log.step(f"Type D (D85): #4@9 EF BW (h/face={horiz_pf}, v/face={vert_pf}), "
             f"#5 top Tot 6, 2-#5 add, #4 Tot 2, hoops @9", source="WingwallTypeD")
    return _mult(bars, _nstruct(p))


# ===========================================================================
# Type E — stepped wingwall (D85 Type E table), founded on RCB bottom slab
# ===========================================================================

def rule_ww_type_e(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D85 Type E stepped wingwall: 'k' bars (outside face, table) + 'L' bars
    (concentrated, table) + #5 along top Tot 2 + extra #4 @12 Tot 3 into box +
    #4 hoops @12. 'n'/'m' inside-face bars match the adjacent RCB 'a' bars
    (need box span) so they are noted, not generated.
    """
    if p.wingwall_type != "E":
        return []

    e = lookup_type_e_row(p.wall_height_ft)
    h_in = p.wall_height_ft * 12.0
    lol = p.wall_length_ft * 12.0
    k_size, k_sp = e["k_bar"], e["k_spacing_in"]
    L_size, L_cnt = e["L_bar"], e["L_num_each_wall"]
    length = lol + _BOX_LAP
    k_qty = math.floor(h_in / k_sp) + 1

    bars = [
        BarRow(mark="WEk", size=k_size, qty=k_qty, length_in=length, shape="Str",
               notes=f"outside-face 'k' bars @{k_sp}\" oc, incl 2'-0\" box lap (D85 Type E)",
               source_rule="rule_ww_type_e"),
        BarRow(mark="WEL", size=L_size, qty=L_cnt, length_in=length, shape="Str",
               notes=f"concentrated 'L' bars, {L_cnt}/wall (D85 Type E table)",
               source_rule="rule_ww_type_e"),
        BarRow(mark="WET", size="#5", qty=2, length_in=lol, shape="Str",
               notes="#5 along top of wall, Tot 2 (D85 Type E)", source_rule="rule_ww_type_e"),
        BarRow(mark="WEX", size="#4", qty=3, length_in=lol + _BOX_LAP, shape="Str",
               notes="extra #4 @12 Tot 3, extend 2'-0\" into adjoining box (D85 Type E)",
               source_rule="rule_ww_type_e"),
        BarRow(mark="WEO", size="#4", qty=math.floor(lol / 12.0) + 1,
               length_in=2 * (h_in + 9.0), shape="Rect", leg_a_in=h_in, leg_b_in=9.0,
               notes="#4 hoops @12 max (D85 Type E End Elevation)", source_rule="rule_ww_type_e"),
    ]
    log.step(f"Type E (D85): k={k_size}@{k_sp}\" qty={k_qty}, L={L_size}x{L_cnt}/wall, "
             f"#5 top Tot 2, extra #4 Tot 3, hoops @12", source="WingwallTypeE")
    log.warn("Type E 'n'/'m' inside-face bars match the adjacent RCB 'a' bars — supply from "
             "box culvert design (not generated here).", source="WingwallTypeE")
    return _mult(bars, _nstruct(p))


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
    return _mult([BarRow(mark="WCK", size="#4", qty=qty, length_in=_CUTOFF_LEG, shape="Str",
                   notes="#4 @12± 'k' bars to cutoff wall, 3'-0\" (D85; omit if paved channel)",
                   source_rule="rule_ww_de_common",
                   review_flag="verify cutoff wall bars vs D85 / footing step")], _nstruct(p))
