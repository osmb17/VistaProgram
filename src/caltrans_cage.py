"""
Drilled Shaft Cage Parametric Solver
=====================================
Computes bar counts and cut lengths for drilled pier / caisson reinforcement
cages — the circular rebar assembly lowered into a drilled hole.

This solver is triggered when Vision identifies a cage / drilled shaft detail
and extracts the five key dimensions.  It produces the same bar rows that the
RebarGenerator "Drilled Shaft Cage" template produces, so estimators get a
deterministic, auditable barlist instead of relying on low-DPI Vision reads.

Bar types generated
-------------------
  V1  Longitudinal (vertical) bars — full cage depth + 6" bottom embed
  H1  Standard hoops at uniform spacing over full depth
  H2  Confinement hoops at top of cage (seismic, optional, 3" o.c. × 6" zone)

Formulas (from cage_rules.py gold-verified logic)
--------------------------------------------------
  V1 length   = cage_depth_in + 6"   (embed per ACI / common practice)
  H1 OD       = hole_diameter_in − 2 × 3"  (cover per ACI 318-19 §20.6.1.3.1)
  H1 circ     = π × OD
  H1 length   = circ + 36"  (standard 3' lap)
  H1 qty      = floor(cage_depth_in / ring_spacing_in) + 1
  H2 qty      = floor(6" / 3") + 1 = 3  (fixed seismic zone constants)

Constants (source notes in cage_rules.py)
-----------------------------------------
  EMBED_IN  = 6.0"   ACI / common practice, cage bottom embedment
  COVER_IN  = 3.0"   ACI 318-19 Table 20.6.1.3.1, cast against earth
  LAP_FT    = 3.0'   ACI 318-19 §25.7.3, verify against bar size / f'c
  RING_BAR  = #4     typical hoop bar, verify for larger shafts / seismic
  CONF_SPC  = 3.0"   seismic confinement hoop spacing (Caltrans SDC §8.6)
  CONF_DEP  = 6.0"   confinement zone depth — PLACEHOLDER, verify with PE

Required dimensions dict keys
------------------------------
  cage_depth_ft     (float) — cage height in feet
  hole_diameter_ft  (float) — drilled hole diameter in feet
  vert_count        (int)   — number of longitudinal bars
  vert_bar_size     (str)   — e.g. "#5", "#6"

Optional keys
-------------
  ring_spacing_in      (float) — hoop spacing in inches (default 12")
  has_confinement_zone (bool)  — generate H2 confinement hoops (default False)

Usage
-----
    # Direct call
    from src.caltrans_cage import solve_cage
    rows = solve_cage(cage_depth_ft=12, hole_diameter_ft=3, vert_count=21,
                      vert_bar_size="#5", ring_spacing_in=3)

    # Via engine (preferred)
    from src.parametric_plans import match_standard_plan
    result = match_standard_plan(
        "Drilled Pier Cage",
        {"cage_depth_ft": 12, "hole_diameter_ft": 3,
         "vert_count": 21, "vert_bar_size": "#5", "ring_spacing_in": 3},
    )
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Hardcoded constants (mirror cage_rules.py)
# ---------------------------------------------------------------------------
_EMBED_IN  = 6.0    # cage bottom embedment, ACI / common practice
_COVER_IN  = 3.0    # ACI 318-19 Table 20.6.1.3.1 (cast against earth)
_LAP_FT    = 3.0    # hoop lap splice length in feet → 36"
_RING_BAR  = "#4"   # standard hoop bar size
_CONF_SPC  = 3.0    # confinement hoop spacing (inches)
_CONF_DEP  = 6.0    # confinement zone depth (inches)

_PI = math.pi


# ---------------------------------------------------------------------------
# Helper: human-readable feet-inches string  e.g. 90 → "7-6"
# ---------------------------------------------------------------------------
def _ft_in(total_in: float) -> str:
    total_in = round(total_in)
    ft   = int(total_in) // 12
    inch = int(total_in) % 12
    return f"{ft}-{inch}"


# ---------------------------------------------------------------------------
# Core solver
# ---------------------------------------------------------------------------

def solve_cage(
    cage_depth_ft: float,
    hole_diameter_ft: float,
    vert_count: int,
    vert_bar_size: str = "#5",
    ring_spacing_in: float = 12.0,
    has_confinement_zone: bool = False,
) -> List[Dict[str, Any]]:
    """
    Return a barlist for a drilled shaft cage.

    Args:
        cage_depth_ft:        Total cage height in feet.
        hole_diameter_ft:     Drilled hole diameter in feet.
        vert_count:           Number of longitudinal bars.
        vert_bar_size:        Bar size string for longitudinal bars (e.g. "#5").
        ring_spacing_in:      Hoop spacing in inches (default 12").
        has_confinement_zone: If True, add H2 seismic confinement hoops at top.

    Returns:
        List of bar-row dicts matching barlist.csv column schema.
    """
    depth_in  = cage_depth_ft    * 12.0
    hole_in   = hole_diameter_ft * 12.0
    ring_spc  = float(ring_spacing_in)

    # --- V1: longitudinal bars ---
    v1_len  = depth_in + _EMBED_IN
    v1_qty  = int(vert_count)

    # --- H1: standard hoops ---
    h1_OD   = hole_in - 2.0 * _COVER_IN
    h1_circ = _PI * h1_OD
    h1_len  = h1_circ + _LAP_FT * 12.0
    h1_qty  = math.floor(depth_in / ring_spc) + 1

    # --- H2: confinement hoops (seismic, optional) ---
    h2_len  = h1_len   # same ring size
    h2_qty  = math.floor(_CONF_DEP / _CONF_SPC) + 1   # = 3

    def row(
        qty: int,
        size: str,
        mark: str,
        location: str,
        description: str,
        dim_b: Optional[str] = None,
        hoop_od_in: Optional[float] = None,
        lap_length_in: Optional[float] = None,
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
            "bar_marks": [mark] if mark else [],
            "location": location,
            "description": description,
            "source": "caltrans_cage",
            "confidence": 1.0,
        }
        if dim_b is not None:
            r["dim_b"] = dim_b
        if hoop_od_in is not None:
            r["hoop_od_in"] = hoop_od_in
        if lap_length_in is not None:
            r["lap_length_in"] = lap_length_in
        r.update(extra)
        return r

    rows: List[Dict[str, Any]] = [
        # V1 — longitudinal bars
        row(
            v1_qty, vert_bar_size, "V1",
            "cage vertical",
            f"Longitudinal bars, {int(_EMBED_IN)}\" bot. embed",
            dim_b=_ft_in(v1_len),
        ),
        # H1 — standard hoops
        row(
            h1_qty, _RING_BAR, "H1",
            "cage hoop",
            f"Std hoops @{int(ring_spc)}\" o.c., OD={_ft_in(h1_OD)}, lap=3'-0\"",
            hoop_od_in=h1_OD,
            lap_length_in=_LAP_FT * 12.0,
        ),
    ]

    if has_confinement_zone:
        rows.append(row(
            h2_qty, _RING_BAR, "H2",
            "cage hoop — confinement",
            f"Seismic confinement hoops @{int(_CONF_SPC)}\" o.c., top {int(_CONF_DEP)}\"",
            hoop_od_in=h1_OD,
            lap_length_in=_LAP_FT * 12.0,
        ))

    return rows


# ---------------------------------------------------------------------------
# StandardPlanSolver implementation
# ---------------------------------------------------------------------------

class DrilledShaftCageSolver:
    """
    Parametric solver for drilled pier / caisson reinforcement cages.

    Matched when the structure label contains cage / drilled pier keywords
    AND the dimensions dict provides the five required cage parameters.

    Required dimensions keys:
        cage_depth_ft     (float) — cage depth in feet
        hole_diameter_ft  (float) — hole diameter in feet
        vert_count        (int)   — longitudinal bar count
        vert_bar_size     (str)   — e.g. "#5"

    Optional:
        ring_spacing_in      (float, default 12) — hoop spacing (inches)
        has_confinement_zone (bool,  default False)
    """

    plan_code = "CAGE_DRILLED_PIER"
    plan_description = "Drilled Shaft Cage — Drilled Pier / Caisson Reinforcement"

    _LABEL_KEYWORDS = [
        "cage", "drilled pier", "drilled shaft", "caisson", "drilled pile",
        "shaft cage", "pier cage", "caisson cage",
    ]

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        """Score 0.0–1.0 for how well this solver fits the detected structure."""
        label_lower = structure_label.lower()
        has_label = any(kw in label_lower for kw in self._LABEL_KEYWORDS)

        has_dims = (
            "cage_depth_ft"    in dimensions
            and "hole_diameter_ft" in dimensions
            and "vert_count"       in dimensions
        )

        if has_label and has_dims:
            return 0.93
        if has_label:
            return 0.40   # label match but missing key dims
        if has_dims:
            return 0.30   # dims look right but label is ambiguous
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        return solve_cage(
            cage_depth_ft        = float(dimensions["cage_depth_ft"]),
            hole_diameter_ft     = float(dimensions["hole_diameter_ft"]),
            vert_count           = int(dimensions["vert_count"]),
            vert_bar_size        = str(dimensions.get("vert_bar_size", "#5")),
            ring_spacing_in      = float(dimensions.get("ring_spacing_in", 12.0)),
            has_confinement_zone = bool(dimensions.get("has_confinement_zone", False)),
        )


# Self-register when this module is imported
def _register() -> None:
    try:
        from src.parametric_plans import register_solver
        register_solver(DrilledShaftCageSolver())
    except ImportError:
        pass  # parametric_plans not available (e.g. standalone test)

_register()


# ---------------------------------------------------------------------------
# Quick self-test — python -m src.caltrans_cage
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Pacific Tide cage drawing values: 21 × #5 vert, #4 @ 3" spirals, 12'-0" depth, 3'-0" hole
    test_cases = [
        dict(cage_depth_ft=12, hole_diameter_ft=3.0, vert_count=21,
             vert_bar_size="#5", ring_spacing_in=3, label="Pacific Tide cage (21×#5, 3\" spirals, 12ft)"),
        dict(cage_depth_ft=20, hole_diameter_ft=4.0, vert_count=16,
             vert_bar_size="#6", ring_spacing_in=6, has_confinement_zone=True,
             label="Seismic cage (16×#6, 6\" hoops, confinement)"),
    ]

    for tc in test_cases:
        label = tc.pop("label")
        print(f"\n{'='*65}")
        print(f"  {label}")
        print(f"{'='*65}")
        rows = solve_cage(**tc)
        for r in rows:
            qty  = r["quantity"]
            size = r["bar_size"]
            mark = ",".join(r.get("bar_marks") or []) or "—"
            desc = r["description"]
            dimb = r.get("dim_b", "")
            od   = r.get("hoop_od_in", "")
            lap  = r.get("lap_length_in", "")
            lap_str = ('lap=' + str(lap) + '"') if lap else ''
            print(f"  {qty:>3}  {size:<3}  {mark:<3}  {desc:<55} "
                  f"{'B='+dimb if dimb else '':>8}  "
                  f"{'OD='+str(round(od,1)) if od else '':>10}  "
                  f"{lap_str}")
