"""
Param → Solver Bridge
=====================
Joins the archetype parameter schemas (src/param_extract.py /
src/archetype_schemas.py) to the parametric standard-plan solvers
(src/parametric_plans.py, src/vista_engine_adapter.py).

Why this exists
---------------
The dispatcher's label matching can identify WHICH standard plan governs a
structure even when the general Vision pass captured no usable dimensions —
and today that case dead-ends ("no parseable dims — skipping"). The dedicated
schema extraction (`param_extract.extract_parameters`) was built exactly for
that gap: one focused call that reads the ~12 typed parameters for a known
archetype, with deterministic validation and cross-view conflict detection.

This module is the deterministic glue between the two:

    plan code  ->  which archetype schema to extract
    validated params instance  ->  flat numeric dims the solver understands

Conservative by design:
  * No LLM calls happen here — callers inject the extraction.
  * A param that fails to normalize is OMITTED, never guessed; the solver
    then reports which required inputs are missing instead of running on
    invented values.
  * Unmapped plan codes return None/{} so the dispatcher's existing skip
    path stays in charge.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

from .param_extract import normalize_dim

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# plan_code -> (archetype, {solver_dim_key: (param_name, unit)})
#
# `unit` is the unit the SOLVER key expects ("ft" or "in"); normalize_dim
# always returns inches, so "ft" keys divide by 12. Param names refer to the
# archetype schema's properties (verbatim dimension strings).
#
# Only plans whose governing dims are plain scalars in the schema are mapped.
# CAGE_DRILLED_PIER needs nested reads (vertical_bars.count, ring spacing) —
# wire it once the scalar path is proven on pads/vaults.
# ---------------------------------------------------------------------------
_PLAN_PARAM_MAP: Dict[str, Tuple[str, Dict[str, Tuple[str, str]]]] = {
    "VISTA_EQUIPMENT_PAD": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
            "T_in": ("pad_thickness", "in"),
        },
    ),
    "VISTA_SLAB_ON_GRADE": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
            "T_in": ("pad_thickness", "in"),
        },
    ),
    "VISTA_FLAT_SLAB": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
        },
    ),
    "VISTA_RECT_VAULT": (
        "rect_vault",
        {
            "L_ft": ("outside_length", "ft"),
            "W_ft": ("outside_width", "ft"),
            "H_ft": ("overall_height", "ft"),
            "T_in": ("wall_thickness", "in"),
        },
    ),
}


def archetype_for_plan(plan_code: str) -> Optional[str]:
    """Archetype schema name to extract for a plan code, or None if unmapped."""
    entry = _PLAN_PARAM_MAP.get(plan_code)
    return entry[0] if entry else None


def _first_mat(arr: Any) -> Optional[Dict[str, Any]]:
    """First mat entry of a schema mat array ({bar_size, spacing, ...}), or None."""
    if isinstance(arr, list) and arr and isinstance(arr[0], dict):
        return arr[0]
    return None


def _rect_vault_extras(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    rect_vault carries more than the four aliased dims: the CatchBasinTemplate
    only trusts its defaults for the convention placeholders (default_ok in the
    adapter registration), so floor thickness and the per-mat size/spacing must
    come from the drawing. The schema captures them as mat arrays; the template
    takes one size+spacing per mat, so the first (primary) callout is used.
    """
    out: Dict[str, Any] = {}
    ft = normalize_dim(params.get("floor_thickness"))
    if ft is not None and ft > 0:
        out["floor_thickness_in"] = round(ft, 2)
    # overall_height is often not dimensioned directly — vault drawings give
    # rim and invert ELEVATIONS instead (e.g. "EL. 0'-1\"" / "EL. -4'-8\"").
    # top − bottom is exact engineering recovery, not a guess. Only derived
    # when overall_height itself is absent/unparseable, and only when the
    # difference is positive (elevations swapped or misread → omit, let the
    # solver refuse).
    if normalize_dim(params.get("overall_height")) in (None, 0):
        top = normalize_dim(params.get("top_elevation"))
        bottom = normalize_dim(params.get("bottom_elevation"))
        if top is not None and bottom is not None and top > bottom:
            out["overall_height_ft"] = round((top - bottom) / 12.0, 4)
            logger.info(
                "param_solver_bridge: overall_height derived from elevations "
                "(%s − %s = %.4f ft)",
                params.get("top_elevation"), params.get("bottom_elevation"),
                out["overall_height_ft"],
            )
    for pname, size_key, spacing_key in (
        ("wall_vertical", "wall_vert_size", "wall_vert_spacing_in"),
        ("wall_horizontal", "wall_horiz_size", "wall_horiz_spacing_in"),
        ("floor_mat", "floor_bar_size", "floor_spacing_in"),
    ):
        entry = _first_mat(params.get(pname))
        if not entry:
            continue
        bar_size = str(entry.get("bar_size") or "").strip()
        if bar_size:
            out[size_key] = bar_size
        spacing = normalize_dim(entry.get("spacing"))
        if spacing is not None and spacing > 0:
            out[spacing_key] = round(spacing, 2)
    return out


# Per-plan builders for inputs beyond the flat alias map (nested schema reads).
_EXTRA_BUILDERS = {
    "VISTA_RECT_VAULT": _rect_vault_extras,
}


def params_to_solver_dims(plan_code: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert a raw extracted params instance into solver dims for `plan_code`.

    Values in `params` are verbatim drawing strings ("8'-6\"", "6 in", …) or
    already-numeric values. Anything normalize_dim cannot parse is omitted.
    Non-positive dims are omitted too — a 0 or negative dimension is always a
    misread, and passing it through would let a solver divide by it. Bar-size
    tokens ("#8") pass through as strings.
    """
    entry = _PLAN_PARAM_MAP.get(plan_code)
    if not entry or not isinstance(params, dict):
        return {}
    _, mapping = entry
    dims: Dict[str, Any] = {}
    for solver_key, (param_name, unit) in mapping.items():
        raw = params.get(param_name)
        # Schemas sometimes nest a dimension as {"verbatim": ..., "value": ...};
        # accept the plain string form (current schemas) and the nested form.
        if isinstance(raw, dict):
            raw = raw.get("verbatim") or raw.get("value")
        inches = normalize_dim(raw)
        if inches is None or inches <= 0:
            if raw not in (None, ""):
                logger.info(
                    "param_solver_bridge: %s.%s=%r not parseable — omitted",
                    plan_code, param_name, raw,
                )
            continue
        dims[solver_key] = round(inches / 12.0, 4) if unit == "ft" else round(inches, 2)
    extras = _EXTRA_BUILDERS.get(plan_code)
    if extras:
        dims.update(extras(params))
    return dims
