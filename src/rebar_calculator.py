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

# Bend deduction chart ("Reductions at Bends"), inches.
# Source: user-provided bend chart image in this project context.
#
# Keys:
# - "1","2","3","4": bend chart types in the image
# - "truss": truss column
# - "stirrup_per_90": stirrup reduction per 90-degree bend
#
# Notes:
# - We keep values in inches so formulas stay deterministic and unit-safe.
# - Not every bar size has every entry in the chart; missing values default to 0.
BEND_REDUCTION_IN = {
    "#2": {"1": 0.5, "2": 1.0, "3": 1.5, "4": 2.0, "truss": 0.0, "stirrup_per_90": 0.5},
    "#3": {"1": 0.75, "2": 1.5, "3": 2.25, "4": 3.0, "truss": 0.0, "stirrup_per_90": 0.75},
    "#4": {"1": 1.0, "2": 2.0, "3": 3.0, "4": 4.0, "truss": 0.25, "stirrup_per_90": 1.0},
    "#5": {"1": 1.5, "2": 3.0, "3": 4.5, "4": 6.0, "truss": 0.25, "stirrup_per_90": 1.25},
    "#6": {"1": 2.0, "2": 4.0, "3": 6.0, "4": 8.0, "truss": 0.375, "stirrup_per_90": 1.75},
    "#7": {"1": 2.25, "2": 4.5, "3": 6.75, "4": 9.0, "truss": 0.5, "stirrup_per_90": 2.0},
    "#8": {"1": 3.0, "2": 6.0, "3": 9.0, "4": 12.0, "truss": 0.5, "stirrup_per_90": 2.5},
    "#9": {"1": 3.25, "2": 6.5, "3": 9.75, "4": 13.0, "truss": 0.625, "stirrup_per_90": 2.75},
    "#10": {"1": 4.0, "2": 8.0, "3": 12.0, "4": 16.0, "truss": 0.75, "stirrup_per_90": 2.75},
    "#11": {"1": 4.5, "2": 9.0, "3": 13.5, "4": 18.0, "truss": 0.75, "stirrup_per_90": 3.5},
    "#14": {"1": 6.0, "2": 12.0, "3": 18.0, "4": 24.0, "truss": 1.0, "stirrup_per_90": 4.0},
    "#18": {"1": 8.0, "2": 16.0, "3": 24.0, "truss": 1.0},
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

    # Handle "8-6" or "5-2.25" feet-inches format (inches may be decimal)
    if "-" in dim_str:
        parts = dim_str.split("-")
        if len(parts) == 2:
            try:
                feet = float(parts[0])
                inches = float(parts[1])
                return int(round(feet * 12 + inches))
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


def _recover_spacing_text_from_callout(rebar_callout: Dict[str, Any]) -> Optional[str]:
    """
    Recover spacing text when `spacing` is missing in structured fields.

    Why this exists:
    - Some LLM outputs place spacing only in notes/description/evidence text.
    - Grid callouts without spacing are currently dropped as invalid.
    - A deterministic text fallback improves robustness without extra model calls.
    """
    direct = rebar_callout.get("spacing")
    if direct is not None and str(direct).strip() not in {"", "none", "null"}:
        return str(direct).strip()

    haystack = " ".join(
        str(rebar_callout.get(k) or "")
        for k in ("notes", "evidence_text", "description", "location", "spacing_direction")
    ).lower()
    if not haystack.strip():
        return None

    # Common plan patterns: "@12", "@12oc", "12 in o.c.", '12" O.C.'
    patterns = [
        # Prefer explicit unit matches first.
        # NOTE: require 'oc' / 'o.c.' when the unit is 'ft' or "'" so that bare
        # dimension text like "2070ft length" is NOT mistaken for a spacing value.
        # Inch units don't need the requirement because "@12in" without "oc" is
        # common in plan drawings, whereas "2ft length" is never a spacing note.
        r"(\d+(?:\.\d+)?)\s*(?:ft|')\s*(?:o\.c\.|oc)",
        r"(\d+(?:\.\d+)?)\s*(?:in|\"|inch|inches)\s*(?:o\.c\.|oc)?",
        # Generic @N patterns can include unit or omit it.
        r"@\s*(\d+(?:\.\d+)?)\s*(?:ft|'|in|\"|oc|o\.c\.)?",
    ]
    for p in patterns:
        m = re.search(p, haystack, re.IGNORECASE)
        if not m:
            continue
        num = m.group(1)
        # Normalize to explicit unit string so parse_spacing stays deterministic.
        unit = "in"
        if re.search(r"(ft|')", m.group(0), re.IGNORECASE):
            unit = "ft"
        return f"{num}{unit}"
    return None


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
    return t in {"0-0", "0-00", "0", "0-0.0", "0-0.5"}


def _length_text_to_inches(length_text: Any) -> Optional[float]:
    """
    Parse length strings to inches with support for half-inch outputs.

    Supported:
    - "8-0"
    - "1-0.5"
    - "8ft 6in"
    - numeric strings (assumed inches)
    """
    if length_text is None:
        return None
    t = str(length_text).strip().lower()
    if not t:
        return None

    # Feet-inches form with optional half-inch.
    m_dash = re.fullmatch(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)", t)
    if m_dash:
        ft = float(m_dash.group(1))
        inch = float(m_dash.group(2))
        return ft * 12.0 + inch

    # Verbose feet/inches.
    ft_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:ft|\')', t, re.IGNORECASE)
    in_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:in|")', t, re.IGNORECASE)
    if ft_match or in_match:
        ft = float(ft_match.group(1)) if ft_match else 0.0
        inch = float(in_match.group(1)) if in_match else 0.0
        return ft * 12.0 + inch

    # Bare numeric fallback.
    try:
        return float(t)
    except ValueError:
        return None


def _format_inches_as_cut_length(inches: float) -> str:
    """
    Deterministic cut-length formatter:
    - floors to nearest 1/2 inch
    - renders feet-inches with optional .5 remainder
    """
    safe = _floor_to_half_in(max(0.0, float(inches)))
    feet = int(safe // 12)
    rem = safe - (feet * 12)
    whole = int(rem)
    frac = rem - whole
    if abs(frac - 0.5) < 1e-6:
        return f"{feet}-{whole}.5"
    return f"{feet}-{whole}"


def _format_inches_with_step(inches: float, step_in: float = 0.25) -> str:
    """
    Format inches to feet-inches using configurable snap step.

    Why this exists:
    - Legacy output used 1/2-inch steps.
    - Bend deductions (JIP) include 1/4-inch values (e.g., #4 truss = 1/4").
    - For bend-chart exports we need to preserve quarter-inch fidelity.
    """
    safe = max(0.0, float(inches))
    if step_in <= 0:
        step_in = 0.25
    snapped = round(safe / step_in) * step_in
    feet = int(snapped // 12)
    rem = snapped - (feet * 12)
    whole = int(rem)
    frac = rem - whole

    # Stable decimal rendering (0, .25, .5, .75)
    frac_str = ""
    if abs(frac) > 1e-6:
        frac_str = f"{frac:.2f}".lstrip("0").rstrip("0").rstrip(".")
    return f"{feet}-{whole}{frac_str}"


def _has_positive_leg(length_text: Any) -> bool:
    """Return True when a hook/leg text parses to a positive inch value."""
    v = _length_text_to_inches(length_text)
    return bool(v and v > 0)


def _explicit_bend_chart_type_from_text(text: str) -> Optional[str]:
    """
    Extract explicit bend chart type references from free text.

    Supported examples:
    - "TYPE 3", "TYPE-4"
    - "BEND TYPE 3"
    - "SHAPE 4"

    Guardrail:
    - We require a contextual keyword (TYPE/SHAPE/BEND) to avoid confusing
      bar-size tokens like "#3" with bend chart type 3.
    """
    t = str(text or "").lower()
    patterns = [
        r"\bbend\s*type\s*[:#-]?\s*([34])\b",
        r"\btype\s*[:#-]?\s*([34])\b",
        r"\bshape\s*[:#-]?\s*([34])\b",
    ]
    for p in patterns:
        m = re.search(p, t)
        if m:
            return m.group(1)
    return None


def _infer_bend_chart_type(
    location: Optional[str],
    description: Optional[str],
    hook_left: Optional[str],
    hook_right: Optional[str],
) -> str:
    """
    Infer bend chart type for output labeling.

    Deterministic heuristic mapping:
    - both hooks/tails present -> type 2 (U)
    - one hook/tail present -> type 1 (L)
    - stirrup keyword -> stirrup_per_90
    - truss keyword -> truss
    - otherwise -> 0 (straight/unspecified)
    """
    text = f"{location or ''} {description or ''}".lower()

    # Priority 1: explicit chart-type hints in extracted text.
    # If detail notes/callouts explicitly say "type 3/4", trust that first.
    explicit = _explicit_bend_chart_type_from_text(text)
    if explicit in {"3", "4"}:
        return explicit

    # Priority 2: strongly-named families in bend chart.
    # These should map to dedicated columns from the reduction table.
    # Spiral is exported as explicit "SPI" so the downstream barlist can
    # carry A/B/C (height/OD/pitch) instead of forcing straight/hoop labels.
    if "spiral" in text:
        return "SPI"
    if "stirrup" in text:
        return "stirrup_per_90"
    # Hoops and closed ties are fully closed rings → 4 × 90° bends (stirrup_per_90).
    # T13 on the SCS bend chart is the standard rectangular closed hoop/tie.
    if any(tok in text for tok in ["hoop", "closed tie", "closed hoop", "ring tie", "column tie", "cage tie"]):
        return "stirrup_per_90"
    if "truss" in text:
        return "truss"

    # Priority 3: infer by leg presence (legacy heuristic).
    has_left = _has_positive_leg(hook_left)
    has_right = _has_positive_leg(hook_right)
    if has_left and has_right:
        return "2"
    if has_left or has_right:
        return "1"
    return "0"


def _bend_reduction_inches(bar_size: Optional[str], bend_chart_type: str) -> float:
    """Return JIP deduction (in) from bend chart for given bar size + type."""
    norm_size = _normalize_bar_size(bar_size) or "#4"
    row = BEND_REDUCTION_IN.get(norm_size, {})
    return float(row.get(bend_chart_type, 0.0))


def _estimate_stirrup_90_bend_count(location: Optional[str], description: Optional[str]) -> int:
    """
    Estimate number of 90-degree bends for stirrup deductions.

    Chart column "stirrup per 90°" is a per-bend deduction, so we need a
    bend-count multiplier.

    Heuristic priority:
    1) Explicit numeric bend counts in text.
    2) Shape words (closed/rectangular/u-stirrup/crosstie).
    3) Fallback to 4 (typical rectangular closed stirrup).
    """
    text = f"{location or ''} {description or ''}".lower()

    # Normalize common unicode degree symbol to simplify regex patterns.
    text = text.replace("°", " deg ")

    # 1) Explicit numeric count patterns.
    patterns = [
        r"\b(\d+)\s*(?:x|\*)\s*90\b",                 # "4x90"
        r"\b(\d+)\s*90(?:\s*deg|\s*degree)?\b",       # "4 90 deg"
        r"\b(\d+)\s*bends?\b",                        # "4 bends"
        r"\b(\d+)\s*corners?\b",                      # "4 corners"
        r"\b(\d+)\s*legs?\b",                         # "4 leg stirrup"
        r"\b(?:stirrup|tie)\s*with\s*(\d+)\s*bends?\b",  # "stirrup with 6 bends"
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            try:
                n = int(m.group(1))
                if n > 0:
                    return n
            except ValueError:
                pass

    # 2) Shape-word inference when count is omitted.
    # Closed rectangular ties generally have 4 x 90° corners.
    if any(tok in text for tok in ["closed stirrup", "closed tie", "rectangular stirrup", "rectangle tie"]):
        return 4

    # U-stirrups / crossties commonly have 2 major bends.
    if any(tok in text for tok in ["u stirrup", "u-stirrup", "u bar stirrup", "crosstie", "cross tie"]):
        return 2

    # Hoops and closed rectangular ties have 4 × 90° bends (T13 SCS type).
    if any(tok in text for tok in ["hoop", "closed tie", "closed hoop", "ring tie", "column tie", "cage tie"]):
        return 4

    # Circular ties are typically represented as bend-like fabrication forms;
    # use 4 for full closed circles (360°/90° = 4 equivalent).
    if any(tok in text for tok in ["circular tie", "round tie", "circular hoop", "round hoop"]):
        return 4

    return 4


def _estimate_truss_bend_count(location: Optional[str], description: Optional[str]) -> int:
    """
    Estimate effective truss bend-count multiplier for reduction deductions.

    Why this exists:
    - Truss reductions in the bend chart are per repeated truss bend pattern.
    - Some notes explicitly encode repeat count ("3 truss", "5 waves", "4 panel").
    - Without this multiplier, truss JIP is often under-deducted.

    Heuristic priority:
    1) explicit numeric count near truss/wave/panel keywords
    2) fallback to 1 (single truss pattern)
    """
    text = f"{location or ''} {description or ''}".lower()

    patterns = [
        r"\b(\d+)\s*(?:x|\*)\s*truss\b",      # "3x truss"
        r"\btruss\s*(?:x|\*)?\s*(\d+)\b",     # "truss 3"
        r"\b(\d+)\s*(?:waves?|zigs?|zags?)\b",# "5 waves"
        r"\b(\d+)\s*(?:panels?|bays?)\b",     # "4 panels"
        r"\b(\d+)\s*(?:repeats?|repeat)\b",   # "3 repeats"
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            try:
                n = int(m.group(1))
                if n > 0:
                    return n
            except ValueError:
                pass
    return 1


def _infer_shape_and_bend_type(
    location: Optional[str],
    description: Optional[str],
    hook_left: Optional[str],
    hook_right: Optional[str],
) -> Tuple[str, str]:
    """
    Infer fabrication shape labels from location/description/hooks.

    Output BendType numbers match the Vista Steel bend chart:
      "2"  — any bar with one or more 90° bends (right-angle OR U-bar).
             Distinction is in the dimensions: right-angle has A+B only (no G);
             U-bar has A+B+G.
      "0"  — straight bar, no bends.

    The internal BendChartType (used separately for JIP deduction lookup) still
    distinguishes "1" (one bend) from "2" (two bends) so deductions are correct.
    """
    text = f"{location or ''} {description or ''}".lower()
    h_left = str(hook_left or "").lower()
    h_right = str(hook_right or "").lower()
    _no_leg = {"", "none", "0-0", "0"}
    has_left = h_left not in _no_leg
    has_right = h_right not in _no_leg

    # Spiral bars are a separate shop shape family. Keep them explicit so
    # exported BendType is "SPI" (not straight/0).
    if "spiral" in text:
        return "spiral", "SPI"

    # U-shaped support elements (standees, hairpins): two legs, bend type 2.
    if any(tok in text for tok in ["standee", "hairpin", "support pin", "support pins", "chair"]):
        return "u_bar", "2"

    # Hook dimensions are more specific than description text — check them first.
    # A bar with hooks on both ends is physically U-shaped regardless of how it's described.
    if has_left and has_right:
        return "u_bar", "2"       # Two legs → U-bar (A + B + G)
    if has_left or has_right:
        return "right_angle", "2" # One leg  → right-angle (A + B)

    # Description-based fallback for bars without explicit hook dimensions.
    is_pure_footing = "footing" in text and "mat" not in text
    if "dowel" in text or is_pure_footing:
        return "right_angle", "2"

    return "straight", "0"


def _normalize_bar_row(bar: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize a calculated bar row to deterministic fabrication fields.

    Goals:
    - canonical bar size token (#N)
    - integer quantity string safety
    - stable cut-length representation
    - shape / bend-type labels for Milestone 6 outputs
    """
    b = dict(bar)

    # Canonical bar-size token keeps downstream grouping/scoring stable.
    norm_size = _normalize_bar_size(b.get("bar_size"))
    if norm_size:
        b["bar_size"] = norm_size

    # Quantity should always be an integer piece count.
    try:
        b["quantity"] = int(round(float(b.get("quantity", 0) or 0)))
    except (TypeError, ValueError):
        b["quantity"] = 0

    # Keep "length" as the geometry leg (e.g., gut length A), and compute
    # fabrication cut lengths in dedicated fields.
    # This avoids the old confusion where length and cut_length were identical
    # even when hooks/tails existed.
    raw_len_text = b.get("length")
    len_in = _length_text_to_inches(raw_len_text)
    if len_in is not None:
        # Canonicalize text but preserve semantic meaning as the main bar leg.
        b["length"] = _format_inches_as_cut_length(len_in)

    shape, bend = _infer_shape_and_bend_type(
        location=b.get("location"),
        description=b.get("description"),
        hook_left=b.get("hook_left"),
        hook_right=b.get("hook_right"),
    )
    b["bar_shape"] = shape
    b["bend_type"] = bend

    # Bend chart representation (requested output format)
    bend_chart_type = _infer_bend_chart_type(
        location=b.get("location"),
        description=b.get("description"),
        hook_left=b.get("hook_left"),
        hook_right=b.get("hook_right"),
    )
    b["bend_chart_type"] = bend_chart_type

    left_in = _length_text_to_inches(b.get("hook_left")) or 0.0
    right_in = _length_text_to_inches(b.get("hook_right")) or 0.0
    main_in = len_in or 0.0

    # Dimension labels (SCS / Vista Steel bend chart convention):
    #
    # The SCS "TYPICAL BAR BENDS" sheet defines the standard label assignment:
    #   A  — SHORT first leg (hook arm / tail).  Absent for straight bars.
    #   B  — LONG main body / gut length.  Always the primary straight dimension.
    #         For a straight bar (no bends) B is the entire cut length and A is null.
    #   G  — second short leg (opposite hook arm).  U-bars only.
    #
    # Previous code had A and B swapped (A was the long span, B the hook) which
    # caused straight bars to be marked as "A = 10'-0"" instead of "B = 10'-0"".
    first_leg_in  = left_in if left_in > 0 else (right_in if right_in > 0 and shape != "u_bar" else 0.0)
    second_leg_in = right_in if shape == "u_bar" else 0.0

    if bend_chart_type == "SPI":
        # Spiral mapping requested by detailing workflow:
        #   A = spiral height
        #   B = outside diameter (OD)
        #   C = pitch
        #
        # In current extraction:
        # - OD usually lands in "length"
        # - pitch usually lands in "spacing"
        # - height is sometimes unavailable, so we leave A null unless present.
        spacing_in = _length_text_to_inches(b.get("spacing")) or 0.0
        dim_a_in = _length_text_to_inches(b.get("dim_a")) or 0.0
        b["dim_a"] = _format_inches_with_step(dim_a_in, step_in=0.25) if dim_a_in > 0 else None
        b["dim_b"] = _format_inches_with_step(main_in, step_in=0.25) if main_in > 0 else None
        b["dim_c"] = _format_inches_with_step(spacing_in, step_in=0.25) if spacing_in > 0 else None
        b["dim_g"] = None
    else:
        # A = short hook arm (null for straight bars)
        b["dim_a"] = _format_inches_with_step(first_leg_in, step_in=0.25) if first_leg_in > 0 else None
        # B = long main body / total length for straight bars
        b["dim_b"] = _format_inches_with_step(main_in, step_in=0.25) if main_in > 0 else None
        # For chart types 3/4 we expose the second leg as C (common shop notation).
        if bend_chart_type in {"3", "4"} and right_in > 0:
            b["dim_c"] = _format_inches_with_step(right_in, step_in=0.25)
        else:
            b["dim_c"] = None
        # G = second hook arm — ONLY for u_bar (two-legged bars); null for right_angle / straight.
        b["dim_g"] = _format_inches_with_step(second_leg_in, step_in=0.25) if second_leg_in > 0 else None

    # Cut lengths:
    # - cut_length_raw   = estimated cut length  (before bend deductions)
    #     u_bar      → B + A + G  (body + both legs)
    #     right_angle → B + A     (body + one hook leg)
    #     straight   → B only     (no bends, no deduction)
    # - cut_length_final = fabricator cut length = raw − JIP deduction
    if shape == "u_bar":
        cut_raw_in = main_in + left_in + right_in
    elif shape == "right_angle":
        cut_raw_in = main_in + (left_in if left_in > 0 else right_in)
    else:
        cut_raw_in = main_in
    # Spiral bars are exported as SPI; we skip generic bend-table deduction
    # here because spiral cut-length math needs full turn geometry inputs.
    jip_in = 0.0 if bend_chart_type == "SPI" else _bend_reduction_inches(b.get("bar_size"), bend_chart_type)
    if bend_chart_type == "stirrup_per_90":
        # Stirrup table values are per 90-degree bend; multiply by bend count.
        bend_count = _estimate_stirrup_90_bend_count(
            location=b.get("location"),
            description=b.get("description"),
        )
        jip_in = jip_in * bend_count
    elif bend_chart_type == "truss":
        # Truss reductions are per repeated truss bend segment/pattern.
        truss_count = _estimate_truss_bend_count(
            location=b.get("location"),
            description=b.get("description"),
        )
        jip_in = jip_in * truss_count
    cut_final_in = max(0.0, cut_raw_in - jip_in)

    # ── Cut length export (Step 7) ────────────────────────────────────────────
    #
    # Two distinct values the estimator/detailer always needs:
    #
    #   estimated_cut_length  = geometric sum of all legs BEFORE bend deductions
    #       • U-bar      → A + B + G
    #       • Right-angle → A + B   (G=0 for single-leg bars)
    #       • Straight   → A only
    #
    #   fabricator_cut_length = estimated_cut_length − JIP bend deduction
    #       This is what the fabricator actually cuts.
    #
    # Both are stored under primary names AND backward-compat aliases so
    # existing CSV export and scoring logic is unaffected.
    # ─────────────────────────────────────────────────────────────────────────
    b["jip_deduction"] = _format_inches_with_step(jip_in, step_in=0.25) if jip_in > 0 else "0-0"

    # Primary names (schema v2)
    b["estimated_cut_length"] = _format_inches_with_step(cut_raw_in, step_in=0.25) if cut_raw_in > 0 else None
    b["fabricator_cut_length"] = _format_inches_with_step(cut_final_in, step_in=0.25) if cut_final_in > 0 else None

    # Backward-compat aliases — kept so export/barlist_csv columns still work.
    b["cut_length_raw"] = b["estimated_cut_length"]
    b["cut_length_final"] = b["fabricator_cut_length"]
    b["cut_length"] = b["fabricator_cut_length"] or b["estimated_cut_length"] or raw_len_text
    return b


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
    - fixed_qty bars can omit spacing because quantity is taken directly from callout.
    """
    # fixed_qty bars are explicitly counted in the drawing and can still be
    # valid when one structural dimension is missing. We only require at least
    # one usable dimension here; detailed length fallback happens later.
    if bar_type == "fixed_qty":
        if length_inches <= 0 and width_inches <= 0:
            return True, "invalid_dimensions_fixed_qty"
        return False, None

    if length_inches <= 0 or width_inches <= 0:
        return True, "invalid_dimensions"
    if bar_type not in ("perimeter", "fixed_qty") and spacing_inches <= 0:
        return True, "invalid_spacing"
    # Guard against cover-dimension annotations mis-read as bar spacing.
    # True bar spacing is never ≤ 2in; values ≤ 2in are almost certainly a
    # concrete-cover or clear-distance note (e.g., "2" CLR", "1½" COVER").
    if bar_type == "grid" and 0 < spacing_inches <= 2:
        return True, "spacing_too_small_likely_cover_notation"
    return False, None


def _extract_length_hint_inches(notes: Optional[str]) -> int:
    """
    Recover a bar-length hint from callout note text.

    Why this exists:
    - Some fixed-qty callouts provide explicit lengths in notes while one
      structure dimension is missing.
    - This keeps counted bars from being dropped just because width/length is
      partially missing.
    """
    if not notes:
        return 0
    txt = str(notes)

    # Prefer feet-inches pattern near common notations.
    m_dash = re.search(r"\b(\d+)\s*-\s*(\d+(?:\.\d+)?)\b", txt)
    if m_dash:
        try:
            ft = float(m_dash.group(1))
            inch = float(m_dash.group(2))
            return int(round(ft * 12 + inch))
        except ValueError:
            pass

    # Fallback to parser for verbose forms (e.g., 1'-6", 9ft 6in).
    return parse_dimension(txt)


def _recover_grid_width_hint_inches(notes: Optional[str]) -> int:
    """
    Recover missing width for grid callouts from note text.

    Target use-cases:
    - Pipe encasement notes with explicit pipe size ("24in RCP")
    - Spiral/dia notes ("Ø1'-6\" spiral")

    Guardrail:
    - This is only used when structure width is missing.
    - We prefer diameter-style tokens first to avoid pulling unrelated numbers.
    """
    if not notes:
        return 0
    txt = str(notes)

    # Handle common diameter format "Ø1'-6"" explicitly.
    m_ft_in = re.search(r"[Øø]\s*(\d+)\s*['’]\s*-\s*(\d+(?:\.\d+)?)", txt)
    if m_ft_in:
        try:
            ft = float(m_ft_in.group(1))
            inch = float(m_ft_in.group(2))
            v = int(round(ft * 12 + inch))
            if v > 0:
                return v
        except ValueError:
            pass

    # Diameter symbols and dia keywords (common in cage/pipe notes).
    dia_patterns = [
        r"[Øø]\s*(\d+\s*-\s*\d+(?:\.\d+)?)",
        r"[Øø]\s*(\d+(?:\.\d+)?)\s*(?:IN|\"|FT|')",
        r"\b(?:DIA|DIAMETER)\s*[:=]?\s*(\d+\s*-\s*\d+(?:\.\d+)?)",
        r"\b(?:DIA|DIAMETER)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:IN|\"|FT|')",
    ]
    for p in dia_patterns:
        m = re.search(p, txt, re.IGNORECASE)
        if m:
            v = parse_dimension(m.group(1))
            if v > 0:
                return v

    # Pipe size patterns ("24in RCP", "18\" PIPE").
    pipe_patterns = [
        r"\b(\d+(?:\.\d+)?)\s*(?:IN|\"|INCH|INCHES)\s*(?:RCP|PIPE)\b",
        r"\b(?:RCP|PIPE)\s*(\d+(?:\.\d+)?)\s*(?:IN|\"|INCH|INCHES)\b",
    ]
    for p in pipe_patterns:
        m = re.search(p, txt, re.IGNORECASE)
        if m:
            v = parse_dimension(f"{m.group(1)}in")
            if v > 0:
                return v

    return 0


def _is_non_rebar_hardware_callout(rebar_callout: Dict[str, Any]) -> bool:
    """
    Detect hardware/anchor callouts that should not be treated as rebar bars.

    This prevents false bar rows from texts like:
    - anchor rods
    - hex nuts / washers / bolts
    """
    text = " ".join(
        str(rebar_callout.get(k) or "").lower()
        for k in ("notes", "location", "description", "evidence_text")
    )
    hardware_tokens = [
        "anchor rod",
        "anchor bolt",
        "hex nut",
        "washer",
        "lock washer",
        "flat washer",
        "bolt",
        "threaded rod",
        # Seismic hooks are bend details on bar ends, not separate bar callouts.
        # They describe the hook geometry of the vertical bars rather than a
        # distinct bar quantity. Including them produces false rows.
        "seismic hook",
        # Concrete pourback / grout notes are construction-process annotations,
        # not rebar callouts. They have no bar size or quantity.
        "pourback",
        "grout",
        "pour-back",
    ]
    return any(tok in text for tok in hardware_tokens)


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
        # Normalize first so pruning decisions run on canonical values.
        nb = _normalize_bar_row(bar)
        qty = int(nb.get("quantity", 0) or 0)
        length_text = str(nb.get("length", "") or "")
        if qty <= 0:
            continue
        if _is_zero_length(length_text):
            continue
        valid_bars.append(nb)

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

    # Guard: double-mat standees/hairpins are spaced horizontally (each way or transverse)
    # across the slab — their spacing_direction is NEVER "vertical".
    # A "vertical" spacing_direction means the bar runs along a cage height (vertical
    # longitudinal bar) and must NOT have its length overridden by the slab-standee formula
    # even if the LLM mislabeled the location as "standees".
    sd = str(rebar_callout.get("spacing_direction") or "").lower()
    if "vertical" in sd:
        logger.info(
            "Skipping standee/hairpin height override for vertical-direction bar (likely cage vertical): %s",
            rebar_callout.get("location"),
        )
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


def _is_support_location(location: str) -> bool:
    """Determine if a callout is a double-mat support element (standee, hairpin, etc.)."""
    loc = location.lower()
    return any(tok in loc for tok in ["standee", "hairpin", "support pin", "support pins", "chair"])


def _is_hooked_location(location: str) -> bool:
    """Determine if bars at this location get hooks (90° bends)."""
    loc = location.lower()
    # Cage components never get auto-added hooks:
    #   - vertical longitudinal bars (straight up the cage height)
    #   - hoops / closed ties / stirrups (already have their own bend geometry)
    #   - rack braces (straight or U-bar, hooks set by their own shape)
    if any(tok in loc for tok in ['vertical', 'longitudinal', 'hoop', 'tie', 'rack brace', 'cage', 'stirrup']):
        return False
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


def _get_hook_lengths(
    location: str,
    bar_size: Optional[str] = None,
    hook_info: Optional[str] = None,
    notes: Optional[str] = None,
) -> Tuple[str, str]:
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

    # Conservative guardrail for directional bars in collar/wall/section details:
    # when notes explicitly describe a directional run (transverse/longitudinal)
    # and do NOT mention hooks, we keep bars straight. This prevents false
    # top-mat hook inference on sheets where "TOP TRANSV" is about layer
    # position, not fabrication bends.
    #
    # Why this is safe:
    # - We still honor explicit hook_info above.
    # - We only suppress auto-hooks for strongly directional notes.
    # - Existing footing/dowel logic remains unchanged.
    note_text = str(notes or "").lower()
    has_directional_note = any(tok in note_text for tok in ("transverse", "transv", "longitudinal", "long"))
    mentions_hook = any(tok in note_text for tok in ("hook", "std hook", "90"))
    if has_directional_note and not mentions_hook:
        return ('none', 'none')

    if _is_footing_dowel(location):
        return ('2-0', '2-0')
    elif _is_hooked_location(location):
        # Calculate standard ACI 90-degree hook (approx 12 * db)
        # Default to 10" if calculation fails, but try to be precise.
        dia = _bar_diameter_in(bar_size)
        # Round up to nearest inch for standard hook
        hook_len = int(math.ceil(12.0 * dia))
        hook_str = f"0-{hook_len}"
        return (hook_str, hook_str)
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

    # Spacing fallback:
    # - use explicit structured spacing first
    # - recover from callout text when missing
    # - keep a stable default for legacy behavior
    spacing_str = rebar_callout.get('spacing', '12in')
    if spacing_str is None or str(spacing_str).strip().lower() in {"", "none", "null"}:
        recovered_spacing = _recover_spacing_text_from_callout(rebar_callout)
        spacing_str = recovered_spacing if recovered_spacing else '12in'
    spacing_inches = parse_spacing(spacing_str)

    spacing_direction = rebar_callout.get('spacing_direction', 'each way')
    # If LLM returns "bar_size": null, rebar_callout.get('bar_size', '#4') returns None
    # (the default only fires when the key is absent, not when the value is None).
    # Fall back to '#4' so null-bar_size rows still appear in the barlist instead of
    # being dropped by the regression scorer (which skips rows with empty BarSize).
    bar_size = rebar_callout.get('bar_size') or '#4'
    location = rebar_callout.get('location', 'mat')
    bar_type = rebar_callout.get('bar_type', 'grid')
    hook_info = rebar_callout.get('hook_type')
    thickness_str = dimensions.get('thickness')
    thickness_inches = parse_dimension(thickness_str) if thickness_str else 0

    # Missing-dimension recovery for grid callouts:
    # Some details omit explicit structure width but include pipe/diameter size
    # in callout notes (e.g., "24in RCP", "Ø1'-6\" spiral").
    # We use this only when width is currently missing.
    if bar_type == 'grid' and width_inches <= 0:
        width_hint = _recover_grid_width_hint_inches(rebar_callout.get('notes'))
        if width_hint > 0:
            width_inches = width_hint

    # For vertical cage callouts, some drawings store height under thickness.
    # Use that as length fallback so vertical bars/spirals are not discarded.
    if str(spacing_direction or "").lower() == "vertical" and length_inches <= 0 and thickness_inches > 0:
        length_inches = thickness_inches

    # Skip non-rebar hardware lines (anchors/nuts/washers) deterministically.
    if _is_non_rebar_hardware_callout(rebar_callout):
        logger.info(
            "Skipping non-rebar hardware callout for '%s': %s",
            structure_label or structure_ref or "unknown_structure",
            (rebar_callout.get("notes") or "")[:120],
        )
        return None

    # Handle None values for string fields
    if spacing_direction is None:
        spacing_direction = 'each way'
    if location is None:
        location = 'mat'

    # Skip callouts where ALL three key fields are null — these are "ghost" rows
    # where the LLM could not determine any bar information (e.g., notes say
    # "No rebar callout visible" but the structure was still returned).
    # Allowing these produces noise bars calculated from default spacing/dimensions.
    _raw_bar_size = rebar_callout.get('bar_size')
    _raw_quantity = rebar_callout.get('quantity')
    _raw_spacing = rebar_callout.get('spacing')
    if _raw_bar_size is None and _raw_quantity is None and _raw_spacing is None:
        logger.info(
            "Skipping ghost callout for '%s' (all key fields null: bar_size/quantity/spacing)",
            structure_label or structure_ref or "unknown_structure",
        )
        return None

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

    # Collar details are typically straight counted bars unless the sheet
    # explicitly calls out hooks. Prevent generic top-mat hook inference here.
    structure_text = f"{structure_ref or ''} {structure_label or ''}".lower()
    is_collar_structure = "collar" in structure_text
    if is_collar_structure and (hook_info is None or str(hook_info).strip().lower() in {"", "none", "null"}):
        hook_left, hook_right = ('none', 'none')
    else:
        hook_left, hook_right = _get_hook_lengths(
            location=location,
            bar_size=bar_size,
            hook_info=hook_info,
            notes=rebar_callout.get('notes'),
        )

    dims_display = f"{length_str.replace('-', 'ft ')}in x {width_str.replace('-', 'ft ')}in"

    is_each_way = ('each way' in spacing_direction.lower() or
                   'ea way' in spacing_direction.lower() or
                   'ew' == spacing_direction.lower().strip() or
                   'e.w.' in spacing_direction.lower())

    # --- FIXED-QTY BARS: quantity stated explicitly in the drawing ---
    # Used for "double mat EW" bars, explicit bar counts, quantity-specified elements.
    # The LLM extracts the stated qty; we use it directly without spacing-based formula.
    if bar_type == 'fixed_qty':
        qty = int(rebar_callout.get('quantity') or 0)
        if qty <= 0:
            # Continuous spirals are always a single piece of steel regardless of turns/pitch.
            # Prompt rule 19(a) says quantity=1, but LLM sometimes returns null.
            # Recover: if the location or notes mentions spiral/continuous spiral, default qty=1.
            loc_notes = f"{location} {rebar_callout.get('notes') or ''}".lower()
            if any(tok in loc_notes for tok in ['spiral', 'cont. spiral', 'continuous spiral']):
                qty = 1
                logger.info(
                    "Defaulting spiral fixed_qty to 1 for '%s' (LLM returned null quantity)",
                    structure_label or structure_ref or "unknown_structure",
                )
            else:
                logger.info(
                    "Skipping fixed_qty callout for '%s': quantity=%s",
                    structure_label or structure_ref or "unknown_structure",
                    rebar_callout.get('quantity'),
                )
                return None

        # Determine bar length from spacing_direction (which axis the bars run along).
        # "longitudinal" / "length"  → bars span the LENGTH → length = WIDTH - clearance
        # "transverse"  / "width"    → bars span the WIDTH  → length = LENGTH - clearance
        # "vertical" + "longitudinal/vertical" location
        #                            → cage vertical bars run the cage HEIGHT → use length/thickness
        # "vertical" + hoop/tie location
        #                            → hoop cut-length from cage WIDTH cross-section
        # "horizontal"               → bars span the LENGTH
        # "each way" or default      → use width as perpendicular (matches grid each-way logic)
        sd = str(spacing_direction or '').lower()
        loc_lower = str(location or '').lower()

        # ── Rack brace: diagonal U-bar for cage X-braces ──────────────────────
        # Square/rectangular cage: gut = sqrt(A² + B²) − 2 × bar_diameter
        # Round cage:              gut = ring_diameter  − 2 × bar_diameter
        # The rack brace is a U-bar spanning the cage cross-section (corner-to-corner
        # for square, or diameter for round).
        #
        # Per Vista Steel engineering notes (Dane Rios):
        #   #N bar diameter = N/8 inches  (e.g. #4 → 0.5 in, #3 → 0.375 in)
        #
        # Dimension conventions in the LLM prompt (Example 10 / cage callouts):
        #   dimensions.length   = cage cross-section dim (length or diameter)
        #   dimensions.width    = cage cross-section dim (width or diameter — same as length for round)
        #   dimensions.thickness = cage HEIGHT (always the vertical embedment / cage length)
        #
        # Round vs square detection: check callout notes for "round".
        # Default (no keyword) → square/rectangular cage (Pythagorean diagonal).
        if 'rack brace' in loc_lower:
            bar_diam = _bar_diameter_in(bar_size)
            notes_lower = str(rebar_callout.get('notes') or '').lower()
            cross_a = width_inches    # one cross-section dimension (width or diameter)
            cross_b = length_inches   # other cross-section dimension (length; NOT thickness)
            is_round = 'round' in notes_lower
            if not is_round and cross_a > 0 and cross_b > 0:
                # Square or rectangular cage — diagonal gut via Pythagorean theorem.
                gut_in = math.sqrt(cross_a ** 2 + cross_b ** 2) - 2.0 * bar_diam
            elif cross_a > 0:
                # Round cage (or square with only one cross-section dim given):
                # gut = ring diameter minus 2 bar diameters.
                gut_in = cross_a - 2.0 * bar_diam
            else:
                gut_in = 0.0
            gut_in = max(0.0, gut_in)
            leg_in = cross_a if cross_a > 0 else cross_b   # legs = cage cross-section width
            gut_ft, gut_in_rem = divmod(int(round(gut_in)), 12)
            gut_str = format_length(gut_ft, gut_in_rem)
            leg_ft, leg_in_rem = divmod(int(round(leg_in)), 12)
            leg_str = format_length(leg_ft, leg_in_rem)
            marks = bar_marks or []
            mark = marks[0] if marks else 'auto'
            return _prune_invalid_bars({
                'structure_ref': structure_ref,
                'structure_label': structure_label,
                'structure_dimensions': dims_display,
                'bars': [{
                    'quantity': qty,
                    'bar_size': bar_size,
                    'length': gut_str,      # gut of U-bar (the diagonal distance)
                    'hook_left': leg_str,   # one leg of the U
                    'hook_right': leg_str,  # opposite leg (symmetric)
                    'location': location,
                    'spacing': spacing_str,
                    'bar_mark': mark,
                    'description': f"rack brace (gut={gut_str}, legs={leg_str})",
                    'row_bbox': rebar_callout.get('row_bbox'),
                }]
            })

        if 'transverse' in sd or 'width' in sd:
            primary_dim = length_inches
            fallback_dim = width_inches
        elif 'vertical' in sd and any(tok in loc_lower for tok in [
            # "verts" is common shorthand in cage drawings (e.g., "5 #5 verts").
            # Using the substring "vert" intentionally catches both "vertical"
            # and "verts" without relying on one exact spelling.
            'vert', 'longitudinal',
            # Keep existing recovery tokens for mis-labeled cage rows.
            'standee', 'hoop', 'ring', 'tie', 'spiral', 'stirrup',
            # Some rows only say "cage verticals"/"cage bars" in location text.
            'cage',
        ]):
            # Cage bars that run or are spaced along the cage HEIGHT:
            #   - vertical/longitudinal: bars run full cage height
            #   - standees mislabeled as vertical: same height span
            #   - hoop/ring/tie/spiral/stirrup: spacing counted over cage height
            # All use length or thickness (cage height dimension) as the span.
            primary_dim = length_inches if length_inches > 0 else thickness_inches
            fallback_dim = width_inches
        else:
            # longitudinal / horizontal / each way / default:
            # perpendicular (bar cut-length) is the width
            primary_dim = width_inches
            fallback_dim = length_inches

        # Robust fallback order for fixed-qty:
        # 1) preferred perpendicular dimension from spacing direction
        # 2) alternate known dimension if preferred is missing
        # 3) explicit length token in notes text
        length_basis = primary_dim if primary_dim > 0 else fallback_dim
        if length_basis <= 0:
            length_basis = _extract_length_hint_inches(rebar_callout.get("notes"))
        if length_basis <= 0:
            logger.info(
                "Skipping fixed_qty callout for '%s': no usable length basis",
                structure_label or structure_ref or "unknown_structure",
            )
            return None

        bar_ft, bar_in = calculate_bar_length(length_basis)
        bar_length = format_length(bar_ft, bar_in)

        marks = bar_marks or []
        mark = marks[0] if marks else 'auto'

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
                    'description': f"{location} (fixed qty={qty})"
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
        # Support elements (standees, hairpins) placed "each way" form a 2D point
        # grid, not two parallel rows of bars.  Their total piece count =
        # ceil(length_dim / spacing) × ceil(width_dim / spacing).
        # We emit ONE bar row so the count matches the fabricator's tally sheet.
        if _is_support_location(location):
            qty_2d = (
                calculate_bar_quantity(eff_length, spacing_inches)
                * calculate_bar_quantity(eff_width, spacing_inches)
            )
            mark = bar_marks[0] if bar_marks else 'auto'
            # Build entry WITHOUT pruning first — the length placeholder '0-0'
            # will be replaced by _apply_support_height_rule before we prune.
            raw_entry = {
                'structure_ref': structure_ref,
                'structure_label': structure_label,
                'structure_dimensions': dims_display,
                'bars': [
                    {
                        'quantity': qty_2d,
                        'bar_size': bar_size,
                        'length': '1-0',   # safe non-zero placeholder; replaced below
                        'hook_left': 'none',
                        'hook_right': 'none',
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'description': f"{location} @{spacing_str} EW"
                    }
                ]
            }
            # Support height rule overrides the placeholder with the real standee height.
            entry = _apply_support_height_rule(
                entry=raw_entry,
                dimensions=dimensions,
                rebar_callout=rebar_callout,
                mat_top_bar_size=mat_top_bar_size,
                mat_bottom_bar_size=mat_bottom_bar_size,
            )
            return _prune_invalid_bars(entry) if entry else None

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

        # Square-slab combine rule: when both directions produce identical bar
        # lengths (length == width), the fabricator convention is to report
        # all EW pieces as a single line item (total = dir1 + dir2).  This
        # matches gold barlists that show e.g. "8 #4" for a 3'-6"×3'-6" slab
        # @12" EW instead of two rows of "4 #4".
        if len_dir1 == len_dir2:
            logger.info(
                "Square-slab grid combine: merging two EW directions into one "
                "row (%d + %d = %d %s) for '%s' loc='%s'.",
                qty_dir1, qty_dir2, qty_dir1 + qty_dir2, bar_size,
                structure_label or structure_ref or "unknown", location,
            )
            entry = _prune_invalid_bars({
                'structure_ref': structure_ref,
                'structure_label': structure_label,
                'structure_dimensions': dims_display,
                'bars': [
                    {
                        'quantity': qty_dir1 + qty_dir2,
                        'bar_size': bar_size,
                        'length': len_dir1,
                        'hook_left': hook_left,
                        'hook_right': hook_right,
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': bar1_mark,
                        'description': f"{location} @{spacing_str} EW"
                    }
                ]
            })
        else:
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
        # One direction only — use spacing_direction to pick counting vs spanning axis.
        #
        # Convention:
        #   "transverse" / "width": bars run across the width of the structure.
        #       → count how many fit along the LENGTH (rings / tie sets).
        #       → each bar spans the WIDTH dimension.
        #   "longitudinal" / "length" / default: bars run along the length.
        #       → count how many fit across the WIDTH (bar rows in cross-section).
        #       → each bar spans the LENGTH dimension.
        #
        # Why this matters: for linear structures (pipe encasements, long walls)
        # the length can be hundreds of feet while the width is only a few feet.
        # Using width for qty (old default) gave ~5 bars for a 2070-LF pipe with
        # @12oc ties — correct is ~2070 tie rings.
        sd_lower = str(spacing_direction or '').lower()
        if 'transverse' in sd_lower or 'width' in sd_lower:
            # Transverse: count tie rings along the length, each bar spans the width.
            qty = calculate_bar_quantity(eff_length, spacing_inches)
            bar_feet, bar_inches = calculate_bar_length(width_inches)
        elif 'vertical' in sd_lower:
            # Vertical: hoops / ties spaced along the cage HEIGHT (the "length" dimension
            # of the cage element).  Each hoop's cut-length is derived from the cage
            # cross-section width.  This mirrors "transverse" logic but on the vertical axis.
            count_dim = (length_inches if length_inches > 0
                         else (thickness_inches if thickness_inches > 0
                               else eff_width))
            qty = calculate_bar_quantity(count_dim, spacing_inches)
            bar_feet, bar_inches = calculate_bar_length(width_inches)
        else:
            # Longitudinal or default: count bar rows across the width, each bar runs the length.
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


def _extract_marks_from_text(text: Optional[str]) -> List[str]:
    """
    Recover bar marks from free text (deterministic regex only).

    Why this exists:
    - Mark F1 is currently limited by missing `bar_marks` in some LLM outputs.
    - We already have high-quality text snippets in callout fields (notes/evidence).
    - A conservative regex recovery pass can boost mark coverage without
      introducing another model call.

    Supported examples:
    - "MK 500"
    - "MARK 500/501"
    - "mk A401, A402"
    """
    if not text:
        return []
    t = str(text).upper()

    found: List[str] = []

    # Pattern 1: explicit MK/MARK prefixes with one or more slash/comma-separated marks.
    # We intentionally require 3-4 digit core tokens to avoid matching dimensions.
    for m in re.finditer(
        r"\b(?:MK|MARK)\s*[:#-]?\s*([A-Z]?\d{3,4}(?:\s*[/,&]\s*[A-Z]?\d{3,4})*)",
        t,
    ):
        block = m.group(1)
        for tok in re.split(r"[/,&\s]+", block):
            tok = tok.strip().upper()
            if re.fullmatch(r"[A-Z]?\d{3,4}", tok):
                found.append(tok)

    # Pattern 2: standalone A###/A#### style marks sometimes appear without MK prefix.
    for tok in re.findall(r"\b[A-Z]\d{3,4}\b", t):
        found.append(tok.strip().upper())

    # Pattern 3: numeric marks that appear in explicit mark contexts.
    #
    # Why this exists:
    # - Some sheets emit marks as plain numbers in notes, e.g.:
    #   "813 spacing", "814 SPACING", "MARK 811", "MK 813 AT SIDE".
    # - We do NOT want to treat every 3-4 digit number as a mark because
    #   that would incorrectly capture weights and dimensions.
    # - Therefore, we only accept numeric tokens when they are adjacent
    #   to strong mark words ("MARK", "MK", "SPACING", "AT SIDE", etc).
    #
    # Accepted examples:
    # - "813 spacing" -> 813
    # - "MARK 811" -> 811
    # - "811 at side" -> 811
    #
    # Rejected examples (by design):
    # - "284 lbs total" (no mark-context word near the number)
    # - "35-6 length" (dimension context, not mark context)
    numeric_context_patterns = [
        r"\b(?:MARK|MK)\s*[:#-]?\s*(\d{3,4})\b",
        r"\b(\d{3,4})\s*(?:SPACING|SPC)\b",
        r"\b(\d{3,4})\s*(?:AT\s+SIDE|AT\s+TOP|AT\s+BOTTOM|AT\s+BOT)\b",
    ]
    for pattern in numeric_context_patterns:
        for m in re.finditer(pattern, t):
            tok = m.group(1).strip().upper()
            if re.fullmatch(r"\d{3,4}", tok):
                found.append(tok)

    # Keep deterministic ordering + de-duplication.
    out: List[str] = []
    seen = set()
    for mk in found:
        if mk not in seen:
            seen.add(mk)
            out.append(mk)
    return out


def _recover_bar_marks_for_callout(callout: Dict[str, Any]) -> List[str]:
    """
    Recover missing callout marks from available callout text fields.

    Guardrail:
    - We only recover when parsed `bar_marks` is empty.
    - We do not fabricate synthetic IDs; we only extract explicit mark-like tokens.
    """
    marks = callout.get("bar_marks", [])
    if marks:
        # Normalize existing marks for stability.
        norm = []
        seen = set()
        for raw in marks:
            mk = str(raw or "").strip().upper()
            if re.fullmatch(r"[A-Z]?\d{3,4}", mk) and mk not in seen:
                seen.add(mk)
                norm.append(mk)
        if norm:
            return norm

    text_fields = [
        callout.get("bar_mark"),      # some models return singular bar_mark
        callout.get("notes"),
        callout.get("evidence_text"),
        callout.get("description"),
        callout.get("location"),
        callout.get("spacing_direction"),
    ]
    recovered: List[str] = []
    for txt in text_fields:
        recovered.extend(_extract_marks_from_text(txt))

    # deterministic unique
    out: List[str] = []
    seen = set()
    for mk in recovered:
        if mk not in seen:
            seen.add(mk)
            out.append(mk)
    return out


def _mark_signature(callout: Dict[str, Any]) -> Tuple[str, str, str]:
    """
    Build a deterministic callout signature for cross-callout mark propagation.

    Signature dimensions:
    - bar_size (normalized)
    - spacing (lowercased string)
    - location (lowercased string)

    Why this exists:
    - Many drawings repeat one mark in one callout and omit it in sibling
      callouts that share the same core rebar spec.
    - We can safely propagate marks inside a structure only when core spec
      matches exactly.
    """
    size_norm = _normalize_bar_size(callout.get("bar_size")) or str(callout.get("bar_size") or "").strip().upper()
    spacing = str(callout.get("spacing") or "").strip().lower()
    location = str(callout.get("location") or "").strip().lower()
    return (size_norm, spacing, location)


def _propagate_marks_within_structure(callouts: List[Dict[str, Any]]) -> List[List[str]]:
    """
    Recover marks for each callout, then propagate within same-signature groups.

    Output contract:
    - Returns list of mark lists aligned to `callouts` order.

    Deterministic rule:
    - If a callout has no marks, reuse marks from other callouts in the same
      signature group (bar_size + spacing + location).
    - If group has no known marks, keep empty list (later becomes `auto`).
    """
    recovered_per_callout: List[List[str]] = []
    for c in callouts:
        recovered_per_callout.append(_recover_bar_marks_for_callout(c))

    # Build signature -> union of recovered marks from that signature.
    signature_marks: Dict[Tuple[str, str, str], List[str]] = {}
    for c, marks in zip(callouts, recovered_per_callout):
        sig = _mark_signature(c)
        if sig not in signature_marks:
            signature_marks[sig] = []
        for mk in marks:
            if mk not in signature_marks[sig]:
                signature_marks[sig].append(mk)

    # Fill empty mark lists from same-signature group marks.
    filled: List[List[str]] = []
    for c, marks in zip(callouts, recovered_per_callout):
        if marks:
            filled.append(marks)
            continue
        sig = _mark_signature(c)
        group_marks = signature_marks.get(sig, [])
        filled.append(group_marks[:] if group_marks else [])
    return filled


def _is_collar_structure(structure_ref: Optional[str], structure_label: Optional[str]) -> bool:
    """
    Detect collar structures for targeted low-risk cleanup rules.

    This keeps special handling scoped only to collar details and avoids
    changing behavior for slabs/walls/other structures.
    """
    txt = f"{structure_ref or ''} {structure_label or ''}".lower()
    return "collar" in txt


def _dedupe_collar_transverse_aliases(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Remove redundant generic "transverse" rows when specific rows exist.

    Why this exists:
    - Collar runs sometimes produce both:
      1) specific rows ("top transverse", "bottom transverse")
      2) generic alias rows ("transverse")
    - These generic rows are duplicates and hurt quantity accuracy.

    Rule (intentionally narrow):
    - Only drop location=="transverse" rows when an equivalent
      top/bottom transverse row already exists in the same structure output.
    - Equivalence uses deterministic fabrication keys:
      (bar_size, quantity, spacing, length)
    - `bar_mark` is intentionally ignored so placeholder "auto" rows are
      removed when a specific marked row exists.
    """
    # Build signatures for specific transverse rows.
    specific_signatures = set()
    for entry in entries:
        for bar in entry.get("bars", []):
            loc = str(bar.get("location") or "").strip().lower()
            if loc in {"top transverse", "bottom transverse"}:
                sig = (
                    str(bar.get("bar_size") or ""),
                    int(bar.get("quantity") or 0),
                    str(bar.get("spacing") or ""),
                    str(bar.get("length") or ""),
                )
                specific_signatures.add(sig)

    if not specific_signatures:
        return entries

    deduped_entries: List[Dict[str, Any]] = []
    for entry in entries:
        kept_bars = []
        for bar in entry.get("bars", []):
            loc = str(bar.get("location") or "").strip().lower()
            if loc == "transverse":
                sig = (
                    str(bar.get("bar_size") or ""),
                    int(bar.get("quantity") or 0),
                    str(bar.get("spacing") or ""),
                    str(bar.get("length") or ""),
                )
                if sig in specific_signatures:
                    # Skip generic alias duplicate.
                    continue
            kept_bars.append(bar)

        if kept_bars:
            e = dict(entry)
            e["bars"] = kept_bars
            deduped_entries.append(e)
    return deduped_entries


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
        structure_entries: List[Dict[str, Any]] = []

        # Traceability fields (Step 3/9): plan_view_ref, governing_detail_ref,
        # section_ref are extracted by the LLM from detail callout bubbles,
        # section references, and sheet cross-references on the drawing.
        # These flow through to every bar row for full auditability.
        _plan_view_ref = structure.get('plan_view_ref')
        _governing_detail_ref = structure.get('governing_detail_ref') or structure_ref
        _section_ref = structure.get('section_ref')
        _source_details = structure.get('source_details')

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
        #
        # Exception: fixed_qty callouts that differ by quantity are NOT
        # duplicates — each one is a distinct explicitly-counted bar group.
        # We include quantity in the key for fixed_qty to preserve them.
        seen_callout_keys: set = set()
        unique_callouts = []
        for callout in rebar_callouts:
            bar_type_val = callout.get('bar_type', 'grid')
            key: tuple
            if bar_type_val == 'fixed_qty':
                key = (
                    bar_type_val,
                    callout.get('bar_size'),
                    callout.get('quantity'),
                    callout.get('spacing_direction'),
                    callout.get('location'),
                )
            else:
                key = (
                    callout.get('bar_size'),
                    callout.get('spacing'),
                    callout.get('spacing_direction'),
                    callout.get('location'),
                    bar_type_val,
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

        # Prefer-explicit rule: when the LLM returns BOTH a grid (null-quantity)
        # callout AND explicit fixed_qty callouts for the same (bar_size, location),
        # discard the grid callout.  This handles a common nondeterminism pattern:
        # the model sometimes emits a grid callout with no explicit count alongside
        # one or more fixed_qty callouts that already capture the same bars from
        # explicit drawing labels. Keeping the grid callout produces extra rows
        # (the grid each-way branch emits TWO rows — one per direction) that inflate
        # the prediction and hurt precision without adding any TP.
        #
        # Safety: we only drop the grid callout when at least one fixed_qty callout
        # with an explicit positive quantity shares the same (bar_size, location).
        _explicit_covered: set = set()
        for c in rebar_callouts:
            if c.get('bar_type') == 'fixed_qty' and (c.get('quantity') or 0) > 0:
                _explicit_covered.add((
                    str(c.get('bar_size') or '').strip().lower(),
                    str(c.get('location') or '').strip().lower(),
                ))
        if _explicit_covered:
            filtered_callouts = []
            for c in rebar_callouts:
                if c.get('bar_type') == 'grid' and c.get('quantity') is None:
                    key = (
                        str(c.get('bar_size') or '').strip().lower(),
                        str(c.get('location') or '').strip().lower(),
                    )
                    if key in _explicit_covered:
                        logger.info(
                            "Dropping grid/null callout for '%s' loc='%s' — "
                            "explicit fixed_qty callout already covers these bars.",
                            structure_label or structure_ref or "unknown",
                            c.get('location'),
                        )
                        continue
                filtered_callouts.append(c)
            rebar_callouts = filtered_callouts

        propagated_marks = _propagate_marks_within_structure(rebar_callouts)
        for callout, bar_marks in zip(rebar_callouts, propagated_marks):
            # Mark recovery pass:
            # - If `bar_marks` is missing/empty, recover explicit "MK xxx" tokens
            #   from callout text fields.
            # - Then propagate marks across same-signature sibling callouts to
            #   reduce unnecessary `auto` fallback.
            # - This is deterministic and cheap, and directly targets low mark F1.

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
                # Inject traceability + bbox into every bar row.
                _row_bbox = callout.get("row_bbox")  # [x,y,w,h] pixels from LLM
                for bar_row in entry.get("bars", []):
                    if _plan_view_ref:
                        bar_row.setdefault("plan_view_ref", _plan_view_ref)
                    if _governing_detail_ref:
                        bar_row.setdefault("governing_detail_ref", _governing_detail_ref)
                    if _section_ref:
                        bar_row.setdefault("section_ref", _section_ref)
                    if _source_details:
                        bar_row.setdefault("source_details", _source_details)
                    if _row_bbox:
                        bar_row.setdefault("row_bbox", _row_bbox)
                structure_entries.append(entry)

        # Collar-only cleanup:
        # remove redundant generic transverse aliases when top/bottom rows exist.
        if _is_collar_structure(structure_ref, structure_label):
            structure_entries = _dedupe_collar_transverse_aliases(structure_entries)

        barlist.extend(structure_entries)

    return barlist
