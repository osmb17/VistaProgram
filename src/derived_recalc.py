"""
Keep calculator-derived values honest after a human corrects a source field.

Track B7 made source fields (BarMark, BarSize, Quantity, Spacing, Location,
Description) human-editable and left everything the calculator derives from
them read-only. That was the safe call, but it left a gap: correcting a bar's
SIZE changed the inputs to the bend deduction without changing the deduction,
so the exported cut length could disagree with the bar it belongs to.

WHAT ACTUALLY DEPENDS ON WHAT
-----------------------------
Tracing src/rebar_calculator.py, a final row's derived values come from:

    cut_raw   = A (+ B, + G depending on shape)     <- dimensions only
    jip       = _bend_reduction_inches(bar_size, bend_chart_type)
    cut_final = cut_raw - jip

So of the six correctable fields, only **BarSize** reaches a derived value,
and only through the bend deduction. Quantity, BarMark, Location, Description
and Spacing change nothing downstream — quantity is a multiplier on the row,
not an input to its geometry.

That makes the honest scope of this module small and exact: recompute the bend
deduction and the fabricator cut length, using the SAME engine functions the
pipeline used, and leave every other value alone. Nothing here re-derives
geometry or re-runs extraction.

A straight bar (bend chart type 0) has a zero deduction at every bar size, so
correcting the size of a straight bar legitimately changes nothing.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .rebar_calculator import (
    _bend_reduction_inches,
    _estimate_stirrup_90_bend_count,
    _estimate_truss_bend_count,
    _format_inches_with_step,
    _length_text_to_inches,
)

# Derived columns this module may rewrite. Deliberately short: these are the
# only values a source-field correction can legitimately move.
RECALCULABLE_FIELDS = ("JipDeduction", "FabricatorCutLength", "CutLengthFinal")

# Correcting any other source field cannot change a derived value, so there is
# nothing to recompute and we must not touch the row.
FIELDS_THAT_AFFECT_DERIVED = ("BarSize",)


def _cell(row: Dict[str, Any], key: str) -> str:
    v = str(row.get(key, "") or "").strip()
    return "" if v.lower() == "nan" else v


def bend_deduction_inches(row: Dict[str, Any]) -> float:
    """
    The JIP bend deduction for a row, via the engine's own table.

    Mirrors the pipeline's treatment of the two multi-bend families: stirrup
    tables are per 90-degree bend and truss reductions are per repeated
    pattern, so both are multiplied by the same estimated counts the
    calculator uses.
    """
    bend_type = _cell(row, "BendChartType")
    if not bend_type or bend_type.upper() == "SPI":
        # Spiral cut length needs full turn geometry; the pipeline skips the
        # generic bend table there and so do we.
        return 0.0
    jip = _bend_reduction_inches(_cell(row, "BarSize"), bend_type)
    if jip <= 0:
        return 0.0
    if bend_type == "stirrup_per_90":
        jip *= _estimate_stirrup_90_bend_count(
            location=row.get("Location"), description=row.get("Description"))
    elif bend_type == "truss":
        jip *= _estimate_truss_bend_count(
            location=row.get("Location"), description=row.get("Description"))
    return jip


def recompute_derived(row: Dict[str, Any]) -> Dict[str, str]:
    """
    Derived values implied by this row's CURRENT source values.

    Returns only fields whose value actually changes, so a caller can tell
    "nothing moved" from "these three moved". Returns {} when the row lacks
    what the computation needs — a missing estimated cut length means we
    cannot subtract a deduction from anything, and inventing one would be
    worse than leaving the row as extracted.
    """
    raw_text = _cell(row, "EstimatedCutLength") or _cell(row, "CutLengthRaw")
    cut_raw_in = _length_text_to_inches(raw_text)
    if cut_raw_in is None or cut_raw_in <= 0:
        return {}

    jip_in = bend_deduction_inches(row)
    cut_final_in = max(0.0, cut_raw_in - jip_in)

    proposed = {
        "JipDeduction": _format_inches_with_step(jip_in, step_in=0.25) if jip_in > 0 else "0-0",
        "FabricatorCutLength": _format_inches_with_step(cut_final_in, step_in=0.25) if cut_final_in > 0 else "",
    }
    proposed["CutLengthFinal"] = proposed["FabricatorCutLength"]

    # Compare by measured length, not by formatting. The pipeline writes
    # "10ft 0in" while the formatter emits "10-0"; a string comparison would
    # call every row changed and rewrite cut lengths that never moved.
    changed: Dict[str, str] = {}
    for key, value in proposed.items():
        if not value:
            continue
        was, now = _length_text_to_inches(_cell(row, key)), _length_text_to_inches(value)
        if was is not None and now is not None:
            if abs(was - now) < 1e-6:
                continue
        elif _cell(row, key) == value:
            continue
        changed[key] = value
    return changed


def recalculate_after_correction(
    row: Dict[str, Any], corrected_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """
    Derived values to refresh after a human corrected `corrected_fields`.

    Returns {} unless a corrected field can actually reach a derived value.
    This guard is the point: a quantity fix must never quietly rewrite a cut
    length, because that would look like the engine second-guessing a
    correction it had no business touching.
    """
    if corrected_fields is not None:
        if not any(f in FIELDS_THAT_AFFECT_DERIVED for f in corrected_fields):
            return {}
    return recompute_derived(row)
