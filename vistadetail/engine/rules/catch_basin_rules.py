"""
Rule functions for the Catch Basin / Rectangular Utility Vault template (DRAFT).

Geometry: rectangular CIP vault — floor slab, four walls, optional roof
(spanned by grating on the reference job). Modeled on the Yara Port Hueneme
stormwater vault (GAI dwgs S-001/S-002) and Dane Rios' hand barlist for that
job (VistaProgram: data/gold/yara/).

── DRAFT STATUS ─────────────────────────────────────────────────────────────
The member DECOMPOSITION follows Dane's barlist (floor mats T&B EW as U-bars,
wall verticals EF with a footing foot, wall horizontals EF wrapping corners),
but the COUNTING and HOOK-RETURN conventions are UNCONFIRMED — Dane's numbers
run higher than the plain extent/spacing math (46 vs ~32, 125 vs ~100), and
the shop-standard extras (standees, wall spreaders, drain supports, opening
trim) have no rule yet. Until DANE_QUESTIONS A1–A11 are answered
(VistaProgram: docs/DANE_QUESTIONS.md):

  * every emitted row carries review_flag pointing at its open question;
  * the shop-extras rule emits NOTHING (a missing bar an estimator adds beats
    an invented one — the barlist says so loudly via the validation warning).

Candidate formulas implemented (all flagged):
  mat qty/layer   = floor(perp_extent_in / spacing_in) + 1, two layers (T&B)
  mat U-bar       = Type 2; legs A=G=mat_hook_return_in; B = span out-to-out
  vert qty        = (floor(L/sp)+1 + floor(W/sp)+1) × 2 faces × 2 walls
  vert L-bar      = Type 2; A = vert_foot_in; B = overall height
  horiz rows/face = floor(H/sp) + 1; U-bar legs A=G=wall_horiz_return_in
"""

from __future__ import annotations

import math

from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches

_DRAFT = "DRAFT catch basin — convention unconfirmed"


def _dims(p: Params) -> tuple[float, float, float]:
    """(outside_length_in, outside_width_in, overall_height_in)."""
    return (p.outside_length_ft * 12.0,
            p.outside_width_ft * 12.0,
            p.overall_height_ft * 12.0)


# ---------------------------------------------------------------------------
# Floor mat — transverse (bars span the WIDTH), top & bottom
# ---------------------------------------------------------------------------

def rule_cb_floor_mat_transverse(p: Params, log: ReasoningLogger) -> list[BarRow]:
    L_in, W_in, _H = _dims(p)
    sp = p.floor_spacing_in
    per_layer = math.floor(L_in / sp) + 1
    qty = per_layer * 2  # top & bottom
    hook = p.mat_hook_return_in
    length = W_in + 2 * hook

    log.step(
        f"Floor mat transverse: ⌊{L_in:.0f}/{sp:.0f}⌋+1 = {per_layer}/layer × 2 (T&B) = {qty}",
        detail="candidate formula — Dane's Yara qty is higher (A1)",
        source="CatchBasinRules",
    )
    log.result("", f"{p.floor_bar_size} × {qty} @ {fmt_inches(length)} [floor mat transverse T&B]",
               source="CatchBasinRules")
    return [BarRow(
        mark="", size=p.floor_bar_size, qty=qty, length_in=length,
        shape="U", bend_type="2",
        leg_a_in=hook, leg_b_in=W_in, leg_g_in=hook,
        notes=f"floor mat transverse T&B @{sp:.0f}oc EW",
        source_rule="rule_cb_floor_mat_transverse",
        review_flag=f"{_DRAFT} (A1 qty, A3 hook return)",
    )]


# ---------------------------------------------------------------------------
# Floor mat — longitudinal (bars span the LENGTH), top & bottom
# ---------------------------------------------------------------------------

def rule_cb_floor_mat_longitudinal(p: Params, log: ReasoningLogger) -> list[BarRow]:
    L_in, W_in, _H = _dims(p)
    sp = p.floor_spacing_in
    per_layer = math.floor(W_in / sp) + 1
    qty = per_layer * 2
    hook = p.mat_hook_return_in
    length = L_in + 2 * hook

    log.step(
        f"Floor mat longitudinal: ⌊{W_in:.0f}/{sp:.0f}⌋+1 = {per_layer}/layer × 2 = {qty}",
        detail="candidate formula — Dane's Yara qty is higher (A2)",
        source="CatchBasinRules",
    )
    log.result("", f"{p.floor_bar_size} × {qty} @ {fmt_inches(length)} [floor mat longitudinal T&B]",
               source="CatchBasinRules")
    return [BarRow(
        mark="", size=p.floor_bar_size, qty=qty, length_in=length,
        shape="U", bend_type="2",
        leg_a_in=hook, leg_b_in=L_in, leg_g_in=hook,
        notes=f"floor mat longitudinal T&B @{sp:.0f}oc EW",
        source_rule="rule_cb_floor_mat_longitudinal",
        review_flag=f"{_DRAFT} (A2 qty/leg, A3 hook return)",
    )]


# ---------------------------------------------------------------------------
# Wall verticals — each face, all four walls
# ---------------------------------------------------------------------------

def rule_cb_wall_verticals(p: Params, log: ReasoningLogger) -> list[BarRow]:
    L_in, W_in, H_in = _dims(p)
    sp = p.wall_vert_spacing_in
    per_long = math.floor(L_in / sp) + 1
    per_short = math.floor(W_in / sp) + 1
    qty = (per_long + per_short) * 2 * 2  # both walls of each pair × both faces
    foot = p.vert_foot_in
    length = H_in + foot

    log.step(
        f"Wall verticals: (⌊{L_in:.0f}/{sp:.0f}⌋+1 + ⌊{W_in:.0f}/{sp:.0f}⌋+1) ×2 faces ×2 walls = {qty}",
        detail="candidate formula — Dane's Yara qty and leg length are higher (A4)",
        source="CatchBasinRules",
    )
    log.result("", f"{p.wall_vert_size} × {qty} @ {fmt_inches(length)} [wall verticals EF]",
               source="CatchBasinRules")
    return [BarRow(
        mark="", size=p.wall_vert_size, qty=qty, length_in=length,
        shape="L", bend_type="2",
        leg_a_in=foot, leg_b_in=H_in,
        notes=f"wall verticals EF @{sp:.0f}oc, {fmt_inches(foot)} foot into floor",
        source_rule="rule_cb_wall_verticals",
        review_flag=f"{_DRAFT} (A4 count rule + leg length)",
    )]


# ---------------------------------------------------------------------------
# Wall horizontals — each face, wrapping corners (long + short runs)
# ---------------------------------------------------------------------------

def rule_cb_wall_horizontals(p: Params, log: ReasoningLogger) -> list[BarRow]:
    L_in, W_in, H_in = _dims(p)
    sp = p.wall_horiz_spacing_in
    rows_per_face = math.floor(H_in / sp) + 1
    qty_per_dir = rows_per_face * 2 * 2  # 2 faces × 2 walls
    ret = p.wall_horiz_return_in

    log.step(
        f"Wall horizontals: ⌊{H_in:.0f}/{sp:.0f}⌋+1 = {rows_per_face} rows/face; "
        f"{qty_per_dir} per direction",
        detail="candidate formula — Dane's Yara qty is higher (A5)",
        source="CatchBasinRules",
    )
    rows = []
    for span, label in ((L_in, "long walls"), (W_in, "short walls")):
        length = span + 2 * ret
        log.result("", f"{p.wall_horiz_size} × {qty_per_dir} @ {fmt_inches(length)} [horiz {label}]",
                   source="CatchBasinRules")
        rows.append(BarRow(
            mark="", size=p.wall_horiz_size, qty=qty_per_dir, length_in=length,
            shape="U", bend_type="2",
            leg_a_in=ret, leg_b_in=span, leg_g_in=ret,
            notes=f"wall horizontals EF @{sp:.0f}oc, {label}, corner returns",
            source_rule="rule_cb_wall_horizontals",
            review_flag=f"{_DRAFT} (A5 row count, A3 corner return)",
        ))
    return rows


# ---------------------------------------------------------------------------
# Shop-standard extras — NOT generated in the draft (see DANE_QUESTIONS A7-A10)
# ---------------------------------------------------------------------------

def rule_cb_shop_extras_stub(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Dane's Yara barlist contains four member groups that appear NOWHERE on the
    drawings: standees (A7), wall spreaders (A8), drain supports (A9), and
    opening trim (A10). Their rules are shop conventions we refuse to guess —
    emitting nothing + a loud warning beats inventing quantities.
    """
    log.warn(
        "DRAFT: shop-standard extras NOT generated — standees, wall spreaders, "
        "drain supports, opening trim (DANE_QUESTIONS A7–A10). Estimator must "
        "add these manually until the conventions are confirmed."
    )
    return []


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_catch_basin(p: Params, log: ReasoningLogger) -> list[BarRow]:
    L_in, W_in, H_in = _dims(p)
    wall = p.wall_thickness_in
    interior_l = L_in - 2 * wall
    interior_w = W_in - 2 * wall
    if interior_l <= 0 or interior_w <= 0:
        log.warn(
            f"Catch basin geometry invalid: interior {interior_l:.0f}×{interior_w:.0f} in "
            f"(walls {wall:.0f} in thicker than the plan allows)"
        )
    if H_in < p.floor_thickness_in:
        log.warn("Overall height is less than the floor thickness — check inputs.")
    log.warn(
        "TEMPLATE IS DRAFT (v0.1): every row is review-flagged; counting and "
        "hook conventions pending Dane (DANE_QUESTIONS A1–A11)."
    )
    return []
