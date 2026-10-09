"""
Template: Rectangular Cage  (v1.0)

Rectangular rebar cage — column / pier / pilaster cages and grade-beam style
cages alike (neutral wording: section W x D, cage length). The rectangular
sibling of the Drilled Shaft Cage: longitudinal bars on a rectangular
perimeter with CLOSED RECTANGULAR TIES instead of circular rings.

Generates:
  L1 — longitudinal bars (cage length − 6", 3" clear each end)
  T1 — closed stirrups with hook ears (one line; + 2 in top 5" when confined)
  B1 — rack braces (2 × #4 U, shipping/handling)

GOLD — verified 2026-07-14 against VistaProgram/data/gold
cage.pretraining.square.w.ears (2'-6" square pier, cage 5'-3"):
  12 x #6 longs 4'-9", 7 x #4 stirrups (2'-0" legs + 4" ears, @12 + 2 top 5"),
  2 x #4 rack braces (2'-9" + 2'-0" legs). See rectangular_cage_rules.py.
"""

from __future__ import annotations

from vistadetail.engine.schema import BAR_SIZES, InputField, Params
from vistadetail.engine import pedestal_link as pl
from vistadetail.engine.templates.base import BaseTemplate


class RectangularCageTemplate(BaseTemplate):
    name: str = "Rectangular Cage"
    version: str = "1.1"
    description: str = (
        "Rectangular cage: longs + closed stirrups w/ ears + rack braces. "
        "Gold-verified vs the square-pier example."
    )

    def __init__(self):
        super().__init__()
        self.name        = "Rectangular Cage"
        self.version     = "1.1"
        self.description = (
            "Rectangular cage: longs + closed stirrups w/ ears + rack braces. "
            "Gold-verified vs the square-pier example."
        )

        self.inputs = [
            # ── Cage geometry ─────────────────────────────────────────────
            InputField(
                "section_width_in", float,
                label="Section Width (in)",
                min=6.0, max=120.0, default=24.0,
                hint="Outside concrete section width (stirrup leg = this - 2×cover)",
            ),
            InputField(
                "section_depth_in", float,
                label="Section Depth (in)",
                min=6.0, max=120.0, default=24.0,
                hint="Outside concrete section depth (stirrup leg = this - 2×cover)",
            ),
            InputField(
                "cage_length_ft", float,
                label="Cage Length (ft)",
                min=2.0, max=200.0, default=10.0,
                hint="Total cage length (column height or beam run); longs run this - 6\"",
            ),
            # ── Longitudinal bars ─────────────────────────────────────────
            InputField(
                "long_bar_size", str,
                label="Longitudinal Bar Size",
                choices=BAR_SIZES, default="#6",
                hint="Size of the longitudinal bars",
            ),
            InputField(
                "long_count", float,
                label="Number of Longitudinal Bars",
                min=4.0, max=60.0, default=8.0,
                hint="Direct count around the perimeter, like the schedule calls it (8-#6)",
            ),
            InputField(
                "long_hook_in", float,
                label="Long bar end hook (in), 0 = straight",
                min=0.0, max=48.0, default=0.0,
                hint="Only when the drawing calls a hook on the longs, e.g. '(4) #4 vert w/ 8\" hooks'. "
                     "One 90-degree hook at one end; the drawn value is used as-is.",
            ),
            # ── Ties ──────────────────────────────────────────────────────
            InputField(
                "tie_bar_size", str,
                label="Stirrup Bar Size",
                choices=["#3", "#4", "#5"], default="#4",
                hint="Closed stirrup (tie) size",
            ),
            InputField(
                "tie_spacing_in", float,
                label="Stirrup Spacing (in)",
                min=3.0, max=18.0, default=12.0,
                hint="Center-to-center stirrup spacing over the longitudinal run",
            ),
            InputField(
                "cover_in", float,
                label="Cover (in)",
                min=1.5, max=4.0, default=3.0,
                hint="Clear cover each side (gold: 3\" cast pier, 2\" formed pedestal)",
            ),
            InputField(
                "top_clear_in", float,
                label="Top Clear to Longs (in)",
                min=0.0, max=12.0, default=3.0,
                hint="Longs stop this far below the top of the cage (gold: 3\")",
            ),
            InputField(
                "bot_clear_in", float,
                label="Bottom Clear to Longs (in)",
                min=0.0, max=12.0, default=3.0,
                hint="Longs stop this far above the bottom of the cage (gold: 3\")",
            ),
            InputField(
                "tie_ear_in", float,
                label="Stirrup Hook Ears (in)",
                min=0.0, max=8.0, default=4.0,
                hint="Hook ear length, two per stirrup (gold: 4\" on #4; 0 on small #3 ties)",
            ),
            InputField(
                "tie_bend_type", str,
                label="Stirrup Bend Type",
                choices=["T1", "T2"], default="T1",
                hint="T1 = closed hoop, diagonal clipped corner; "
                     "T2 = closed hoop, small hook tab at the top corner",
            ),
            # ── Supporting footing (pedestal on a footing; optional) ──────
            InputField(
                "supporting_footing", str,
                label="Supporting footing",
                choices=list(pl.LINK_CHOICES), default=pl.LINK_NONE,
                hint="'none' = standalone cage (longs run cage length - 6\"). 'footing below' = pedestal "
                     "cast on a footing: the vertical run comes from the pedestal and footing geometry below",
                group="Supporting footing",
            ),
            InputField("pedestal_top_above_grade_in", float, label="Pedestal top above grade (in), 0 = not given",
                       min=0.0, max=240.0, default=0.0, group="Supporting footing"),
            InputField("footing_bottom_below_grade_in", float,
                       label="Grade to footing bottom (in), 0 = not given",
                       min=0.0, max=240.0, default=0.0, group="Supporting footing"),
            InputField("footing_top_below_grade_in", float,
                       label="Grade to footing top (in), 0 = not given",
                       min=0.0, max=240.0, default=0.0, group="Supporting footing"),
            InputField("footing_thickness_in", float, label="Footing thickness (in), 0 = not given",
                       min=0.0, max=120.0, default=0.0, group="Supporting footing"),
            InputField("footing_bottom_cover_in", float,
                       label="Footing bottom cover (in), 0 = use cage end clear (3\")",
                       min=0.0, max=6.0, default=0.0, group="Supporting footing"),
            InputField("pedestal_top_cover_in", float,
                       label="Pedestal top cover (in), 0 = use cage end clear (3\")",
                       min=0.0, max=6.0, default=0.0, group="Supporting footing"),
            InputField(
                "footing_bottom_basis", str,
                label="Footing bottom from",
                choices=list(pl.BASIS_CHOICES), default=pl.BASIS_NOT_SELECTED,
                hint="Only needed when the direct and indirect dimensions disagree; the conflict is always flagged",
                group="Supporting footing",
            ),
            InputField(
                "pedestal_link_source", str,
                label="Pedestal / footing dimensions from",
                choices=list(pl.SOURCES), default=pl.SRC_REVIEW_REQUIRED,
                hint="DRAWING when read off the drawing; REVIEW_REQUIRED keeps the rows flagged",
                group="Supporting footing",
            ),
            # ── Rack braces ───────────────────────────────────────────────
            InputField(
                "brace_count", float,
                label="Rack Braces (count)",
                min=0.0, max=4.0, default=2.0,
                hint="Shipping/handling braces per cage (0 = none; gold shows 2)",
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
                label="Z-bar Step Factor (× cage length)",
                min=0.1, max=0.5, default=0.25,
                hint="Z-bar rise as a fraction of the cage length "
                     "(0.25 or 0.33 per Waldo) — ignored for the U-bar",
            ),
            # ── Confinement (optional) ────────────────────────────────────
            InputField(
                "has_confinement_zone", float,    # stored as float 0/1 for Excel compat
                label="2 Extra Ties in Top 5\"? (0=No 1=Yes)",
                min=0.0, max=1.0, default=1.0,
                hint="1 = add (2) stirrups within the top 5\" of the cage (gold pier detail)",
            ),
        ]

        self.rules = [
            "rule_rect_cage_longs",
            "rule_rect_cage_ties",
            "rule_rect_cage_braces",
            "rule_validate_rect_cage",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        if params.cage_length_ft > 50.0:
            triggers.append("long_cage_splice_required")
        if bool(params.has_confinement_zone):
            triggers.append("seismic_confinement_zone_present")
        return triggers


TEMPLATE = RectangularCageTemplate()
