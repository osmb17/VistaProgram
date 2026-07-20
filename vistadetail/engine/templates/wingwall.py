"""
Unified Caltrans Box Culvert Wingwall template (Types A through E).

Replaces the separate D84 (A/B/C) and D85 (D/E) entries with one template
whose first input selects the wingwall type:

  Type A / B / C  — STRAIGHT wingwalls (Standard Plan D84). The wall stem is a
                    Retaining Wall Type 1 detailed on B3-1A/B/C; the design
                    load case (1/2/3) chooses the governing B3-1 table:
                        Case 1 -> B3-1A (level / varied surcharge)
                        Case 2 -> B3-1B (2:1 slope)
                        Case 3 -> B3-1C (1.5:1 slope)
  Type D          — STRAIGHT wingwall, multiple/single span (Standard Plan D85).
  Type E          — STEPPED wingwall (Standard Plan D85), uses the Type E
                    "k"/"L" reinforcement table.

Reinforcement sizes/spacings/counts come from vistadetail/engine/wingwall_tables.py
(verified against the plan sheets). Bar lengths/shapes follow the same
conventions as the existing D84/D85 rules and are flagged for detailer review.
"""

from __future__ import annotations

from vistadetail.engine.schema import InputField, Params
from vistadetail.engine.templates.base import BaseTemplate


class WingwallTemplate(BaseTemplate):

    def __init__(self):
        super().__init__()
        self.name = "Wingwall"
        self.version = "1.0"
        self.description = (
            "Caltrans Box Culvert Wingwall, Types A-E. "
            "A/B/C straight (D84, stem per Retaining Wall Type 1 B3-1A/B/C by "
            "load case); D straight (D85); E stepped (D85 Type E table)."
        )

        self.inputs = [
            InputField(
                "wingwall_type", str,
                label="Wingwall Type",
                choices=["A", "B", "C", "D", "E"],
                choice_labels={
                    "A": "Type A — Straight (D84)",
                    "B": "Type B — Straight (D84)",
                    "C": "Type C — Straight (D84)",
                    "D": "Type D — Straight (D85)",
                    "E": "Type E — Stepped (D85)",
                },
                default="A",
                group="Type",
                hint="A/B/C = straight wingwall, stem per Retaining Wall Type 1 "
                     "(D84). D = straight (D85); E = stepped (D85). For A/B/C the "
                     "stem steel is driven by the Load Case below, not the letter.",
            ),
            InputField(
                "load_case", int,
                label="Stem Load Case (A/B/C only)",
                choices=["1", "2", "3"],
                choice_labels={
                    "1": "Case 1 — Level / varied surcharge (B3-1A)",
                    "2": "Case 2 — 2:1 slope surcharge (B3-1B)",
                    "3": "Case 3 — 1.5:1 slope surcharge (B3-1C)",
                },
                default="1",
                group="Type",
                optional=True,
                hint="Selects the Retaining Wall Type 1 stem schedule for the "
                     "straight A/B/C wingwall: Case 1 level/varied (B3-1A), Case 2 "
                     "2:1 slope (B3-1B), Case 3 1.5:1 slope (B3-1C). This drives all "
                     "the A/B/C stem steel. Ignored for Types D/E.",
            ),
            InputField(
                "wall_height_ft", float,
                label="H -- Wall Height (ft)",
                min=2.0, max=36.0, default=8.0,
                hint="Design H at the box face. A/B/C table 4-36 ft; D/E table 3-14 ft.",
            ),
            InputField(
                "wall_length_ft", float,
                label="LOW -- Wall Length (ft)",
                min=1.0, max=60.0, default=12.0,
                hint="Length of wingwall from box face to toe of slope.",
            ),
            # ── Adjacent RCB (Type E only) — drives the inside-face n/m bars ──
            InputField(
                "box_config", str,
                label="RCB Configuration — Type E",
                choices=["Single", "Multiple"],
                default="Single",
                group="Adjacent Box (Type E)",
                hint="Single box: 'n' inside verticals, 'b'+'e' horizontals "
                     "continued from box. Multiple box: 'm' verticals, 'e' "
                     "horizontals, extra #4 Tot 3 into adjoining section. "
                     "Ignored for A-D.",
            ),
            InputField(
                "box_span_ft", int,
                label="RCB Clear Span S (ft) — Type E",
                choices=["4", "5", "6", "7", "8", "10", "12", "14"],
                default="8",
                group="Adjacent Box (Type E)",
                hint="Clear span of the adjoining box culvert. Type E 'n'/'m' "
                     "bars match the RCB 'a' bars (spans 4-8: same size+spacing; "
                     "10-14: same size, half spacing). Ignored for A-D.",
            ),
            InputField(
                "box_height_ft", float,
                label="RCB Height (ft) — Type E",
                min=2.0, max=14.0, default=6.0,
                group="Adjacent Box (Type E)",
                hint="Inside height of the adjoining box culvert (D80 row "
                     "lookup for the 'a'/'e' bars). Ignored for A-D.",
            ),
            InputField(
                "max_earth_cover_ft", int,
                label="RCB Max Earth Cover (ft) — Type E",
                choices=["10", "20"],
                default="10",
                group="Adjacent Box (Type E)",
                hint="Earth cover of the adjoining box culvert (D80 row "
                     "lookup). Ignored for A-D.",
            ),
            InputField(
                "num_structures", int,
                label="Number of Wingwalls",
                min=1, max=20, default=1,
                hint="Barlist is multiplied by this count.",
            ),
        ]

        self.rules = [
            "rule_ww_validate",
            "rule_ww_geometry",
            # Types A / B / C (straight, D84 — stem + footing only, gold-derived)
            "rule_ww_abc_footing_transverse",
            "rule_ww_abc_verticals",
            "rule_ww_abc_footing_long",
            "rule_ww_abc_distribution",
            "rule_ww_abc_standees",
            "rule_ww_abc_spreaders",
            "rule_ww_abc_stirrups",
            # Type D (straight, D85)
            "rule_ww_type_d",
            # Type E (stepped, D85)
            "rule_ww_type_e",
            # Types D / E shared (hoops, top bars, footing mat, cutoff)
            "rule_ww_de_common",
        ]

    def evaluate_triggers(self, params: Params) -> list[str]:
        triggers: list[str] = []
        t = getattr(params, "wingwall_type", "A")
        h = getattr(params, "wall_height_ft", 0.0)
        if t in ("A", "B", "C") and h > 36.0:
            triggers.append("abc_height_over_table")
        if t in ("D", "E") and h > 14.0:
            triggers.append("de_height_over_table")
        return triggers


TEMPLATE = WingwallTemplate()
