"""
Rebar Calculator - To generate bar lists from structural dimensions and rebar callouts

This module implements the calculation formulas for rebar takeoff:
- Quantity = ceil(dimension / spacing)
- Length = perpendicular_dimension - clearance
- Hook lengths vary by location (mat hooks, footing dowels, straight bars)

Based on the calculation formula from example drawings.
"""

from __future__ import annotations
from typing import Dict, Any, List, Tuple, Optional
import math
import re
import logging

logger = logging.getLogger(__name__)

# Standard value
STANDARD_CLEARANCE = 6  # inches (3" each side)


def parse_dimension(dim_str: str) -> int:
    """
    Parse dimension string to total inches.

    Handles multiple formats that Claude might return:
    - "8-6" → 8*12 + 6 = 102 inches
    - "20-10" → 20*12 + 10 = 250 inches
    - "9ft" → 108 inches
    - "3ft 6in" → 42 inches
    - "6in" → 6 inches
    """
    if not dim_str:
        return 0

    dim_str = dim_str.strip()

    # Handle "8-6" feet-inches format
    if "-" in dim_str:
        parts = dim_str.split("-")
        if len(parts) == 2:
            try:
                feet = int(parts[0])
                inches = int(parts[1])
                return feet * 12 + inches
            except ValueError:
                pass

    # Handle "9ft 6in" or "9ft" or "6in" formats
    ft_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:ft|\')', dim_str, re.IGNORECASE)
    in_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:in|")', dim_str, re.IGNORECASE)

    total = 0
    if ft_match:
        total += float(ft_match.group(1)) * 12
    if in_match:
        total += float(in_match.group(1))

    if total > 0:
        return int(round(total))

    # Try plain number (assume inches if small, feet if large)
    try:
        val = float(dim_str)
        return int(round(val))
    except ValueError:
        pass

    logger.warning(f"Could not parse dimension: {dim_str}")
    return 0


def parse_spacing(spacing_str: str) -> int:
    """
    Parse spacing string to inches.

    Examples:
    - "12in" → 12
    - "18in" → 18
    - "4ft" → 48
    - "10in" → 10
    """
    if not spacing_str:
        return 0

    spacing_str = spacing_str.lower().strip()

    match = re.search(r'(\d+(?:\.\d+)?)', spacing_str)
    if not match:
        return 0

    value = float(match.group(1))

    if 'ft' in spacing_str:
        return int(value * 12)
    else:  # Assume inches
        return int(value)


def calculate_bar_quantity(dimension_inches: int, spacing_inches: int) -> int:
    """
    Calculate number of bars needed based on dimension and spacing.

    Formula: ceil(dimension / spacing)

    Example from ground truth documentation:
    - Dimension: 25ft 10in = 310 inches
    - Spacing: 18 inches
    - Quantity: 310 / 18 = 17.22 → round up to 18
    """
    if spacing_inches == 0:
        return 0

    quantity = dimension_inches / spacing_inches
    return math.ceil(quantity)


def calculate_bar_length(perpendicular_dimension_inches: int, clearance: int = STANDARD_CLEARANCE) -> Tuple[int, int]:
    """
    Calculate bar length based on perpendicular dimension minus clearance.

    Formula: perpendicular_dimension - clearance

    Example from ground truth:
    - Perpendicular dimension: 22ft 10in = 274 inches
    - Clearance: 6 inches (3" each side)
    - Length: 274 - 6 = 268 inches = 22ft 4in → "22-4"
    """
    total_inches = perpendicular_dimension_inches - clearance
    if total_inches < 0:
        total_inches = 0

    feet = total_inches // 12
    inches = total_inches % 12

    return (feet, inches)


def format_length(feet: int, inches: int) -> str:
    """Format length as "feet-inches" string."""
    return f"{feet}-{inches}"


def _is_hooked_location(location: str) -> bool:
    """Determine if bars at this location get hooks (90° bends)."""
    loc = location.lower()
    # Bottom mat and slab bars are straight — no hooks
    if 'bottom' in loc or 'slab' in loc:
        return False
    # Top mat bars and "mat and footing" bars get standard hooks
    if 'top mat' in loc or 'mat and footing' in loc or 'mat' in loc:
        return True
    return False


def _is_footing_dowel(location: str) -> bool:
    """Determine if bars are footing dowels (longer hooks/extensions)."""
    loc = location.lower()
    # Pure footing bars (not "mat and footing") are dowels with 2-0 extensions
    if 'footing' in loc and 'mat' not in loc:
        return True
    if 'dowel' in loc:
        return True
    return False


def _get_hook_lengths(location: str, hook_info: Optional[str] = None) -> Tuple[str, str]:
    """
    Determine hook lengths based on bar location.

    Returns (hook_left, hook_right) as "feet-inches" strings.
    - Mat bars: 0-10 (standard 10" hooks)
    - Footing dowels: 2-0 (24" extensions)
    - Bottom mat / straight bars: none (no hooks)
    """
    if hook_info and hook_info.lower() not in ('none', 'null', ''):
        # If the LLM extracted specific hook info, use it
        return (hook_info, hook_info)

    if _is_footing_dowel(location):
        return ('2-0', '2-0')
    elif _is_hooked_location(location):
        return ('0-10', '0-10')
    else:
        # Bottom mat, straight bars, slab bars - no hooks
        return ('none', 'none')


def generate_bar_list_entry(
    structure_ref: Optional[str],
    structure_label: Optional[str],
    dimensions: Dict[str, str],
    rebar_callout: Dict[str, Any],
    bar_marks: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Generate bar list entries from structure dimensions and rebar callout.

    Handles three bar types:
    - "grid": Normal spacing-based bars. qty = ceil(dim / spacing)
    - "perimeter": Footing edge bars. qty = 2 per direction (one each side)

    For grid bars with footing_extension: adds footing extension to the
    effective dimension for quantity calculation (bars extend into footing).
    """
    length_str = dimensions.get('length', '0-0')
    width_str = dimensions.get('width', '0-0')
    footing_ext_str = dimensions.get('footing_extension')

    # Handle None values from Claude Vision
    if length_str is None:
        length_str = '0-0'
    if width_str is None:
        width_str = '0-0'

    length_inches = parse_dimension(length_str)
    width_inches = parse_dimension(width_str)
    footing_ext_inches = parse_dimension(footing_ext_str) if footing_ext_str else 0

    spacing_str = rebar_callout.get('spacing', '12in')
    spacing_inches = parse_spacing(spacing_str)

    spacing_direction = rebar_callout.get('spacing_direction', 'each way')
    bar_size = rebar_callout.get('bar_size', '#4')
    location = rebar_callout.get('location', 'mat')
    bar_type = rebar_callout.get('bar_type', 'grid')
    hook_info = rebar_callout.get('hook_type')

    # Handle None values for string fields
    if spacing_direction is None:
        spacing_direction = 'each way'
    if location is None:
        location = 'mat'

    hook_left, hook_right = _get_hook_lengths(location, hook_info)

    dims_display = f"{length_str.replace('-', 'ft ')}in x {width_str.replace('-', 'ft ')}in"

    is_each_way = ('each way' in spacing_direction.lower() or
                   'ea way' in spacing_direction.lower() or
                   'ew' == spacing_direction.lower().strip() or
                   'e.w.' in spacing_direction.lower())

    # --- PERIMETER BARS: fixed qty = 2 per direction ---
    if bar_type == 'perimeter':
        marks = bar_marks or []
        bar1_mark = marks[0] if len(marks) >= 1 else 'auto'
        bar2_mark = marks[1] if len(marks) >= 2 else (marks[0] if len(marks) == 1 else 'auto')

        # Length direction: 2 bars, length = structure length - clearance
        len_dir1_ft, len_dir1_in = calculate_bar_length(length_inches)
        len_dir1 = format_length(len_dir1_ft, len_dir1_in)

        # Width direction: 2 bars, length = structure width - clearance
        len_dir2_ft, len_dir2_in = calculate_bar_length(width_inches)
        len_dir2 = format_length(len_dir2_ft, len_dir2_in)

        return {
            'structure_ref': structure_ref,
            'structure_label': structure_label,
            'structure_dimensions': dims_display,
            'bars': [
                {
                    'quantity': 2,
                    'bar_size': bar_size,
                    'length': len_dir1,
                    'hook_left': hook_left,
                    'hook_right': hook_right,
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': bar1_mark,
                    'description': f"{location} perimeter"
                },
                {
                    'quantity': 2,
                    'bar_size': bar_size,
                    'length': len_dir2,
                    'hook_left': hook_left,
                    'hook_right': hook_right,
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': bar2_mark,
                    'description': f"{location} perimeter"
                }
            ]
        }

    # --- GRID BARS: quantity = ceil(effective_dim / spacing) ---
    # If footing_extension exists, add it to the effective dimension
    # for quantity calculation (bars extend past pad edge into footing)
    eff_length = length_inches + footing_ext_inches
    eff_width = width_inches + footing_ext_inches

    if is_each_way:
        # Bars running in length direction (quantity based on width)
        qty_dir1 = calculate_bar_quantity(eff_width, spacing_inches)
        len_dir1_ft, len_dir1_in = calculate_bar_length(length_inches)
        len_dir1 = format_length(len_dir1_ft, len_dir1_in)

        # Bars running in width direction (quantity based on length)
        qty_dir2 = calculate_bar_quantity(eff_length, spacing_inches)
        len_dir2_ft, len_dir2_in = calculate_bar_length(width_inches)
        len_dir2 = format_length(len_dir2_ft, len_dir2_in)

        marks = bar_marks or []

        # Each mark = one direction
        bar1_mark = marks[0] if len(marks) >= 1 else 'auto'
        bar2_mark = marks[1] if len(marks) >= 2 else (marks[0] if len(marks) == 1 else 'auto')

        return {
            'structure_ref': structure_ref,
            'structure_label': structure_label,
            'structure_dimensions': dims_display,
            'bars': [
                {
                    'quantity': qty_dir1,
                    'bar_size': bar_size,
                    'length': len_dir1,
                    'hook_left': hook_left,
                    'hook_right': hook_right,
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': bar1_mark,
                    'description': f"{location} @{spacing_str}"
                },
                {
                    'quantity': qty_dir2,
                    'bar_size': bar_size,
                    'length': len_dir2,
                    'hook_left': hook_left,
                    'hook_right': hook_right,
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': bar2_mark,
                    'description': f"{location} @{spacing_str}"
                }
            ]
        }
    else:
        # One direction only
        qty = calculate_bar_quantity(eff_width, spacing_inches)
        bar_feet, bar_inches = calculate_bar_length(length_inches)
        bar_length = format_length(bar_feet, bar_inches)
        mark = bar_marks[0] if bar_marks else 'auto'

        return {
            'structure_ref': structure_ref,
            'structure_label': structure_label,
            'structure_dimensions': dims_display,
            'bars': [
                {
                    'quantity': qty,
                    'bar_size': bar_size,
                    'length': bar_length,
                    'hook_left': hook_left,
                    'hook_right': hook_right,
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': mark,
                    'description': f"{location} @{spacing_str}"
                }
            ]
        }


def generate_full_barlist(extracted_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Generate complete bar list from extracted structural data.

    Takes the JSON output from the extraction prompt and calculates
    all bar quantities and lengths.

    Key fix: Pass all bar_marks for a callout together so the calculator
    can assign one mark per direction instead of duplicating.
    """
    barlist = []

    structures = extracted_data.get('structures', [])

    for structure in structures:
        structure_ref = structure.get('structure_ref')
        structure_label = structure.get('structure_label')
        dimensions = structure.get('dimensions', {})
        rebar_callouts = structure.get('rebar_callouts', [])

        for callout in rebar_callouts:
            bar_marks = callout.get('bar_marks', [])

            # Pass ALL marks together — the entry generator assigns
            # one mark per direction instead of duplicating
            entry = generate_bar_list_entry(
                structure_ref,
                structure_label,
                dimensions,
                callout,
                bar_marks=bar_marks if bar_marks else None
            )
            barlist.append(entry)

    return barlist
