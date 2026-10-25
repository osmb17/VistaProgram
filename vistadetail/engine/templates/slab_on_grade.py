"""
Template: Slab on Grade  (v2.5)

Rectangular concrete slab placed directly on compacted subgrade.
Bar size, spacing, and cover are inputs (defaults #4@12oc, 3" cover —
cast against earth). Optional thickened-edge G3 perimeter bars.
G1 (long) and G2 (short) mat bars.

Covers 7 PDFs in the clean_examples set:
  slabongrade.20x10by31x8, slabongrade.25x10by22x10,
  slabongrade.15-41x2by8-1x4, slabongrade.gmz.lapc.parkinglot07, etc.

Formulas:
  main length = span_dim_in - 2 × cover_in
  qty         = per structure_family (estimator_policy.mat_count); the
                default family is 'unclassified' (legacy floor, flagged)
  mat ends    = straight / hook one end / hook both ends (mat_hooks.py);
                hook legs only when supplied, with provenance
"""

from __future__ import annotations

from vistadetail.engine.schema import InputField, Params
from vistadetail.engine.templates.base import BaseTemplate
from vistadetail.engine import estimator_policy as policy
from vistadetail.engine import mat_hooks as mh
from vistadetail.engine import edge_bars as eb
from vistadetail.engine import standees as sd
from vistadetail.engine.rules import slab_on_grade_rules as R


class SlabOnGradeTemplate(BaseTemplate):
    name: str = "Slab on Grade"
    version: str = "2.5"
    description: str = (
        "Rectangular slab on compacted subgrade. Mat size/spacing/cover are "
        "inputs (defaults #4@12oc, 3\" cover); optional thickened-edge bars."
    )

    def __init__(self):
        super().__init__()
        self.name        = "Slab on Grade"
        self.version     = "2.5"
        self.description = (
            "Rectangular slab on compacted subgrade. Mat size/spacing/cover are "
            "inputs (defaults #4@12oc, 3\" cover); optional thickened-edge bars."
        )

        self.inputs = [
            # ── Plan dimensions ───────────────────────────────────────────
            InputField(
                "structure_family", str,
                label="Structure type",
                choices=list(policy.FAMILIES),
                choice_labels=dict(policy.FAMILY_LABELS),
                default=policy.FAMILY_UNCLASSIFIED,
                hint="Sets how bars are counted. 'Not set' keeps the old count and marks the "
                     "rows for review.",
            ),
            InputField(
                "slab_length_ft", float,
                label="Slab Length (ft)  — long side",
                min=2.0, max=500.0, default=20.0,
                hint="Longer plan dimension in feet",
            ),
            InputField(
                "slab_width_ft", float,
                label="Slab Width (ft)  — short side",
                min=2.0, max=500.0, default=10.0,
                hint="Shorter plan dimension in feet",
            ),
            InputField(
                "slab_thickness_in", float,
                label="Slab Thickness (in)",
                min=3.5, max=24.0, default=5.0,
                hint="Nominal slab thickness (used for ACI spacing check)",
            ),
            # ── Mat bars ──────────────────────────────────────────────────
            InputField(
                "bar_size", str,
                label="Bar Size",
                choices=["#3", "#4", "#5", "#6", "#7", "#8", "#9", "#10", "#11"],
                default="#4",
                hint="Mat bar size — #4 typical for slab on grade",
                group="Bars",
            ),
            InputField(
                "spacing_in", float,
                label="Bar Spacing (in oc)",
                min=3.0, max=24.0, default=12.0,
                hint="Mat spacing each way — real SOG jobs commonly 16-18\" oc",
                group="Bars",
            ),
            InputField(
                "cover_in", float,
                label="Clearance (in)",
                min=1.5, max=4.0, default=3.0,
                hint="End cover — 3\" for concrete cast against earth (ACI 20.6.1.3.1)",
                group="Bars",
            ),
            InputField(
                "mats", str,
                label="Mats (single / double T&B)",
                choices=["single", "double"], default="single",
                hint="double = top AND bottom mat (doubles G1/G2 quantities)",
                group="Bars",
            ),
            # ── Mat bar ends ──────────────────────────────────────────────
            InputField(
                "mat_ends", str,
                label="Mat bar ends",
                choices=list(mh.END_CHOICES), choice_labels=dict(mh.END_LABELS),
                default=mh.END_STRAIGHT,
                hint="Straight, or turned down at one/both ends as drawn (top mat of a double mat)",
                group="Mat ends",
            ),
            InputField(
                "hooked_edge_depth_in", float,
                label="Depth at hooked edge (in)",
                min=0.0, max=120.0, default=0.0,
                hint="Total concrete depth where the mat turns down (thickened edge / turned-down "
                     "footing), not the slab thickness. Hook leg = depth - 6\". Leave 0 if not shown.",
                group="Mat ends",
            ),
            InputField(
                "hooked_edge_depth_source", str,
                label="Edge depth is",
                choices=list(mh.DEPTH_SOURCE_CHOICES), default=mh.DEPTH_FROM_DRAWING,
                hint="'estimated - verify' keeps the hooked rows flagged",
                group="Mat ends",
            ),
            InputField(
                "bottom_mat_ends", str,
                label="Bottom mat ends (double mat)",
                choices=[R.SAME_AS_TOP, *mh.END_CHOICES], default=R.SAME_AS_TOP,
                hint="Set when the bottom mat fabricates differently from the top mat",
                group="Mat ends",
            ),
            InputField(
                "mat_hook_leg_in", float,
                label="Hook leg override (in), 0 = use depth rule",
                min=0.0, max=60.0, default=0.0,
                hint="Replaces the leg from the depth rule; the barlist notes the override",
                group="Mat ends",
            ),
            InputField(
                "bottom_mat_hook_leg_in", float,
                label="Bottom hook leg override (in), 0 = same as top",
                min=0.0, max=60.0, default=0.0,
                group="Mat ends",
            ),
            InputField(
                "hook_leg_provenance", str,
                label="Hook leg override source",
                choices=list(mh.PROV_CHOICES), default=mh.PROV_NOT_SUPPLIED,
                hint="DRAWING when the leg is dimensioned; otherwise the row stays flagged",
                group="Mat ends",
            ),
            InputField(
                "min_bars_each_way", int,
                label="Minimum bars each way (from drawing), 0 = none",
                min=0, max=50, default=0,
                hint="Only for an explicit drawing note such as '3 bars EW min'",
                group="Bars",
            ),
            # ── Thickened edge (optional) ─────────────────────────────────
            InputField(
                "has_edge_beam", str,
                label="Thickened Edge Beam?",
                choices=["no", "yes"], default="no",
                hint="Adds G3 perimeter bars in a thickened edge / haunch",
                group="Edge",
            ),
            InputField(
                "edge_bar_size", str,
                label="Edge Bar Size",
                choices=["#3", "#4", "#5", "#6", "#7", "#8"], default="#4",
                hint="Bar size for the thickened-edge perimeter bars",
                group="Edge",
            ),
            InputField(
                "edge_bars_per_side", int,
                label="Edge Bars per Side",
                min=1, max=6, default=2,
                hint="Continuous bars in the edge beam, each side",
                group="Edge",
            ),
            InputField(
                "edge_corner_continuity", str,
                label="Edge corner continuity",
                choices=list(eb.CONTINUITY), default=eb.CONT_NOT_SPECIFIED,
                hint="'required' when the edge bars must carry around the corners (footing pads)",
                group="Edge",
            ),
            InputField(
                "edge_fab_form", str,
                label="Edge bar fabrication",
                choices=list(eb.FORMS), choice_labels=dict(eb.FORM_LABELS), default=eb.FORM_STRAIGHT,
                hint="How the edge bars are made. CNStruct does not choose this; 'Not known yet' keeps "
                     "the runs and flags the corners",
                group="Edge",
            ),
            InputField(
                "edge_return_in", float,
                label="Corner return / lap (in), 0 = not given",
                min=0.0, max=96.0, default=0.0,
                hint="Return leg for U / L pieces, or both legs of a corner L",
                group="Edge",
            ),
            InputField(
                "edge_return_provenance", str,
                label="Corner return source",
                choices=list(eb.RETURN_PROVENANCE), default=eb.RET_NOT_SUPPLIED,
                group="Edge",
            ),
            InputField(
                "edge_bar_evidence", str,
                label="Edge bars from",
                choices=[R.EDGE_EVIDENCE_DEFAULT, R.EDGE_EVIDENCE_DRAWING],
                default=R.EDGE_EVIDENCE_DEFAULT,
                hint="'drawing' when the edge bar size/count are called out; otherwise G3 "
                     "rows carry a review flag",
                group="Edge",
            ),
            # ── Standees (explicit only; never added automatically) ──────
            InputField(
                "standee_qty", int,
                label="Standees, quantity (0 = none)",
                min=0, max=2000, default=0,
                hint="Standees are an estimator convention, not on the design drawing. "
                     "CNSTRUCT never adds them on its own: enter the count to get the row",
                group="Standees",
            ),
            InputField(
                "standee_bar_size", str,
                label="Standee bar size",
                choices=[R.STANDEE_SIZE_NOT_SUPPLIED, "#3", "#4", "#5", "#6"],
                default=R.STANDEE_SIZE_NOT_SUPPLIED,
                group="Standees",
            ),
            InputField(
                "standee_top_in", float,
                label="Standee top D (in), 0 = not given",
                min=0.0, max=48.0, default=0.0, group="Standees",
            ),
            InputField(
                "standee_leg_in", float,
                label="Standee leg / height C (in), 0 = not given",
                min=0.0, max=120.0, default=0.0, group="Standees",
            ),
            InputField(
                "standee_foot_in", float,
                label="Standee foot B (in), 0 = not given",
                min=0.0, max=48.0, default=0.0, group="Standees",
            ),
            InputField(
                "standee_source", str,
                label="Standee values from",
                choices=list(sd.SOURCES), default=sd.SRC_ESTIMATOR_OVERRIDE,
                hint="ESTIMATOR_OVERRIDE = typed in by the estimator. REVIEW_REQUIRED keeps the row flagged",
                group="Standees",
            ),
            InputField(
                "standee_qty_source", str,
                label="Standee quantity from (if different)",
                choices=[R.SAME_SOURCE] + list(sd.SOURCES), default=R.SAME_SOURCE, group="Standees",
            ),
            InputField(
                "standee_leg_source", str,
                label="Standee height from (if different)",
                choices=[R.SAME_SOURCE] + list(sd.SOURCES), default=R.SAME_SOURCE, group="Standees",
            ),
        ]

        self.rules = [
            "rule_sog_long_bars",
            "rule_sog_short_bars",
            "rule_sog_edge_bars",
            "rule_sog_standees",
            "rule_validate_sog",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        area = params.slab_length_ft * params.slab_width_ft
        if area > 2000.0:
            triggers.append("large_sog_contraction_joints_required")
        return triggers


TEMPLATE = SlabOnGradeTemplate()
