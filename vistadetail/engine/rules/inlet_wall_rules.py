"""
Rule functions for Inlet – 9in Wall template.

Every rule function has the signature:
    def rule_xxx(p: Params, log: ReasoningLogger) -> list[BarRow]

Rules are pure: they read from p, write to log, return BarRow list.
No side effects, no global state.
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import hook_add
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches


# ---------------------------------------------------------------------------
# HORIZONTAL BARS — each face
# ---------------------------------------------------------------------------

def rule_horizontal_bars_EF(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Horizontal bars, each face, full wall length with standard hooks.

    Quantity: floor((usable_height / spacing) + 1) bars per face × 2 faces.
    Length:   wall_length + 2 × hook_add_per_end.
    """
    usable_h_in = (p.wall_height_ft * 12) - (2 * p.cover_in)
    qty_per_face = math.floor(usable_h_in / p.horiz_spacing_in) + 1
    qty_total = qty_per_face * 2   # each face

    hook_add_in = hook_add(p.hook_type, p.horiz_bar_size)
    bar_len_in = (p.wall_length_ft * 12) + (2 * hook_add_in)

    log.step(f"Wall height = {p.wall_height_ft} ft = {p.wall_height_ft * 12:.0f} in")
    log.step(f"Cover each face = {p.cover_in} in  →  usable height = {usable_h_in:.2f} in")
    log.step(
        f"Spacing = {p.horiz_spacing_in} in  "
        f"→  courses = ⌊{usable_h_in:.2f}/{p.horiz_spacing_in}⌋ + 1 = {qty_per_face} bars/face"
    )
    log.step(
        f"Hook add = {hook_add_in} in/end ({p.hook_type})  "
        f"→  length = {p.wall_length_ft * 12:.0f} + 2×{hook_add_in} = {bar_len_in:.2f} in "
        f"= {fmt_inches(bar_len_in)}"
    )
    log.result(
        "H1",
        f"{p.horiz_bar_size} × {qty_total} @ {fmt_inches(bar_len_in)} [EF]",
    )

    return [BarRow(
        mark="H1",
        size=p.horiz_bar_size,
        qty=qty_total,
        length_in=bar_len_in,
        shape="Str",
        notes="Horiz EF",
        source_rule="rule_horizontal_bars_EF",
    )]


# ---------------------------------------------------------------------------
# VERTICAL BARS — each face
# ---------------------------------------------------------------------------

def rule_vertical_bars_EF(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Vertical bars, each face, from bottom hook to top development.

    Quantity: floor((usable_length / spacing) + 1) bars per face × 2 faces.
    Length:   wall_height + bottom_hook + top_dev_stub.
    Top development stub = 6 in (standard); bottom hook = std_90 add.
    """
    usable_l_in = (p.wall_length_ft * 12) - (2 * p.cover_in)
    qty_per_face = math.floor(usable_l_in / p.vert_spacing_in) + 1
    qty_total = qty_per_face * 2

    from vistadetail.engine.hooks import development_length_tension
    bottom_hook_in = hook_add("std_90", p.vert_bar_size)   # always 90° at base
    # ACI 318-19 §25.5.2 tension development length — replaces hardcoded 6 in stub.
    # For #5 @ 4000 psi / 2 in cover this yields ~14 in vs the previous 6 in.
    top_dev_in = development_length_tension(p.vert_bar_size, cover_in=p.cover_in)

    bar_len_in = (p.wall_height_ft * 12) + bottom_hook_in + top_dev_in

    log.step(f"Wall length = {p.wall_length_ft} ft = {p.wall_length_ft * 12:.0f} in")
    log.step(f"Cover each face = {p.cover_in} in  →  usable length = {usable_l_in:.2f} in")
    log.step(
        f"Spacing = {p.vert_spacing_in} in  "
        f"→  columns = ⌊{usable_l_in:.2f}/{p.vert_spacing_in}⌋ + 1 = {qty_per_face} bars/face"
    )
    log.step(
        f"Top dev length (ACI §25.5.2) = {top_dev_in:.1f} in  "
        f"[{p.vert_bar_size}, cover={p.cover_in} in, fc=4000 psi]"
    )
    log.step(
        f"Bar length = {p.wall_height_ft * 12:.0f} (height) + {bottom_hook_in} (base hook) "
        f"+ {top_dev_in:.1f} (top dev) = {bar_len_in:.2f} in = {fmt_inches(bar_len_in)}"
    )
    log.result(
        "V1",
        f"{p.vert_bar_size} × {qty_total} @ {fmt_inches(bar_len_in)} [EF]",
    )

    return [BarRow(
        mark="V1",
        size=p.vert_bar_size,
        qty=qty_total,
        length_in=bar_len_in,
        shape="Str",
        notes="Vert EF",
        source_rule="rule_vertical_bars_EF",
    )]


# ---------------------------------------------------------------------------
# CORNER L-BARS
# ---------------------------------------------------------------------------

def rule_corner_L_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Corner L-bars at each vertical edge of the wall (2 corners × 2 faces = 4 legs).

    One L-bar per wall face at each corner.
    Leg A (horizontal): min(wall_length/6, 24 in), min 18 in.
    Leg B (vertical):   same as Leg A for symmetry.
    Qty: 4 (one per corner per face side).
    """
    if getattr(p, "corner_bars", "yes") != "yes":
        log.step("Corner bars: disabled by user input")
        return []

    leg_a_in = max(18.0, min((p.wall_length_ft * 12) / 6.0, 24.0))
    leg_b_in = leg_a_in   # symmetric L
    qty = 4

    log.step(f"Corner L-bar leg = max(18, min(length/6, 24)) = {leg_a_in:.1f} in")
    log.step(f"Qty: {qty} (2 corners × 2 faces)")
    log.result(
        "C1",
        f"{p.corner_bar_size} × {qty}  L-bar: {fmt_inches(leg_a_in)} × {fmt_inches(leg_b_in)}",
    )

    return [BarRow(
        mark="C1",
        size=p.corner_bar_size,
        qty=qty,
        length_in=leg_a_in + leg_b_in,   # total bar length (both legs)
        shape="L",
        leg_a_in=leg_a_in,
        leg_b_in=leg_b_in,
        notes="Corner EF",
        source_rule="rule_corner_L_bars",
    )]


# ---------------------------------------------------------------------------
# VALIDATION rules — produce no bars but write warnings
# ---------------------------------------------------------------------------

def rule_validate_min_cover(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Flag if clear cover is below ACI 318-19 minimum for the inferred exposure.
    Soil-contact elements require ≥ 3 in (ACI Table 20.6.1.3.1).
    """
    if p.cover_in < 1.5:
        log.warn(
            f"Cover {p.cover_in} in < 1.5 in absolute minimum (ACI 318-19 §20.6.1.3)."
        )
    if p.cover_in < 2.0:
        log.warn(
            f"Cover {p.cover_in} in may be insufficient for soil-contact exposure. "
            "ACI 318-19 Table 20.6.1.3.1 requires 3 in cast-against-soil."
        )
    return []


def rule_validate_max_spacing_ACI(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Flag if bar spacing exceeds ACI 318-19 Section 24.3.2 maximum.
    Max spacing = min(3×slab_thickness, 18 in) for wall/slab.
    """
    t_in = p.wall_thick_in
    max_sp = min(3 * t_in, 18.0)

    if p.horiz_spacing_in > max_sp:
        log.warn(
            f"Horiz spacing {p.horiz_spacing_in} in > ACI max {max_sp} in "
            f"(= min(3×{t_in}, 18)) per §24.3.2"
        )
    if p.vert_spacing_in > max_sp:
        log.warn(
            f"Vert spacing {p.vert_spacing_in} in > ACI max {max_sp} in "
            f"(= min(3×{t_in}, 18)) per §24.3.2"
        )
    return []
