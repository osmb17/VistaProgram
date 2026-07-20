"""
Template: Catch Basin / Rectangular Utility Vault  (v0.1 — DRAFT)

Rectangular CIP vault: floor slab + four walls (roof optionally spanned by
grating). Modeled on the Yara Port Hueneme stormwater vault and Dane Rios'
hand barlist for that job.

⚠ DRAFT: the member decomposition matches Dane's barlist, but counting and
hook-return conventions are UNCONFIRMED and the shop-standard extras
(standees, spreaders, drain supports, opening trim) are NOT generated yet.
Every emitted row is review-flagged with its open question id
(VistaProgram docs/DANE_QUESTIONS.md A1–A11). Do not fabricate from this
template without estimator review.

Reference geometry (Yara): 13'-2" × 7'-0" outside, 18" walls, ~12" floor,
top EL 0'-1" → bottom EL −4'-8"; floor #8@10" T&B EW; wall verts #8@10" EF;
wall horiz #6@12" EF.
"""

from __future__ import annotations

from vistadetail.engine.schema import BAR_SIZES, InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class CatchBasinTemplate(BaseTemplate):
    name: str = "Catch Basin (Draft)"
    version: str = "0.1-draft"
    description: str = (
        "DRAFT rectangular utility vault / catch basin. Floor mats T&B EW as "
        "U-bars, wall verticals EF with footing foot, wall horizontals EF "
        "wrapping corners. Conventions pending Dane (rows review-flagged); "
        "standees/spreaders/opening trim NOT generated."
    )

    def __init__(self):
        super().__init__()
        self.name = "Catch Basin (Draft)"
        self.version = "0.1-draft"
        self.description = CatchBasinTemplate.description

        self.inputs = [
            # ── Plan geometry ────────────────────────────────────────────
            InputField(
                "outside_length_ft", float,
                label="Outside Length (ft) — long side",
                min=3.0, max=100.0, default=13.167,
                hint="Out-to-out plan length (Yara: 13'-2\" = 13.167)",
            ),
            InputField(
                "outside_width_ft", float,
                label="Outside Width (ft) — short side",
                min=3.0, max=100.0, default=7.0,
                hint="Out-to-out plan width",
            ),
            InputField(
                "overall_height_ft", float,
                label="Overall Height (ft)",
                min=2.0, max=40.0, default=4.75,
                hint="Top of structure to bottom of floor (Yara: EL 0'-1\" to -4'-8\" = 4.75)",
            ),
            InputField(
                "wall_thickness_in", float,
                label="Wall Thickness (in)",
                min=6.0, max=36.0, default=18.0,
            ),
            InputField(
                "floor_thickness_in", float,
                label="Floor Slab Thickness (in)",
                min=6.0, max=36.0, default=12.0,
            ),
            # ── Reinforcement callouts (read off the sections) ───────────
            InputField(
                "floor_bar_size", str,
                label="Floor Mat Bar Size",
                choices=BAR_SIZES, default="#8",
            ),
            InputField(
                "floor_spacing_in", float,
                label="Floor Mat Spacing (in o.c.)",
                min=4.0, max=18.0, default=10.0,
            ),
            InputField(
                "wall_vert_size", str,
                label="Wall Vertical Bar Size",
                choices=BAR_SIZES, default="#8",
            ),
            InputField(
                "wall_vert_spacing_in", float,
                label="Wall Vertical Spacing (in o.c.)",
                min=4.0, max=18.0, default=10.0,
            ),
            InputField(
                "wall_horiz_size", str,
                label="Wall Horizontal Bar Size",
                choices=BAR_SIZES, default="#6",
            ),
            InputField(
                "wall_horiz_spacing_in", float,
                label="Wall Horizontal Spacing (in o.c.)",
                min=4.0, max=18.0, default=12.0,
            ),
            # ── Convention placeholders (DANE_QUESTIONS A3/A4) ───────────
            InputField(
                "mat_hook_return_in", float,
                label="Mat U-bar Hook Return (in) [DRAFT — A3]",
                min=6.0, max=60.0, default=24.0,
                hint="Observed 2'-0\" on Dane's Yara sheet; rule unconfirmed",
            ),
            InputField(
                "wall_horiz_return_in", float,
                label="Wall Horiz Corner Return (in) [DRAFT — A3]",
                min=6.0, max=60.0, default=42.0,
                hint="Observed 3'-6\" on Dane's Yara sheet; rule unconfirmed",
            ),
            InputField(
                "vert_foot_in", float,
                label="Wall Vertical Foot (in) [DRAFT — A4]",
                min=6.0, max=48.0, default=18.0,
                hint="Observed 1'-6\" on Dane's Yara sheet; rule unconfirmed",
            ),
        ]

        self.rules = [
            "rule_validate_catch_basin",
            "rule_cb_floor_mat_transverse",
            "rule_cb_floor_mat_longitudinal",
            "rule_cb_wall_verticals",
            "rule_cb_wall_horizontals",
            "rule_cb_shop_extras_stub",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        # Draft template: always worth a reviewer note.
        return ["catch_basin_draft_conventions_pending"]


TEMPLATE = CatchBasinTemplate()
