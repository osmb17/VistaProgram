"""
Rule functions for the Rectangular Cage template.

Geometry: rectangular cage (square/rect pier, column, pilaster, grade-beam).
  - Longitudinal bars stopping 6" short of the cage length (3" clear each end)
  - Closed rectangular stirrups (ties) over the longitudinal run, drawn with
    two hook "ears" at the closing corner
  - Optional confinement: 2 extra ties within the top 5" of the cage
  - Rack braces: two U-bars that stiffen the cage for shipping/handling

GOLD — verified 2026-07-14 against VistaProgram/data/gold:
  cage.pretraining.square.w.ears.{layout,barlist}.pdf — 2'-6" square pier,
  cage 5'-3", 12-#6 verts, #4 closed stirrups @12 + (2) within top 5":
    verts    12 × #6 × 4'-9"            (63" − 6")
    stirrups  7 × #4, legs 4 × 2'-0"    (30" − 2×3" cover) + 2 × 4" ears
              (5 @12oc over the 57" run + 2 in the top 5", one line item)
    braces    2 × #4 U: top 2'-9" (30" + 3"), legs 2'-0" (= stirrup leg)
  AGHS.pig.barn.pedastal.cage.pdf (secondary) — 10" pedestal, #3 ties with
  6" legs (2"/side cover) and NO ears → cover and ears stay INPUTS.

Formulas:
  long_len  = cage_length_in − 6"                (3" clear each end)
  tie_leg_A = section_width_in − 2 × cover_in
  tie_leg_B = section_depth_in − 2 × cover_in
  tie_stock = 2 × (A + B) + 2 × ear_in           (sum-of-legs convention)
  tie_qty   = floor(long_len / spacing) + 1  [+ 2 within top 5" if confined]
  braces    = 2 × #4 U: top = width + 3", legs = tie_leg_A
              ASSUMPTION — single-example generalization, pending Dane.
"""

from __future__ import annotations

import math

from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine import pedestal_link as pl

_END_CLEAR_IN = 6.0    # GOLD — longs stop 6" short of the cage length (3" + 3")
_END_CLEAR_EACH_IN = 3.0   # default top / bottom clear when the drawing is silent
_BRACE_BAR    = "#4"   # GOLD — braces are #4 on every example

_BRACE_REVIEW = "rack brace top=W+3\"/legs=tie-leg generalized from one gold — pending review"
_TIE_TYPE_REVIEW = ("closed tie emitted as T1/T2; per-leg chart mapping "
                    "(B/C/D/E sides, G inner, A tail) pending the bend chart")


def _end_clears(p: Params) -> tuple[float, float]:
    """(top, bottom) clear to the longs. Inputs; default 3" + 3" = the gold 6"."""
    return (float(getattr(p, "top_clear_in", _END_CLEAR_EACH_IN)),
            float(getattr(p, "bot_clear_in", _END_CLEAR_EACH_IN)))


def _long_len_in(p: Params) -> float:
    top, bot = _end_clears(p)
    return p.cage_length_ft * 12 - top - bot


def _linked_run(p: Params) -> "pl.VerticalRun | None":
    """Vertical run from pedestal -> supporting footing geometry, or None for a
    standalone cage (supporting_footing = none: the typed cage length is used)."""
    ref = pl.make_refs(
        link=getattr(p, "supporting_footing", pl.LINK_NONE),
        top_above_grade_in=getattr(p, "pedestal_top_above_grade_in", 0.0),
        footing_bottom_below_grade_in=getattr(p, "footing_bottom_below_grade_in", 0.0),
        footing_top_below_grade_in=getattr(p, "footing_top_below_grade_in", 0.0),
        footing_thickness_in=getattr(p, "footing_thickness_in", 0.0),
        footing_bottom_cover_in=getattr(p, "footing_bottom_cover_in", 0.0),
        top_cover_in=getattr(p, "pedestal_top_cover_in", 0.0),
        bottom_basis=getattr(p, "footing_bottom_basis", pl.BASIS_NOT_SELECTED),
        source=getattr(p, "pedestal_link_source", pl.SRC_REVIEW_REQUIRED),
    )
    return None if ref is None else pl.derive_vertical_run(ref)


def _tie_dims(p: Params) -> tuple[float, float, float]:
    """Tie legs and stock: A = W-2c, B = D-2c, stock = 2(A+B) + 2 ears."""
    leg_a = p.section_width_in - 2 * p.cover_in
    leg_b = p.section_depth_in - 2 * p.cover_in
    stock = 2 * (leg_a + leg_b) + 2 * p.tie_ear_in
    return leg_a, leg_b, stock


# ---------------------------------------------------------------------------
# L1 — longitudinal bars
# ---------------------------------------------------------------------------

def rule_rect_cage_longs(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Longs run the cage length minus the top and bottom clears (gold: 3" + 3")."""
    length_in = p.cage_length_ft * 12
    bar_len   = _long_len_in(p)
    qty       = int(p.long_count)
    link = _linked_run(p)
    if link is not None:
        return _linked_longs(p, log, link, qty)

    log.step(
        f"Longs (L1): length = {length_in:.1f} − {_end_clears(p)[0]:g} top − "
        f"{_end_clears(p)[1]:g} bottom clear = {bar_len:.1f} in = {fmt_inches(bar_len)}",
        detail="cage length − top clear − bottom clear (gold: 3in + 3in)",
        source="RectCageRules",
    )
    log.step(
        f"Qty L1 = {qty}  (long_count input, per schedule call-out)",
        detail="direct count, e.g. 12-#6",
        source="RectCageRules",
    )
    log.result("L1", f"{p.long_bar_size} x {qty} @ {fmt_inches(bar_len)} [long]",
               detail="longitudinal cage bars", source="RectCageRules")

    hook = float(getattr(p, "long_hook_in", 0.0) or 0.0)
    if hook > 0:
        # Drawing-called hook (e.g. "w/ 8\" hooks"): representation only, the drawn
        # value is the leg. The main segment stays cage length - 6"; how the hook
        # lands on a footing is not modelled by this template.
        from vistadetail.engine import mat_hooks as mh
        geo = mh.mat_bar_geometry(p.long_bar_size, bar_len,
                                  mh.make_ends(mh.END_ONE, hook, mh.PROV_DRAWING))
        log.step(f"L1 hooked one end per drawing: {geo.note}", source="RectCageRules")
        return [BarRow(
            mark="L1", size=p.long_bar_size, qty=qty, length_in=geo.length_in,
            shape=geo.shape, bend_type=geo.bend_type, leg_a_in=geo.leg_a_in, leg_b_in=geo.leg_b_in,
            notes=f"Cage longs, {fmt_inches(hook)} hook (drawing)",
            source_rule="rule_rect_cage_longs",
            review_flag=(f"hooked longs: main segment is cage length - {sum(_end_clears(p)):g}\"; "
                         f"confirm it against the footing depth"),
        )]

    return [BarRow(
        mark="L1",
        size=p.long_bar_size,
        qty=qty,
        length_in=bar_len,
        shape="Str",
        notes="Cage longs",
        source_rule="rule_rect_cage_longs",
    )]


def _linked_longs(p: Params, log: ReasoningLogger, link: "pl.VerticalRun", qty: int) -> list[BarRow]:
    """Longs of a pedestal on a supporting footing: the derived run goes through
    the SAME straight / hooked-L path as a standalone cage."""
    for line in link.evidence:
        log.step(f"L1 pedestal link: {line}", source="RectCageRules")
    flag = link.review_flag()
    if flag:
        log.warn(f"L1: {flag}", source="RectCageRules")
    if not link.resolved:
        return [BarRow(mark="L1", size=p.long_bar_size, qty=qty, length_in=0.0, shape="Str",
                       notes="Pedestal verts: vertical run unresolved (supporting footing); "
                             "tie count also unresolved; " + link.explain(),
                       source_rule="rule_rect_cage_longs", review_flag=flag)]
    run = link.run_in
    hook = float(getattr(p, "long_hook_in", 0.0) or 0.0)
    why = f"Pedestal verts on supporting footing: {link.explain()}"
    if hook > 0:
        from vistadetail.engine import mat_hooks as mh
        geo = mh.mat_bar_geometry(p.long_bar_size, run, mh.make_ends(mh.END_ONE, hook, mh.PROV_DRAWING))
        log.step(f"L1 hooked one end per drawing: {geo.note}", source="RectCageRules")
        log.result("L1", f"{p.long_bar_size} x {qty} @ {fmt_inches(geo.length_in)} [long, linked]",
                   source="RectCageRules")
        return [BarRow(mark="L1", size=p.long_bar_size, qty=qty, length_in=geo.length_in,
                       shape=geo.shape, bend_type=geo.bend_type, leg_a_in=geo.leg_a_in, leg_b_in=geo.leg_b_in,
                       notes=f"{why}; {fmt_inches(hook)} hook (drawing)",
                       source_rule="rule_rect_cage_longs", review_flag=flag)]
    log.result("L1", f"{p.long_bar_size} x {qty} @ {fmt_inches(run)} [long, linked]", source="RectCageRules")
    return [BarRow(mark="L1", size=p.long_bar_size, qty=qty, length_in=run, shape="Str", notes=why,
                   source_rule="rule_rect_cage_longs", review_flag=flag)]


# ---------------------------------------------------------------------------
# T1 — closed stirrups (one line item; top-5" pair folds into the count)
# ---------------------------------------------------------------------------

def rule_rect_cage_ties(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Closed stirrups with hook ears, one line item. Gold: 5 @12oc over the
    57" run + 2 within the top 5" = 7 total on a single row."""
    long_len = _long_len_in(p)
    link = _linked_run(p)
    if link is not None:
        if not link.resolved:
            log.warn("T1: tie count needs the pedestal vertical run, which is unresolved; "
                     "no stirrup row generated", source="RectCageRules")
            return []
        long_len = link.run_in          # spacing/count only; tie section is unchanged
        log.step(f"T1 count over the linked vertical run {fmt_inches(long_len)}", source="RectCageRules")
    leg_a, leg_b, stock = _tie_dims(p)
    qty = math.floor(long_len / p.tie_spacing_in) + 1
    conf = bool(p.has_confinement_zone)
    if conf:
        qty += 2

    log.step(
        f"Stirrup legs: A = {p.section_width_in:.1f} − 2×{p.cover_in:.1f} = {fmt_inches(leg_a)}, "
        f"B = {p.section_depth_in:.1f} − 2×{p.cover_in:.1f} = {fmt_inches(leg_b)}",
        detail="section − 2 × cover each way — gold (3in on the square pier)",
        source="RectCageRules",
    )
    log.step(
        f"Stirrup stock = 2×({leg_a:.1f} + {leg_b:.1f}) + 2×{p.tie_ear_in:.0f} ears "
        f"= {stock:.1f} in = {fmt_inches(stock)}",
        detail="2(A+B) + two hook ears — gold (4in ears on #4)",
        source="RectCageRules",
    )
    if conf:
        log.step(
            f"Qty T1 = ⌊{long_len:.0f} ÷ {p.tie_spacing_in:.0f}⌋ + 1 + 2 (top 5\") = {qty}",
            detail="standard run + 2 within top 5in of cage — gold, one line item",
            source="RectCageRules",
        )
    else:
        log.step(
            f"Qty T1 = ⌊{long_len:.0f} ÷ {p.tie_spacing_in:.0f}⌋ + 1 = {qty}",
            detail="floor(long run / spacing) + 1",
            source="RectCageRules",
        )
    note = (f"Closed stirrups @{p.tie_spacing_in:.0f}\" oc"
            + (", 2 extra in top 5\"" if conf else "")
            + (f", count over linked vertical run {fmt_inches(long_len)}" if link is not None else ""))
    log.result("T1", f"{p.tie_bar_size} x {qty} @ {fmt_inches(stock)} [stirrup]",
               detail=note, source="RectCageRules")

    btype = str(getattr(p, "tie_bend_type", "T1"))
    return [BarRow(
        mark="T1",
        size=p.tie_bar_size,
        qty=qty,
        length_in=stock,
        shape="Rect",
        bend_type=btype,
        leg_a_in=leg_a,
        leg_b_in=leg_b,
        notes=note + (f", {p.tie_ear_in:.0f}\" ears" if p.tie_ear_in else ""),
        source_rule="rule_rect_cage_ties",
        review_flag=_TIE_TYPE_REVIEW,
    )]


# ---------------------------------------------------------------------------
# B1 — rack braces
# ---------------------------------------------------------------------------

def rule_rect_cage_braces(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """#4 U-bars bracing the cage; count is an input (gold shows 2).
    Gold: top 2'-9" (width + 3"), legs 2'-0" (= stirrup leg) on the
    2'-6" square pier."""
    qty = int(getattr(p, "brace_count", 2.0))
    if qty <= 0:
        log.step("Rack braces: count 0 — skipped", source="RectCageRules")
        return []
    leg_a, _, _ = _tie_dims(p)
    top  = p.section_width_in + 3.0
    legs = leg_a
    length = top + 2 * legs

    if str(getattr(p, "brace_type", "U-bar")) == "Z-bar":
        from vistadetail.engine.rules.cage_rules import z_brace_row
        return z_brace_row(p, log, span=top, tail=legs,
                           height=_long_len_in(p),
                           rule="rule_rect_cage_braces", source="RectCageRules")

    log.step(
        f"Rack braces (B1): top = W + 3\" = {fmt_inches(top)}, "
        f"legs = tie leg = {fmt_inches(legs)} × 2, stock = {fmt_inches(length)}",
        detail=f"{qty} per cage — shipping/handling brace (single-gold generalization pending Dane)",
        source="RectCageRules",
    )
    log.result("B1", f"{_BRACE_BAR} × {qty} @ {fmt_inches(length)} [rack brace]",
               detail="U-bar cage brace", source="RectCageRules")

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
        notes="Rack braces",
        source_rule="rule_rect_cage_braces",
        review_flag=_BRACE_REVIEW,
    )]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_rect_cage(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Sanity checks mirroring the drilled shaft cage validator."""
    leg_a, leg_b, _ = _tie_dims(p)

    log.ok(
        f"Cover {p.cover_in:.1f} in  [ACI Table 20.6.1.3.1 — 3\" cast against "
        f"earth, 1.5-2\" formed]",
        detail="gold: 3in on the cast pier, 2in on the formed pedestal",
        source="Validator",
    )

    if p.tie_spacing_in > 18.0:
        log.warn(
            f"Tie spacing {p.tie_spacing_in} in > 18 in — check ACI §25.7.2",
            detail="ACI 318-19 §25.7.2 — tie max spacing",
            source="Validator",
        )
    else:
        log.ok(
            f"Tie spacing {p.tie_spacing_in} in ≤ 18 in  [ACI §25.7.2]",
            detail="ACI 318-19 §25.7.2",
            source="Validator",
        )

    if int(p.long_count) < 4:
        log.warn(
            f"Long count {int(p.long_count)} < 4 — a rectangular tie needs a bar "
            f"in each corner",
            detail="ACI 318-19 §10.7.3.1 — min 4 bars with rectangular ties",
            source="Validator",
        )
    else:
        log.ok(
            f"Long count {int(p.long_count)} ≥ 4  [ACI §10.7.3.1]",
            detail="ACI 318-19 §10.7.3.1",
            source="Validator",
        )

    if leg_a < 3.0 or leg_b < 3.0:
        log.warn(
            f"Tie legs {fmt_inches(leg_a)} × {fmt_inches(leg_b)} — too small to bend",
            detail="Practical tie limit — verify section and cover",
            source="Validator",
        )
    else:
        log.ok(
            f"Tie legs {fmt_inches(leg_a)} × {fmt_inches(leg_b)}  [geometry OK]",
            detail="leg = section − 2 × cover",
            source="Validator",
        )

    return []
