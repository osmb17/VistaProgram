"""
Caltrans D72B / D72C CIP Drainage Inlet Type G1.

Single-grate box, no curb.  Fixed 3'-0" x 2'-0" interior (per Dane); the only
variables are wall thickness T and height H (<= 6'-6").
"""

# Rules: vistadetail/engine/rules/g_type_inlet_rules.py

from __future__ import annotations
from vistadetail.engine.schema import InputField
from vistadetail.engine.templates.base import BaseTemplate


class G1InletTemplate(BaseTemplate):
    def __init__(self):
        super().__init__()
        self.name = "G1 Inlet"
        self.version = "2.0"
        self.description = (
            "Caltrans D72B -- CIP Drainage Inlet Type G1. Single-grate box, no "
            "curb. Fixed 3'-0\"x2'-0\" interior; variable wall thickness and height."
        )
        self.inputs = [
            InputField("y_dim_ft", float, label="H -- Inlet Height (ft)",
                       min=2.0, max=6.5, default=6.5,
                       hint="Grate to flowline. Max 6'-6\" for a standard G1."),
            InputField("wall_thick_in", float, label="T -- Wall Thickness (in)",
                       min=6.0, max=10.0, default=6.0,
                       hint="6\" standard; up to 10\" if the inspector approves."),
            InputField("num_structures", int, label="Number of Inlets",
                       min=1, max=20, default=1,
                       hint="Multiply the bar list by this count"),
        ]
        self.rules = [
            "rule_g1_validate",
            "rule_g1_geometry",
            "rule_g1_bottom_mat",
            "rule_g1_wall_bars",
        ]


TEMPLATE = G1InletTemplate()
