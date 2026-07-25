"""
Parametric Standard Plan Engine
================================
A general framework for computing rebar bar schedules from known structural
standard plans (CalTrans, APWA, local agency, etc.).

When the pipeline identifies a structure that matches a well-defined standard
plan, this engine can generate the full bar schedule parametrically — using
only the key dimensions as input — rather than relying solely on PDF extraction.

This is high-value when:
  • The original drawing is scanned at low resolution (schedule table is fuzzy)
  • The structure is a standard CalTrans or agency type with no deviations
  • The extracted barlist has low confidence or NeedsReview flags
  • We want to cross-check extracted bars against the expected schedule

Architecture
------------
  StandardPlanSolver  — Protocol / base class every solver must implement
  parametric_plans.py — Registry + match_standard_plan() entry point
  caltrans_headwall.py — CalTrans headwall solver (D89A and future variants)

Adding a new plan type
----------------------
  1. Create src/my_plan.py — implement StandardPlanSolver
  2. At module level call:  register_solver(MySolver())
  3. Import the module anywhere before solve is needed (usually via
     the "import all solvers" block at the bottom of this file).

Return format
-------------
Each bar row dict from solver.solve() must match barlist.csv column schema
(keys: BarMark, BarSize, Quantity, Location, Description, CutLengthFinal, etc.)
so the caller can splice parametric rows directly into the pipeline.

Usage
-----
    from src.parametric_plans import match_standard_plan

    result = match_standard_plan(
        structure_label="D89A Headwall",
        dimensions={"L_ft": 8, "D_in": 36, "H_in": 71},
    )
    if result:
        print(result.plan_code, result.confidence)
        for row in result.bar_rows:
            print(row)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class StandardPlanResult:
    """Outcome of a successful standard-plan match."""
    plan_code: str            # e.g. "CALTRANS_D89A"
    plan_description: str     # human-readable plan name
    confidence: float         # 0.0–1.0 — how sure we are this applies
    bar_rows: List[Dict[str, Any]] = field(default_factory=list)
    notes: str = ""           # any caveats / unresolved dimensions


# ---------------------------------------------------------------------------
# Solver protocol
# ---------------------------------------------------------------------------

class StandardPlanSolver:
    """
    Base class for parametric rebar schedule solvers.

    Subclass this for each standard plan type.  Override:
        plan_code        : str — unique identifier, e.g. "CALTRANS_D89A"
        plan_description : str — human label
        matches()        : assess whether this solver applies
        solve()          : compute bar rows
    """

    plan_code: str = ""
    plan_description: str = ""

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        """
        Return a confidence score 0.0–1.0 indicating how likely this solver
        applies to the given structure.

        Args:
            structure_label: The structure label / description from the drawing.
            dimensions: Key–value dict of dimensions already extracted or inferred.
                        Keys vary by plan type; each solver documents what it needs.

        Returns:
            0.0  — definitely does not apply
            0.5  — possible match, low confidence
            0.9+ — very likely to apply
        """
        raise NotImplementedError

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Compute the full parametric bar schedule for this structure.

        Args:
            dimensions: Same dict passed to matches(), augmented with any
                        additional known values (e.g. cover, fill height).

        Returns:
            List of bar row dicts (barlist.csv column schema).
        """
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} plan_code={self.plan_code!r}>"


# ---------------------------------------------------------------------------
# Global registry
# ---------------------------------------------------------------------------

_REGISTRY: List[StandardPlanSolver] = []


def register_solver(solver: StandardPlanSolver) -> None:
    """Register a solver so it participates in match_standard_plan()."""
    _REGISTRY.append(solver)
    logger.debug("parametric_plans: registered %s", solver)


def list_solvers() -> List[StandardPlanSolver]:
    """Return all registered solvers (read-only copy)."""
    _ensure_solvers_loaded()
    return list(_REGISTRY)


def best_label_match(structure_label: str, min_confidence: float = 0.35) -> Optional[Tuple[str, float]]:
    """
    Label-only matching: which plan (if any) does this label suggest, before
    any dimensions are known? Used by the dispatcher to decide whether a
    dedicated schema param-extraction call is worth making for a structure
    whose general Vision pass produced no parseable dims.

    The default threshold is 0.35 on purpose: VistaTemplateSolver.matches()
    scores a keyword hit with unresolvable dims as exactly 0.4 ("right
    structure type, but can't run the template safely") — which is precisely
    the situation this hint exists to detect. Solvers still gate the actual
    match/solve on real dims afterwards; this only decides whether one
    focused extraction call is worth making.

    Returns (plan_code, confidence) or None. Never solves — no dims exist yet.
    """
    _ensure_solvers_loaded()
    best: Optional[Tuple[str, float]] = None
    for solver in _REGISTRY:
        try:
            conf = solver.matches(structure_label, {})
        except Exception as exc:
            logger.warning("Solver %s raised during label-only matches(): %s", solver, exc)
            continue
        if conf >= min_confidence and (best is None or conf > best[1]):
            best = (solver.plan_code, conf)
    return best


# ---------------------------------------------------------------------------
# Primary entry point
# ---------------------------------------------------------------------------

def match_standard_plan(
    structure_label: str,
    dimensions: Dict[str, Any],
    min_confidence: float = 0.5,
) -> Optional[StandardPlanResult]:
    """
    Find the best-matching solver for a given structure and compute its
    parametric bar schedule.

    Args:
        structure_label: Label or description string from the drawing
                         (e.g. "D89A Headwall", "Type 1 Wingwall").
        dimensions:      Dict of known key dimensions.  Each solver documents
                         which keys it needs (e.g. {"L_ft": 8, "D_in": 36}).
        min_confidence:  Minimum confidence score to accept a match (default 0.5).

    Returns:
        StandardPlanResult if a solver matches above min_confidence, else None.

    Example:
        result = match_standard_plan(
            "D89A Headwall 8ft",
            {"L_ft": 8, "D_in": 36, "H_in": 71},
        )
        if result and result.confidence >= 0.8:
            barlist.extend(result.bar_rows)
    """
    _ensure_solvers_loaded()

    best_solver: Optional[StandardPlanSolver] = None
    best_conf = 0.0

    for solver in _REGISTRY:
        try:
            conf = solver.matches(structure_label, dimensions)
        except Exception as exc:
            logger.warning("Solver %s raised during matches(): %s", solver, exc)
            conf = 0.0

        if conf > best_conf:
            best_conf = conf
            best_solver = solver

    if best_solver is None or best_conf < min_confidence:
        return None

    try:
        bar_rows = best_solver.solve(dimensions)
    except Exception as exc:
        logger.error("Solver %s raised during solve(): %s", best_solver, exc)
        return None

    logger.info(
        "parametric_plans: matched %s (conf=%.2f) for %r → %d rows",
        best_solver.plan_code, best_conf, structure_label, len(bar_rows),
    )
    return StandardPlanResult(
        plan_code=best_solver.plan_code,
        plan_description=best_solver.plan_description,
        confidence=best_conf,
        bar_rows=bar_rows,
    )


def solve_by_code(
    plan_code: str,
    dimensions: Dict[str, Any],
) -> Optional[StandardPlanResult]:
    """
    Directly invoke a specific solver by its plan_code, bypassing label matching.

    Useful when the calling code already knows the plan type (e.g. from a
    drawing note "PER CALTRANS D89A") and just needs the bar schedule.
    """
    _ensure_solvers_loaded()

    for solver in _REGISTRY:
        if solver.plan_code == plan_code:
            try:
                bar_rows = solver.solve(dimensions)
            except Exception as exc:
                logger.error("Solver %s raised: %s", solver, exc)
                return None
            return StandardPlanResult(
                plan_code=solver.plan_code,
                plan_description=solver.plan_description,
                confidence=1.0,
                bar_rows=bar_rows,
            )
    logger.warning("parametric_plans: no solver found for plan_code=%r", plan_code)
    return None


# ---------------------------------------------------------------------------
# Keyword helpers shared across solvers
# ---------------------------------------------------------------------------

def label_contains_any(label: str, keywords: List[str]) -> bool:
    """Case-insensitive check whether label contains any of the keywords."""
    ll = label.lower()
    return any(kw.lower() in ll for kw in keywords)


def to_ft_in(total_in: float) -> str:
    """Convert total inches to 'F-I' string used in barlist (e.g. 90 → '7-6')."""
    total_in = round(total_in)
    ft = int(total_in) // 12
    inch = int(total_in) % 12
    return f"{ft}-{inch}"


# ---------------------------------------------------------------------------
# Lazy solver loading — import all solver modules once
# ---------------------------------------------------------------------------

_solvers_loaded = False


def _ensure_solvers_loaded() -> None:
    global _solvers_loaded
    if _solvers_loaded:
        return
    _solvers_loaded = True

    # Import each solver module; their module-level register_solver() calls
    # will populate _REGISTRY automatically.
    _try_import("src.caltrans_headwall")
    _try_import("src.caltrans_d89b_headwall")
    _try_import("src.caltrans_g2_inlet")
    _try_import("src.caltrans_cage")
    # RebarGenerator-backed solvers (vendored vistadetail.engine) — collar,
    # equipment pad, slab-on-grade, flat slab, seatwall, concrete header,
    # pipe encasement, wingwall. See src/vista_engine_adapter.py.
    _try_import("src.vista_engine_adapter")


def _try_import(module_name: str) -> None:
    try:
        import importlib
        importlib.import_module(module_name)
    except ImportError as exc:
        logger.debug("parametric_plans: could not import %s: %s", module_name, exc)
    except Exception as exc:
        logger.warning("parametric_plans: error loading %s: %s", module_name, exc)
