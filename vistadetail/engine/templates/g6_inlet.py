"""
Caltrans D72B / D72C CIP Drainage Inlet Type G6.

Same-slope gutter type (no depression) -- #4 all around. Standard W = 2'-11¾".
Grate flush with gutter grade, no flowline depression.
"""

# Rules: vistadetail/engine/rules/g_type_inlet_rules.py

from __future__ import annotations
from vistadetail.engine.schema import InputField
from vistadetail.engine.templates.base import BaseTemplate


class G6InletTemplate(BaseTemplate):
    def __init__(self):
        super().__init__()
        self.name = "G6 Inlet"
        self.version = "1.0"
        self.description = (
            "Caltrans D72B -- CIP Drainage Inlet Type G6. "
            "Same-slope gutter, no depression, #4 all around, std W=2'-11¾\"."
        )
        self.inputs = [
            InputField("x_dim_ft", float, label="L1 -- Inlet Box Length (ft)",
                       min=2.0, max=30.0, default=4.0,
                       hint="Length of inlet box along roadway."),
            InputField("y_dim_ft", float, label="H -- Inlet Depth (ft)",
                       min=2.0, max=12.0, default=4.0,
                       hint="Depth from grate to flowline."),
            InputField("wall_thick_in", float, label="Wall Thickness (in)",
                       min=9.0, max=12.0, default=9.0,
                       hint="Standard 9\" per D72."),
            InputField("grate_type", str, label="Grate Type",
                       choices=["Type 24", "Type 18"], default="Type 24",
                       hint="Standard grate opening type."),
            InputField("num_structures", int, label="Number of Inlets",
                       min=1, max=20, default=1,
                       hint="Multiply barlist by this count."),
        ]
        self.rules = [
            "rule_g6_validate",
            "rule_g6_geometry",
            "rule_g6_wall_bars",
            "rule_g6_top_slab",
            "rule_g6_bottom_mat",
            "rule_g6_hoops",
        ]


TEMPLATE = G6InletTemplate()
