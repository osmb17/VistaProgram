"""
Template: Circular Cage  (v3.0)

Circular rebar cage for a drilled pier / caisson / shaft.

Generates:
  V1 — vertical bars (longitudinal)
  H1 — transverse steel: T3 rings (plain lap), T13 rings (hooked), or spiral
  B1 — rack braces (#4 U, count input, shipping/handling)

Formulas (re-verified 2026-07-14 against the gold barlist PDFs):
  vert_length = hole_depth_in - top_clear - bot_clear   (defaults 3" + 3")
  ring_OD     = hole_diameter_in - 2 × 3"
  T3 ring     = π × OD + 36" lap                    (plain lap, gold)
  T13 ring    = π × OD + 36" lap + 2 × 6db hooks    (hooked lap)
  spiral      = J × π × OD, J = ceil(run/pitch) + 3 finishing turns
  ring_qty    = floor(vert_len / spacing) + 1
  braces      = brace_count × #4 U (top = OD - 1", legs = 12")

Renamed from "Drilled Shaft Cage" 2026-07-14 (aliased for saved jobs).
"""

from __future__ import annotations

from vistadetail.engine.schema import BAR_SIZES, InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class CageTemplate(BaseTemplate):
    name: str = "Circular Cage"
    version: str = "3.0"
    description: str = (
        "Circular drilled-shaft cage. T3/T13 rings or spiral, split top/bottom "
        "clearances, rack braces. Gold-verified (T3 defaults)."
    )

    def __init__(self):
        super().__init__()
        self.name        = "Circular Cage"
        self.version     = "3.0"
        self.description = (
            "Circular drilled-shaft cage. T3/T13 rings or spiral, split top/bottom "
            "clearances, rack braces. Gold-verified (T3 defaults)."
        )

        self.inputs = [
            InputField(
                "description", str,
                label="Description",
                default="", optional=True,
                hint="What this cage is, e.g. \"Gate post pier, MS-26108\". "
                     "Prints as a heading on the barlist so a job with several "
                     "piers comes back labelled",
            ),
            # ── Cage geometry ─────────────────────────────────────────────
            InputField(
                "cage_depth_ft", float,
                label="Hole Depth (ft)",
                min=2.0, max=200.0, default=5.0,
                hint="Depth of the drilled hole (verts run this − top/bottom clearance)",
            ),
            InputField(
                "hole_diameter_ft", float,
                label="Hole Diameter (ft)",
                min=0.5, max=12.0, default=3.0,
                hint="Hole diameter in feet (ring OD = this − 2×cover)",
            ),
            # ── Vertical bars ─────────────────────────────────────────────
            InputField(
                "vert_bar_size", str,
                label="Vertical Bar Size",
                choices=BAR_SIZES, default="#5",
                hint="Size of the longitudinal vertical bars",
            ),
            InputField(
                "vert_count", float,
                label="Number of Vertical Bars",
                min=4.0, max=40.0, default=4.0,
                hint="Count of vertical bars around cage perimeter (must be ≥ 4)",
            ),
            # ── Clearances ────────────────────────────────────────────────
            InputField(
                "top_clear_in", float,
                label="Top Clearance (in)",
                min=0.0, max=12.0, default=3.0,
                hint="Verts stop this far below the top of the hole. Default "
                     "3+3 = the drilled-shaft gold (depth − 6\"); set 2\" here "
                     "with 3\" below for the pier convention (depth − 5\")",
            ),
            InputField(
                "bot_clear_in", float,
                label="Bottom Clearance (in)",
                min=0.0, max=12.0, default=3.0,
                hint="Verts stop this far above the bottom of the hole",
            ),
            InputField(
                "vert_hook", str,
                label="Vertical Bar Bottom Hook",
                choices=["None", "180 J-hook bottom"], default="None",
                hint="Only when the drawing calls it, e.g. 'STANDARD 180 J-HOOK AT "
                     "BOTTOM OF VERTICAL REBAR'",
            ),
            InputField(
                "vert_hook_leg_in", float,
                label="Vertical Hook Leg A (in, 0 = not drawn)",
                min=0.0, max=24.0, default=0.0,
                hint="Drawn hook leg, recorded as A. Leave 0 when the drawing gives "
                     "none: A stays unresolved (no default leg). The cut length is "
                     "withheld for review either way",
            ),
            InputField(
                "cover_in", float,
                label="Side Clearance / Cover (in)",
                min=1.5, max=6.0, default=3.0,
                hint="Clear cover to the ring, each side (ring OD = hole − 2×this). "
                     "3\" cast against earth (ACI 20.6.1.3.1); raise for wet holes",
            ),
            # ── Transverse steel: rings or spiral ─────────────────────────
            InputField(
                "transverse_type", str,
                label="Rings / Spiral",
                choices=["T3 Rings", "T13 Rings", "Spiral"], default="T3 Rings",
                hint="T3 = plain lapped ring (no hooks), T13 = hooked lapped ring, "
                     "Spiral = one continuous bar",
            ),
            InputField(
                "ring_bar_size", str,
                label="Ring / Spiral Bar Size",
                choices=["#3", "#4", "#5", "#6"], default="#5",
                hint="Transverse bar size — gold barlists use #5 on 3ft holes",
            ),
            InputField(
                "ring_schedule", str,
                label="Ring Schedule",
                default="", optional=True,
                hint="Type it the way you'd say it, top down. Shop lingo "
                     "works: \"#3 ties @2in oc in the top 6in, #3 ties @9oc\", "
                     "\"4 #4 ties in the top 8in, #4 ties @12in oc\", "
                     "\"#4 rings @3in oc for top 2ft, #4 rings @12oc\", "
                     "\"2 extra rings top and bottom, rings @12oc\". Short "
                     "form also works: \"3@3, bal@12\", or plain \"12\" for "
                     "uniform. A stated bar size sets the ring size. Leave "
                     "blank to use the spacing and tight-zone fields below",
            ),
            InputField(
                "ring_spacing_in", float,
                label="Ring Spacing / Spiral Pitch (in)",
                min=3.0, max=18.0, default=16.0,
                hint="Ring center-to-center spacing, or the spiral pitch",
            ),
            InputField(
                "spiral_end_turns", float,
                label="Spiral Finishing Turns (each end)",
                min=1.0, max=2.0, default=2.0,
                hint="Extra anchorage turns at each end, ACI 318-19 §25.7.3.4 "
                     "(1 1/2 to 2). 2 is the house standard, matching the note "
                     "on Dane's school barlists. Spiral only",
            ),
            # ── Tight top zone (optional two-tier ring schedule) ──────────
            InputField(
                "top_zone_len_in", float,
                label="Tight Top Zone Length (in, 0 = none)",
                min=0.0, max=24.0, default=0.0,
                hint="Rings at a tighter spacing over the first N inches "
                     "(e.g. 6 for \"first 6in @3oc then @12oc\")",
                group="Rings",
            ),
            InputField(
                "top_zone_spacing_in", float,
                label="Tight Top Zone Spacing (in oc)",
                min=1.0, max=12.0, default=3.0,
                hint="Ring spacing inside the tight top zone",
                group="Rings",
            ),
            # ── Rack braces ───────────────────────────────────────────────
            InputField(
                "brace_count", float,
                label="Rack Braces (count)",
                min=0.0, max=4.0, default=2.0,
                hint="Shipping/handling U-bar braces per cage (0 = none; gold shows 2)",
            ),
            InputField(
                "brace_leg_in", float,
                label="Rack Brace Legs (in)",
                min=6.0, max=36.0, default=12.0,
                hint="Brace U-bar leg length — Dane's cages use 2'-0\" (24)",
            ),
            InputField(
                "brace_type", str,
                label="Rack Brace Shape",
                choices=["U-bar", "Z-bar"], default="U-bar",
                hint="U-bar (bend type 2) is the gold-verified brace. "
                     "Z-bar (bend type 30) is the anti-racking diagonal: "
                     "45° crank, C = step × √2",
            ),
            InputField(
                "brace_step_factor", float,
                label="Z-bar Step Factor (× cage height)",
                min=0.1, max=0.5, default=0.25,
                hint="Z-bar rise as a fraction of the cage height "
                     "(0.25 or 0.33 per Waldo) — ignored for the U-bar",
            ),
        ]

        self.rules = [
            "rule_cage_verticals",
            "rule_cage_hoops_standard",
            "rule_cage_rack_braces",
            "rule_validate_cage",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        if params.cage_depth_ft > 50.0:
            triggers.append("deep_cage_splice_required")
        ratio = params.cage_depth_ft / max(params.hole_diameter_ft, 0.1)
        if ratio > 15.0:
            triggers.append("high_slenderness_cage")
        return triggers


TEMPLATE = CageTemplate()
