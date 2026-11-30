"""
Caltrans D72B / D72C CIP Drainage Inlet, Types G1 / G3 / G4 / G5 / G6.

One picker entry for the whole G family (Waldo 2026-08-03): the same questions
and inputs for every type, with the diagram and the bars switching to whichever
type is picked. Each type still runs exactly the rules its own template ran, so
no barlist changed — see rules/g_type_inlet_rules.rule_g_inlet.

Types:
  G1  single-grate box, no curb
  G3  box with a curb on one 3'-0" wall (taller beveled curb-side verticals)
  G5  same as G3 with the spliced-dowel curb detail
  G4  concrete curb type (legacy variable-length model, pending Dane barlists)
  G6  same-slope gutter, no depression (same legacy model as G4)

G1/G3/G5 are Dane's rebuilt fixed 3'-0"x2'-0" interior: only wall thickness T
and height H vary. G4/G6 still run the legacy variable-length model, so they
additionally ask for the box length L1 and the grate type — those two fields
appear only when G4 or G6 is picked, and go away once Dane's sheets let them
move onto the fixed-interior model too.

G2 and G2 Expanded are their own templates: different box, different sheets.
"""

# Rules: vistadetail/engine/rules/g_type_inlet_rules.py

from __future__ import annotations
from vistadetail.engine.schema import InputField
from vistadetail.engine.templates.base import BaseTemplate


class GInletTemplate(BaseTemplate):
    def __init__(self):
        super().__init__()
        self.name = "G Inlet"
        self.version = "1.0"
        self.description = (
            "Caltrans D72B/D72C -- CIP Drainage Inlet Types G1, G3, G4, G5, G6. "
            "Pick the type; the drawing and the barlist follow it."
        )
        self.inputs = [
            InputField("inlet_type", str, label="Inlet Type",
                       choices=["G1", "G3", "G4", "G5", "G6"], default="G1",
                       choice_labels={
                           "G1": "G1 -- grate box, no curb",
                           "G3": "G3 -- curb on one wall",
                           "G4": "G4 -- concrete curb type",
                           "G5": "G5 -- curb, spliced-dowel detail",
                           "G6": "G6 -- same-slope gutter, no depression",
                       },
                       group="Type",
                       hint="Which Caltrans G-type inlet this is. Same questions "
                            "for every type; the drawing and bars follow it."),
            InputField("y_dim_ft", float, label="H -- Inlet Height (ft)",
                       min=2.0, max=12.0, default=6.5,
                       group="Dimensions",
                       hint="Grate to flowline. Max 6'-6\" for a standard "
                            "G1/G3/G5; G4/G6 allow deeper boxes."),
            InputField("wall_thick_in", float, label="T -- Wall Thickness (in)",
                       min=6.0, max=12.0, default=6.0,
                       group="Dimensions",
                       hint="6\" standard on G1/G3/G5 (up to 10\" with inspector "
                            "approval); 9\" standard on G4/G6."),
            # G4/G6 only — the legacy variable-length model needs these. The
            # form hides them for the fixed-interior types (see templateLayouts).
            InputField("x_dim_ft", float, label="L1 -- Inlet Box Length (ft)",
                       min=2.0, max=30.0, default=4.0,
                       group="G4 / G6 Geometry",
                       hint="Length of the inlet box along the roadway. Asked for "
                            "G4/G6 only: G1/G3/G5 have a fixed 3'-0\"x2'-0\" interior."),
            InputField("grate_type", str, label="Grate Type",
                       choices=["Type 24", "Type 18"], default="Type 24",
                       group="G4 / G6 Geometry",
                       hint="Grate opening type. Asked for G4/G6 only."),
            InputField("num_structures", int, label="Number of Inlets",
                       min=1, max=20, default=1,
                       group="Quantity",
                       hint="Multiply the barlist by this count."),
        ]
        self.rules = ["rule_g_inlet"]


TEMPLATE = GInletTemplate()
