"""
G2 Drainage Inlet Parametric Solver
=====================================
Computes rebar quantities and cut lengths for G2 precast / cast-in-place
drainage inlet structures with 9-inch walls.

Three variants are supported, matching the three Excel calculator files:

  G2_INLET_STD      — Standard G2 inlet (bottom section, square-ish plan)
  G2_INLET_EXPANDED — Expanded G2 inlet (wider Y dimension; adds notched hoops)
  G2_INLET_TOP      — Top section of a taller G2 inlet structure

All formulas are transcribed directly from the Vista Steel Excel calculators:
  • "G2 inlet 9in walls.xlsx"
  • "expanded G2 inlet 9in walls.xlsx"
  • "G2 inlet Top 9in walls.xlsx"

REQUIRED DIMENSIONS
-------------------
  Y_ft, Y_in   — interior Y dimension (ft + in)  e.g. 3, 6 → 3'-6"
  X_ft, X_in   — interior X dimension (ft + in)  e.g. 4, 2 → 4'-2"
  T_in         — wall thickness in inches (default 9)
  VH_ft, VH_in — vertical height (ft + in); for Top variant provide the
                 section height for horizontal spacing; vert length is
                 computed from a shorter sub-height (vert_in parameter).
  num_structures — multiplier for multiple identical structures (default 1)

OPTIONAL (Top variant only)
  vert_in      — raw vertical bar length in inches before offset (default 20)

USAGE
-----
  from src.caltrans_g2_inlet import solve_g2_inlet
  rows = solve_g2_inlet(Y_ft=3, Y_in=6, X_ft=4, X_in=2, VH_ft=5, VH_in=0)

  # Via engine (any registered plan):
  from src.parametric_plans import match_standard_plan
  result = match_standard_plan("G2 Inlet", {"Y_ft": 3, "Y_in": 6, ...})
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_ft_in(total_in: float) -> str:
    """Convert total inches to 'F-I' string (e.g. 90 → '7-6')."""
    total_in = round(total_in)
    ft = int(total_in) // 12
    inch = int(total_in) % 12
    return f"{ft}-{inch}"


def _ru(value: float) -> int:
    """Excel ROUNDUP to 0 decimal places — always ceiling."""
    return math.ceil(value)


# ---------------------------------------------------------------------------
# Main solver
# ---------------------------------------------------------------------------

def solve_g2_inlet(
    Y_ft: int,
    Y_in: int,
    X_ft: int,
    X_in: int,
    VH_ft: int,
    VH_in: int = 0,
    T_in: int = 9,
    variant: str = "standard",
    num_structures: int = 1,
    vert_in: int = 20,
) -> List[Dict[str, Any]]:
    """
    Return a parametric barlist for a G2 drainage inlet.

    Args:
        Y_ft, Y_in      Interior Y dimension (feet + inches).
        X_ft, X_in      Interior X dimension (feet + inches).
        VH_ft, VH_in    Vertical wall height (feet + inches).
        T_in            Wall thickness in inches (default 9).
        variant         One of "standard", "expanded", or "top".
        num_structures  Number of identical structures to price.
        vert_in         Top-variant only: raw vert bar height in inches
                        before the +10 engineering offset (default 20 in).

    Returns:
        List of bar-row dicts matching barlist.csv column schema.
        All quantities are exact Excel ROUNDUP equivalents.
        ``source`` is "g2_inlet_parametric"; ``confidence`` is 1.0.
    """
    # ------------------------------------------------------------------
    # Base dimensions (all in inches)
    # ------------------------------------------------------------------
    Y = Y_ft * 12 + Y_in          # interior Y span, in
    X = X_ft * 12 + X_in          # interior X span, in
    T = T_in                       # wall thickness, in
    n = num_structures

    # Design height H (raw, from drawing) vs engineering bar length VH (H + 4" offset).
    # Validated against 10 ds400 G2 barlist examples:
    #   - H is used for horizontal bar COUNT formulas
    #   - VH = H + 4 is used as the bar CUT LENGTH dimension
    H = VH_ft * 12 + VH_in            # design height in inches (from drawing)
    if variant == "top":
        VH_vert = vert_in + 10         # vertical bar cut length for top section
        VH_ra   = vert_in - 2          # vert leg of right-angle bar in top section
    else:
        VH_vert = H + 4                # standard +4" engineering offset for bar length
        VH_ra   = None                 # unused for standard/expanded

    # Output dimensions (Excel "Output Dim." rows)
    CLEAR_HORZ = 6    # cover/clearance for most bars (inches)
    CLEAR_AB   = 4.5  # cover for A & B bars (inches)

    Y_horz   = Y + 2 * T - CLEAR_HORZ   # horizontal Y bar length
    X_horz   = X + 2 * T - CLEAR_HORZ   # horizontal X bar length
    Y_bot    = Y + 2 * T - CLEAR_HORZ   # bottom mat Y bar length (same formula)
    X_bot    = X + 2 * T - CLEAR_HORZ   # bottom mat X bar length
    hoop_gut = X + T - 29               # inside clear span of regular hoops

    # ------------------------------------------------------------------
    # Row builder helper
    # ------------------------------------------------------------------
    def row(
        qty: int,
        size: str,
        description: str,
        location: str,
        spacing: str = "",
        dim_a: Optional[str] = None,
        dim_b: Optional[str] = None,
        shape_type: Optional[str] = None,
        **extra: Any,
    ) -> Dict[str, Any]:
        r: Dict[str, Any] = {
            "quantity": qty,
            "bar_size": size,
            # bar_type MUST be "fixed_qty": these are table-driven counts.
            # Without it rebar_calculator defaults to "grid" and recomputes
            # quantity from spacing × structure dims (same bug class as the
            # D89A headwall fix on 2026-06-10).
            "bar_type": "fixed_qty",
            "bar_marks": [],
            "location": location,
            "description": description,
            "source": "g2_inlet_parametric",
            "confidence": 1.0,
        }
        if spacing:
            r["spacing"] = spacing
        if dim_b is not None:
            r["dim_b"] = dim_b
        if dim_a is not None:
            r["dim_a"] = dim_a
        if shape_type is not None:
            r["shape_type"] = shape_type
        r.update(extra)
        return r

    bars: List[Dict[str, Any]] = []

    # ==================================================================
    # EXPANDED VARIANT — completely different bar schedule
    # Validated against 12 reference barlists (X=36", Y=54", T=11"/12")
    # Key differences from standard:
    #   • Wall verts / grate verts: #6 @4.5oc  (not #5 @5oc)
    #   • Horizontals: #6 @4oc, count = 2*floor(H/4)+4 per direction
    #   • Outside corner bars split into L1 and L2 directions
    #   • Hoops split into L1 (regular) and L2 (notched/split) types
    # ==================================================================
    if variant == "expanded":
        # --- Bottom mat (#5 @5oc) ---
        bars.append(row(
            qty=_ru(X_horz / 5) * n, size="#5",
            description="Bottom Mat X-direction", location="bottom mat",
            spacing="@5oc", dim_b=_to_ft_in(X_bot),
        ))
        bars.append(row(
            qty=_ru(Y_horz / 5) * n, size="#5",
            description="Bottom Mat Y-direction", location="bottom mat",
            spacing="@5oc", dim_b=_to_ft_in(Y_bot),
        ))

        # --- Wall verticals — #6 @4.5oc (H-independent) ---
        # main_verts = ROUNDUP((2*X_horz + Y_horz) / 4.5); for X=36",Y=54",T=11": 39 ✓
        qty_main_verts  = _ru((2 * X_horz + Y_horz) / 4.5) * n
        # grate_verts = ROUNDUP(Y_horz / 4.5); for Y=54",T=11": 16 ✓
        qty_grate_verts = _ru(Y_horz / 4.5) * n
        bars.append(row(
            qty=qty_main_verts, size="#6",
            description="Wall Verticals", location="wall vertical",
            spacing="@4.5oc", dim_b=_to_ft_in(VH_vert),
        ))
        bars.append(row(
            qty=qty_grate_verts, size="#6",
            description="Wall Verticals — grate side", location="wall vertical grate",
            spacing="@4.5oc", dim_b=_to_ft_in(VH_vert),
        ))

        # --- Outside corner L-bars — two directions (#5) ---
        deck_leg = X + T - 29           # short horizontal leg
        vert_leg = deck_leg * 1.5
        # L1: along Y span — ROUNDUP(Y_horz/6); for Y=54",T=11": 12 ✓
        qty_l1 = _ru(Y_horz / 6) * n
        bars.append(row(
            qty=qty_l1, size="#5",
            description="L1 bars — outside corner (field-bent, leave tail up)",
            location="outside corner L1",
            spacing="@6oc", shape_type="l_bar",
            dim_a=_to_ft_in(deck_leg), dim_b=_to_ft_in(vert_leg),
        ))
        # L2: along X span, 2 rows — 2*ROUNDUP(X_horz/6); for X=36",T=11": 18 ✓
        qty_l2 = 2 * _ru(X_horz / 6) * n
        bars.append(row(
            qty=qty_l2, size="#5",
            description="L2 bars — outside corner (field-bent, leave tail up)",
            location="outside corner L2",
            spacing="@6oc", shape_type="l_bar",
            dim_a=_to_ft_in(deck_leg), dim_b=_to_ft_in(vert_leg),
        ))

        # --- Hoops (#5 @5oc) ---
        # L1 regular hoops along Y span: ROUNDUP(Y_horz/5); for Y=54",T=11": 14 ✓
        qty_hoops_l1 = _ru(Y_horz / 5) * n
        bars.append(row(
            qty=qty_hoops_l1, size="#5",
            description="L1 Hoops (regular)", location="hoop L1",
            spacing="@5oc", shape_type="rectangular_hoop",
            dim_a=_to_ft_in(hoop_gut),
        ))
        # L2 notched hoops along X span, 2 rows: 2*ROUNDUP(X_horz/5); for X=36",T=11": 22 ✓
        qty_hoops_l2 = 2 * _ru(X_horz / 5) * n
        # L2 notched hoop inner span = half-Y interior dim (= Y/2)
        notched_gut = Y / 2
        notched_dim = Y / 2 + 2 * T - CLEAR_AB
        bars.append(row(
            qty=qty_hoops_l2, size="#5",
            description="L2 Hoops (notched/split)", location="hoop L2",
            spacing="@5oc", shape_type="rectangular_hoop",
            dim_a=_to_ft_in(notched_gut),
        ))

        # --- A & B bars (tie bars through hoops) ---
        AB_dim_l1 = X + 2 * T - CLEAR_AB   # bar length through L1 hoops
        # L1 A bars: ROUNDUP(hoop_gut/5); for X=36",T=11": hoop_gut=18, ROUNDUP(18/5)=4 ✓
        bars.append(row(
            qty=_ru(hoop_gut / 5) * n, size="#5",
            description="A bars — L1 hoops", location="wall",
            spacing="@5oc", dim_b=_to_ft_in(AB_dim_l1),
        ))
        # L1 B bars: ROUNDUP(hoop_gut/6); ROUNDUP(18/6)=3 ✓
        bars.append(row(
            qty=_ru(hoop_gut / 6) * n, size="#4",
            description="B bars — L1 hoops", location="wall",
            spacing="@6oc", dim_b=_to_ft_in(AB_dim_l1),
        ))
        # L2 A bars: ROUNDUP(Y/2/5); ROUNDUP(27/5)=6 ✓
        bars.append(row(
            qty=_ru(notched_gut / 5) * n, size="#5",
            description="A bars — L2 hoops", location="wall",
            spacing="@5oc", dim_b=_to_ft_in(notched_dim),
        ))
        # L2 B bars: ROUNDUP(Y/2/5)=6 ✓ (same @5oc spacing as A for this span)
        bars.append(row(
            qty=_ru(notched_gut / 5) * n, size="#4",
            description="B bars — L2 hoops", location="wall",
            spacing="@5oc", dim_b=_to_ft_in(notched_dim),
        ))

        # --- Horizontal bars — #6 @4oc ---
        # Formula: 2*floor(H/4)+4 per direction
        # Validated: H=48→28, H=60→34, H=72→40, H=84→46, H=96→52,
        #            H=108→58, H=120→64, H=132→70, H=144→76, H=156→82 ✓
        qty_horz = (2 * math.floor(H / 4) + 4) * n
        bars.append(row(
            qty=qty_horz, size="#6",
            description="Wall Horizontal Y-direction", location="wall horizontal",
            spacing="@4oc", dim_b=_to_ft_in(Y_horz),
        ))
        bars.append(row(
            qty=qty_horz, size="#6",
            description="Wall Horizontal X-direction", location="wall horizontal",
            spacing="@4oc", dim_b=_to_ft_in(X_horz),
        ))

        return bars

    # ==================================================================
    # STANDARD and TOP variants
    # ==================================================================

    # 1. Bottom Mat  (standard only — top has no slab)
    if variant != "top":
        # Y-direction bars (counted along X span, divide X_bot by spacing 5")
        bars.append(row(
            qty=_ru(X_bot / 5 * n), size="#5",
            description="Bottom Mat Y-direction", location="bottom mat",
            spacing="@5oc", dim_b=_to_ft_in(Y_bot),
        ))
        # X-direction bars (counted along Y span)
        bars.append(row(
            qty=_ru(Y_bot / 5 * n), size="#5",
            description="Bottom Mat X-direction", location="bottom mat",
            spacing="@5oc", dim_b=_to_ft_in(X_bot),
        ))

    # 2. Horizontal bars
    # Top 2 ft zone: fixed 12 bars per face regardless of dimensions
    bars.append(row(
        qty=12, size="#6",
        description="Wall Horizontal Y — top 2ft zone", location="wall horizontal top",
        spacing="@4oc", dim_b=_to_ft_in(Y_horz),
    ))
    bars.append(row(
        qty=12, size="#6",
        description="Wall Horizontal X — top 2ft zone", location="wall horizontal top",
        spacing="@4oc", dim_b=_to_ft_in(X_horz),
    ))
    # Below 2 ft zone: 2 walls per direction × ROUNDUP(below-zone / 5") + 4 end bars.
    # Confirmed: H=60→20, H=72→24, H=84→28, H=96→34. ✓
    qty_below = (2 * _ru((H - 24) / 5) + 4) * n
    bars.append(row(
        qty=qty_below, size="#5",
        description="Wall Horizontal Y — below 2ft zone", location="wall horizontal",
        spacing="@5oc", dim_b=_to_ft_in(Y_horz),
    ))
    bars.append(row(
        qty=qty_below, size="#5",
        description="Wall Horizontal X — below 2ft zone", location="wall horizontal",
        spacing="@5oc", dim_b=_to_ft_in(X_horz),
    ))

    # 3. Vertical bars — standard/top formula
    qty_verts       = _ru((X_horz * 2 - 48 + Y_horz + 6) / 5)
    qty_verts_grate = _ru((Y_horz + 52) / 5)
    bars.append(row(
        qty=qty_verts, size="#5",
        description="Wall Verticals", location="wall vertical",
        spacing="@5oc", dim_b=_to_ft_in(VH_vert),
    ))
    bars.append(row(
        qty=qty_verts_grate, size="#5",
        description="Wall Verticals — grate side", location="wall vertical grate",
        spacing="@5oc", dim_b=_to_ft_in(VH_vert),
    ))

    # 4. A & B bars
    AB_dim_reg = X + 2 * T - CLEAR_AB
    bars.append(row(
        qty=_ru(hoop_gut / 5), size="#5",
        description="A bars", location="wall",
        spacing="@5oc", dim_b=_to_ft_in(AB_dim_reg),
    ))
    bars.append(row(
        qty=_ru(hoop_gut / 6), size="#4",
        description="B bars", location="wall",
        spacing="@6oc", dim_b=_to_ft_in(AB_dim_reg),
    ))

    # 5. Outside Right Angle bars (L1 bars)
    deck_leg = X + T - 29
    if variant == "top":
        vert_leg = VH_ra
        qty_l1   = _ru((Y + 2 * T + 7) / 6 * n)
    else:
        vert_leg = deck_leg * 1.5
        # Placed @5oc along Y_horz — confirmed: always 10 for Y=36" (Y_horz=48") ✓
        qty_l1   = _ru(Y_horz / 5) * n

    bars.append(row(
        qty=qty_l1, size="#5",
        description="L1 bars (field-bent right angle, leave 3-4 tail up)",
        location="outside corner",
        spacing="@5oc", shape_type="l_bar",
        dim_a=_to_ft_in(deck_leg), dim_b=_to_ft_in(vert_leg),
    ))

    # 6. Hoops — placed @5oc along Y_horz, confirmed: always 10 for Y=36" ✓
    bars.append(row(
        qty=_ru(Y_horz / 5) * n, size="#5",
        description="Hoops", location="hoop",
        spacing="@5oc", shape_type="rectangular_hoop",
        dim_a=_to_ft_in(hoop_gut),
    ))

    return bars


# ---------------------------------------------------------------------------
# StandardPlanSolver implementation
# ---------------------------------------------------------------------------

class G2InletSolver:
    """
    G2 Drainage Inlet — 9-inch wall variant.

    Required dimensions dict keys:
        Y_ft, Y_in   — interior Y dimension
        X_ft, X_in   — interior X dimension
        VH_ft        — vertical height feet
        VH_in        — vertical height inches (default 0)

    Optional:
        T_in            — wall thickness (default 9)
        variant         — "standard" | "expanded" | "top" (default "standard")
        num_structures  — count (default 1)
        vert_in         — top-variant vert sub-height (default 20)
    """

    plan_code = "G2_INLET"
    plan_description = "G2 Drainage Inlet — 9-inch walls"

    _LABEL_KEYWORDS = ["g2 inlet", "g2inlet", "type g2", "g-2 inlet"]

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        try:
            from src.parametric_plans import label_contains_any
            has_label = label_contains_any(structure_label, self._LABEL_KEYWORDS)
        except ImportError:
            has_label = any(kw in structure_label.lower() for kw in self._LABEL_KEYWORDS)

        has_dims = all(k in dimensions for k in ("Y_ft", "X_ft", "VH_ft"))

        if has_label and has_dims:
            return 0.95
        if has_label:
            return 0.40
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        return solve_g2_inlet(
            Y_ft=int(dimensions["Y_ft"]),
            Y_in=int(dimensions.get("Y_in", 0)),
            X_ft=int(dimensions["X_ft"]),
            X_in=int(dimensions.get("X_in", 0)),
            VH_ft=int(dimensions["VH_ft"]),
            VH_in=int(dimensions.get("VH_in", 0)),
            T_in=int(dimensions.get("T_in", 9)),
            variant=str(dimensions.get("variant", "standard")),
            num_structures=int(dimensions.get("num_structures", 1)),
            vert_in=int(dimensions.get("vert_in", 20)),
        )


# Self-register when this module is imported
def _register() -> None:
    try:
        from src.parametric_plans import register_solver
        register_solver(G2InletSolver())
    except ImportError:
        pass


_register()


# ---------------------------------------------------------------------------
# Self-test — run with: python -m src.caltrans_g2_inlet
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    CASES = [
        {
            "label": "Standard G2 — 3'-6\" × 4'-2\", VH=5ft, T=9in",
            "kwargs": dict(Y_ft=3, Y_in=6, X_ft=4, X_in=2, VH_ft=5, VH_in=0),
            "variant": "standard",
        },
        {
            "label": "Expanded G2 — 5'-6\" × 4'-2\", VH=5ft, T=9in",
            "kwargs": dict(Y_ft=5, Y_in=6, X_ft=4, X_in=2, VH_ft=5, VH_in=0),
            "variant": "expanded",
        },
        {
            "label": "Top G2 — 3'-6\" × 4'-2\", VH=7ft, vert_in=20in",
            "kwargs": dict(Y_ft=3, Y_in=6, X_ft=4, X_in=2, VH_ft=7, VH_in=0, vert_in=20),
            "variant": "top",
        },
    ]

    for case in CASES:
        print(f"\n{'='*65}")
        print(f"  {case['label']}")
        print(f"{'='*65}")
        rows = solve_g2_inlet(**case["kwargs"], variant=case["variant"])
        print(f"  {'QTY':>4}  {'SIZE':<4}  {'SPACING':<7}  {'DIM-A':>6}  {'DIM-B':>6}  DESCRIPTION")
        print(f"  {'-'*4}  {'-'*4}  {'-'*7}  {'-'*6}  {'-'*6}  {'-'*35}")
        for r in rows:
            qty   = r["quantity"]
            size  = r["bar_size"]
            spc   = r.get("spacing", "")
            da    = r.get("dim_a", "—")
            db    = r.get("dim_b", "—")
            desc  = r["description"]
            print(f"  {qty:>4}  {size:<4}  {spc:<7}  {da:>6}  {db:>6}  {desc}")
