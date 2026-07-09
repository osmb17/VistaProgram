"""
Rule functions for Caltrans Retaining Wall Type 1 (B3-1A/B/C).

STANDARD PLAN WALLS ONLY. All bar sizes, spacings, and dimensions come from
the verified 2025 Standard Plan tables in vistadetail/engine/wingwall_tables.py
(B3-1A Case 1, B3-1B Case 2, B3-1C Case 3) — the same data the D84 wingwall
Types A/B/C use, interpreted the same way. Project-engineered walls (varying H,
special geometry/surcharge) should use the generic Retaining Wall template
with custom inputs instead.

Design basis (B3-1):
  AASHTO LRFD 8th Ed w/ CA Amendments (Preface Apr 2019)
  f'c = 3,600 psi, fy = 60,000 psi
  Soil: gamma = 120 pcf, phi = 34 deg
  Cover: 2" stem, 3" footing

Marks:
  CW1  -- c-bars: primary back-face vertical (to h2, or full H)
  CW1S -- short-c: supplemental base verticals (to h1, where listed)
  CW1B -- b-bars: back-face splice tier (laps c at h2, runs to h3/top)
  CW1A -- a-bars: top back-face splice tier (laps at h3, runs to top of wall)
  CW1F -- front-face verticals (#5@12 H<=18' Case 1, else match Zone 2 s)
  CW2  -- Zone 1 (top half) horizontal distribution, each face
  CW3  -- Zone 2 (bottom half) horizontal distribution, each face
  CW4  -- bottom mat transverse, full width (H-band size @ 12")
  CW4T -- toe top transverse (H-band size @ 12", C - 3 + 18 hook)
  D    -- heel top mat d @ S (the plan's D-bar — Dane 2026-06-28)
  CW6  -- footing longitudinal #5 Tot 4 at the stem
  CW6L -- footing longitudinal @ "S", both mats (#4/#5 per 2025 callout)
  CW6S -- toe/heel T9 support pins (Cases 2/3 only)
  CW7  -- stem-footing dowels
  CW9  -- shear key U-bars (optional)
  CW10 -- e-bars at expansion joints (B3-1 Note 5)
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bar_diameter, hook_add, min_bend_diameter
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine.wingwall_tables import lookup_case_row, select_design_h

# Cover per Caltrans B3-1 typical section / ACI 318-19 Table 20.6.1.3.1
_STEM_COVER = 2.0   # inches
_FTG_COVER = 3.0    # inches


def _case_num(p: Params) -> int:
    """'case_1' / 'case_2' / 'case_3' -> 1 / 2 / 3."""
    return int(str(getattr(p, "wall_case", "case_1")).rsplit("_", 1)[-1])


def _row(p: Params) -> dict:
    return lookup_case_row(_case_num(p), p.design_h_ft)


def _parse_zone(spec: str) -> tuple[str, int]:
    """'#5@18' -> ('#5', 18)."""
    size, _, sp = spec.partition("@")
    return size, int(sp)


def _stem_lap_db(case: int, h_ft: float) -> int:
    """Stem vertical lap class (2025 B3-1 sheets), per case height threshold:
    Case 1: 35db (H<=18') else 45db.  Cases 2/3: 35db (H<=14') else 45db."""
    if case == 1:
        return 35 if h_ft <= 18 else 45
    return 35 if h_ft <= 14 else 45


def _bundle_d(case: int, design_h_ft: float) -> bool:
    """B3-1 Note 4 d-bar bundling range: A H>=22', B H>=26', C H=36' only."""
    return ((case == 1 and design_h_ft >= 22)
            or (case == 2 and design_h_ft >= 26)
            or (case == 3 and design_h_ft >= 36))


# 2025 section callouts (decoded 2026-07-03): footing bottom-mat transverse
# size runs by Design H band, always @ 12" oc (the d @ S bar is the heel TOP
# mat only). Bands: (H ceiling, size).
_BOTTOM_MAT_BANDS = {
    1: ((24, "#5"), (30, "#6"), (999, "#7")),
    2: ((10, "#5"), (20, "#6"), (999, "#7")),
    3: ((22, "#5"), (999, "#6")),
}

# Optional-key depth bands per case (2025 sections; key sits at W/3).
_KEY_DEPTH_BANDS = {
    1: ((14, 8.0), (999, 12.0)),
    2: ((8, 12.0), (999, 15.0)),
    3: ((10, 8.0), (26, 12.0), (999, 15.0)),
}


def _h_band(bands: tuple, h_ft: float):
    """First band value whose H ceiling covers h_ft."""
    for h_max, val in bands:
        if h_ft <= h_max:
            return val
    return bands[-1][1]


def _ftg_longl_size(case: int, h_ft: float) -> str:
    """Footing longitudinal @ "S" size per the 2025 section callouts:
    A: #5 all H.  B: #4 H<=24' / #5 H>=26'.  C: #4 H=10'-22' / #5 elsewhere."""
    if case == 1:
        return "#5"
    if case == 2:
        return "#4" if h_ft <= 24 else "#5"
    return "#4" if 10 <= h_ft <= 22 else "#5"


# ---------------------------------------------------------------------------
# CW1 family -- stem verticals (c / short-c / b / a), exact per case table
# ---------------------------------------------------------------------------

def rule_ct_rw_stem_vert(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Stem vertical bars per B3-1 case table (same model as D84 wingwalls):
    c-bars to h2 (or full H), short-c to h1, b splice bars lapping c at h2
    (to h3/top), a splice bars lapping at h3 (to top of wall, tallest walls).
    Splice laps 35db/45db per case height threshold (2025 sheets)."""
    row = _row(p)
    case = _case_num(p)
    stem_ht = p.design_h_ft * 12.0
    wall_len = p.wall_length_ft * 12.0
    S = row["S"]
    qty = math.floor((wall_len - 2 * _STEM_COVER) / S) + 1

    bars: list[BarRow] = []

    # h2 can tabulate above top of wall (B3-1B H=20': h2=20'-3" vs H=20'-0");
    # a bar cannot extend above the wall, so the cut clamps to stem height.
    c_top = min(row["h2"], stem_ht) if row["h2"] is not None else stem_ht
    log.step(f"B3-1{'ABC'[case-1]} H={row['design_h_ft']}': c={row['c']}@{S}\" "
             f"to {fmt_inches(c_top)}  qty={qty}", source="CaltransRetWallRules")
    log.result("CW1", f"{row['c']} x {qty} @ {fmt_inches(c_top)}",
               source="CaltransRetWallRules")
    c_note = (f"c-bars primary vert @{S}\" oc, joint to "
              f"{'h2='+fmt_inches(row['h2']) if row['h2'] else 'full H'} "
              f"(B3-1{'ABC'[case-1]})")
    if row["a"] is not None:
        c_note += "  (2) bundle c per elevation — verify"
    bars.append(BarRow(
        mark="CW1", size=row["c"], qty=qty, length_in=c_top, shape="Str",
        notes=c_note,
        source_rule="rule_ct_rw_stem_vert",
    ))

    if row["h1"] is not None:
        bars.append(BarRow(
            mark="CW1S", size=row["c"], qty=qty, length_in=row["h1"], shape="Str",
            notes=f"short-c supplemental vert @{S}\" oc, joint to h1={fmt_inches(row['h1'])}",
            source_rule="rule_ct_rw_stem_vert",
        ))

    splice_flag = "splice tier length / lap position pending Dane's detailer"

    if row["b"] is not None and row["h2"] is not None:
        lap_db = _stem_lap_db(case, p.design_h_ft)
        lap_in = math.ceil(lap_db * bar_diameter(row["b"]))
        b_top = row["h3"] if row["h3"] is not None else stem_ht
        bars.append(BarRow(
            mark="CW1B", size=row["b"], qty=qty,
            length_in=max(b_top - min(row["h2"], stem_ht), 0.0) + lap_in, shape="Str",
            notes=f"b splice bar @{S}\" oc: laps c at h2(={fmt_inches(row['h2'])}), to "
                  f"{'h3(='+fmt_inches(row['h3'])+')' if row['h3'] is not None else 'top of wall'} "
                  f"+ {lap_db}db lap(={fmt_inches(lap_in)}); no splice within H/4 of "
                  f"footing (Note 3)",
            source_rule="rule_ct_rw_stem_vert",
            review_flag=splice_flag,
        ))

    if row["a"] is not None:
        lap_db = _stem_lap_db(case, p.design_h_ft)
        lap_in = math.ceil(lap_db * bar_diameter(row["a"]))
        a_bot = row["h3"] if row["h3"] is not None else (row["h2"] or 0.0)
        bars.append(BarRow(
            mark="CW1A", size=row["a"], qty=qty,
            length_in=stem_ht - a_bot + lap_in, shape="Str",
            notes=f"a splice bar @{S}\" oc: laps b/c at h3(={fmt_inches(a_bot)}), "
                  f"runs to top of wall + {lap_db}db lap(={fmt_inches(lap_in)}); "
                  f"no splice within H/4 of footing (Note 3)",
            source_rule="rule_ct_rw_stem_vert",
            review_flag=splice_flag,
        ))

    # Front-face verticals (2025 sections): Case 1 = #5 @ 12" for H <= 18',
    # else match Zone 2 s bars; the B/C sections read "MATCH ZONE 2 s BARS"
    # with no explicit band, so Cases 2/3 match Zone 2 at all heights.
    if case == 1 and p.design_h_ft <= 18:
        f_size, f_sp = "#5", 12
        f_basis = "#5@12 (H<=18')"
    else:
        f_size, f_sp = _parse_zone(row["zone2_S"])
        f_basis = "match Zone 2 s bars"
    qty_f = math.floor((wall_len - 2 * _STEM_COVER) / f_sp) + 1
    f_len = stem_ht + (row["F"] or 12.0) + 7.0     # same anchorage as wingwall WV1
    bars.append(BarRow(
        mark="CW1F", size=f_size, qty=qty_f, length_in=f_len, shape="Str",
        notes=f"front-face verticals @{f_sp}\" oc ({f_basis}, 2025 section): "
              f"H(={fmt_inches(stem_ht)}) + F + 7\" = {fmt_inches(f_len)}",
        source_rule="rule_ct_rw_stem_vert",
        review_flag="front-face vertical spec/anchorage per 2025 section — "
                    "verify" + ("" if case == 1 else " (B/C band unconfirmed)"),
    ))

    return bars


# ---------------------------------------------------------------------------
# CW2/CW3 -- horizontal distribution by zone, exact per case table
# ---------------------------------------------------------------------------

def rule_ct_rw_stem_horiz(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Stem horizontal distribution ('S' bars): Zone 1 = top half, Zone 2 =
    bottom half, size/spacing exact from the case table, each face."""
    row = _row(p)
    stem_ht = p.design_h_ft * 12.0
    bar_len = p.wall_length_ft * 12.0 - 2 * _STEM_COVER
    half = stem_ht / 2.0
    bars: list[BarRow] = []

    for key, name, mark in (("zone1_S", "Zone 1 (top)", "CW2"),
                            ("zone2_S", "Zone 2 (bot)", "CW3")):
        size, sp = _parse_zone(row[key])
        per_face = math.floor(half / sp) + 1
        total = per_face * 2
        log.result(mark, f"{size} x {total} @ {fmt_inches(bar_len)}",
                   f"{name} horiz EF @{sp}\"", source="CaltransRetWallRules")
        bars.append(BarRow(
            mark=mark, size=size, qty=total, length_in=bar_len, shape="Str",
            notes=f"{name} horizontal distribution EF @{sp}\" oc (B3-1)",
            source_rule="rule_ct_rw_stem_horiz",
        ))
    return bars


# ---------------------------------------------------------------------------
# CW4/CW5/CW6 -- footing: toe/heel d-bars, longitudinal, case 2/3 stirrups
# ---------------------------------------------------------------------------

def rule_ct_rw_toe_heel(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Footing mats per the 2025 sections (decoded 2026-07-03):
      bottom mat transverse: full width, H-band size @ 12" oc (NOT the d bar)
      toe TOP transverse:    same H-band size @ 12", C - 3" + 18" hook
      heel TOP "D" bar:      d @ S, B - 3" + 18" hook (Dane's gold formula)
      longitudinal:          #5 Tot 4 at the stem + #4/#5 @ "S" in both mats
      T9 support pins:       Cases 2/3 rows per table (Dane 2026-06-28)."""
    row = _row(p)
    case = _case_num(p)
    h = row["design_h_ft"]
    wall_len = p.wall_length_ft * 12.0
    S = row["S"]
    W = row["W"] or 0.0
    B = row["B"] or 0.0
    C = row["C"] or 0.0
    qty_d = math.floor((wall_len - 2 * _FTG_COVER) / S) + 1       # d @ S
    qty_12 = math.floor((wall_len - 2 * _FTG_COVER) / 12.0) + 1   # bands @ 12"
    bot_size = _h_band(_BOTTOM_MAT_BANDS[case], h)
    bot_len = max(W - 2 * _FTG_COVER + 18.0, 12.0)   # full width + toe hook
    toe_len = max(C - _FTG_COVER + 18.0, 12.0)       # gold: C - 3 + 18
    d_len = max(B - _FTG_COVER + 18.0, 12.0)         # gold: B - 3 + 18
    long_len = wall_len - 2 * _FTG_COVER
    longl_size = _ftg_longl_size(case, h)
    longl_qty = 2 * (math.floor((W - 2 * _FTG_COVER) / S) + 1)   # both mats
    band_flag = "footing mat model per 2025 section callouts — Dane to verify"
    # Note 4 bundles the d bars on the tallest walls (note only; qty NOT doubled).
    bundle = ("  (2) bundle d bars per Note 4 — verify"
              if _bundle_d(case, h) else "")

    log.step(f"Footing mats: bot {bot_size}@12\" x{qty_12}, toe top {bot_size}@12\", "
             f"heel top D={row['d']}@{S}\" x{qty_d}, longl {longl_size}@{S}\" "
             f"x{longl_qty} + #5 Tot 4", source="CaltransRetWallRules")
    log.result("D", f"{row['d']} x {qty_d} @ {fmt_inches(d_len)} [heel top]",
               source="CaltransRetWallRules")

    bars = [
        BarRow(mark="CW4", size=bot_size, qty=qty_12, length_in=bot_len, shape="Str",
               notes=f"bottom mat transverse @12\" oc: W(={fmt_inches(W)}) - 6\" "
                     f"+ 18\"(toe hook) = {fmt_inches(bot_len)} "
                     f"({bot_size} H-band, B3-1{'ABC'[case-1]})",
               source_rule="rule_ct_rw_toe_heel", review_flag=band_flag),
        BarRow(mark="CW4T", size=bot_size, qty=qty_12, length_in=toe_len, shape="Str",
               notes=f"toe top transverse @12\" oc: C(={fmt_inches(C)}) - 3\" "
                     f"+ 18\"(hook) = {fmt_inches(toe_len)}",
               source_rule="rule_ct_rw_toe_heel", review_flag=band_flag),
        BarRow(mark="D", size=row["d"], qty=qty_d, length_in=d_len, shape="Str",
               notes=f"D-bar: heel top mat d @{S}\" oc: B(={fmt_inches(B)}) - 3\" "
                     f"+ 18\"(hook) = {fmt_inches(d_len)}{bundle}",
               source_rule="rule_ct_rw_toe_heel"),
        BarRow(mark="CW6", size="#5", qty=4, length_in=long_len, shape="Str",
               notes="footing longitudinal #5 Tot 4 at stem (B3-1)",
               source_rule="rule_ct_rw_toe_heel"),
        BarRow(mark="CW6L", size=longl_size, qty=longl_qty, length_in=long_len,
               shape="Str",
               notes=f"footing longitudinal @{S}\" oc across both mats "
                     f"({longl_size} per 2025 callout, B3-1{'ABC'[case-1]})",
               source_rule="rule_ct_rw_toe_heel",
               review_flag="footing longitudinal @S count basis — Dane to verify"),
    ]

    toe = row.get("toe_stirrups", 0) or 0
    heel = row.get("heel_stirrups", 0) or 0
    if toe + heel > 0:
        # T9 support pins (Dane 2026-06-28): B = F - 6" clearance, A = G = 5",
        # hooked around the transverse bars @ 2 x S (Note 5).
        along = math.floor(wall_len / (2 * S)) + 1   # pins @ 2 x S
        total = (toe + heel) * along
        F = row["F"] or 12.0
        leg_b = F - 6.0
        bars.append(BarRow(
            mark="CW6S", size="#5", qty=total,
            length_in=leg_b + 10.0, shape="T9", bend_type="T9",
            leg_a_in=5.0, leg_b_in=leg_b, leg_g_in=5.0,
            notes=f"T9 support pins: {toe} toe + {heel} heel rows, "
                  f"B = F(={fmt_inches(F)}) - 6\" = {fmt_inches(leg_b)}, "
                  f"A=G=5\", @ 2xS (Note 5)",
            source_rule="rule_ct_rw_toe_heel",
            review_flag="T9 support pin size #5 assumed — confirm",
        ))
    return bars


# ---------------------------------------------------------------------------
# CW7 -- dowels at the stem-footing construction joint
# ---------------------------------------------------------------------------

def rule_ct_rw_dowels(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Dowels at the stem-footing joint: same size/spacing as the c-bars,
    footing embed (F - cover) + 35db/45db lap by height."""
    row = _row(p)
    wall_len = p.wall_length_ft * 12.0
    S = row["S"]
    qty = math.floor((wall_len - 2 * _STEM_COVER) / S) + 1
    embed = max((row["F"] or 12.0) - _FTG_COVER, 6.0)
    lap_db = _stem_lap_db(_case_num(p), p.design_h_ft)
    lap_in = math.ceil(lap_db * bar_diameter(row["c"]))
    bar_len = embed + lap_in

    log.result("CW7", f"{row['c']} x {qty} @ {fmt_inches(bar_len)}",
               f"dowels: embed {fmt_inches(embed)} + {lap_db}db lap",
               source="CaltransRetWallRules")
    return [BarRow(
        mark="CW7", size=row["c"], qty=qty, length_in=bar_len, shape="Str",
        notes=f"stem-footing dowels @{S}\" oc, embed {fmt_inches(embed)} + {lap_db}db lap",
        source_rule="rule_ct_rw_dowels",
    )]


# ---------------------------------------------------------------------------
# CW9 -- shear key bars (optional)
# ---------------------------------------------------------------------------

def rule_ct_rw_shear_key(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Shear key U-bars if requested."""
    if p.shear_key != "yes":
        log.step("No shear key requested", source="CaltransRetWallRules")
        return []

    row = _row(p)
    wall_len = p.wall_length_ft * 12.0
    S = row["S"]
    qty = math.floor((wall_len - 2 * _FTG_COVER) / S) + 1

    # Key depth per the 2025 section bands (key sits at W/3):
    #   A: 8" H<=14' / 1'-0" H>=16'   B: 1'-0" H<=8' / 1'-3" H>=10'
    #   C: 8" H<=10' / 1'-0" 12'-26' / 1'-3" H>=28'
    case = _case_num(p)
    key_depth = _h_band(_KEY_DEPTH_BANDS[case], row["design_h_ft"])
    bend_d = min_bend_diameter(row["d"])
    leg = key_depth - _FTG_COVER
    bar_len = max(2 * leg + bend_d, 12.0)

    log.result("CW9", f"{row['d']} x {qty} @ {fmt_inches(bar_len)}",
               f"key {fmt_inches(key_depth)} deep at W/3",
               source="CaltransRetWallRules")
    return [BarRow(
        mark="CW9", size=row["d"], qty=qty, length_in=bar_len,
        shape="U", bend_type="2", leg_a_in=leg, leg_b_in=bend_d, leg_g_in=leg,
        notes=f"shear key U-bars @{S}\" oc, key {fmt_inches(key_depth)} deep "
              f"at W/3 (B3-1{'ABC'[case-1]} section)",
        source_rule="rule_ct_rw_shear_key",
        review_flag="optional key — depth per 2025 section band; verify per "
                    "project geotech",
    )]


# ---------------------------------------------------------------------------
# CW10 -- e-bars: transverse at expansion joints (B3-1 Note 5)
# ---------------------------------------------------------------------------

def rule_ct_rw_e_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """e bars per 2025 B3-1A Note 5: #6 @ 10\" x 18'-0\" over 8'-0\" zones
    measured from EVERY expansion joint plus begin wall and end wall — all
    heights. For H <= 16', hook into the footing and trim to maintain cover."""
    row = _row(p)
    stem_ht = p.design_h_ft * 12.0
    n_joints = max(0, math.floor(p.wall_length_ft / 30.0))   # assumed 30' oc
    n_zones = n_joints + 2                                   # + begin/end wall
    bars_per_zone = math.floor(96.0 / 10.0) + 1              # 8'-0" zone @ 10"
    qty = n_zones * bars_per_zone
    flag = "exp joint spacing assumed 30' — verify per project joint layout (B0-3)"

    if select_design_h(p.design_h_ft) <= 16:
        # Hooked into the footing, trimmed to maintain Min Clr cover.
        hook = hook_add("std_90", "#6")
        body = min(18.0 * 12.0, stem_ht - 2.0 + (row["F"] or 12.0) - _FTG_COVER)
        bar_len = body + hook
        log.result("CW10", f"#6 x {qty} @ {fmt_inches(bar_len)}",
                   f"{n_zones} zones x {bars_per_zone}, hooked (H<=16')",
                   source="CaltransRetWallRules")
        return [BarRow(
            mark="CW10", size="#6", qty=qty, length_in=bar_len,
            shape="Hook", bend_type="1", leg_a_in=body, leg_g_in=hook,
            notes=f"e-bars @10\" over 8'-0\" zones at exp joints + wall ends: "
                  f"H(={fmt_inches(stem_ht)}) - 2\" + F - 3\" = {fmt_inches(body)} "
                  f"+ {fmt_inches(hook)}(hook into ftg, H<=16') (Note 5)",
            source_rule="rule_ct_rw_e_bars", review_flag=flag,
        )]

    bar_len = 18.0 * 12.0
    log.result("CW10", f"#6 x {qty} @ {fmt_inches(bar_len)}",
               f"{n_zones} zones x {bars_per_zone}", source="CaltransRetWallRules")
    return [BarRow(
        mark="CW10", size="#6", qty=qty, length_in=bar_len, shape="Str",
        notes="e-bars #6@10\" x 18'-0\" over 8'-0\" zones at exp joints "
              "+ wall ends (Note 5)",
        source_rule="rule_ct_rw_e_bars", review_flag=flag,
    )]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_ct_rw(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Validate inputs against the B3-1 tables (all three cases supported)."""
    h = p.design_h_ft
    case = _case_num(p)
    if h < 4:
        log.warn(f"Design H = {h}' < 4' minimum per B3-1",
                 source="CaltransRetWallRules")
    if h > 36.5:
        log.warn(f"Design H = {h}' exceeds the B3-1 table (36') — "
                 "special design required", source="CaltransRetWallRules")
    log.step(f"Standard Plan B3-1{'ABC'[case-1]} (Case {case}) — table walls only; "
             "project-engineered walls should use the Retaining Wall (custom "
             "inputs) template.", source="CaltransRetWallRules")
    return []
