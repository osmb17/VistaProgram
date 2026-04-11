"""Template: Headwall  (v1.0) — Caltrans standard headwall."""

from __future__ import annotations

from vistadetail.engine.schema import BAR_SIZES, InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class HeadwallTemplate(BaseTemplate):

    def __init__(self):
        super().__init__()
        self.name = "Headwall"
        self.version = "1.0"
        self.description = "Caltrans standard headwall — front face, back face, top bars, connection dowels."

        self.inputs = [
            InputField("wall_width_ft",    float, label="Wall Width (ft)",   min=2.0,  max=40.0,  default=8.0),
            InputField("wall_height_ft",   float, label="Wall Height (ft)",  min=2.0,  max=20.0,  default=5.0),
            InputField("wall_thick_in",    int,   label="Wall Thickness (in)", min=8, max=36,     default=12),
            InputField("cover_in",         float, label="Clear Cover (in)",  min=1.5,  max=4.0,   default=2.0),
            InputField("horiz_bar_size",   str,   label="Horiz Bar Size",    choices=BAR_SIZES,   default="#5"),
            InputField("horiz_spacing_in", float, label="Horiz Spacing (in)", min=6.0, max=18.0,  default=12.0),
            InputField("vert_bar_size",    str,   label="Vert Bar Size",     choices=BAR_SIZES,   default="#5"),
            InputField("vert_spacing_in",  float, label="Vert Spacing (in)",  min=6.0, max=18.0,  default=12.0),
            InputField("top_bar_size",     str,   label="Top Bar Size",      choices=BAR_SIZES,   default="#4"),
            InputField("top_spacing_in",   float, label="Top Bar Spacing (in)", min=6.0, max=18.0, default=12.0),
            InputField("batter_in",        float, label="Back Face Batter (in/side)", min=0.0, max=12.0, default=0.0,
                       hint="Horizontal batter offset each side of back face"),
            InputField("dowel_qty",        int,   label="Connection Dowel Qty", min=0, max=20,    default=4),
            InputField("dowel_bar_size",   str,   label="Connection Dowel Size", choices=BAR_SIZES, default="#5"),
        ]

        self.rules = [
            "rule_front_face_horiz",
            "rule_front_face_vert",
            "rule_back_face_horiz",
            "rule_top_bars",
            "rule_connection_dowels",
            "rule_validate_headwall_cover",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        if params.cover_in < 2.0:
            triggers.append("cover_unusual")
        ratio = params.wall_height_ft / max(params.wall_width_ft, 0.1)
        if ratio > 2.5:
            triggers.append("aspect_ratio_high")
        return triggers


TEMPLATE = HeadwallTemplate()
