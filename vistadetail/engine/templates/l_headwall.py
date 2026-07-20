"""Template: L Headwall (v1.0) — Caltrans D89A/D89B, one-sided footing."""

from __future__ import annotations

from vistadetail.engine.schema import InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class LHeadwallTemplate(BaseTemplate):

    def __init__(self):
        super().__init__()
        self.name = "L Headwall"
        self.version = "2.0"
        self.description = (
            "Caltrans D89A/D89B 'L' headwall — two wall faces at 90°. "
            "L1 = front face width (pipe opening); L2 = side wing width. "
            "All bar quantities cover both faces. "
            "D89A = higher loading (Case I); D89B = lighter (Cases II/III)."
        )

        self.inputs = [
            InputField(
                "loading_case", str, label="Standard Plan (D89A / D89B)",
                choices=["D89A", "D89B"],
                default="D89A",
                group="Standard Plan",
                hint="Pick the headwall standard plan: D89A = higher loading (Case I); "
                     "D89B = lighter loading (Cases II/III). Drives all bar sizes/dims.",
            ),
            InputField(
                "wall_width_ft", float, label="L1 — Front Face Width (ft)",
                min=4.0, max=40.0, default=8.0,
                group="Geometry",
                hint="L1: width of the main front face (pipe opening side)",
            ),
            InputField(
                "l2_ft", float, label="L2 — Side Wing Width (ft)",
                min=0.0, max=40.0, default=0.0,
                group="Geometry",
                hint="L2: width of the perpendicular side wing. 0 = straight "
                     "headwall (no corner); >0 = L-in-plan (min 1.5H per D89).",
            ),
            InputField(
                "wall_height_ft", float, label="Wall Height H (ft)",
                min=2.0, max=12.0, default=5.0,
                hint="H: wall height above footing top (D89A/D89B table rounds up)",
            ),
            InputField(
                "pipe_qty", int, label="Number of Pipes",
                min=0, max=4, default=0,
                group="Pipe",
                hint="Number of pipes through the L1 front face (0 = no pipe)",
            ),
            InputField(
                "pipe_dia_in", str, label="Pipe OD",
                choices=["18\"", "24\"", "30\"", "36\"", "42\"", "48\""],
                default="24\"",
                hint="RCP pipe outside diameter — standard sizes only",
            ),
            InputField(
                "ftg_w", str, label="Actual Footing Width (ft-in, optional)",
                default=None, optional=True,
                group="Geometry",
                hint="Override: actual footing width as feet-inches from the drawing "
                     "(e.g. 3-3 for 3'-3\"). Leave blank to use the D89A/D89B "
                     "standard-plan table width. Drives transverse footing / D-bar / "
                     "pipe-opening cut lengths (length = width − 4\").",
            ),
        ]

        self.rules = [
            "rule_lhw_tf_bars",        # TF        transverse footing  (both faces)
            "rule_lhw_d_bars",         # D1        top invert D-bars   (both faces)
            "rule_lhw_long_invert",    # LI        footing L-bar       (turns corner)
            "rule_hw_pipe_hoops",      # PH        pipe hoops mk600    (L1 face, pipe only)
            "rule_hw_pipe_opening",    # PO        pipe opening bars   (L1 face, pipe only)
            "rule_lhw_vw_bars",        # VW        vertical wall       (both faces)
            "rule_lhw_cb_bars",        # CB        C-bar hairpin       (both faces)
            "rule_lhw_lw_bars",        # LW1/LW2   long wall           (one row per face)
            "rule_lhw_tw_bars",        # TW1/TW2   top wall            (one row per face)
            "rule_lhw_ws_bars",        # WS        wall spreaders      (both faces)
            "rule_lhw_st_bars",        # ST        mat standees        (both faces)
            "rule_lhw_addl_verts",     # AVB/AVF   addl verts BNDL     (pipe, Note 4)
            "rule_lhw_addl_horiz",     # AHB       addl horiz BNDL T&B (pipe, Note 4)
            "rule_lhw_diags",          # DG        diagonal corner bars(pipe, Reinf Mod)
            "rule_lhw_corners",        # CN1/CN2   L-plan corner bars + saddle/orient warns
            "rule_validate_headwall",  # validation / warnings
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        H = params.wall_height_ft * 12
        case = getattr(params, "loading_case", "D89A")
        max_h = 77 if case == "D89B" else 83
        if H > max_h:
            triggers.append("height_exceeds_d89_table")
        return triggers


TEMPLATE = LHeadwallTemplate()
