"""Confirmed Vista Steel estimator / fabrication policies, keyed by structure family.

Only rules that have been CONFIRMED (or FAMILY_CONFIRMED) by the estimator
live here. Evidence, pending conventions and counter-examples are kept by the
benchmark (VistaProgram/benchmark/rules/estimator_rules.json); each rule below
points back to its benchmark id.

Safety model
------------
* A family policy runs ONLY when the structure family is positively known
  (an explicit `structure_family` input). A template name is not a family:
  "Slab on Grade" is geometry, and equipment pads, AT&T pads and 1/S3-type pads
  are all modelled with it.
* The default family is UNCLASSIFIED. Unclassified and rule-pending families
  keep the legacy count; when a confirmed family rule would give a different
  count, the row carries a review note naming the alternatives, so the choice
  is visible instead of silent.
* Two rules are never merged because their arithmetic happens to agree
  (SOG_SPACING_COUNT and ATT_HOOKED_PAD_SPACING_COUNT are both floor+1 today,
  but they are separate estimator conventions with separate evidence).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# ── Structure families ──────────────────────────────────────────────────────
FAMILY_UNCLASSIFIED = "unclassified"
FAMILY_SOG = "slab_on_grade"
FAMILY_ATT_HOOKED_PAD = "att_hooked_pad"
FAMILY_EQUIPMENT_DOUBLE_MAT = "equipment_double_mat_pad"
FAMILY_OTHER = "other_pad_or_slab"               # known, but no confirmed count rule (1/S3, equipment floor)
FAMILY_PAD_PENDING = FAMILY_OTHER                # aliases kept for readability in tests/evidence
FAMILY_OTHER_PENDING = FAMILY_OTHER

FAMILIES = (FAMILY_UNCLASSIFIED, FAMILY_SOG, FAMILY_ATT_HOOKED_PAD, FAMILY_EQUIPMENT_DOUBLE_MAT, FAMILY_OTHER)
# Estimator-facing wording. Never shows rule ids.
FAMILY_LABELS = {
    FAMILY_UNCLASSIFIED: "Not set \u2014 check bar counts",
    FAMILY_SOG: "Slab on grade",
    FAMILY_ATT_HOOKED_PAD: "AT&T pad (turned-down edge)",
    FAMILY_EQUIPMENT_DOUBLE_MAT: "Equipment / switchboard pad",
    FAMILY_OTHER: "Other pad or slab",
}
_LEGACY_FAMILY_VALUES = {"pad_rule_pending": FAMILY_OTHER, "other_rule_pending": FAMILY_OTHER}


def resolve_family(value) -> str:
    """Normalise a structure_family input. Anything not positively recognised is
    UNCLASSIFIED: a missing or unknown value never selects a family policy."""
    v = str(value or "").strip()
    v = _LEGACY_FAMILY_VALUES.get(v, v)
    return v if v in FAMILIES else FAMILY_UNCLASSIFIED


# ── Rule records ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PolicyRule:
    rule_id: str
    name: str
    family: str
    status: str            # CONFIRMED | FAMILY_CONFIRMED
    formula: str
    does: str
    evidence: tuple[str, ...]
    introduced: str
    benchmark_ref: str
    provenance: str
    tests: tuple[str, ...] = field(default_factory=tuple)


_TESTS = ("vistadetail/tests/test_estimator_policy.py", "vistadetail/tests/test_family_policy_isolation.py")

SOG_SPACING_COUNT = PolicyRule(
    rule_id="SOG_SPACING_COUNT",
    name="Slab-on-grade mat count: full dimension / spacing, plus one",
    family=FAMILY_SOG,
    status="FAMILY_CONFIRMED",
    formula="floor(D / S) + 1",
    does="qty per mat = floor(full perpendicular slab dimension / spacing) + 1; no cover deducted before counting",
    evidence=("example.slabongrade.20ft10inby31ft8in (22 / 14)",
              "example.slabongrade.25ft10inby22ft10in (16 / 18)",
              "slabongrade.gmz.lapc.parkinglot07 (4 / 10), held-out validation 2026-09-24"),
    introduced="2026-09-23 (benchmark v0.1.0)",
    benchmark_ref="benchmark/rules/estimator_rules.json#SLAB_SPACING_COUNT_RULE",
    provenance="Vista estimator rule confirmed by Waldo 2026-09-23; 6/6 slab-on-grade rows over 3 jobs. "
               "No exact-multiple slab example yet (flagged).",
    tests=_TESTS,
)

ATT_HOOKED_PAD_SPACING_COUNT = PolicyRule(
    rule_id="ATT_HOOKED_PAD_SPACING_COUNT",
    name="AT&T hooked-pad mat count: full dimension / spacing, plus one",
    family=FAMILY_ATT_HOOKED_PAD,
    status="FAMILY_CONFIRMED",
    formula="floor(D / S) + 1",
    does="qty per mat = floor(full reinforcement dimension / spacing) + 1, including exact multiples (48\"@12 -> 5)",
    evidence=("2slab.at.and.t pad A 8'-6\" x 6'-6\" (7 / 9)",
              "2slab.at.and.t pad B 8'-6\" x 4'-0\" (5 exact multiple / 9)"),
    introduced="2026-09-24 (benchmark v0.2.0)",
    benchmark_ref="benchmark/rules/estimator_rules.json#ATT_HOOKED_PAD_SPACING_COUNT",
    provenance="Approved by Waldo 2026-09-24; 4/4 estimator rows. Separate convention from SOG even though the "
               "arithmetic matches. Does NOT cover the 1/S3 pad (extra-bar rule pending).",
    tests=_TESTS,
)

EQUIPMENT_DOUBLE_MAT_SPACING_COUNT = PolicyRule(
    rule_id="EQUIPMENT_DOUBLE_MAT_SPACING_COUNT",
    name="Equipment / switchboard double-mat pad count: cover-reduced span / spacing, rounded up",
    family=FAMILY_EQUIPMENT_DOUBLE_MAT,
    status="FAMILY_CONFIRMED",
    formula="ceil((D - 2*cover) / S)",
    does="qty per mat = ceil((full dimension - 2 x cover) / spacing)",
    evidence=("School Canyon swbd pg1, 2a-6a (12 rows)",
              "Saturn ES transformer pad 4'-4\" x 4'-0\" and AHU-3 12' x 30' (4 rows); 52\"@12 -> 4 rejects floor+1"),
    introduced="2026-09-24 (benchmark v0.2.0)",
    benchmark_ref="benchmark/rules/estimator_rules.json#EQUIPMENT_DOUBLE_MAT_SPACING_COUNT",
    provenance="Approved by Waldo 2026-09-24 with narrow scope; 16/16 rows over 2 projects. Not for generic "
               "slabs, slab on grade, AT&T pads, 1/S3, flat slabs or anything merely because it has two mats. "
               "No example yet where (D - 2c)/S is itself a whole number (flagged).",
    tests=_TESTS,
)

VISTA_MAT_BAR_WHOLE_INCH_UP = PolicyRule(
    rule_id="VISTA_MAT_BAR_WHOLE_INCH_UP",
    name="Vista slab/pad mat-bar fabrication length: round UP to the next whole inch",
    family="context: slab/pad MAT bars on the mat-bar path (any structure type)",
    status="CONFIRMED",
    formula="ceil(raw mat-bar length) unless already whole",
    does="final fabrication length of a slab/pad mat bar (the straight cut length; the main segment B of a "
         "hooked mat bar) is the exact raw length rounded UP to the next whole inch. Geometry, counts and "
         "spacing use the exact values; rounding is the last step. NOT applied to bend legs, hook legs, edge "
         "or corner bars and returns, standees, spreaders, stirrups/ties, cage bars, rack braces, headwalls, "
         "opening trim or any other fabricated dimension.",
    evidence=("SOG 20x31: 31'-1 1/2\" -> 31-2", "SOG 25x22: 25'-3 3/4\" -> 25-4, 22'-3 1/2\" -> 22-4",
              "Equipment floor (other pad): 24'-2 1/4\" -> 24-3",
              "counter-evidence kept out of scope: standee leg 1-2.5, spreader legs 0-8.5/0-5.5/0-4.5, "
              "stirrup leg 0-4.5, external shop drawings keep 1/2 and 1/4"),
    introduced="2026-09-23 as VISTA_WHOLE_INCH_UP (slab on grade); broadened 2026-09-24 to slab/pad mat bars",
    benchmark_ref="benchmark/rules/estimator_rules.json#CUT_LENGTH_ROUND_UP_INCH",
    provenance="Approved by Waldo 2026-09-24: 4/4 fractional mat-bar lengths across two structure types round up.",
    tests=("vistadetail/tests/test_estimator_policy.py", "vistadetail/tests/test_mat_bar_rounding.py"),
)
VISTA_WHOLE_INCH_UP = VISTA_MAT_BAR_WHOLE_INCH_UP     # former id (slab on grade only)


MAT_HOOK_LEG_FROM_EDGE_DEPTH = PolicyRule(
    rule_id="MAT_HOOK_LEG_FROM_EDGE_DEPTH",
    name="Hooked / turned-down mat bar leg from the concrete depth at the hooked end",
    family="context: mat bars turned down at a slab/pad edge (any structure family)",
    status="CONFIRMED",
    formula="leg = depth at hooked end - 6\"",
    does="out-to-out hook leg of a turned-down mat bar = total concrete depth where the mat turns down "
         "minus 6\" (3\" each face, even where the drawing shows other clears). Depth is drawing geometry; "
         "the leg is a Vista detailing rule. NOT for pedestal/cage verticals, headwalls, corner returns, "
         "edge bars or other bend types.",
    evidence=("School Canyon switchboard pads (6 sheets): 22\" -> 1-4",
              "Equipment floor: 4\" min + 12\" min = 16\" -> 0-10",
              "1/S3 pad: 4\" min + 1'-0\" = 16\" -> 0-10",
              "AT&T 2-slab: 1'-6\" -> 1-0",
              "GMZ LAPC: 4\" max + 6\" min = 10\" -> 0-4"),
    introduced="2026-09-24 (benchmark v0.2.1)",
    benchmark_ref="benchmark/rules/estimator_rules.json#MAT_HOOK_LEG_FROM_EDGE_DEPTH",
    provenance="Approved by Waldo 2026-09-24; 5/5 jobs. Drawn clears fit only 3/5, so the rule is depth - 6, "
               "not depth - top clear - bottom clear.",
    tests=("vistadetail/tests/test_mat_hooks.py",),
)

RULES = {r.rule_id: r for r in (SOG_SPACING_COUNT, ATT_HOOKED_PAD_SPACING_COUNT,
                                EQUIPMENT_DOUBLE_MAT_SPACING_COUNT, VISTA_MAT_BAR_WHOLE_INCH_UP,
                                MAT_HOOK_LEG_FROM_EDGE_DEPTH)}

MAT_HOOK_COVER_ALLOWANCE_IN = 6.0


def mat_hook_leg_from_edge_depth(depth_in: float) -> tuple[float | None, str]:
    """MAT_HOOK_LEG_FROM_EDGE_DEPTH. Returns (leg, note). No leg when the depth
    leaves nothing to bend (depth <= 6"): the row is flagged, never invented."""
    leg = float(depth_in) - MAT_HOOK_COVER_ALLOWANCE_IN
    if leg <= 0:
        return None, (f"depth at hooked edge {depth_in:g}\" leaves no hook leg (depth - 6\" = {leg:g}\"); "
                      f"check the edge depth")
    return leg, ""


# ── Drawing-supplied constraints (NOT estimator rules) ─────────────────────
def apply_explicit_minimum(qty: int, minimum) -> tuple[int, str]:
    """final = max(calculated, minimum) ONLY when the drawing/evidence supplies a
    minimum (e.g. '3 bars each way min'). No minimum -> unchanged. Never a design
    assumption about minimum reinforcement."""
    try:
        m = int(minimum or 0)
    except (TypeError, ValueError):
        m = 0
    if m <= 0 or qty >= m:
        return qty, ""
    return m, f"minimum {m} bars per drawing (calculated {qty})"

# The ONE place a family is mapped to its confirmed count rule.
COUNT_RULE_BY_FAMILY = {
    FAMILY_SOG: SOG_SPACING_COUNT,
    FAMILY_ATT_HOOKED_PAD: ATT_HOOKED_PAD_SPACING_COUNT,
    FAMILY_EQUIPMENT_DOUBLE_MAT: EQUIPMENT_DOUBLE_MAT_SPACING_COUNT,
}
# Mat-bar length rounding follows the bar ROLE (slab/pad mat bar), not the structure type.
MAT_BAR_LENGTH_RULE = VISTA_MAT_BAR_WHOLE_INCH_UP


# ── Count arithmetic ────────────────────────────────────────────────────────
def _is_whole(x: float) -> bool:
    return abs(x - round(x)) < 1e-9


@dataclass(frozen=True)
class CountResult:
    qty: int
    rule_id: str
    formula: str
    review_note: str = ""


def slab_on_grade_spacing_count(dim_in: float, spacing_in: float) -> CountResult:
    """SOG_SPACING_COUNT. At an exact multiple floor+1 is what the policy defines,
    but no verified slab-on-grade example has one yet, so the row is flagged."""
    qty = math.floor(dim_in / spacing_in) + 1
    note = ""
    if _is_whole(dim_in / spacing_in):
        note = (f"{dim_in:g}\"/{spacing_in:g}\" is an exact multiple: SOG_SPACING_COUNT gives "
                f"{qty} (floor+1); not yet verified against an estimator exact-multiple example")
    return CountResult(qty, SOG_SPACING_COUNT.rule_id, f"⌊{dim_in:.2f} ÷ {spacing_in:g}⌋ + 1 = {qty}", note)


def att_hooked_pad_spacing_count(dim_in: float, spacing_in: float) -> CountResult:
    """ATT_HOOKED_PAD_SPACING_COUNT. Exact multiples verified (48"@12 -> 5): no flag."""
    qty = math.floor(dim_in / spacing_in) + 1
    return CountResult(qty, ATT_HOOKED_PAD_SPACING_COUNT.rule_id,
                       f"⌊{dim_in:.2f} ÷ {spacing_in:g}⌋ + 1 = {qty}")


def equipment_double_mat_spacing_count(dim_in: float, spacing_in: float, cover_in: float) -> CountResult:
    """EQUIPMENT_DOUBLE_MAT_SPACING_COUNT: ceil((D - 2c)/S)."""
    span = dim_in - 2 * cover_in
    ratio = span / spacing_in
    qty = round(ratio) if _is_whole(ratio) else math.ceil(ratio)
    note = ""
    if _is_whole(ratio):
        note = (f"({dim_in:g}\" - 2x{cover_in:g}\")/{spacing_in:g}\" is a whole number: "
                f"EQUIPMENT_DOUBLE_MAT_SPACING_COUNT gives {qty}; no estimator example of this case yet")
    return CountResult(qty, EQUIPMENT_DOUBLE_MAT_SPACING_COUNT.rule_id,
                       f"⌈({dim_in:.2f} − 2×{cover_in:g}) ÷ {spacing_in:g}⌉ = {qty}", note)


def legacy_floor_count(dim_in: float, spacing_in: float) -> CountResult:
    """Pre-existing behaviour, kept for families without a confirmed rule."""
    qty = math.floor(dim_in / spacing_in)
    return CountResult(qty, "LEGACY_FLOOR", f"⌊{dim_in:.2f} ÷ {spacing_in:g}⌋ = {qty}")


def _confirmed_count(family: str, dim_in: float, spacing_in: float, cover_in: float) -> CountResult:
    rule = COUNT_RULE_BY_FAMILY[family]
    if rule is SOG_SPACING_COUNT:
        return slab_on_grade_spacing_count(dim_in, spacing_in)
    if rule is ATT_HOOKED_PAD_SPACING_COUNT:
        return att_hooked_pad_spacing_count(dim_in, spacing_in)
    return equipment_double_mat_spacing_count(dim_in, spacing_in, cover_in)


def mat_count(family, dim_in: float, spacing_in: float, cover_in: float) -> CountResult:
    """Bars per mat across `dim_in`. The single family -> count-rule dispatcher.

    Confirmed family -> its rule. Unclassified / pending -> legacy floor, plus a
    review note when any confirmed family rule would give a different count
    (i.e. when the missing classification materially changes the barlist).
    """
    fam = resolve_family(family)
    if fam in COUNT_RULE_BY_FAMILY:
        return _confirmed_count(fam, dim_in, spacing_in, cover_in)
    legacy = legacy_floor_count(dim_in, spacing_in)
    alts = {r.rule_id: _confirmed_count(f, dim_in, spacing_in, cover_in).qty
            for f, r in COUNT_RULE_BY_FAMILY.items()}
    if all(q == legacy.qty for q in alts.values()):
        return legacy
    why = ("structure type not set" if fam == FAMILY_UNCLASSIFIED
           else "no confirmed bar-count rule for this structure type")
    by_label = {}
    for f, r in COUNT_RULE_BY_FAMILY.items():
        by_label.setdefault(alts[r.rule_id], []).append(FAMILY_LABELS[f].lower())
    alt_txt = "; ".join(f"{' / '.join(v)}: {q}" for q, v in by_label.items())
    note = (f"{why}: {legacy.qty} bars per mat used ({dim_in:g}\" @ {spacing_in:g}\"). "
            f"Known structure types would give {alt_txt}. Check the bar count.")
    return CountResult(legacy.qty, legacy.rule_id, legacy.formula, note)


# ── Length ──────────────────────────────────────────────────────────────────
def vista_fabrication_length(length_in: float) -> float:
    """VISTA_MAT_BAR_WHOLE_INCH_UP arithmetic: round up to the next whole inch;
    whole values (within float noise) unchanged. Only mat_main_length calls it."""
    nearest = round(length_in)
    if abs(length_in - nearest) < 1e-6:
        return float(nearest)
    return float(math.ceil(length_in))


def mat_main_length(family, exact_in: float) -> tuple[float, str]:
    """Final fabrication length of a slab/pad MAT bar from its exact raw length.
    `family` is accepted for call-site compatibility; the rule follows the bar
    role, so every structure type on the mat-bar path gets it. Returns
    (fabrication length, provenance note) - the note keeps the raw value."""
    fab = vista_fabrication_length(exact_in)
    if fab != exact_in:
        from vistadetail.engine.schema import fmt_inches
        return fab, (f"raw {fmt_inches(exact_in)}; fabrication length rounded up to {fmt_inches(fab)} "
                     f"by Vista mat-bar policy")
    return fab, ""
