"""
Rule functions for Headwall template.

Caltrans standard headwall: front face bars, back face bars,
top/bottom bars, and wing-connection dowels.

Generates:
  FF1 — front face horizontal bars
  FF2 — front face vertical bars
  BF1 — back face horizontal bars (same layout, shorter due to batter)
  TB1 — top bars (transverse)
  BB1 — bottom bars (transverse, at base)
  CD1 — connection dowels to barrel/wing
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import hook_add
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches


def rule_front_face_horiz(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Front face horizontal bars — full width with 90° hooks."""
    usable_h = (p.wall_height_ft * 12) - (2 * p.cover_in)
    qty = math.floor(usable_h / p.horiz_spacing_in) + 1
    hook_add_in = hook_add("std_90", p.horiz_bar_size)
    bar_len_in = (p.wall_width_ft * 12) + (2 * hook_add_in)

    log.step(f"Front face usable height = {usable_h:.1f} in → {qty} bars")
    log.step(f"Length = {p.wall_width_ft * 12:.0f} + 2×{hook_add_in} = {bar_len_in:.1f} in")
    log.result("FF1", f"{p.horiz_bar_size} × {qty} @ {fmt_inches(bar_len_in)}")

    return [BarRow(
        mark="FF1", size=p.horiz_bar_size, qty=qty, length_in=bar_len_in,
        shape="Str", notes="FF Horiz", source_rule="rule_front_face_horiz",
    )]


def rule_front_face_vert(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Front face vertical bars — height + base hook + top dev length (ACI 318-19 §25.5.2)."""
    from vistadetail.engine.hooks import development_length_tension
    usable_w = (p.wall_width_ft * 12) - (2 * p.cover_in)
    qty = math.floor(usable_w / p.vert_spacing_in) + 1
    bot_hook = hook_add("std_90", p.vert_bar_size)
    top_dev = development_length_tension(p.vert_bar_size, cover_in=p.cover_in)
    bar_len_in = (p.wall_height_ft * 12) + bot_hook + top_dev

    log.step(f"Front face usable width = {usable_w:.1f} in → {qty} bars")
    log.step(
        f"Top dev length (ACI §25.5.2) = {top_dev:.1f} in  "
        f"[{p.vert_bar_size}, cover={p.cover_in} in, fc=4000 psi]"
    )
    log.step(f"Length = {p.wall_height_ft * 12:.0f} + {bot_hook} + {top_dev:.1f} = {bar_len_in:.1f} in")
    log.result("FF2", f"{p.vert_bar_size} × {qty} @ {fmt_inches(bar_len_in)}")

    return [BarRow(
        mark="FF2", size=p.vert_bar_size, qty=qty, length_in=bar_len_in,
        shape="Str", notes="FF Vert", source_rule="rule_front_face_vert",
    )]


def rule_back_face_horiz(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Back face horizontal bars.
    Headwall back face is typically shorter by the batter offset.
    Conservative: same qty as front face, length reduced by 2× batter.
    """
    batter_in = getattr(p, "batter_in", 0.0)
    usable_h = (p.wall_height_ft * 12) - (2 * p.cover_in)
    qty = math.floor(usable_h / p.horiz_spacing_in) + 1
    hook_add_in = hook_add("std_90", p.horiz_bar_size)
    bar_len_in = (p.wall_width_ft * 12) - (2 * batter_in) + (2 * hook_add_in)
    bar_len_in = max(bar_len_in, 12.0)   # never shorter than 12 in

    log.step(f"Back face batter offset = {batter_in} in each side")
    log.step(f"Length = {p.wall_width_ft * 12:.0f} - 2×{batter_in} + 2×{hook_add_in} = {bar_len_in:.1f} in")
    log.result("BF1", f"{p.horiz_bar_size} × {qty} @ {fmt_inches(bar_len_in)}")

    return [BarRow(
        mark="BF1", size=p.horiz_bar_size, qty=qty, length_in=bar_len_in,
        shape="Str", notes="BF Horiz", source_rule="rule_back_face_horiz",
    )]


def rule_top_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Top transverse bars across headwall thickness."""
    usable_w = (p.wall_width_ft * 12) - (2 * p.cover_in)
    qty = math.floor(usable_w / p.top_spacing_in) + 1
    bar_len_in = (p.wall_thick_in) - (2 * p.cover_in)

    log.step(f"Top bars: {qty} across width @ {p.top_spacing_in} in spacing")
    log.step(f"Bar length = thickness - 2×cover = {bar_len_in:.1f} in")
    log.result("TB1", f"{p.top_bar_size} × {qty} @ {fmt_inches(bar_len_in)}")

    return [BarRow(
        mark="TB1", size=p.top_bar_size, qty=qty, length_in=bar_len_in,
        shape="Str", notes="Top Trans", source_rule="rule_top_bars",
    )]


def rule_connection_dowels(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Connection dowels from headwall into barrel/wing.
    Qty and size driven by the connecting element; length = 2 × development length.
    """
    if getattr(p, "dowel_qty", 0) == 0:
        log.step("Connection dowels: none")
        return []

    from vistadetail.engine.hooks import development_length_tension
    ld_in = development_length_tension(p.dowel_bar_size, cover_in=p.cover_in)
    bar_len_in = 2 * ld_in  # each side: ld into headwall + ld into barrel

    log.step(f"Dev length each side = {ld_in:.1f} in → total = {bar_len_in:.1f} in")
    log.result("CD1", f"{p.dowel_bar_size} × {p.dowel_qty} @ {fmt_inches(bar_len_in)}")

    return [BarRow(
        mark="CD1", size=p.dowel_bar_size, qty=p.dowel_qty, length_in=bar_len_in,
        shape="Str", notes="Conn Dowels", source_rule="rule_connection_dowels",
    )]


def rule_validate_headwall_cover(p: Params, log: ReasoningLogger) -> list[BarRow]:
    if p.cover_in < 2.0:
        log.warn(f"Cover {p.cover_in} in < 2 in minimum for exposed headwall (ACI §20.6.1.3)")
    return []
