"""
Drilled-pier cage solver registration (CAGE_DRILLED_PIER).

Cages route to the validated Classic Circular Cage engine through
``src.cage_engine`` — the single source of truth. The old in-module solver
(verts = depth + 6", hard-coded #4 hoops at floor(depth/spacing)+1, fixed 3"
cover) diverged from the validated Classic engine and was removed on
2026-10-08 (Cage Phase 1). This module keeps its import path because
``parametric_plans._ensure_solvers_loaded`` and existing callers import it.

    from src.caltrans_cage import solve_cage
    rows = solve_cage(cage_depth_ft=10, hole_diameter_ft=2.5, vert_count=18,
                      vert_bar_size="#4", ring_bar_size="#4", ring_spacing_in=3,
                      transverse_type="Spiral")

Each returned callout carries the lossless Classic BarRow payload under
``classic_engine_row`` (see src/cage_engine.py).
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.cage_engine import CircularCageSolver, solve_circular_cage

__all__ = ["solve_cage", "CircularCageSolver"]


def solve_cage(**dims: Any) -> List[Dict[str, Any]]:
    """Cage facts (template field names) → Classic engine callouts."""
    return solve_circular_cage(dims)


def _register() -> None:
    try:
        from src.parametric_plans import register_solver
        register_solver(CircularCageSolver())
        from src.rect_cage_engine import RectangularCageSolver
        register_solver(RectangularCageSolver())
    except ImportError:
        pass  # parametric_plans not available (e.g. standalone test)


_register()
