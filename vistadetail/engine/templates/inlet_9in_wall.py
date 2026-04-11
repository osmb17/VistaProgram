"""
Template: Inlet – 9in Wall  (v2.1)

Standard rectangular inlet wall with horizontal and vertical bars each face,
optional corner L-bars, and standard hooks.

Caltrans Standard Plan D73A / AASHTO LRFD reference.
"""

from __future__ import annotations

from vistadetail.engine.schema import BAR_SIZES, HOOK_TYPES, InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class InletWallTemplate(BaseTemplate):
    name: str = "Inlet – 9in Wall"
    version: str = "2.1"
    description: str = (
        "Rectangular inlet wall, 9 in nominal thickness. "
        "Generates horizontal EF, vertical EF, and corner L-bars."
    )

    def __init__(self):
        super().__init__()
        self.name = "Inlet – 9in Wall"
        self.version = "2.1"
        self.description = (
            "Rectangular inlet wall, 9 in nominal thickness. "
            "Generates horizontal EF, vertical EF, and corner L-bars."
        )

        self.inputs = [
            InputField(
                "wall_length_ft", float,
                label="Wall Length (ft)",
                min=2.0, max=60.0, default=12.5,
                hint="Measured face-to-face of concrete",
            ),
            InputField(
                "wall_height_ft", float,
                label="Wall Height (ft)",
                min=2.0, max=20.0, default=6.0,
                hint="From bottom of footing to top of wall",
            ),
            InputField(
                "wall_thick_in", int,
                label="Wall Thickness (in)",
                min=6, max=24, default=9,
                hint="Nominal wall thickness",
            ),
            InputField(
                "cover_in", float,
                label="Clear Cover (in)",
                min=1.5, max=4.0, default=2.0,
                hint="Clear cover to outermost bar — check exposure class",
            ),
            InputField(
                "horiz_bar_size", str,
                label="Horiz Bar Size",
                choices=BAR_SIZES, default="#5",
                hint="Horizontal bars, each face",
            ),
            InputField(
                "horiz_spacing_in", float,
                label="Horiz Spacing (in)",
                min=6.0, max=18.0, default=12.0,
                hint="Center-to-center spacing of horizontal bars",
            ),
            InputField(
                "vert_bar_size", str,
                label="Vert Bar Size",
                choices=BAR_SIZES, default="#5",
                hint="Vertical bars, each face",
            ),
            InputField(
                "vert_spacing_in", float,
                label="Vert Spacing (in)",
                min=6.0, max=18.0, default=12.0,
                hint="Center-to-center spacing of vertical bars",
            ),
            InputField(
                "hook_type", str,
                label="Hook Type",
                choices=HOOK_TYPES, default="std_90",
                hint="Hook type for horizontal bar ends",
            ),
            InputField(
                "corner_bars", str,
                label="Corner L-Bars",
                choices=["yes", "no"], default="yes",
                hint="Include corner L-bars at wall edges",
            ),
            InputField(
                "corner_bar_size", str,
                label="Corner Bar Size",
                choices=BAR_SIZES, default="#4",
                hint="Size for corner L-bars (if enabled)",
            ),
        ]

        self.rules = [
            "rule_horizontal_bars_EF",
            "rule_vertical_bars_EF",
            "rule_corner_L_bars",
            "rule_validate_min_cover",
            "rule_validate_max_spacing_ACI",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []

        cover = params.cover_in
        if cover < 1.5 or cover > 3.0:
            triggers.append("cover_unusual")
        if cover <= 2.0:
            triggers.append("thin_cover_soil")

        h_sp = params.horiz_spacing_in
        v_sp = params.vert_spacing_in
        if h_sp > 16.0 or v_sp > 16.0:
            triggers.append("spacing_near_max")

        ratio = params.wall_height_ft / max(params.wall_length_ft, 0.1)
        if ratio > 2.5:
            triggers.append("aspect_ratio_high")

        return triggers


# ---------------------------------------------------------------------------
# Module-level singleton for TEMPLATE_REGISTRY
# ---------------------------------------------------------------------------

TEMPLATE = InletWallTemplate()
