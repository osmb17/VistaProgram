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

# Imperial rebar diameters (inches) for common US bar sizes.
# Used when computing standee heights, where we must subtract the
# top + bottom mat bar thickness in addition to concrete cover.
BAR_DIAMETER_IN = {
    "#3": 0.375,
    "#4": 0.500,
    "#5": 0.625,
    "#6": 0.750,
    "#7": 0.875,
    "#8": 1.000,
    "#9": 1.128,
    "#10": 1.270,
    "#11": 1.410,
}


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


def _normalize_bar_size(bar_size: Optional[str]) -> Optional[str]:
    """
    Normalize bar-size strings to #N format so diameter lookup is reliable.
    Examples: "5" -> "#5", "NO.5" -> "#5", "#5" -> "#5"
    """
    if bar_size is None:
        return None
    t = str(bar_size).strip().upper().replace(" ", "")
    t = t.replace("NO.", "#").replace("NO", "#")
    if re.fullmatch(r"\d{1,2}", t):
        t = f"#{t}"
    if re.fullmatch(r"#\d{1,2}", t):
        return t
    return None


def _bar_diameter_in(bar_size: Optional[str]) -> float:
    """Return bar diameter in inches, defaulting to #4 if unknown."""
    norm = _normalize_bar_size(bar_size)
    if norm and norm in BAR_DIAMETER_IN:
        return BAR_DIAMETER_IN[norm]
    return BAR_DIAMETER_IN["#4"]


def _detect_support_type(location: Optional[str], notes: Optional[str]) -> Optional[str]:
    """
    Identify double-mat support callouts.
    - "standee": support between mats (subtract cover + bar diameters)
    - "hairpin": tied around bars (subtract cover only)
    """
    txt = f"{location or ''} {notes or ''}".lower()
    if "hairpin" in txt or "support pin" in txt or "support pins" in txt:
        return "hairpin"
    if "standee" in txt or "standees" in txt or "chair" in txt or "chairs" in txt:
        return "standee"
    return None


def _extract_cover_in(notes: Optional[str]) -> Tuple[float, float]:
    """
    Extract top/bottom concrete cover from note text when explicitly called out.
    Defaults to 3" top + 3" bottom (=6" total), which is the shop-safe default.
    """
    default_top = 3.0
    default_bottom = 3.0
    if not notes:
        return default_top, default_bottom

    txt = notes.upper()

    # Typical plan-style patterns:
    # "2 IN TOP", "TOP 2 IN", "3\" BOTTOM", "BOT 3 IN"
    top_patterns = [
        r"(\d+(?:\.\d+)?)\s*(?:IN|INCH|INCHES|\")\s*(?:TOP|CLR\s*TOP|CLEAR(?:ANCE)?\s*TOP)",
        r"(?:TOP|CLR\s*TOP|CLEAR(?:ANCE)?\s*TOP)\s*(\d+(?:\.\d+)?)\s*(?:IN|INCH|INCHES|\")",
    ]
    bottom_patterns = [
        r"(\d+(?:\.\d+)?)\s*(?:IN|INCH|INCHES|\")\s*(?:BOTTOM|BOT|CLR\s*BOT|CLEAR(?:ANCE)?\s*BOTTOM)",
        r"(?:BOTTOM|BOT|CLR\s*BOT|CLEAR(?:ANCE)?\s*BOTTOM)\s*(\d+(?:\.\d+)?)\s*(?:IN|INCH|INCHES|\")",
    ]

    top = default_top
    bottom = default_bottom

    for p in top_patterns:
        m = re.search(p, txt)
        if m:
            top = float(m.group(1))
            break

    for p in bottom_patterns:
        m = re.search(p, txt)
        if m:
            bottom = float(m.group(1))
            break

    return top, bottom


def _extract_thickness_in(notes: Optional[str]) -> int:
    """
    Extract slab/foundation thickness from support-related note text.

    This is a fallback when LLM misses dimensions.thickness but still places
    thickness wording in notes (common in scanned details).
    Supported examples:
    - 'THK 1'-8"' / 'THICKNESS 1'-8"' -> 20 in
    - '20 IN THICK' / 'THK=20IN' -> 20 in
    """
    if not notes:
        return 0

    txt = notes.upper()

    # Pattern 1: feet-inches near THK/THICK words
    p1 = re.search(
        r"(?:THK|THICK|THICKNESS)[^\d]{0,10}(\d+)\s*(?:FT|')\s*-?\s*(\d+)\s*(?:IN|\")?",
        txt,
    )
    if p1:
        ft = int(p1.group(1))
        inch = int(p1.group(2))
        return ft * 12 + inch

    # Pattern 2: inch-only thickness near THK/THICK words
    p2 = re.search(
        r"(?:THK|THICK|THICKNESS)[^\d]{0,10}(\d+(?:\.\d+)?)\s*(?:IN|INCH|INCHES|\")",
        txt,
    )
    if p2:
        return int(round(float(p2.group(1))))

    # Pattern 3: generic X'-Y" without explicit THK label, used as last resort
    p3 = re.search(r"\b(\d+)\s*(?:FT|')\s*-?\s*(\d+)\s*(?:IN|\")", txt)
    if p3:
        ft = int(p3.group(1))
        inch = int(p3.group(2))
        return ft * 12 + inch

    return 0


def _floor_to_half_in(inches: float) -> float:
    """
    Round down to the nearest 1/2 inch.
    This enforces the shop rule: no quarter-inch increments.
    """
    if inches <= 0:
        return 0.0
    return math.floor(inches * 2.0) / 2.0


def _format_inches_to_feet_dash(inches: float) -> str:
    """
    Format inches as feet-inches with optional .5 inches.
    Examples: 12.5 -> "1-0.5", 17.0 -> "1-5"
    """
    safe = max(0.0, inches)
    feet = int(safe // 12)
    rem = safe - (feet * 12)
    whole = int(rem)
    frac = rem - whole
    if abs(frac - 0.5) < 1e-6:
        return f"{feet}-{whole}.5"
    return f"{feet}-{whole}"


def _is_zero_length(length_text: str) -> bool:
    """
    Normalize different "zero" renderings of length.

    Why this exists:
    - The pipeline may produce "0-0", "0-00", or nearby variants.
    - We need one centralized zero-length check so filters are consistent.
    """
    if not length_text:
        return True
    t = str(length_text).strip().lower().replace(" ", "")
    return t in {"0-0", "0-00", "0"}


def _should_skip_callout(
    bar_type: str,
    length_inches: int,
    width_inches: int,
    spacing_inches: int
) -> Tuple[bool, Optional[str]]:
    """
    Validate inputs BEFORE we compute bars for a callout.

    Design intent:
    - Most low-quality output rows came from incomplete extraction
      (missing dimensions, missing spacing), which then produced quantity=0
      or length=0-0 records.
    - Instead of emitting known-bad rows and hoping review catches them,
      we stop early and log why the callout was skipped.

    Rules:
    - Both major dimensions must be > 0 for any bar type.
    - Grid bars also require spacing > 0.
    - Perimeter bars can omit spacing because quantity is fixed (2 each way).
    """
    if length_inches <= 0 or width_inches <= 0:
        return True, "invalid_dimensions"
    if bar_type != "perimeter" and spacing_inches <= 0:
        return True, "invalid_spacing"
    return False, None


def _prune_invalid_bars(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Final cleanup pass to remove bad bar rows from an already-built entry.

    Why a second pass is useful even after pre-validation:
    - Multi-branch calculations can still produce edge rows with quantity <= 0
      or length == 0-0 in special cases.
    - Centralizing post-filtering keeps behavior deterministic and easy to tune.

    Returns:
    - The same entry with only valid bars
    - None if all bars were filtered out
    """
    bars = entry.get("bars", [])
    valid_bars = []
    for bar in bars:
        qty = int(bar.get("quantity", 0) or 0)
        length_text = str(bar.get("length", "") or "")
        if qty <= 0:
            continue
        if _is_zero_length(length_text):
            continue
        valid_bars.append(bar)

    if not valid_bars:
        return None

    entry = dict(entry)
    entry["bars"] = valid_bars
    return entry


def _apply_support_height_rule(
    entry: Dict[str, Any],
    dimensions: Dict[str, str],
    rebar_callout: Dict[str, Any],
    mat_top_bar_size: Optional[str],
    mat_bottom_bar_size: Optional[str],
) -> Optional[Dict[str, Any]]:
    """
    Override bar length for standees/hairpins using slab-thickness rules.

    Engineering rule implemented from field guidance:
    - Hairpin: subtract concrete cover only (default 3" top + 3" bottom)
    - Standee: subtract concrete cover + top mat bar dia + bottom mat bar dia

    Additional safety/manufacturing rule:
    - Round DOWN to nearest 1/2 inch (never quarter-inch increments)
    """
    support_type = _detect_support_type(
        location=rebar_callout.get("location"),
        notes=rebar_callout.get("notes"),
    )
    if not support_type:
        return entry

    thickness_str = dimensions.get("thickness")
    thickness_in = parse_dimension(thickness_str) if thickness_str else 0
    # Fallback: if thickness dimension was missed, recover it from callout notes.
    if thickness_in <= 0:
        thickness_in = _extract_thickness_in(rebar_callout.get("notes"))
    if thickness_in <= 0:
        logger.info(
            "Skipping support callout (%s): missing/invalid thickness '%s'",
            support_type,
            thickness_str,
        )
        return None

    top_cover, bottom_cover = _extract_cover_in(rebar_callout.get("notes"))
    deduction = top_cover + bottom_cover

    if support_type == "standee":
        top_dia = _bar_diameter_in(mat_top_bar_size)
        bottom_dia = _bar_diameter_in(mat_bottom_bar_size)
        deduction += (top_dia + bottom_dia)

    support_height = _floor_to_half_in(thickness_in - deduction)
    if support_height <= 0:
        return None

    updated = dict(entry)
    bars = []
    for bar in updated.get("bars", []):
        b = dict(bar)
        b["length"] = _format_inches_to_feet_dash(support_height)
        # Standee/hairpin pieces are support elements; hooks are typically
        # handled by shape, not by generic mat hook assumptions.
        b["hook_left"] = "none"
        b["hook_right"] = "none"
        bars.append(b)
    updated["bars"] = bars
    return updated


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
    bar_marks: Optional[List[str]] = None,
    mat_top_bar_size: Optional[str] = None,
    mat_bottom_bar_size: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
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

    # Defensive guard: if extraction missed essential numeric inputs,
    # skip this callout instead of generating noisy zero rows.
    should_skip, skip_reason = _should_skip_callout(
        bar_type=bar_type,
        length_inches=length_inches,
        width_inches=width_inches,
        spacing_inches=spacing_inches,
    )
    if should_skip:
        logger.info(
            "Skipping callout for '%s' (%s): length=%s in, width=%s in, spacing=%s in",
            structure_label or structure_ref or "unknown_structure",
            skip_reason,
            length_inches,
            width_inches,
            spacing_inches,
        )
        return None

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

        entry = _prune_invalid_bars({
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
        })
        if entry:
            entry = _apply_support_height_rule(
                entry=entry,
                dimensions=dimensions,
                rebar_callout=rebar_callout,
                mat_top_bar_size=mat_top_bar_size,
                mat_bottom_bar_size=mat_bottom_bar_size,
            )
            entry = _prune_invalid_bars(entry) if entry else None
        return entry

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

        entry = _prune_invalid_bars({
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
        })
        if entry:
            entry = _apply_support_height_rule(
                entry=entry,
                dimensions=dimensions,
                rebar_callout=rebar_callout,
                mat_top_bar_size=mat_top_bar_size,
                mat_bottom_bar_size=mat_bottom_bar_size,
            )
            entry = _prune_invalid_bars(entry) if entry else None
        return entry
    else:
        # One direction only
        qty = calculate_bar_quantity(eff_width, spacing_inches)
        bar_feet, bar_inches = calculate_bar_length(length_inches)
        bar_length = format_length(bar_feet, bar_inches)
        mark = bar_marks[0] if bar_marks else 'auto'

        entry = _prune_invalid_bars({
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
        })
        if entry:
            entry = _apply_support_height_rule(
                entry=entry,
                dimensions=dimensions,
                rebar_callout=rebar_callout,
                mat_top_bar_size=mat_top_bar_size,
                mat_bottom_bar_size=mat_bottom_bar_size,
            )
            entry = _prune_invalid_bars(entry) if entry else None
        return entry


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

        # Build per-structure context for support-height math.
        # For standees we need top/bottom MAT bar diameters, not standee bar size.
        mat_top_bar_size = None
        mat_bottom_bar_size = None
        for callout in rebar_callouts:
            loc = str(callout.get('location') or '').lower()
            size = callout.get('bar_size')
            if not size:
                continue
            if 'top mat' in loc and mat_top_bar_size is None:
                mat_top_bar_size = size
            if 'bottom mat' in loc and mat_bottom_bar_size is None:
                mat_bottom_bar_size = size

        # Deduplicate callouts: if two callouts have identical
        # (bar_size, spacing, spacing_direction, location, bar_type),
        # the second is a duplicate caused by Claude splitting "each way"
        # bars into two directional callouts. Keep only the first.
        seen_callout_keys: set = set()
        unique_callouts = []
        for callout in rebar_callouts:
            key = (
                callout.get('bar_size'),
                callout.get('spacing'),
                callout.get('spacing_direction'),
                callout.get('location'),
                callout.get('bar_type'),
            )
            if key not in seen_callout_keys:
                seen_callout_keys.add(key)
                unique_callouts.append(callout)
            else:
                logger.info(
                    "Deduplicating duplicate callout %s for '%s'",
                    key, structure_label or structure_ref or "unknown"
                )
        rebar_callouts = unique_callouts

        for callout in rebar_callouts:
            bar_marks = callout.get('bar_marks', [])

            # Pass ALL marks together — the entry generator assigns
            # one mark per direction instead of duplicating
            entry = generate_bar_list_entry(
                structure_ref,
                structure_label,
                dimensions,
                callout,
                bar_marks=bar_marks if bar_marks else None,
                mat_top_bar_size=mat_top_bar_size,
                mat_bottom_bar_size=mat_bottom_bar_size,
            )
            if entry:
                barlist.append(entry)

    return barlist
