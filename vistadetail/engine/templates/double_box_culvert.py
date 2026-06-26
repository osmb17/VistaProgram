"""Template: Double Box Culvert (D81) v1.0 — Caltrans D81 CIP double box culvert."""

from __future__ import annotations

from vistadetail.engine.schema import InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class DoubleBoxCulvertTemplate(BaseTemplate):

    def __init__(self):
        super().__init__()
        self.name = "Double Box Culvert"
        self.version = "1.0"
        self.description = (
            "Caltrans D81 CIP reinforced concrete double box culvert. "
            "All bar sizes, spacings, and concrete thicknesses are looked up from "
            "the D81 table by (span, height, max earth cover). "
            "Two parallel barrels share a common center wall."
        )

        self.inputs = [
            InputField(
                "span_ft", int, label="Span S (ft)",
                choices=["4", "5", "6", "7", "8", "10", "12", "14"],
                default="8",
                group="Geometry",
                hint="Inside horizontal span of each barrel — D81 standard sizes",
            ),
            InputField(
                "height_ft", float, label="Height H (ft)",
                min=2.0, max=14.0, default=6.0,
                hint="Inside vertical height. Valid heights depend on span; "
                     "nearest table entry is used if exact match not found.",
            ),
            InputField(
                "barrel_length_ft", float, label="Barrel Length (ft)",
                min=4.0, max=200.0, default=20.0,
                hint="Total length along the culvert axis (both barrels are the same length)",
            ),
            InputField(
                "max_earth_cover_ft", int, label="Max Earth Cover (ft)",
                choices=["10", "20"],
                default="10",
                group="Loading",
                hint="Maximum earth cover over the roof slab — governs D81 table row selection",
            ),
        ]

        self.rules = [
            "rule_dbc_validate",
            "rule_dbc_geometry",
            "rule_dbc_a_bars",
            "rule_dbc_b_bars",
            "rule_dbc_e_bars",
            "rule_dbc_f_bars",
            "rule_dbc_h_bars",
            "rule_dbc_i_bars",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        span = int(params.span_ft)
        if params.height_ft > 14.0:
            triggers.append("height_exceeds_d81_table")
        if span > 14:
            triggers.append("span_exceeds_d81_table")
        return triggers


TEMPLATE = DoubleBoxCulvertTemplate()
