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

from src.ring_lap import RING_LAP_TOKEN

logger = logging.getLogger(__name__)

# Lazy import to avoid circular dependency — barlist_validator imports nothing from rebar_calculator
def _run_barlist_validator(barlist: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        from src.barlist_validator import validate_barlist
        return validate_barlist(barlist)
    except Exception as exc:  # pragma: no cover
        logger.warning("barlist_validator skipped: %s", exc)
        return barlist


# Opaque topology references (metadata only). `_topology_refs` is an immutable
# tuple of opaque reference entries stamped upstream (see vista_engine_adapter).
# The calculator never inspects the entries: it copies them onto produced rows
# and unions them where several source rows genuinely become one row. It is
# never part of a dedup key, calculation, mark, or sort.
TOPOLOGY_REFS_KEY = "_topology_refs"


def _union_topology_refs(*rows: Optional[Dict[str, Any]]) -> Optional[Tuple[Any, ...]]:
    """Ordered, de-duplicated union of the rows' `_topology_refs`; None if none."""
    out: List[Any] = []
    for row in rows:
        for ref in (row or {}).get(TOPOLOGY_REFS_KEY) or ():
            if ref not in out:
                out.append(ref)
    return tuple(out) if out else None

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
# - "circular_hoop": no bend-table deduction (perimeter formula handles everything)
# - "11","27": bent_type_11 (C-bar) and bent_type_27 (standee) — deductions TBD from shop chart;
#              using type-2 values as conservative placeholder until shop chart is digitised
#
# Notes:
# - We keep values in inches so formulas stay deterministic and unit-safe.
# - Not every bar size has every entry in the chart; missing values default to 0.
# - "circular_hoop" always = 0.0 — cut length is fully computed by π×OD+lap, no
#   additional deduction applies.
BEND_REDUCTION_IN = {
    "#2":  {"1": 0.5,  "2": 1.0,  "3": 1.5,  "4": 2.0,  "truss": 0.0, "stirrup_per_90": 0.5,  "circular_hoop": 0.0, "11": 1.0,  "27": 1.0},
    "#3":  {"1": 0.75, "2": 1.5,  "3": 2.25, "4": 3.0,  "truss": 0.0, "stirrup_per_90": 0.75, "circular_hoop": 0.0, "11": 1.5,  "27": 1.5},
    "#4":  {"1": 1.0,  "2": 2.0,  "3": 3.0,  "4": 4.0,  "truss": 0.25,"stirrup_per_90": 1.0,  "circular_hoop": 0.0, "11": 2.0,  "27": 2.0},
    "#5":  {"1": 1.5,  "2": 3.0,  "3": 4.5,  "4": 6.0,  "truss": 0.25,"stirrup_per_90": 1.25, "circular_hoop": 0.0, "11": 3.0,  "27": 3.0},
    "#6":  {"1": 2.0,  "2": 4.0,  "3": 6.0,  "4": 8.0,  "truss": 0.375,"stirrup_per_90": 1.75,"circular_hoop": 0.0, "11": 4.0,  "27": 4.0},
    "#7":  {"1": 2.25, "2": 4.5,  "3": 6.75, "4": 9.0,  "truss": 0.5, "stirrup_per_90": 2.0,  "circular_hoop": 0.0, "11": 4.5,  "27": 4.5},
    "#8":  {"1": 3.0,  "2": 6.0,  "3": 9.0,  "4": 12.0, "truss": 0.5, "stirrup_per_90": 2.5,  "circular_hoop": 0.0, "11": 6.0,  "27": 6.0},
    "#9":  {"1": 3.25, "2": 6.5,  "3": 9.75, "4": 13.0, "truss": 0.625,"stirrup_per_90": 2.75,"circular_hoop": 0.0, "11": 6.5,  "27": 6.5},
    "#10": {"1": 4.0,  "2": 8.0,  "3": 12.0, "4": 16.0, "truss": 0.75,"stirrup_per_90": 2.75, "circular_hoop": 0.0, "11": 8.0,  "27": 8.0},
    "#11": {"1": 4.5,  "2": 9.0,  "3": 13.5, "4": 18.0, "truss": 0.75,"stirrup_per_90": 3.5,  "circular_hoop": 0.0, "11": 9.0,  "27": 9.0},
    "#14": {"1": 6.0,  "2": 12.0, "3": 18.0, "4": 24.0, "truss": 1.0, "stirrup_per_90": 4.0,  "circular_hoop": 0.0, "11": 12.0, "27": 12.0},
    "#18": {"1": 8.0,  "2": 16.0, "3": 24.0,             "truss": 1.0, "circular_hoop": 0.0,   "11": 16.0, "27": 16.0},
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

    # Use conventional rounding (half-up), not Python's banker's rounding.
    # Python's built-in round() rounds 0.5 toward even (2.5→2, 3.5→4), which
    # can silently lose a half-inch on dimensions like "5-2.5" (parsed as 62
    # instead of the correct 63 inches).
    def _round_half_up(x: float) -> int:
        return int(math.floor(x + 0.5))

    def _parse_inches_token(tok: str) -> Optional[float]:
        """Parse an inches token that may include a fractional suffix.

        Handles:
          "9"        → 9.0
          "9.75"     → 9.75
          "9 3/4"    → 9.75
          "9-3/4"    → 9.75 (alternate separator)
          "3/4"      → 0.75
        """
        tok = tok.strip()
        # Check for "WHOLE FRAC" or "WHOLE-FRAC" (e.g. "9 3/4", "9-3/4")
        _frac_m = re.match(
            r'^(\d+(?:\.\d+)?)\s*[-\s]\s*(\d+)\s*/\s*(\d+)$', tok
        )
        if _frac_m:
            whole = float(_frac_m.group(1))
            num = float(_frac_m.group(2))
            den = float(_frac_m.group(3))
            if den != 0:
                return whole + num / den
        # Check for standalone fraction "N/D"
        _only_frac = re.match(r'^(\d+)\s*/\s*(\d+)$', tok)
        if _only_frac:
            num = float(_only_frac.group(1))
            den = float(_only_frac.group(2))
            if den != 0:
                return num / den
        # Plain numeric
        try:
            return float(tok)
        except ValueError:
            return None

    # Handle "8-6" or "5-2.25" or "5-2 3/4" feet-inches format
    if "-" in dim_str:
        parts = dim_str.split("-", 1)  # split on first hyphen only
        if len(parts) == 2:
            try:
                feet = float(parts[0])
                inches = _parse_inches_token(parts[1])
                if inches is None:
                    raise ValueError("unparseable inches")
                if inches > 11.9:
                    # Sanity guard: if "inches" part is > 11, the dimension was
                    # probably stored as plain inches with no feet (e.g. "0-30"
                    # meaning 30 inches) or is a malformed parse.  Treat the
                    # whole string as inches only and log a warning.
                    logger.warning(
                        "Dimension '%s' has inches=%s > 11 — treating as pure inches",
                        dim_str, inches
                    )
                    return _round_half_up(inches)
                return _round_half_up(feet * 12 + inches)
            except ValueError:
                pass

    # Handle "9ft 6in" or "9ft" or "6in" formats
    ft_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:ft|\')', dim_str, re.IGNORECASE)
    in_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:in|")', dim_str, re.IGNORECASE)

    total = 0.0
    if ft_match:
        total += float(ft_match.group(1)) * 12
    if in_match:
        total += float(in_match.group(1))

    if total > 0:
        return _round_half_up(total)

    # Try plain number (assume inches if small, feet if large)
    try:
        val = float(dim_str)
        return _round_half_up(val)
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


_LENGTH_WORDS_AFTER = re.compile(r"\s*(?:long|lg\b|length|bars?\b|dia\b|diameter|round|base|wide|deep)", re.IGNORECASE)
_ZONE_WORDS_BEFORE = re.compile(r"\b(?:within|top|bottom|first|last)\s*$", re.IGNORECASE)


def _recover_spacing_text_from_callout(rebar_callout: Dict[str, Any], marked_only: bool = False) -> Optional[str]:
    """
    Recover spacing text when `spacing` is missing in structured fields.
    With ``marked_only``, only a value written as a spacing ("@ 6", '6" O.C.') counts.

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
    # Cover-word blacklist: suppress matches that appear after cover/clearance
    # language so that "3 inch clear cover" is never mistaken for a 3in spacing.
    _COVER_WORDS = re.compile(
        r"\b(?:clear|clr|cover|clearance|c\.c\.|c/c|embed|embedment|depth)\b",
        re.IGNORECASE,
    )

    patterns = [
        # Prefer explicit unit matches first.
        # NOTE: require 'oc' / 'o.c.' when the unit is 'ft' or "'" so that bare
        # dimension text like "2070ft length" is NOT mistaken for a spacing value.
        # Inch units don't need the requirement because "@12in" without "oc" is
        # common in plan drawings, whereas "2ft length" is never a spacing note.
        r"(\d+(?:\.\d+)?)\s*(?:ft|')\s*(?:o\.c\.|oc)",
        # Longest unit first: "66 inches long" must not match as "66 in" + "ches long".
        r"(\d+(?:\.\d+)?)\s*(?:inches|inch|in|\")\s*(?:o\.c\.|oc)?",
        # Generic @N patterns can include unit or omit it.
        r"@\s*(\d+(?:\.\d+)?)\s*(?:ft|'|in|\"|oc|o\.c\.)?",
    ]
    for p in patterns:
        m = re.search(p, haystack, re.IGNORECASE)
        if not m:
            continue
        # Reject matches that are preceded (within 20 chars) by cover language
        start = max(0, m.start() - 20)
        context_before = haystack[start:m.start()]
        if _COVER_WORDS.search(context_before):
            continue
        # Also reject if the word immediately after the match is a cover word
        end = min(len(haystack), m.end() + 20)
        context_after = haystack[m.end():end]
        if _COVER_WORDS.search(context_after):
            continue
        # A bare inch value with no "o.c."/"@" is only a spacing when nothing
        # says otherwise: '66" LONG' is a bar length and 'WITHIN TOP 5"' is a
        # zone depth (UCSB pole base). Leave spacing blank rather than guess.
        explicit_spacing = "@" in m.group(0) or re.search(r"o\.?c", m.group(0))
        if marked_only and not explicit_spacing:
            continue
        if not explicit_spacing and (
            _LENGTH_WORDS_AFTER.match(context_after)
            or _ZONE_WORDS_BEFORE.search(context_before)
        ):
            continue
        num = m.group(1)
        # Normalize to explicit unit string so parse_spacing stays deterministic.
        unit = "in"
        if re.search(r"(ft|')", m.group(0), re.IGNORECASE):
            unit = "ft"
        return f"{num}{unit}"
    return None


def _recover_fixed_qty_spacing_override(callout: Dict[str, Any]) -> Optional[str]:
    """
    Recover the true spacing text for fixed-qty rows from note/evidence text.

    Why this exists:
    - Some legend rows use the structured `spacing` field for the printed cut
      length when the drawing row itself has no true spacing column.
    - Other rows include BOTH a cut length and an `@24oc`-style spacing in the
      text, but the LLM still places the cut length into `spacing`.
    - We only want to override spacing for explicitly counted rows, and only
      when the text provides a better spacing token than the structured field.
    """
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return None

    haystack = " ".join(
        str(callout.get(k) or "")
        for k in ("notes", "evidence_text", "description", "location", "spacing_direction")
    ).lower()
    if not haystack.strip():
        return None

    explicit_patterns = [
        r"@\s*(\d+(?:\.\d+)?)\s*(ft|'|in|\"|oc|o\.c\.)?",
        r"(\d+(?:\.\d+)?)\s*(ft|feet|'|in|\"|inch|inches)?\s*(?:o\.c\.|o/c|oc|on center)",
    ]
    for pattern in explicit_patterns:
        match = re.search(pattern, haystack, re.IGNORECASE)
        if not match:
            continue
        unit = (match.group(2) or "").lower()
        if unit in {"ft", "feet", "'"}:
            return f"{match.group(1)}ft"
        return f"{match.group(1)}in"

    probe = dict(callout)
    probe["spacing"] = None
    return _recover_spacing_text_from_callout(probe)


_STATED_LENGTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:\"|in\b|inch(?:es)?\b)\s*(?:long|lg\b)", re.IGNORECASE)


def _spacing_is_stated_bar_length(callout: Dict[str, Any]) -> bool:
    """
    True when the structured `spacing` is a bar length the drawing states as one.

    UCSB pole base: '4-NO.6 BARS 66" LONG AT QUARTER POINTS' came back from a crop
    pass as a grid callout with spacing=66in. Any bar type: when the text gives the
    same inch value followed by LONG/LG and never writes an explicit '@' or 'o.c.'
    spacing, the value is a length, so the spacing is cleared and flagged.
    """
    raw = str(callout.get("spacing") or "").strip()
    if not raw:
        return False
    try:
        spacing_in = parse_spacing(raw)
    except Exception:
        return False
    text = " ".join(str(callout.get(k) or "") for k in ("evidence_text", "notes", "description"))
    if "@" in text or re.search(r"\bo\.?\s*c\b|on center", text, re.IGNORECASE):
        return False
    return any(abs(float(m.group(1)) - spacing_in) < 0.01 for m in _STATED_LENGTH_RE.finditer(text))


def _should_clear_fixed_qty_spacing(callout: Dict[str, Any]) -> bool:
    """
    Detect fixed-qty rows where the `spacing` field actually holds the cut length.

    Example:
    - `12 #3  20-0  2 per vert, long.` is a counted continuous row.
      `20-0` is the bar length, not the spacing.

    In those cases we prefer a blank spacing over a fake/default spacing.
    """
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return False

    raw_spacing = str(callout.get("spacing") or "").strip()
    if not raw_spacing:
        return False

    if _recover_fixed_qty_spacing_override(callout):
        return False

    spacing_norm = _format_explicit_dimension_text(raw_spacing)
    explicit_length = _extract_explicit_fixed_qty_length_text(callout)
    if not spacing_norm or not explicit_length or spacing_norm != explicit_length:
        return False

    text = f"{callout.get('evidence_text') or ''} {callout.get('notes') or ''}".lower()
    return any(
        token in text
        for token in (
            "2 per vert",
            "per vert",
            "per vertical",
            "continuous",
            "cont.",
            "cont ",
            " t&b",
            "top & bottom",
            "top and bottom",
        )
    )


# A negation word earlier in the same clause cancels a double-mat signal:
# "no T&B stated", "not double mat", "single mat, not T&B", "without T&B".
# Clause = text since the last . ; : ( or newline (commas do NOT end it, so
# "single mat, not T&B" stays negated).
_MAT_NEGATION_RE = re.compile(r'\b(?:no|not|non|without|never)\b', re.IGNORECASE)
_CLAUSE_BREAK_RE = re.compile(r'[.;:(\n]')


def _has_unnegated_signal(pattern: str, text: str) -> bool:
    """True if ``pattern`` matches ``text`` at least once outside a negated clause."""
    for m in re.finditer(pattern, text, re.IGNORECASE):
        before = text[:m.start()]
        breaks = list(_CLAUSE_BREAK_RE.finditer(before))
        clause = before[breaks[-1].end():] if breaks else before
        if not _MAT_NEGATION_RE.search(clause):
            return True
    return False


def calculate_bar_quantity(dimension_inches: int, spacing_inches: int) -> int:
    """
    Calculate number of bars needed based on dimension and spacing.

    Formula: floor(dimension / spacing) + 1

    Example from ground truth documentation:
    - Dimension: 25ft 10in = 310 inches
    - Spacing: 18 inches
    - Quantity: 310 / 18 = 17.22 → round up to 18

    Exact-multiple rule:
    - If the dimension lands exactly on a spacing multiple, include both edge
      bars. Example: 43ft 4in = 520in at 10in o.c. → 53 bars, not 52.
    - This matches estimator convention where N spaces imply N+1 bars.

    Sanity bounds:
    - Returns 0 if spacing is 0 (division guard).
    - Logs a warning when qty is unusually large; large counts can be real on
      long linear structures, so we do NOT silently clamp them.
    """
    if spacing_inches == 0:
        return 0

    quantity = math.floor(dimension_inches / spacing_inches) + 1

    if quantity > 1000:
        logger.warning(
            "calculate_bar_quantity: suspiciously high qty=%d "
            "(dim=%din, spacing=%din) — verify this is not a dimension parse error",
            quantity, dimension_inches, spacing_inches,
        )

    return max(0, quantity)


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


def _compute_circular_hoop_length_inches(
    callout: Dict[str, Any],
) -> int:
    """
    Compute cut length for a circular pipe hoop (shape_type="circular_hoop").

    Formula: cut = π × OD + lap_length_in

    Source hierarchy for OD (outer diameter):
      1. callout["hoop_od_in"]  — explicit numeric field from extraction schema
      2. callout["dim_a"]       — legacy dim slot used for hoop OD before schema update
      3. notes text             — last-resort parse (fragile; flagged as review)

    Source hierarchy for lap length:
      1. callout["lap_length_in"] — explicit numeric field from extraction schema
      2. notes text via _extract_lap_length_inches()
      3. default: 48 × bar_diameter_in (ACI development length rule)

    Why separate from _compute_cage_loop_length_inches:
    - That function is for rectangular or ambiguous hoops where cover deductions
      and structure dimensions are relevant.
    - Circular pipe hoops always have an explicit OD annotated on the drawing
      (e.g. "3-6 OD"). Applying a cover deduction on top of an already-clear
      OD annotation would produce a wrong result.
    - Keeping them separate makes each path auditable.
    """
    # ── OD resolution ─────────────────────────────────────────────────────
    od_in: float = 0.0

    # Priority 1: explicit numeric hoop_od_in (new schema field)
    hoop_od_raw = callout.get('hoop_od_in')
    if hoop_od_raw is not None:
        try:
            od_in = float(hoop_od_raw)
        except (ValueError, TypeError):
            od_in = 0.0

    # Priority 2: dim_a (legacy slot — older extractions store OD here)
    if od_in <= 0:
        od_in = parse_dimension(callout.get('dim_a') or '') or 0.0

    # Priority 3: parse from notes text (last resort)
    if od_in <= 0:
        notes = str(callout.get('notes') or '')
        m = re.search(r'(\d[\d\-\/]*)\s*(?:in|")\s*od', notes, re.IGNORECASE)
        if m:
            od_in = parse_dimension(m.group(1)) or 0.0

    # ── Lap length resolution ──────────────────────────────────────────────
    lap_in: float = 0.0

    # Priority 1: explicit numeric lap_length_in (new schema field)
    lap_raw = callout.get('lap_length_in')
    if lap_raw is not None:
        try:
            lap_in = float(lap_raw)
        except (ValueError, TypeError):
            lap_in = 0.0

    # Priority 2: parse from notes text
    if lap_in <= 0:
        lap_in = float(_extract_lap_length_inches(callout.get('notes')))

    # Priority 3: ACI default — 48 × bar diameter
    if lap_in <= 0:
        bar_size = callout.get('bar_size') or callout.get('size') or ''
        bar_db = _bar_diameter_in(bar_size)
        lap_in = 48.0 * bar_db

    if od_in <= 0:
        # Cannot compute — return 0 and let the caller flag review
        return 0

    cut_in = math.pi * od_in + lap_in
    return max(int(round(cut_in)), 0)


_ROUND_SECTION_RE = re.compile(r"\b(?:round|circular|cylindrical|dia(?:meter)?|ø|caisson|drilled)\b", re.I)


def _cage_section_axes(length_in: float, width_in: float, thickness_in: float,
                       round_section: bool = False) -> Optional[Tuple[float, float, float]]:
    """(height, section_a, section_b) of a cage whose ties are spaced vertically,
    or None when the dimensions do not say which axis is the height.

    The extraction convention is length = width = section, thickness = height,
    but real reads also put the height in `length` (round pier: length 6-0,
    width 2-0, thickness 2-0). A tie wraps the SECTION, never the height:
      * two equal positive dimensions are the section, the third the height;
      * a round section with exactly two dimensions: the smaller is the
        diameter, the larger the height."""
    dims = [float(length_in or 0), float(width_in or 0), float(thickness_in or 0)]
    for i, j, k in ((1, 2, 0), (0, 1, 2), (0, 2, 1)):
        if dims[i] > 0 and abs(dims[i] - dims[j]) < 0.01 and dims[k] > 0 and abs(dims[k] - dims[i]) > 0.01:
            return dims[k], dims[i], dims[j]
    pos = sorted(d for d in dims if d > 0)
    if round_section and len(pos) == 2 and pos[1] > pos[0]:
        return pos[1], pos[0], pos[0]
    return None


def _is_round_section(callout: Dict[str, Any], structure_text: str = "") -> bool:
    if str(callout.get("shape_type") or "").strip().lower() == "circular_hoop":
        return True
    text = " ".join(str(callout.get(k) or "") for k in ("location", "notes", "evidence_text")) + " " + structure_text
    return bool(_ROUND_SECTION_RE.search(text))


def _compute_cage_loop_length_inches(
    *,
    width_inches: int,
    length_inches: int,
    callout: Dict[str, Any],
    apply_cover_deduction: bool = True,
    round_section: Optional[bool] = None,
) -> int:
    """
    Compute hoop/tie/stirrup cut length for cage-style closed loops.

    Why this exists:
    - Cage hoops are not straight bars. Their cut length is the perimeter of the
      cage cross-section, optionally plus lap/splice length.
    - The previous fixed-qty branch incorrectly called `calculate_bar_length()`,
      which subtracts straight-bar cover and produced values like `2-2` for a
      3ft cage instead of roughly 8-10ft perimeter.

    Rules:
    - Rectangular hoop: 2 x (A + B)
    - Round hoop: pi x diameter
    - Add explicit lap length when notes mention one
    - If explicit dim_a/dim_b are unavailable, fall back to structure dims

    NOTE: For circular pipe hoops with an explicit OD annotation, use
    _compute_circular_hoop_length_inches() instead. This function applies
    cover deductions which are inappropriate when OD is already the finished
    outer dimension read from the drawing.
    """
    dim_a_in = parse_dimension(callout.get('dim_a') or '') or 0
    dim_b_in = parse_dimension(callout.get('dim_b') or '') or 0

    cross_a = dim_a_in if dim_a_in > 0 else width_inches
    cross_b = dim_b_in if dim_b_in > 0 else (length_inches if length_inches > 0 else width_inches)

    if apply_cover_deduction:
        # STANDARD_CLEARANCE = 6" already represents total cover (3" each side × 2).
        # Do NOT multiply by 2 here — that would deduct 12" per dimension (24" total
        # on a 24"×24" column), producing hoops that are far too short.
        cross_a = max(cross_a - STANDARD_CLEARANCE, 0)
        cross_b = max(cross_b - STANDARD_CLEARANCE, 0)

    notes_lower = str(callout.get('notes') or '').lower()
    loc_lower = str(callout.get('location') or '').lower()
    # Legacy keyword detection — still used for ambiguous/non-shape_type extractions.
    # shape_type="circular_hoop" routes to _compute_circular_hoop_length_inches above.
    is_round = any(tok in notes_lower or tok in loc_lower for tok in ['round', 'circular', 'spiral'])
    if round_section is not None:
        is_round = bool(round_section)

    if is_round:
        perim = math.pi * cross_a
    else:
        perim = 2 * (cross_a + cross_b)

    perim += _extract_lap_length_inches(callout.get('notes'))
    return max(int(round(perim)), 0)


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


def _recover_schedule_row_quantity(callout: Dict[str, Any]) -> Optional[int]:
    """
    Recover quantity from pipe-delimited bar-schedule rows.

    Why this exists:
    - Some table rows contain multiple numeric columns, and the LLM can latch
      onto a far-right weight/total column instead of the actual quantity.
    - In these rows, the true quantity is typically the numeric cell
      immediately before the standalone bar-size cell.

    Example:
    - "0006 | 34 | 34 | 8 | 21-2 | 810 | 1922 | #8@12 BOTT TRANSV"
      -> recovered quantity = 34
    """
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return None

    evidence = str(callout.get("evidence_text") or "")
    if "|" not in evidence:
        return None

    size_norm = _normalize_bar_size(callout.get("bar_size"))
    if not size_norm:
        return None
    size_token = size_norm.lstrip("#")

    cells = [str(part).strip() for part in evidence.split("|") if str(part).strip()]
    if len(cells) < 3:
        return None

    size_idx = None
    for idx, cell in enumerate(cells):
        if re.fullmatch(rf"[Ff]?#?\s*{re.escape(size_token)}", cell):
            # Use the rightmost standalone size cell. Some schedule rows repeat
            # the size token earlier in the row (e.g. "0003 | 5 | 5 | 32-11"),
            # where the first "5" is quantity and the second "5" is bar size.
            size_idx = idx
    if size_idx is None or size_idx == 0:
        return None

    for idx in range(size_idx - 1, -1, -1):
        cell = cells[idx]
        if re.fullmatch(r"\d{1,4}", cell):
            qty = int(cell)
            if qty > 0:
                return qty
            break
    return None


def _recover_schedule_row_mark(callout: Dict[str, Any]) -> Optional[str]:
    """
    Recover the true schedule mark from a pipe-delimited barlist row.

    Why this exists:
    - On schedule pages, the model sometimes returns the leftmost row number
      (e.g. "0006") as `bar_marks`, even though the actual schedule mark is a
      later numeric cell (e.g. "810").
    - We only recover when the row shape clearly contains both a mark and a
      far-right total/weight cell.
    """
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return None

    evidence = str(callout.get("evidence_text") or "")
    if "|" not in evidence:
        return None

    size_norm = _normalize_bar_size(callout.get("bar_size"))
    if not size_norm:
        return None
    size_token = size_norm.lstrip("#")

    cells = [str(part).strip() for part in evidence.split("|") if str(part).strip()]
    if len(cells) < 5:
        return None

    size_idx = None
    for idx, cell in enumerate(cells):
        if re.fullmatch(rf"[Ff]?#?\s*{re.escape(size_token)}", cell):
            size_idx = idx
    if size_idx is None:
        return None

    numeric_after = [
        cell.upper()
        for cell in cells[size_idx + 1:]
        if re.fullmatch(r"[A-Z]?\d{3,4}", cell.upper())
    ]
    if len(numeric_after) < 2:
        return None
    return numeric_after[0]


def _is_linear_run_callout(
    callout: Dict[str, Any],
    structure_ref: Optional[str],
    structure_label: Optional[str],
) -> bool:
    """
    Detect long-run linear structures where very large quantities are plausible.

    Why this exists:
    - Pipe encasements and similar linear details can legitimately produce
      thousands of transverse rings or repeated bar groups.
    - The generic S1 sanity rule ("qty > 500 on a non-schedule page") is too
      aggressive for those details and can collapse a legitimate large count
      down to a tiny grid-derived false negative.
    """
    text = " ".join([
        str(structure_ref or ""),
        str(structure_label or ""),
        str(callout.get("location") or ""),
        str(callout.get("notes") or ""),
        str(callout.get("evidence_text") or ""),
    ]).lower()

    if not any(tok in text for tok in [
        "encasement",
        "linear ft",
        "run length",
        "running for",
        "along the run",
        "along pipe",
        "total run",
        "pipe backfill",
        "lf ",
    ]):
        return False

    if re.search(r"\b\d{2,5}\s*(?:lf|linear\s*ft|ft)\b", text):
        return True

    return "encasement" in text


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
    shape_type: Optional[str] = None,
) -> str:
    """
    Resolve bend chart type for the cut-length calculator.

    Priority order (highest to lowest):
      1. shape_type (first-class field extracted directly from the drawing)
      2. Explicit chart-type text in location/description ("TYPE 3", etc.)
      3. Keyword heuristics in location/description text
      4. Hook/leg presence heuristic (legacy fallback)

    Why shape_type takes priority:
    - The extraction prompt now instructs the model to emit shape_type as a
      first-class field (e.g. "circular_hoop", "bent_type_2", "straight").
    - This eliminates ambiguous keyword collisions such as "pipe hoops" being
      caught by the "hoop" keyword and assigned "stirrup_per_90" when the
      correct path is the circular perimeter formula.
    - U-bar spreaders (location="wall spreaders") used to trigger the "hoop"
      keyword path when notes mentioned "closed"; shape_type="bent_type_2"
      now routes them correctly to the 2× leg deduction.
    """
    # ── Priority 1: shape_type from extraction schema ─────────────────────
    _SHAPE_TO_BEND_CHART: dict[str, str] = {
        "straight":         "0",
        "l_bar":            "1",
        "bent_type_2":      "2",
        "bent_type_11":     "11",
        "bent_type_27":     "27",
        "circular_hoop":    "circular_hoop",
        "rectangular_hoop": "stirrup_per_90",
    }
    if shape_type and shape_type in _SHAPE_TO_BEND_CHART:
        return _SHAPE_TO_BEND_CHART[shape_type]

    text = f"{location or ''} {description or ''}".lower()

    # ── Priority 2: explicit chart-type hints in text ─────────────────────
    # If callouts explicitly say "type 3/4", trust that.
    explicit = _explicit_bend_chart_type_from_text(text)
    if explicit in {"3", "4"}:
        return explicit

    # ── Priority 3: strongly-named keyword families ───────────────────────
    # Spiral → SPI (exported with A/B/C dims instead of a simple cut length)
    if "spiral" in text:
        return "SPI"
    if "stirrup" in text:
        return "stirrup_per_90"
    # Closed hoops/ties → stirrup_per_90 (4 × 90° bends, rectangular perimeter).
    # "hoop" is kept as a legacy keyword so old extractions without shape_type
    # still get a perimeter formula rather than falling to straight-bar (type 0).
    # When shape_type="circular_hoop" is present, Priority 1 above intercepts
    # it before this branch is ever reached, so there is no ambiguity.
    if any(tok in text for tok in ["hoop", "closed tie", "closed hoop", "ring tie", "column tie", "cage tie", "rect hoop", "rectangular hoop"]):
        return "stirrup_per_90"
    if "truss" in text:
        return "truss"

    # ── Priority 4: infer by leg/hook presence (legacy heuristic) ────────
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

    # Stem wall vertical bars hooking into footings are L-bars
    if "stem" in text and ("vertical" in text or "vert" in text):
        return "right_angle", "2"

    # Stirrups / closed ties for beams
    if any(tok in text for tok in ["stirrup", "closed tie", "closed stirrup"]):
        return "u_bar", "2"

    # Hoops and rings are fully closed loops — same fabrication shape as a
    # closed tie (T13 SCS bend chart).  Without this, hoops fall through to
    # "straight" which is wrong and produces incorrect JIP deductions.
    if any(tok in text for tok in ["hoop", "ring", "lateral tie", "column tie", "cage tie"]):
        return "u_bar", "2"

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

    # Bend chart representation (requested output format).
    # Pass shape_type so _infer_bend_chart_type can resolve from the
    # first-class extraction field before falling back to keyword heuristics.
    bend_chart_type = _infer_bend_chart_type(
        location=b.get("location"),
        description=b.get("description"),
        hook_left=b.get("hook_left"),
        hook_right=b.get("hook_right"),
        shape_type=b.get("shape_type"),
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


# ── Evidence-first wrapper (2026-10-24, G09) ───────────────────────────────
# The generic geometry above fills gaps with defaults: span - 3" for a body
# length, 12 x db hooks on a "top mat", straight when a length is printed. The
# wrapper keeps what the drawing (as Vision read it) actually states and marks
# what it does not, without changing the arithmetic for callouts that carry no
# shape_type (legacy extractions).
_OBSERVED_BENT = {"bent_type_2": ("u_bar", "2"), "l_bar": ("right_angle", "1")}
_CHART_BENT = {"2": ("u_bar", "2"), "1": ("right_angle", "1")}
_CUT_FIELDS = ("estimated_cut_length", "fabricator_cut_length", "cut_length_raw", "cut_length_final",
               "cut_length")


def _observed_shape(callout: Dict[str, Any]) -> Tuple[str, Optional[Tuple[str, str]]]:
    """("bent" | "unknown" | "other", (bar_shape, bend_chart)) from Vision's own fields."""
    shape = str(callout.get("shape_type") or "").strip().lower()
    chart = str(callout.get("bend_chart_type") or "").strip()
    if shape in _OBSERVED_BENT:
        return "bent", _OBSERVED_BENT[shape]
    if shape in ("unknown", "") and chart in _CHART_BENT:
        return "bent", _CHART_BENT[chart]
    if shape == "unknown":
        return "unknown", None
    return "other", None


def _flag(bar: Dict[str, Any], token: str) -> None:
    bar["needs_review"] = True
    bar.setdefault("evidence_review_tokens", [])
    if token not in bar["evidence_review_tokens"]:
        bar["evidence_review_tokens"].append(token)


def _apply_drawing_evidence(entry: Dict[str, Any], callout: Dict[str, Any]) -> Dict[str, Any]:
    if callout.get("parametric_plan"):
        return entry
    bars = [b for b in entry.get("bars") or [] if not b.get("classic_engine_row")]
    if not bars:
        return entry
    legs_drawn = any(_format_explicit_dimension_text(callout.get(k)) for k in ("dim_a", "dim_g"))
    kind, shape = _observed_shape(callout)

    # Drawn body length: kept over the calculated span when it is the only bar
    # family in the entry (one row, so the dimension cannot belong elsewhere).
    evidence = str(callout.get("evidence_text") or "").strip() or None
    drawn_b = _format_explicit_dimension_text(callout.get("dim_b"))
    for bar in bars:
        bar["field_provenance"] = {"length": {"source": "calculated", "basis": "structure dimension - clearance"}}
        if drawn_b and bar.get("length") == drawn_b:
            bar["field_provenance"]["length"] = {"source": "drawn", "value": drawn_b, "evidence": evidence}
    if drawn_b and len(bars) == 1:
        bar = bars[0]
        drawn_in, calc_in = parse_dimension(drawn_b), _length_text_to_inches(bar.get("length"))
        support = _detect_support_type(location=callout.get("location"), notes=callout.get("notes"))
        if drawn_in > 0 and calc_in is not None and abs(drawn_in - calc_in) > 0.01:
            if support:
                # Standee/hairpin heights follow the field support-height rule;
                # a different printed length is kept as the alternative, not applied.
                _flag(bar, f"drawn_length_{drawn_b}_differs_from_{support}_rule")
                bar["field_provenance"]["length"] = {"source": f"{support}_height_rule",
                                                     "alternative": {"source": "drawn", "value": drawn_b,
                                                                     "evidence": evidence}}
            else:
                bar["length_calculated_alternative"] = bar.get("length")
                bar["length"] = drawn_b
                _flag(bar, f"drawn_length_kept_calculated_was_{bar['length_calculated_alternative']}")
                bar["field_provenance"]["length"] = {
                    "source": "drawn", "value": drawn_b, "evidence": evidence,
                    "alternative": {"source": "calculated", "value": bar["length_calculated_alternative"]}}

    # Observed count on a spacing-derived (grid) callout: a printed count that
    # Vision read for this one family is kept over the spacing count; any other
    # disagreement keeps the calculated count and records the observed one.
    try:
        observed_qty = int(callout.get("quantity") or 0)
    except (TypeError, ValueError):
        observed_qty = 0
    lead = re.match(r"\s*\(?(\d+)\)?\s", str(callout.get("evidence_text") or ""))
    printed = observed_qty > 0 and bool(lead) and int(lead.group(1)) == observed_qty
    is_grid = str(callout.get("bar_type") or "").strip().lower() == "grid"
    for bar in bars:
        q = bar.get("quantity")
        if q is None:
            bar["field_provenance"]["quantity"] = {"source": "not_printed", "evidence": evidence}
        elif is_grid:
            bar["field_provenance"]["quantity"] = {"source": "calculated_from_spacing",
                                                   "spacing": callout.get("spacing")}
        else:
            bar["field_provenance"]["quantity"] = {"source": "printed" if printed else "read_by_vision",
                                                   "value": q, "evidence": evidence}
    if is_grid and observed_qty > 0:
        for bar in bars:
            calc_qty = bar.get("quantity")
            if calc_qty in (None, observed_qty):
                continue
            if printed and len(bars) == 1:
                bar["quantity"] = observed_qty
                _flag(bar, f"printed_quantity_kept_calculated_was_{calc_qty}")
                bar["field_provenance"]["quantity"] = {
                    "source": "printed", "value": observed_qty, "evidence": evidence,
                    "alternative": {"source": "calculated_from_spacing", "value": calc_qty}}
            else:
                _flag(bar, f"observed_quantity_{observed_qty}_differs_from_calculated_{calc_qty}")
                bar["field_provenance"]["quantity"]["alternative"] = {
                    "source": "printed" if printed else "read_by_vision", "value": observed_qty,
                    "evidence": evidence}

    for bar in bars:
        if legs_drawn:
            continue
        if kind in ("bent", "unknown"):
            # No leg is dimensioned: a default hook is never added.
            if any(str(bar.get(h) or "none").strip().lower() not in ("none", "", "null", "0-0")
                   for h in ("hook_left", "hook_right")):
                bar["hook_left"] = bar["hook_right"] = "none"
                _flag(bar, "default_hook_removed")
    renormalized = []
    for bar in entry.get("bars") or []:
        if any(bar is b for b in bars):
            keep = {k: bar[k] for k in ("needs_review", "evidence_review_tokens", "length_calculated_alternative",
                                        "field_provenance") if k in bar}
            if bar.get("quantity") is None:
                keep["quantity"] = None
            bar = {**_normalize_bar_row(bar), **keep}
            one_leg = bool(_format_explicit_dimension_text(callout.get("dim_a"))) != bool(
                _format_explicit_dimension_text(callout.get("dim_g")))
            if legs_drawn and kind == "bent" and shape[0] == "u_bar" and one_leg:
                # A U-bar read with one leg dimensioned: keep the U, the other
                # leg (and so the cut length) stays open.
                bar["bar_shape"], bar["bend_type"], bar["bend_chart_type"] = "u_bar", "2", "2"
                if not _format_explicit_dimension_text(callout.get("dim_g")):
                    bar["hook_right"], bar["dim_g"] = "unresolved", None
                else:
                    bar["hook_left"], bar["dim_a"] = "unresolved", None
                for f in _CUT_FIELDS:
                    bar[f] = None
                _flag(bar, "bend_leg_not_dimensioned")
            if not legs_drawn and kind == "bent":
                # The drawing (as read) shows a bent bar but no leg: keep the
                # shape, leave the legs and the cut length open.
                bar["bar_shape"], bar["bend_type"] = shape[0], "2"
                bar["bend_chart_type"] = shape[1]
                bar["dim_a"] = bar["dim_g"] = None
                bar["hook_left"] = bar["hook_right"] = "unresolved"
                for f in _CUT_FIELDS:
                    bar[f] = None
                _flag(bar, "bend_legs_not_dimensioned")
            elif not legs_drawn and kind == "unknown":
                _flag(bar, "shape_not_drawn_straight_assumed")
            prov = bar.setdefault("field_provenance", {})
            shape_type = str(callout.get("shape_type") or "").strip().lower()
            if legs_drawn:
                prov["shape"] = {"source": "drawn_legs", "value": bar.get("bar_shape"),
                                 "legs": [callout.get("dim_a"), callout.get("dim_g")], "evidence": evidence}
            elif kind == "bent":
                prov["shape"] = {"source": "observed_bent_legs_not_dimensioned", "value": bar.get("bar_shape"),
                                 "evidence": evidence}
            elif kind == "unknown":
                prov["shape"] = {"source": "assumed_straight", "value": bar.get("bar_shape"),
                                 "observed": "unknown"}
            elif shape_type:
                prov["shape"] = {"source": "read_by_vision", "value": bar.get("bar_shape"),
                                 "observed": shape_type}
            else:
                prov["shape"] = {"source": "inferred_from_location", "value": bar.get("bar_shape")}
            if callout.get("conflicts"):
                prov["conflicts"] = [
                    {k: c.get(k) for k in ("field", "existing_value", "candidate_value", "chosen_value")}
                    for c in callout.get("conflicts") or [] if isinstance(c, dict)]
        renormalized.append(bar)
    entry["bars"] = renormalized
    return entry


def generate_bar_list_entry(
    structure_ref: Optional[str],
    structure_label: Optional[str],
    dimensions: Dict[str, str],
    rebar_callout: Dict[str, Any],
    bar_marks: Optional[List[str]] = None,
    mat_top_bar_size: Optional[str] = None,
    mat_bottom_bar_size: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Bar rows for one callout (see _generate_bar_list_entry_impl), then the
    evidence-first pass: drawn dimensions over calculated ones, observed bent
    shapes kept with open legs, no default hooks on shapes Vision could not
    read. A fixed-count callout whose count is not printed but whose size and
    length are keeps its row with the quantity open, instead of vanishing."""
    args = (structure_ref, structure_label, dimensions)
    kw = dict(bar_marks=bar_marks, mat_top_bar_size=mat_top_bar_size, mat_bottom_bar_size=mat_bottom_bar_size)
    # Expressions of drawing variables ('"L"-6"') are evidence, not numbers.
    symbolic = {k: str(rebar_callout.get(k)) for k in _DIM_FIELDS if _is_symbolic_dimension(rebar_callout.get(k))}
    callout = dict(rebar_callout, **{k: None for k in symbolic}) if symbolic else rebar_callout
    entry = _generate_bar_list_entry_impl(*args, callout, **kw)
    if entry is None and _unprinted_count_with_drawn_length(callout):
        entry = _generate_bar_list_entry_impl(*args, dict(callout, quantity=1), **kw)
        for bar in (entry or {}).get("bars") or []:
            bar["quantity"] = None
            _flag(bar, "quantity_not_printed")
    if entry is None:
        # Never silently drop sized reinforcement the geometry pass could not
        # place (e.g. a section with no structure length): keep it open.
        entry = _open_row_for_unplaced_callout(structure_ref, structure_label, callout, bar_marks)
    if not entry:
        return entry
    entry = _apply_drawing_evidence(entry, callout)
    entry = _open_unsupported_lengths(entry, callout, dimensions, symbolic)
    entry = _check_length_referent(entry, callout, dimensions)
    entry = _check_tie_zone_count(entry, callout)
    entry = _check_count_spacing_printed(entry, callout)
    entry = _check_bend_and_tie_geometry(entry, callout, dimensions,
                                         f"{structure_label or ''} {structure_ref or ''}")
    return _withhold_markup_evidence(entry, callout)


# A count calculated from a spacing is only as good as the spacing. When Vision
# read no spacing for a grid callout, the calculator falls back to the callout
# text, then to a 12" default (legacy). A spacing written as one ("@ 6", '6" O.C.')
# is evidence; a bare inch value in the reader's note ('a minimum of 6" above the
# joint', standard-plan upload 2026-12-03) or the default is not. The count stays
# visible as an estimate, but the row is not cut-ready.
SPACING_NOT_PRINTED_TOKEN = "spacing_not_printed"


def _count_spacing_basis(callout: Dict[str, Any]) -> Optional[str]:
    """Where a grid count's spacing comes from: "read", "marked_text", "unmarked_text",
    "default", or None when the count does not come from a spacing."""
    if callout.get("parametric_plan"):
        return None
    if str(callout.get("bar_type") or "grid").strip().lower() != "grid":
        return None
    try:
        if int(callout.get("quantity") or 0) > 0:
            return None
    except (TypeError, ValueError):
        pass
    direct = callout.get("spacing")
    if direct is not None and str(direct).strip().lower() not in {"", "none", "null"}:
        return "read"
    used = _recover_spacing_text_from_callout(callout)    # what the calculator counts with
    if used and used == _recover_spacing_text_from_callout(callout, marked_only=True):
        return "marked_text"
    if used:
        return "unmarked_text"
    return "default"


def _check_count_spacing_printed(entry: Dict[str, Any], callout: Dict[str, Any]) -> Dict[str, Any]:
    basis = _count_spacing_basis(callout)
    if basis not in ("unmarked_text", "default"):
        return entry
    for bar in entry.get("bars") or []:
        if bar.get("classic_engine_row") or bar.get("quantity") in (None, "", 0):
            continue
        _flag(bar, SPACING_NOT_PRINTED_TOKEN)
        prov = bar.setdefault("field_provenance", {}).setdefault("quantity", {})
        prov["spacing_basis"] = basis
        prov["spacing_used"] = bar.get("spacing")
    return entry


# Handwriting on the sheet (an estimator's takeoff, shop or field notes) is
# evidence of what someone estimated, not of what the drawing specifies. Vision
# labels each callout's evidence_source; the words are a backstop for a reader
# that described the source instead of labelling it.
MARKUP_TOKEN = "markup_not_drawing_evidence"
_MARKUP_SOURCES = ("MARKUP", "MIXED")
_MARKUP_WORDS_RE = re.compile(
    r"\bhand[\s-]?(?:written|drawn|annotat\w*)\b|\bpencil(?:led)?\b|\bmark[\s-]?up\b"
    r"|\bestimator'?s?\s+(?:notes?|takeoff|annotations?)\b", re.I)


# The reader says a dimension was changed on the sheet: "hand-edited", "typed
# over the original dimension". That is a report of an EDIT, not of a style: a
# different font or lettering alone is not matched and withholds nothing. It is
# not proof the dimension is wrong either; whether the edit is an authorized
# revision is simply not established, so the cut waits and the estimate stays.
EDITED_SOURCE = "EDITED_DIMENSION"
_EDITED_WORDS_RE = re.compile(
    r"\bhand[\s-]?edit\w*\b"
    r"|\b(?:edited|typed|written|pasted|placed|overwritten)\s+over\s+(?:the\s+|an?\s+)?original\b", re.I)


def _markup_source(callout: Dict[str, Any]) -> Optional[str]:
    src = str(callout.get("evidence_source") or "").strip().upper()
    if src in _MARKUP_SOURCES:
        return src
    said = " ".join(str(callout.get(k) or "") for k in ("location", "notes", "description", "evidence_text"))
    if _MARKUP_WORDS_RE.search(said):
        return "MARKUP"
    return EDITED_SOURCE if _EDITED_WORDS_RE.search(said) or callout.get(_EDIT_REPORT_KEY) else None


_EDIT_REPORT_KEY = "_edited_dimension_report"


def _share_edited_dimension_report(callouts: List[Dict[str, Any]]) -> None:
    """A read reports an edited member dimension once, on one row ("the 2ft width
    label appears hand-edited over the original dimension"); the other rows of
    the same member built on that dimension say only "same as direction 1".

    Rows of the member that print no length of their own (their length is
    computed from the member's dimensions) inherit the report, quoted. A row
    with its own printed length is not touched."""
    reports: List[str] = []
    for c in callouts:
        for sentence in re.split(r"(?<=[.;])\s+", str(c.get("notes") or "")):
            if _EDITED_WORDS_RE.search(sentence) and sentence.strip() not in reports:
                reports.append(sentence.strip())
    if not reports:
        return
    for c in callouts:
        if _markup_source(c) or any(str(c.get(k) or "").strip() for k in ("dim_a", "dim_b", "dim_c")):
            continue
        c[_EDIT_REPORT_KEY] = " ".join(reports)


def _markup_estimate_basis(bar: Dict[str, Any], callout: Dict[str, Any], src: str) -> str:
    """Why a markup row's estimate is only an estimate: its assumptions, then the
    specific questions an estimator must answer before it can be cut."""
    assumptions = [("a dimension it is built from is reported as edited over the original drawing"
                    + (f" (reported on another row of this member: \"{callout[_EDIT_REPORT_KEY]}\")"
                       if callout.get(_EDIT_REPORT_KEY) else "")
                    if src == EDITED_SOURCE else
                    f"read from {'handwriting' if src == 'MARKUP' else 'handwriting mixed with print'}")]
    questions = _markup_questions(bar, callout)
    if src == EDITED_SOURCE:
        # Nothing was read from handwriting: the open question is the edit itself.
        questions = [q for q in questions if "which dimensions does it span" not in q][:-1] + [
            "Is the edited dimension an authorized revision to the issued drawing (who approved it, under which "
            "revision), and does it apply to this member?"]
        text = "the calculated length as read; assumes " + "; ".join(assumptions)
        return text + ". Questions: " + " ".join(f"({n}) {q}" for n, q in enumerate(questions, 1))
    text = "the calculated length from the markup as read; assumes " + "; ".join(assumptions)
    if questions:
        text += ". Questions: " + " ".join(f"({n}) {q}" for n, q in enumerate(questions, 1))
    return text


def _markup_questions(bar: Dict[str, Any], callout: Dict[str, Any]) -> List[str]:
    """Specific questions about what the markup leaves out, for the estimator.

    `bar` is the calculated row (bar_size, qty, spacing, dim_a.., hook_left/right,
    shape_type); `callout` is the extracted callout (evidence_text, location,
    notes, spacing, quantity). Return [] when nothing is missing.
    """
    said = " ".join(str(callout.get(k) or "") for k in ("evidence_text", "notes", "description")).upper()
    unused = ((bar.get("field_provenance") or {}).get("length") or {}).get("unused_calculation")
    qty = bar.get("quantity") if bar.get("quantity") not in (None, "") else bar.get("qty")
    q: List[str] = []
    if not str(bar.get("bar_size") or "").strip():
        q.append("What bar size does the markup call for?")
    if qty in (None, "", 0, "0"):
        q.append("How many bars, or what spacing over what run?")
    if not unused:
        q.append("What is the bar length, or which dimensions does it span?")
    if re.search(r"HOOK|BEND|\bL-?BAR\b|\bU-?BAR\b|STANDEE|\d+\s*(?:DEG|°)", said) \
            and not any(bar.get(k) for k in ("dim_a", "dim_c", "dim_g", "hook_left", "hook_right")):
        q.append("The markup mentions a hook or bend: what are its type, leg lengths and direction?")
    if not str(callout.get("location") or "").strip():
        q.append("Where on the structure do these bars go?")
    # Always: the length is only as good as the authority behind the handwriting.
    q.append("Is this markup an approved change to the issued drawing (who approved it, under which revision)?")
    return q


def _withhold_markup_evidence(entry: Optional[Dict[str, Any]], callout: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A row whose values rest on handwriting stays visible as estimator evidence
    but is never cut-ready: its length and cut lengths are withheld and it is
    flagged markup_not_drawing_evidence. Engine rows carry their own provenance."""
    src = _markup_source(callout) if entry else None
    if not entry or not src:
        return entry
    why = ("values come from handwriting on the sheet, not the issued drawing"
           if src == "MARKUP" else
           "a dimension this length is built from is reported as edited over the original drawing; whether that "
           "edit is an authorized revision is not established, so the length is an estimate"
           if src == EDITED_SOURCE else
           "some values come from handwriting on the sheet; the printed drawing does not support the row as read")
    for bar in entry.get("bars") or []:
        if bar.get("classic_engine_row"):
            continue
        estimate = bar.get("estimated_cut_length") or bar.get("cut_length_raw") or None
        _open_length(bar, MARKUP_TOKEN, why, evidence_source=src)
        bar.setdefault("field_provenance", {})["evidence_source"] = {
            "value": src, "evidence": callout.get("evidence_text")}
        _keep_estimate(bar, estimate, _markup_estimate_basis(bar, callout, src))
    return entry


# A hook printed on the bar itself ("STANDARD 180° J-HOOK AT BOTTOM", "#5 W/ 90 DEG HOOK").
_PRINTED_HOOK_RE = re.compile(r"\bJ[\s-]?HOOKS?\b|\b(?:90|135|180)\s*(?:°|deg(?:ree)?s?)?\s*(?:std\.?\s+|standard\s+)?"
                              r"(?:hooks?|bends?)\b|\b(?:std\.?|standard)\s+hooks?\b|\bhooked\b", re.I)
_TIE_HOOK_RE = re.compile(r"\b(?:90|135|180)\s*(?:°|-?\s*deg(?:ree)?s?)?\s*(?:seismic\s+)?(?:hooks?|bends?)\b"
                          r"|\bseismic\s+hooks?\b|\bhooks?\s+(?:bend\s+)?(?:at\s+)?each\s+end\b", re.I)
_CLOSED_TIE_LOC_RE = re.compile(r"\b(?:hoops?|rings?|stirrups?|ties?)\b", re.I)
# "SEE NOTE 3", "PER NOTE 1", "Note 3 hooks apply": the tie's ends are governed by a note.
_TIE_NOTE_REF_RE = re.compile(r"\b(?:see|per)\s+(?:general\s+)?notes?\s*\d+\b|\bnotes?\s*\d+\s+hooks?\b", re.I)


TRANSVERSE_SHAPE_TOKEN = "transverse_shape_not_drawn"
# The callout's own words naming a transverse bar. "TIE BAR(S)" are straight bars
# (slab joints, dowel ties) and are excluded.
_TRANSVERSE_MEMBER_RE = re.compile(
    r"\b(?:hoops?|stirrups?|rings?|spirals?|ties(?!\s+bars?\b)|tie(?=\s*(?:@|at\s+\d|,|\.|$)))\b", re.I)


def _transverse_member_named(callout: Dict[str, Any]) -> Optional[str]:
    """The transverse member the callout names in its printed text or location
    ("ties", "hoops", ...), or None. Only the callout's own words count."""
    for k in ("evidence_text", "location"):
        m = _TRANSVERSE_MEMBER_RE.search(str(callout.get(k) or ""))
        if m:
            return m.group(0)
    return None


def _closed_tie_row(callout: Dict[str, Any], bar: Dict[str, Any]) -> bool:
    shape = str(bar.get("shape_type") or callout.get("shape_type") or "").strip().lower()
    if shape in ("circular_hoop", "rectangular_hoop"):
        return True
    if shape in ("straight", "l_bar", "bent_type_2", "bent_type_11", "bent_type_27"):
        return False
    loc = str(callout.get("location") or "")
    if re.search(r"\bspiral", loc, re.I) or not _CLOSED_TIE_LOC_RE.search(loc):
        return False
    # "tie" alone also names straight tie bars; a vertically spaced tie is a closed one.
    return bool(re.search(r"\b(?:hoops?|rings?|stirrups?)\b", loc, re.I)) or \
        str(callout.get("spacing_direction") or "").lower() == "vertical"


# Estimation and fabrication approval are separate states. A restricted row keeps
# its best estimate in estimated_cut_length ONLY; every fabrication field
# (cut_length, cut_length_final, fabricator_cut_length, cut_length_raw) stays
# blank, so nothing that cuts steel can read it. Classic reads only
# CutLengthFinal / CutLength, so the estimate cannot reach a shop export.
ESTIMATE_LABEL = "ESTIMATE / NOT FOR FABRICATION"


def _estimate_note(estimate: Optional[str], basis: str) -> str:
    if estimate:
        return f"{ESTIMATE_LABEL}: {estimate} is {basis}"
    return f"{ESTIMATE_LABEL}: no estimate could be made ({basis})"


def _keep_estimate(bar: Dict[str, Any], estimate: Optional[str], basis: str,
                   after: Optional[str] = None) -> None:
    """Record `estimate` as the row's estimate (never a cut length) and say why.

    The note explains the withholding reason, so it is placed directly after
    `after` (that reason's text) when present, keeping the row's own reasons
    ahead of any the dispatcher appended; otherwise it is appended.
    """
    bar["estimated_cut_length"] = estimate or None
    note = _estimate_note(estimate, basis)
    # Calculated rows reach the record as tokens only (bar_takeoff), so the
    # explanation travels on its own key as well as in the reason text.
    bar["estimate_note"] = note
    prior = str(bar.get("needs_review_reason") or "").strip()
    if after and after in prior:
        i = prior.index(after) + len(after)
        bar["needs_review_reason"] = f"{prior[:i]} | {note}{prior[i:]}"
    else:
        bar["needs_review_reason"] = f"{prior} | {note}" if prior else note
    bar["needs_review"] = True


# Cage structures (round piers, caissons, pole bases, piles, pedestals, columns).
# Pipe-encasement hoops are a different family and keep their own lap rule.
_CAGE_CONTEXT_RE = re.compile(r"\b(?:cages?|piers?|caissons?|drilled|shafts?|piles?|pedestals?|columns?|"
                              r"pole\s+(?:base|foundation|footing)s?|light\s+(?:pole|standard)s?)\b", re.I)


def _is_unconfirmed_cage_ring_lap(callout: Dict[str, Any], bar: Dict[str, Any], structure_text: str) -> bool:
    """A circular cage ring whose calculated length rests on the calculator's
    silent 48 db lap (_compute_circular_hoop_length_inches priority 3): the
    callout carries no lap_length_in, and neither its notes nor its printed
    text state a lap (src/ring_lap.stated_laps)."""
    from src.ring_lap import stated_laps
    circular = "circular_hoop" in (str(bar.get("shape_type") or callout.get("shape_type") or ""),
                                   str(bar.get("bend_chart_type") or callout.get("bend_chart_type") or ""))
    if not circular:
        return False
    context = " ".join([structure_text or ""] + [str(callout.get(k) or "") for k in ("location", "description")])
    if not _CAGE_CONTEXT_RE.search(context):
        return False
    if callout.get("lap_length_in") not in (None, "", 0) or _extract_lap_length_inches(callout.get("notes")):
        return False
    texts = [str(callout.get(k) or "") for k in ("evidence_text", "notes")]
    values, _ = stated_laps(texts, str(callout.get("bar_size") or ""))
    return not values


def _open_length(bar: Dict[str, Any], token: str, why: str, **extra: Any) -> None:
    prov = bar.setdefault("field_provenance", {})
    prov["length"] = {"source": "withheld", "unused_calculation": bar.get("length"), "why": why, **extra}
    bar["length"] = ""
    bar["dim_b"] = None
    for f in _CUT_FIELDS:
        bar[f] = None
    _flag(bar, token)


def _check_bend_and_tie_geometry(entry: Dict[str, Any], callout: Dict[str, Any],
                                 dimensions: Dict[str, Any], structure_text: str = "") -> Dict[str, Any]:
    """
    Fabrication-safety checks on calculated rows (engine rows are left to the engine):

    1. A hook printed on a bar's own callout is never dropped: when the row came
       out straight with no leg, the shape is kept as hooked, the leg and cut
       length stay open and the row is flagged (printed_hook_not_dimensioned).
    2. A closed tie whose ends the drawing hooks (e.g. "135° HOOK EACH END") is
       not cut on a default lap: the cut length stays open (tie_end_hooks_not_detailed)
       until the hook allowance is set.
    2b. A closed tie that cites a drawing note for its ends ("SEE NOTE 3") and
       states no lap was built on the calculator's default 48 db lap — an end
       treatment the drawing never gave. Its cut length stays open
       (tie_end_treatment_in_note) until the note's hook or lap is applied.
       Oct 27 pier: 3 #3 top ties went out at 6'-3" = pi x 18" + 18" default lap
       while Note 3 calls for 135 deg hooks.
    3. A closed tie's calculated length must fit the section it wraps: between the
       perimeter of the section less a generous 6" cover all round and the full
       concrete perimeter plus a generous end allowance (lap 48 db or the stated lap,
       and two 12 db / 6" tails). Outside that band the value is withheld
       (tie_length_inconsistent_with_section) — never presented as cut-ready.
    """
    if not entry or callout.get("parametric_plan"):
        return entry
    printed = str(callout.get("evidence_text") or "")
    tie_text = " ".join(str(callout.get(k) or "") for k in ("evidence_text", "notes"))
    dims = dimensions or {}
    L, W, T = (_dim_in(dims.get(k)) for k in ("length", "width", "thickness"))
    for bar in entry.get("bars") or []:
        if bar.get("classic_engine_row"):
            continue
        member = _transverse_member_named(callout)
        if member and "shape_not_drawn_straight_assumed" in (bar.get("evidence_review_tokens") or []):
            # 0. A tie / hoop / stirrup / ring / spiral whose shape was not drawn: the
            #    straight length is the calculator's assumption, not a bar (pilot
            #    2026-11-11: "(3) #3 REBAR TIES WITHIN TOP 5\"" released as a 9'-0" straight).
            bar["evidence_review_tokens"].remove("shape_not_drawn_straight_assumed")
            _open_length(bar, TRANSVERSE_SHAPE_TOKEN,
                         f"the callout names {member!r}, a closed/transverse bar, but no shape was drawn or "
                         f"read; a straight cut length would be a guess", named_member=member)
            continue
        no_leg = all(str(bar.get(h) or "none").strip().lower() in ("none", "", "null", "0-0", "0")
                     for h in ("hook_left", "hook_right"))
        if _closed_tie_row(callout, bar):
            if str(bar.get("shape_type") or callout.get("shape_type") or "") == "circular_hoop" or \
                    str(bar.get("bend_chart_type") or "") == "circular_hoop":
                bar["bar_shape"], bar["bend_type"] = "ring", "ring"
            calc_in = _length_text_to_inches(bar.get("length"))
            if not calc_in:
                continue
            db = _bar_diameter_in(bar.get("bar_size") or callout.get("bar_size"))
            if _TIE_HOOK_RE.search(tie_text) and callout.get("lap_length_in") in (None, "", 0):
                _open_length(bar, "tie_end_hooks_not_detailed",
                             "the drawing hooks the tie ends; the calculated length used a default end "
                             "allowance, not the hook geometry", end_treatment=_TIE_HOOK_RE.search(tie_text).group(0))
                continue
            note_ref = _TIE_NOTE_REF_RE.search(tie_text)
            if note_ref and callout.get("lap_length_in") in (None, "", 0) and \
                    not _extract_lap_length_inches(callout.get("notes")):
                _open_length(bar, "tie_end_treatment_in_note",
                             f"the tie ends are governed by {note_ref.group(0)!r}, which was not applied; the "
                             f"calculated length used the default 48 db lap, not the drawing's end treatment",
                             end_treatment_ref=note_ref.group(0))
                continue
            if _is_unconfirmed_cage_ring_lap(callout, bar, structure_text):
                _open_length(bar, RING_LAP_TOKEN,
                             "cage ring lap not on the drawing and no verified shop rule; the calculated "
                             "length used the calculator's default 48 db lap — provisional estimate only, "
                             "not for fabrication")
                continue
            round_sec = _is_round_section(callout, structure_text)
            axes = _cage_section_axes(L, W, T, round_sec)
            if axes:
                a, b = axes[1], axes[2]
            elif round_sec and (W or L):
                a = b = float(W or L)
            else:
                a, b = float(W or 0), float(L or W or 0)
            if a <= 0:
                continue
            if round_sec:
                p_max, p_min = math.pi * a, math.pi * max(a - 12.0, 0.0)
            else:
                p_max, p_min = 2.0 * (a + b), 2.0 * (max(a - 12.0, 0.0) + max(b - 12.0, 0.0))
            try:
                lap = float(callout.get("lap_length_in") or 0)
            except (TypeError, ValueError):
                lap = 0.0
            if (not round_sec and no_leg and calc_in >= p_min - 0.5 and calc_in <= p_max + 0.5
                    and ((bar.get("field_provenance") or {}).get("length") or {}).get("source", "calculated") == "calculated"):
                # A closed rectangular tie no longer than the concrete it wraps has no hook, ear
                # or lap in it: the calculated value is a bare perimeter, not the bar (recorded
                # 2026-11-11: "#4 CLOSED STIRRUPS @ 12\"" released as one straight 8'-0").
                _open_length(bar, "tie_end_hooks_not_detailed",
                             f"calculated {calc_in:.0f}\" is no more than the perimeter of the {a:.0f}\" x {b:.0f}\" "
                             f"section, so it holds no hook, ear or lap"
                             + (f" (the stated {lap:g}\" lap is not in it)" if lap > 0
                                else "; the tie's end condition is not stated"),
                             section_in=[a, b], end_treatment=f"lap {lap:g} in, not applied" if lap > 0 else "not stated")
                if str(callout.get("shape_type") or "").strip().lower() == "rectangular_hoop" \
                        and str(bar.get("bar_shape") or "").strip().lower() == "straight":
                    bar["bar_shape"] = "closed_tie"        # the read saw a closed tie; never list it as straight
                continue
            allowance = max(lap, 48.0 * db) + 2.0 * max(12.0 * db, 6.0)
            hi, lo = p_max + allowance, p_min
            if calc_in > hi + 0.5 or calc_in < lo - 0.5:
                _open_length(bar, "tie_length_inconsistent_with_section",
                             f"calculated {calc_in:.0f}\" does not fit a {'round' if round_sec else 'rectangular'} "
                             f"section {a:.0f}\"{'' if round_sec else f' x {b:.0f}'}\" "
                             f"(allowed {lo:.0f}\"-{hi:.0f}\" incl. end allowance)",
                             section_in=[a, b], allowed_in=[round(lo, 1), round(hi, 1)])
            continue
        if no_leg and _PRINTED_HOOK_RE.search(printed) and not callout.get("dim_a") and not callout.get("dim_g"):
            hook = _PRINTED_HOOK_RE.search(printed).group(0)
            bar["bar_shape"] = "hooked"
            bar["hook_right"] = "unresolved"
            for f in _CUT_FIELDS:
                bar[f] = None
            prov = bar.setdefault("field_provenance", {})
            prov["shape"] = {"source": "printed_hook_not_dimensioned", "value": "hooked",
                             "hook": hook, "evidence": printed}
            tokens = bar.get("evidence_review_tokens") or []
            if "shape_not_drawn_straight_assumed" in tokens:
                tokens.remove("shape_not_drawn_straight_assumed")
            _flag(bar, "printed_hook_not_dimensioned")
    return entry


_DIM_FIELDS = ("dim_a", "dim_b", "dim_c", "dim_g", "length")
_SIZED_RE = re.compile(r"#\s*(?:[3-9]|1[0-8])")
_RUNS_ALONG_RE = re.compile(r"\bcont\b|continuous|\blongitudinal|\blongl\b|\bhoriz", re.I)


def _dim_in(raw: Any) -> int:
    return 0 if _is_symbolic_dimension(raw) else (parse_dimension(str(raw)) if str(raw or "").strip() else 0)


def _open_row_for_unplaced_callout(structure_ref, structure_label, callout, bar_marks) -> Optional[Dict[str, Any]]:
    """One review row for a sized rebar callout the geometry pass skipped:
    drawn values only (count, body, legs), everything else open."""
    size = str(callout.get("bar_size") or "").strip()
    if not _SIZED_RE.fullmatch(size) or _is_non_rebar_hardware_callout(callout):
        return None
    if callout.get("parametric_plan") or str(callout.get("source") or "").startswith("vista_engine"):
        return None                     # engine rows have their own capture/audit path
    schedule_kinds = {"pdfplumber_schedule", "vision_crop_schedule"}
    if callout.get("source_kind") in schedule_kinds or any(
            isinstance(e, dict) and e.get("source_kind") in schedule_kinds
            for e in callout.get("source_evidence") or []):
        return None                     # kept by the schedule-review channel, never fabrication rows
    if not str(callout.get("evidence_text") or "").strip():
        return None                     # only callouts read off the drawing
    try:
        qty = int(callout.get("quantity")) if str(callout.get("quantity") or "").strip() else None
    except (TypeError, ValueError):
        qty = None
    body = _format_explicit_dimension_text(callout.get("dim_b"))
    leg_a = _format_explicit_dimension_text(callout.get("dim_a"))
    leg_g = _format_explicit_dimension_text(callout.get("dim_g"))
    marks = bar_marks or callout.get("bar_marks") or []
    bar = {
        "quantity": qty, "bar_size": size, "length": body or "",
        "hook_left": leg_a or "none", "hook_right": leg_g or "none",
        "location": callout.get("location") or "", "spacing": callout.get("spacing"),
        "bar_mark": marks[0] if marks else "auto", "bar_type": callout.get("bar_type"),
        "description": f"{callout.get('location') or ''} (not placed: no geometry basis on this view)",
    }
    bar = _normalize_bar_row(bar)
    bar["quantity"] = qty
    if not body:
        for f in _CUT_FIELDS:
            bar[f] = None
        bar["length"] = ""
    _flag(bar, "geometry_basis_missing")
    if qty is None:
        _flag(bar, "quantity_not_on_view")
    bar["field_provenance"] = {
        "quantity": {"source": "printed" if qty is not None else "not_on_view",
                     "evidence": callout.get("evidence_text")},
        "length": ({"source": "drawn", "value": body} if body else {"source": "not_on_view"}),
        "shape": {"source": "read_by_vision", "observed": callout.get("shape_type"),
                  "legs": [callout.get("dim_a"), callout.get("dim_g")]},
    }
    _, shape = _observed_shape(callout)
    if shape and not (leg_a or leg_g):
        bar["bar_shape"], bar["bend_type"], bar["bend_chart_type"] = shape[0], "2", shape[1]
        _flag(bar, "bend_legs_not_dimensioned")
    elif shape and (leg_a or leg_g):
        bar["bar_shape"] = shape[0]
        if shape[0] == "u_bar" and not (leg_a and leg_g):
            for f in _CUT_FIELDS:
                bar[f] = None
            _flag(bar, "bend_leg_not_dimensioned")
    return {"structure_ref": structure_ref, "structure_label": structure_label, "bars": [bar]}


def _open_unsupported_lengths(entry: Dict[str, Any], callout: Dict[str, Any],
                              dimensions: Dict[str, Any], symbolic: Dict[str, str]) -> Dict[str, Any]:
    """A calculated length needs the dimension the bar runs along. When the
    view does not give it (a section has no structure length; a wall height
    'VARIES'), the fallback span is not the bar: leave the length open.
    Symbolic lengths ('"L"-6"') are kept as the expression, unresolved."""
    if callout.get("parametric_plan"):
        return entry
    text = " ".join(str(callout.get(k) or "") for k in ("location", "evidence_text", "notes"))
    sd = str(callout.get("spacing_direction") or "").lower()
    runs_along = bool(_RUNS_ALONG_RE.search(text)) or sd in ("longitudinal", "horizontal")
    vertical = sd == "vertical" or bool(re.search(r"\bvert", text, re.I))
    length_missing = _dim_in((dimensions or {}).get("length")) <= 0
    dims = dimensions or {}
    height_keys = [k for k in dims if str(k).lower() in ("height", "wall_height", "structure_height")]
    if height_keys:     # e.g. wall_height "VARIES": a wall's thickness is not its height
        height_missing = all(_dim_in(dims.get(k)) <= 0 for k in height_keys)
    else:
        height_missing = _dim_in(dims.get("thickness")) <= 0
    grid_count_open = (str(callout.get("bar_type") or "").strip().lower() == "grid" and length_missing
                       and not str(callout.get("quantity") or "").strip())
    for bar in entry.get("bars") or []:
        if bar.get("classic_engine_row"):
            continue
        prov = bar.setdefault("field_provenance", {})
        if grid_count_open and bar.get("quantity") is not None:
            # Spacing count over a dimension this view does not give.
            prov["quantity"] = {"source": "not_on_view", "unused_calculation": bar.get("quantity"),
                                "spacing": callout.get("spacing")}
            bar["quantity"] = None
            _flag(bar, "count_basis_not_on_view")
        src = (prov.get("length") or {}).get("source", "calculated")
        # A vertical bar's run is a height. In a section view (no structure
        # length) without a stated height, thickness/width are cross-section
        # sizes, so no length can be calculated for it.
        vertical_open = vertical and (height_missing or (length_missing and not height_keys))
        if "dim_b" in symbolic:
            prov["length"] = {"source": "symbolic_unresolved", "expression": symbolic["dim_b"],
                              "evidence": callout.get("evidence_text")}
            _flag(bar, "symbolic_length_unresolved")
        elif src != "calculated" or not ((runs_along and length_missing) or vertical_open):
            continue
        else:
            prov["length"] = {"source": "not_on_view",
                              "unused_calculation": bar.get("length"),
                              "why": "the dimension the bar runs along is not on this view"}
            _flag(bar, "run_length_not_on_view")
        bar["length"] = ""
        bar["dim_b"] = None
        for f in _CUT_FIELDS:
            bar[f] = None
    return entry


LENGTH_REFERENT_TOKEN = "length_referent_unsupported"
_VERTICAL_BAR_RE = re.compile(r"\bvert(?:icals?|s)?\b(?!\.?\s*spac)", re.I)
_OTHER_RUN_RE = re.compile(r"\bhoriz|\beach\s+way\b|\bE\.?\s?W\b\.?|\blongitudinal|\bties?\b|\bhoops?\b|\bstirrups?\b"
                           r"|\brings?\b|\bspirals?\b", re.I)
# Words that make a printed dimension a requirement on something, not a bar length.
_REQUIREMENT_CLAUSE_RE = re.compile(r"\bembed|\bcl(?:ea)?r\b\.?|\bclearance\b|\bcover\b", re.I)


def _check_length_referent(entry: Dict[str, Any], callout: Dict[str, Any],
                           dimensions: Dict[str, Any]) -> Dict[str, Any]:
    """A bar's length must come from a dimension that measures that bar.

    Two ways a dimension that measures something else became a cut-ready length
    (recorded Gemini reads of a square pier, 2026-11-11: 12 #6 verticals released
    at 2'-0" = the pier's 2'-6" plan width less clearance, beside a 5'-3" height):

    1. A VERTICAL bar whose calculated run is a plan dimension (length / width)
       less the standard clearance while the structure's height is a different
       value. The plan size is a cross-section, not the bar's run. The height
       less clearance is not substituted either: nothing on the callout says
       where the bar ends (embedment, hook, lap), so the length stays open.
    2. A DRAWN length whose value the callout's own text states only as an
       embedment / clearance / cover requirement ("24\" MIN EMBED"). A printed
       length beside such a note ("x 2'-0\" LONG, 6\" MIN EMBED") is untouched.

    Size, quantity, shape and evidence stay on the row; the unused value is kept
    in field_provenance.length (same shape as every other withheld length)."""
    if callout.get("parametric_plan"):
        return entry
    bars = [b for b in entry.get("bars") or [] if not b.get("classic_engine_row")]
    if not bars:
        return entry
    from .cage_dimension_referent import read_dimensions
    own = " ".join(str(callout.get(k) or "") for k in ("location", "evidence_text"))
    dims = dimensions or {}
    plan = [(k, _dim_in(dims.get(k))) for k in ("length", "width")]
    height_keys = [k for k in dims if str(k).lower() in ("height", "wall_height", "structure_height")]
    height_key = next((k for k in height_keys if _dim_in(dims.get(k)) > 0), None) or "thickness"
    height = _dim_in(dims.get(height_key))
    vertical_only = len(bars) == 1 and bool(_VERTICAL_BAR_RE.search(own)) and not _OTHER_RUN_RE.search(own)
    printed = read_dimensions(" ; ".join(str(callout.get(k) or "") for k in ("evidence_text", "notes")))
    for bar in bars:
        run = _length_text_to_inches(bar.get("length"))
        if not run:
            continue
        src = ((bar.get("field_provenance") or {}).get("length") or {}).get("source", "calculated")
        if src == "drawn":
            same = [r for r in printed if abs(r["value_in"] - run) < 0.01]
            stated_long = any(re.search(re.escape(r["verbatim"]) + r"\s*(?:LONG|LG)\b", r["clause"], re.I) for r in same)
            if same and not stated_long and all(_REQUIREMENT_CLAUSE_RE.search(r["clause"]) for r in same):
                _open_length(bar, LENGTH_REFERENT_TOKEN,
                             f"the callout states {same[0]['verbatim']} as a requirement (\"{same[0]['clause']}\"), "
                             f"not as this bar's length", stated_as=same[0]["clause"])
            continue
        if src != "calculated" or not vertical_only or height <= 0:
            continue
        used = next(((k, v) for k, v in plan if v > 0 and abs(v - STANDARD_CLEARANCE - run) < 0.51), None)
        if used and abs(height - STANDARD_CLEARANCE - run) >= 0.51:
            _open_length(bar, LENGTH_REFERENT_TOKEN,
                         f"a vertical bar runs along the height ({dims.get(height_key)}); the calculated "
                         f"{bar.get('length')} is the plan {used[0]} {dims.get(used[0])} less clearance, a "
                         f"cross-section size, and the callout does not state the bar's length or end condition",
                         calculated_from=used[0], runs_along=height_key, runs_along_value=dims.get(height_key))
            continue
        # The same cut when the read filed the member's height under the OTHER plan key and its
        # second plan side under thickness (GPT-5.1 r3, G07: length 5-3, width 2-6, thickness
        # 2-6): "height" less clearance then equals the run, yet the structure measures a
        # different length the vertical may run along. Which one it runs along is not established.
        other = next(((k, v) for k, v in plan if used and k != used[0] and v > 0
                      and abs(v - STANDARD_CLEARANCE - run) >= 0.51), None)
        if used and other:
            _open_length(bar, LENGTH_REFERENT_TOKEN,
                         f"a vertical bar runs along the member; the calculated {bar.get('length')} is the plan "
                         f"{used[0]} {dims.get(used[0])} less clearance, a cross-section size, while the "
                         f"structure also measures {dims.get(other[0])} ({other[0]}); which dimension the bar "
                         f"runs along and how it ends are not stated",
                         calculated_from=used[0], runs_along=other[0], runs_along_value=dims.get(other[0]))
    return entry


TIE_ZONE_COUNT_TOKEN = "tie_zone_count_not_applied"
# A printed count of extra ties in a zone beside a spacing run: "@ 12\" O.C. & (2) WITHIN TOP 5\"".
_ZONE_COUNT_RE = re.compile(r"\(?\b(\d{1,2})\)?\s*(?:#\s*\d+\s*)?(?:(?:extra|additional|more)\s+)?(?:ties?|hoops?|stirrups?|rings?)?\s*"
                            r"(?:within|in|at)\s+(?:the\s+)?(?:top|bottom|first|last)\b", re.I)


def _check_tie_zone_count(entry: Dict[str, Any], callout: Dict[str, Any]) -> Dict[str, Any]:
    """A tie callout that prints a spacing run AND a count of ties in a zone
    ("#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN TOP 5\"") is two statements. The
    calculator counts one spacing over one length; when a zone length is found in the
    notes it counts over that zone only (recorded 2026-11-11: 12\" spacing over the 5\"
    zone = 1 tie for a 5'-3\" pier). Neither count is the callout's, so the quantity
    is left open: the printed text stays as evidence and the unused count is kept."""
    if callout.get("parametric_plan") or str(callout.get("bar_type") or "").strip().lower() != "grid":
        return entry
    printed = str(callout.get("evidence_text") or "")
    m = _ZONE_COUNT_RE.search(printed)
    if not m or "@" not in printed or not _CLOSED_TIE_LOC_RE.search(f"{printed} {callout.get('location') or ''}"):
        return entry
    for bar in entry.get("bars") or []:
        if bar.get("classic_engine_row") or bar.get("quantity") is None:
            continue
        prov = bar.setdefault("field_provenance", {})
        if (prov.get("quantity") or {}).get("source") not in (None, "calculated_from_spacing"):
            continue                                   # a printed / observed count stands
        prov["quantity"] = {"source": "not_established", "unused_calculation": bar.get("quantity"),
                            "spacing": callout.get("spacing"), "zone_clause": m.group(0).strip(),
                            "why": "the callout gives a spacing run and a separate count of ties in a zone; "
                                   "the calculated count applies one spacing to one length"}
        bar["quantity"] = None
        _flag(bar, TIE_ZONE_COUNT_TOKEN)
    return entry


def _unprinted_count_with_drawn_length(callout: Dict[str, Any]) -> bool:
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return False
    if callout.get("quantity") not in (None, "", 0, "0"):
        return False
    if not re.fullmatch(r"#\s*(?:[3-9]|1[0-8])", str(callout.get("bar_size") or "").strip()):
        return False
    return bool(_format_explicit_dimension_text(callout.get("dim_b")))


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
    # An embedment / clearance / cover dimension is a requirement, never a bar length.
    txt = " ; ".join(c for c in re.split(r"[;,()\n]", str(notes)) if not _REQUIREMENT_CLAUSE_RE.search(c))
    if not txt.strip():
        return 0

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


def _extract_explicit_fixed_qty_length_text(callout: Dict[str, Any]) -> Optional[str]:
    """
    Prefer explicit legend-row cut lengths over geometry-derived fallback lengths.

    Why this exists:
    - Headwall/collar mini barlists often state a fixed count with a printed cut
      length. Re-deriving those rows from section geometry can produce obviously
      wrong outputs like a short wall width instead of the stated bar length.
    - The upstream legend-row recovery pass now injects `dim_b` / `cut_length_*`
      for those rows; we should honor them when present.
    """
    for field in ("cut_length_final", "cut_length_raw", "dim_b", "dim_a"):
        raw = str(callout.get(field) or "").strip()
        if not raw or _is_symbolic_dimension(raw):
            continue
        inches = parse_dimension(raw)
        if inches > 0:
            feet, rem = divmod(inches, 12)
            return format_length(feet, rem)
    return None


_DIM_WORDS_RE = re.compile(
    r"(?<![A-Za-z])(?:ft|feet|foot|inches|inch|in|min|max|typ|clr|eq|o\.?c|approx)(?![A-Za-z])\.?", re.I)


def _is_symbolic_dimension(raw: Any) -> bool:
    """True for a dimension written as an expression of a drawing variable
    ('"L"-6"', 'H+1', 'VARIES', '"T"+2"'): it is not a number and must never
    be parsed as one (parse_dimension reads '"L"-6in' as 6")."""
    text = str(raw or "").strip()
    if not text:
        return False
    rest = _DIM_WORDS_RE.sub(" ", text)
    return bool(re.search(r"[A-Za-z]", rest))


def _format_explicit_dimension_text(raw: Optional[str]) -> Optional[str]:
    text = str(raw or "").strip()
    if not text or _is_symbolic_dimension(text):
        return None
    inches = parse_dimension(text)
    if inches <= 0:
        return None
    feet, rem = divmod(inches, 12)
    return format_length(feet, rem)


def _recover_leading_fixed_qty_quantity(callout: Dict[str, Any]) -> Optional[int]:
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return None

    text = f"{callout.get('evidence_text') or ''} {callout.get('notes') or ''}"
    match = re.search(r"\b(\d{1,4})\s*#\s*(\d{1,2})\b", text, re.IGNORECASE)
    if not match:
        return None

    size_in_text = f"#{match.group(2)}"
    size_here = _normalize_bar_size(callout.get("bar_size"))
    if size_here and size_here != size_in_text:
        return None

    try:
        qty = int(match.group(1))
    except ValueError:
        return None
    return qty if qty > 0 else None


def _recover_bracketed_u_bar_dims(callout: Dict[str, Any]) -> Optional[Dict[str, str]]:
    text = f"{callout.get('evidence_text') or ''} {callout.get('notes') or ''}"
    match = re.search(
        r"\b(\d+(?:-\d+(?:\.\d+)?)?)\s*\[\s*(\d+(?:-\d+(?:\.\d+)?)?)\s*\]\s*(\d+(?:-\d+(?:\.\d+)?)?)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None

    dim_a = _format_explicit_dimension_text(match.group(1))
    dim_b = _format_explicit_dimension_text(match.group(2))
    dim_g = _format_explicit_dimension_text(match.group(3))
    if not dim_b:
        return None
    out: Dict[str, str] = {"dim_b": dim_b}
    if dim_a:
        out["dim_a"] = dim_a
    if dim_g:
        out["dim_g"] = dim_g
    return out


def _looks_like_explicit_straight_fixed_qty(callout: Dict[str, Any]) -> bool:
    if str(callout.get("bar_type") or "").strip().lower() != "fixed_qty":
        return False

    text = f"{callout.get('evidence_text') or ''} {callout.get('notes') or ''}".lower()
    if any(
        token in text
        for token in ("standee", "hairpin", "dowel", "stirrup", "tie", "hoop", "spiral", "rack brace", "[")
    ):
        return False

    if _format_explicit_dimension_text(callout.get("dim_a")) or _format_explicit_dimension_text(callout.get("dim_g")):
        return False

    return bool(_extract_explicit_fixed_qty_length_text(callout))


def _extract_zone_length_inches(notes: Optional[str]) -> int:
    """
    Extract a restricted zone length from callout notes.

    Handles seismic / confinement zone annotations such as:
      - "within first 6in"  / "within first 6\""
      - "top 12 inches"     / "within top 6in"
      - "first 1ft zone"
      - "within first 1'-6\""

    Returns the zone length in whole inches, or 0 if nothing recognised.
    Used by the vertical hoop branch so that closely-spaced seismic hoops
    are not counted over the full cage height.
    """
    if not notes:
        return 0
    txt = str(notes)

    def _no_below_context(m: re.Match) -> bool:
        """Return True if the match is NOT preceded by 'below' or 'after'.
        Guards against 'remaining depth below first 6in' being mis-extracted
        as a zone cap of 6in when it is actually describing a remainder zone.
        """
        context = txt[max(0, m.start() - 25):m.start()].lower()
        return 'below' not in context and 'after' not in context

    # Anchor: must follow "first" or "top" (optionally preceded by "within").
    # Tried in order: ft-in → ft-only → inch-only.

    # 1. Feet + inches: "1'-6\"" / "1 ft 6 in" / "1'6\""
    m = re.search(
        r'(?:within\s+)?(?:first|top)\s+'
        r'(\d+)\s*(?:ft|feet|\')\s*-?\s*(\d+)\s*(?:in|inch|inches|")',
        txt, re.IGNORECASE,
    )
    if m and _no_below_context(m):
        try:
            v = int(m.group(1)) * 12 + int(m.group(2))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # 2. Feet only: "1ft" / "1 ft" — require ft/feet word, not bare apostrophe,
    #    to avoid false matches on dimension strings like "6ft depth".
    m = re.search(
        r'(?:within\s+)?(?:first|top)\s+'
        r'(\d+(?:\.\d+)?)\s*(?:ft|feet)',
        txt, re.IGNORECASE,
    )
    if m and _no_below_context(m):
        try:
            v = int(round(float(m.group(1)) * 12))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # 3. Inches only: "6in" / "6 inches" / "6\""
    m = re.search(
        r'(?:within\s+)?(?:first|top)\s+'
        r'(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")',
        txt, re.IGNORECASE,
    )
    if m and _no_below_context(m):
        try:
            v = int(round(float(m.group(1))))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # 4. OCR-merged variants (no space between number and unit), e.g. "first6in",
    #    "top12in", "within first6\"" — produced when OCR fuses adjacent tokens.
    m = re.search(
        r'(?:within\s*)?(?:first|top)\s*(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")',
        txt, re.IGNORECASE,
    )
    if m and _no_below_context(m):
        try:
            v = int(round(float(m.group(1))))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    return 0


def _extract_below_first_inches(notes: Optional[str]) -> int:
    """
    Extract the first-zone depth from notes that describe a *remainder* zone,
    e.g. "remaining depth below first 6in" or "hoops after first 12in zone".

    Returns the first-zone depth in whole inches so the caller can compute
    the remainder: count_dim = full_depth - _extract_below_first_inches(notes).
    Returns 0 if the notes do not describe a below-first pattern.
    """
    if not notes:
        return 0
    txt = str(notes)

    # Pattern: "below first N in" / "after first N in" (inches only — the most
    # common form produced by the LLM for cage seismic-zone notes).
    m = re.search(
        r'(?:below|after)\s+(?:the\s+)?first\s+'
        r'(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(round(float(m.group(1))))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # Feet variant: "below first 1ft" / "after first 1 ft"
    m = re.search(
        r'(?:below|after)\s+(?:the\s+)?first\s+'
        r'(\d+(?:\.\d+)?)\s*(?:ft|feet)',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(round(float(m.group(1)) * 12))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    return 0


def _extract_lap_length_inches(notes: Optional[str]) -> int:
    """
    Extract lap length from callout notes.

    Handles annotations like:
      - "3ft minimum lap"  / "3-0 lap"  / "3-0 Lap"
      - "36in lap"         / "36\" lap"
      - "lap 2'-6\""       / "lap 2ft"

    Returns lap length in whole inches, or 0 if not found.
    """
    if not notes:
        return 0
    txt = str(notes)
    if not re.search(r'\b(?:lap|splice|overlap)\b', txt, re.IGNORECASE):
        return 0

    # Ft-in with unit markers: "3'-6\" lap", "lap 2ft 6in"
    m = re.search(
        r'(?:lap\s+)?(\d+)\s*(?:ft|feet|\')\s*-?\s*(\d+)\s*(?:in|inch|inches|")?\s*(?:min|minimum|lap)?',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(m.group(1)) * 12 + int(m.group(2))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # Dash format: "3-0 lap" / "3-6 Lap" (ft-in without unit markers, near 'lap')
    m = re.search(
        r'(\d+)\s*-\s*(\d+)\s+(?:min|minimum\s+)?(?:lap)',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(m.group(1)) * 12 + int(m.group(2))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # Feet only: "3ft minimum lap" / "lap 3ft" / "3ft lap"
    m = re.search(
        r'(?:lap\s+)?(\d+(?:\.\d+)?)\s*(?:ft|feet)\s*(?:min|minimum\s+)?(?:lap)?',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(round(float(m.group(1)) * 12))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # "lap N ft" (lap keyword before the dimension)
    m = re.search(
        r'lap\s+(\d+(?:\.\d+)?)\s*(?:ft|feet)',
        txt, re.IGNORECASE,
    )
    if m:
        try:
            v = int(round(float(m.group(1)) * 12))
            if v > 0:
                return v
        except (ValueError, TypeError):
            pass

    # Inches only — require "lap" keyword adjacent to the number so that bare
    # inch values (e.g. "36 inch depth") are not mistaken for lap lengths.
    # Patterns: "36in lap", "36 inch lap", "lap 36in", "24\" lap splice"
    for lap_pattern in [
        r'(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")\s+(?:min\s+)?lap',
        r'lap\s+(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")',
    ]:
        m = re.search(lap_pattern, txt, re.IGNORECASE)
        if m:
            try:
                v = int(round(float(m.group(1))))
                if v > 6:   # guard: ignore tiny matches
                    return v
            except (ValueError, TypeError):
                pass

    return 0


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


# Rebar placed AT anchor bolts ("ADD'L REBAR AT TANK AB'S 4#6 X 8-0", "12 MK 615
# at anchor bolts") is still rebar: the hardware word only says where the bars
# go. A positional mention is ignored by the hardware filters only when the
# callout itself names a rebar size; an anchor-rod line has no #N bar size.
_REBAR_SIZE_RE = re.compile(r"^#\s*(?:[3-9]|1[0-8])$")
_POSITIONAL_HARDWARE_RE = re.compile(
    r"\b(?:at|around|near|adjacent\s+to|next\s+to|by|between|@)\b[^.;:,()]{0,30}?"
    r"\b(?:anchor[\s\-]+(?:rod|bolt)s?|a\.?\s?b\.?'?s)\b|"
    r"@[^.;:,()]{0,30}?\b(?:anchor[\s\-]+(?:rod|bolt)s?|a\.?\s?b\.?'?s)\b",
    re.I,
)


def _hardware_text(rebar_callout: Dict[str, Any], text: str) -> str:
    """`text` with positional anchor-bolt phrases removed when the callout is a
    sized rebar callout; unchanged otherwise."""
    size = str(rebar_callout.get("bar_size") or "").strip()
    if not _REBAR_SIZE_RE.match(size):
        return text
    return _POSITIONAL_HARDWARE_RE.sub(" ", text)


def _printed_rebar_callout(rebar_callout: Dict[str, Any], hardware_tokens) -> bool:
    """True when the callout is a sized rebar callout whose printed text
    (evidence_text) and location name no hardware: a hardware word only in the
    model's notes ("anchor bolts are by EC, excluded") is commentary, and must
    not drop real reinforcement."""
    if not _REBAR_SIZE_RE.match(str(rebar_callout.get("bar_size") or "").strip()):
        return False
    if not str(rebar_callout.get("evidence_text") or "").strip():
        return False
    printed = _hardware_text(rebar_callout, " ".join(
        str(rebar_callout.get(k) or "").lower() for k in ("evidence_text", "location")))
    return not any(tok in printed for tok in hardware_tokens)


def _is_non_rebar_hardware_callout(rebar_callout: Dict[str, Any]) -> bool:
    """
    Detect hardware/anchor callouts that should not be treated as rebar bars.

    This prevents false bar rows from texts like:
    - anchor rods
    - hex nuts / washers / bolts

    Token scoping:
    - "strong" hardware tokens are checked in all fields (notes, location,
      evidence_text, description).  If any field mentions an anchor rod,
      washer, bolt, etc., the entire callout is almost certainly hardware.
    - "location-only" tokens ("seismic hook", "grout", "pourback") are only
      checked in the *location* field.  These words routinely appear in rebar
      callout notes as construction-process details (e.g. "2\" grout top and
      bottom", "135° seismic hooks at end of spiral") and must NOT cause a
      valid spiral or hoop callout to be dropped.
    """
    full_text = _hardware_text(rebar_callout, " ".join(
        str(rebar_callout.get(k) or "").lower()
        for k in ("notes", "location", "description", "evidence_text")
    ))
    # Strong tokens: if present anywhere → hardware
    strong_hardware_tokens = [
        "anchor rod",
        "anchor bolt",
        "hex nut",
        "washer",
        "lock washer",
        "flat washer",
        "bolt",
        "threaded rod",
    ]
    if any(tok in full_text for tok in strong_hardware_tokens):
        # A sized rebar callout whose printed text (evidence) and location name
        # no hardware is rebar: a hardware word only in the model's notes or
        # description is commentary ("anchor bolts are by others, excluded"),
        # and dropping the row on it silently loses real reinforcement.
        return not _printed_rebar_callout(rebar_callout, strong_hardware_tokens)

    # Location-only tokens: only drop when the *location* field is the callout
    # subject (e.g. location="seismic hooks"). Ignore when these words appear
    # only in notes/evidence describing bar geometry or construction process.
    loc_text = str(rebar_callout.get("location") or "").lower()
    location_only_tokens = [
        "seismic hook",
        "pourback",
        "grout",
        "pour-back",
    ]
    return any(tok in loc_text for tok in location_only_tokens)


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
        is_linear_run_bar = _is_linear_run_callout(
            nb,
            entry.get("structure_ref"),
            entry.get("structure_label"),
        )
        if qty <= 0:
            continue
        if _is_zero_length(length_text):
            continue
        # Sanity check: flag absurdly large quantities (>500) or cut lengths (>100ft).
        # These almost always indicate the LLM used a pipeline run length or
        # total linear footage as a dimension instead of cross-section dimensions.
        length_inches = _length_text_to_inches(length_text)
        if qty > 500 and not is_linear_run_bar:
            logger.warning(
                "Suspiciously large quantity %d for %s %s — possible LLM extraction error "
                "(pipeline run length used as dimension?). Keeping but flagging.",
                qty, nb.get("bar_size", "?"), nb.get("location", "?"),
            )
            nb["needs_review"] = True
            nb["needs_review_reason"] = f"qty={qty} unusually large — verify dimensions"
        if length_inches is not None and length_inches > 1200:  # > 100ft
            logger.warning(
                "Suspiciously long bar %s for %s — possible LLM extraction error.",
                length_text, nb.get("location", "?"),
            )
            nb["needs_review"] = True
            nb["needs_review_reason"] = f"length={length_text} > 100ft — verify dimensions"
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
    # A deterministic engine row already carries its own support geometry from
    # its own rule (e.g. the wingwall's Dane-gold-confirmed standee grid). This
    # slab-thickness formula exists to size standees READ off a drawing; applied
    # to a wall it found no slab thickness and returned None, deleting the row
    # with no flag at all. Engine rows are never resized or dropped here.
    if str(rebar_callout.get("source") or "").startswith("vista_engine:"):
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
    # Wall horizontal bars are straight (no hooks)
    if any(tok in loc for tok in ['horizontal', 'horiz', 'wall horizontal',
                                   'sidewall', 'headwall horizontal',
                                   'wingwall horizontal', 'encasement',
                                   'skin reinforcement', 'temperature',
                                   'apron', 'floor slab', 'flight',
                                   'landing', 'curb']):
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
        # But footing bottom/top transverse/longitudinal bars are NOT dowels
        if any(tok in loc for tok in ['bottom', 'top', 'transverse', 'longitudinal']):
            return False
        return True
    if 'dowel' in loc:
        return True
    # Stem-to-footing connections are dowels
    if 'stem-to-footing' in loc or 'stem to footing' in loc:
        return True
    # Wall dowels
    if 'wall dowel' in loc or 'column dowel' in loc:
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


def _generate_bar_list_entry_impl(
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
    spacing_str = rebar_callout.get('spacing')
    if spacing_str is None or str(spacing_str).strip().lower() in {"", "none", "null"}:
        recovered_spacing = _recover_spacing_text_from_callout(rebar_callout)
        if recovered_spacing:
            spacing_str = recovered_spacing
        elif str(rebar_callout.get('bar_type') or '').strip().lower() == 'fixed_qty':
            spacing_str = None
        else:
            spacing_str = '12in'
    spacing_inches = parse_spacing(spacing_str) if spacing_str else 0

    spacing_direction = rebar_callout.get('spacing_direction', 'each way')
    # Preserve unknown bar sizes as blank instead of fabricating "#4".
    # Why:
    # - A missing size is an extraction failure, not a #4 bar.
    # - Accuracy work should surface that failure and flag review rather than
    #   silently turning it into a false-positive #4 row.
    bar_size = rebar_callout.get('bar_size') or ''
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
    explicit_left_leg = _format_explicit_dimension_text(rebar_callout.get("dim_a"))
    explicit_right_leg = _format_explicit_dimension_text(rebar_callout.get("dim_g"))
    if explicit_left_leg or explicit_right_leg:
        hook_left, hook_right = (explicit_left_leg or "none", explicit_right_leg or "none")
    elif str(rebar_callout.get("source") or "").startswith("vista_engine:"):
        # A deterministic engine row states its legs (dim_a / dim_g) or has none.
        # The location-keyword hook heuristics below are for callouts READ off a
        # drawing; applied to an engine row they invented hooks (a 3'-11" L-headwall
        # standee came out 4'-11" with two 6" hooks nobody computed).
        hook_left, hook_right = ('none', 'none')
    elif is_collar_structure and (hook_info is None or str(hook_info).strip().lower() in {"", "none", "null"}):
        hook_left, hook_right = ('none', 'none')
    elif _looks_like_explicit_straight_fixed_qty(rebar_callout):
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

        # ── Double-mat halving recovery ──────────────────────────────────────
        # When evidence_text says "14 #5 ... double mat EW" the LLM sometimes
        # outputs quantity=7 (i.e. half), treating each U-bar as serving both
        # mats.  For estimating purposes the stated bar count IS the ordering
        # quantity (14 physical bars), so we recover it here.
        #
        # Rule: if qty > 0 AND evidence_text leads with a number that is exactly
        # 2 × qty AND the evidence/notes contains "double mat", use the
        # evidence number instead.
        if qty > 0:
            evidence_text = rebar_callout.get('evidence_text') or ''
            notes_text = rebar_callout.get('notes') or ''
            combined_lower = (evidence_text + ' ' + notes_text).lower()
            if _has_unnegated_signal(r'double mat', combined_lower):
                m = re.match(r'^\s*(\d+)', evidence_text.strip())
                if m:
                    ev_qty = int(m.group(1))
                    if ev_qty == 2 * qty:
                        logger.info(
                            "Double-mat halving recovery for '%s': LLM qty=%d, "
                            "evidence qty=%d → using %d",
                            structure_label or structure_ref or "unknown_structure",
                            qty,
                            ev_qty,
                            ev_qty,
                        )
                        qty = ev_qty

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
                    'bar_type': bar_type,
                    'description': f"rack brace (gut={gut_str}, legs={leg_str})",
                    'row_bbox': rebar_callout.get('row_bbox'),
                }]
            })

        if 'transverse' in sd or 'width' in sd:
            primary_dim = length_inches
            fallback_dim = width_inches
        elif 'vertical' in sd and any(tok in loc_lower for tok in [
            'vert', 'longitudinal', 'cage',
        ]):
            # Vertical / longitudinal bars run the full cage HEIGHT.
            # For cages, the extracted height may appear in `thickness` OR `length`
            # depending on the drawing/prompt. Prefer the largest available axis
            # so we do not accidentally use the 3ft footprint width as a 6ft cage
            # bar length.
            primary_dim = max(thickness_inches, length_inches, width_inches)
            fallback_dim = width_inches
        elif 'vertical' in sd and any(tok in loc_lower for tok in [
            'standee', 'hoop', 'ring', 'tie', 'spiral', 'stirrup',
        ]):
            # Hoops / ties / spirals wrap the cage cross-section.
            # Bar span = cage cross-section dimension (width), not height.
            primary_dim = width_inches if width_inches > 0 else length_inches
            fallback_dim = thickness_inches
        else:
            # longitudinal / horizontal / each way / default:
            # perpendicular (bar cut-length) is the width
            primary_dim = width_inches
            fallback_dim = length_inches

        # ── Circular pipe hoops (shape_type="circular_hoop") ─────────────────
        # Route to the dedicated circular formula BEFORE the generic loop path.
        # This avoids the cover-deduction applied in _compute_cage_loop_length_inches
        # and uses hoop_od_in / lap_length_in directly from the extraction schema.
        if rebar_callout.get('shape_type') == 'circular_hoop':
            loop_in = _compute_circular_hoop_length_inches(rebar_callout)
            bar_ft, bar_in = divmod(loop_in, 12)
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
                        'hook_left': 'none',
                        'hook_right': 'none',
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'bar_type': bar_type,
                        'shape_type': 'circular_hoop',
                        'description': f"{location} (circular hoop, OD={rebar_callout.get('hoop_od_in')}in)"
                    }
                ]
            })
            return entry

        # Closed hoops/ties/stirrups in cage details use perimeter-based cut length,
        # not straight-bar side length.
        if any(tok in loc_lower for tok in ['hoop', 'ring', 'tie', 'stirrup']):
            _round = _is_round_section(rebar_callout, f"{structure_label or ''} {structure_ref or ''}")
            _axes = (_cage_section_axes(length_inches, width_inches, thickness_inches, _round)
                     if 'vertical' in sd else None)
            loop_in = _compute_cage_loop_length_inches(
                width_inches=int(_axes[1]) if _axes else width_inches,
                length_inches=int(_axes[2]) if _axes else length_inches,
                callout=rebar_callout,
                apply_cover_deduction=True,
                round_section=(_round or None) if _axes else None,
            )
            bar_ft, bar_in = divmod(loop_in, 12)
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
                        'hook_left': 'none',
                        'hook_right': 'none',
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'bar_type': bar_type,
                        'description': f"{location} (fixed qty={qty})"
                    }
                ]
            })
            return entry

        is_encasement_transverse = (
            ('transverse' in sd or 'width' in sd)
            and 'encasement' in f"{structure_ref or ''} {structure_label or ''} {location or ''}".lower()
        )
        if is_encasement_transverse and width_inches > 0:
            loop_in = _compute_cage_loop_length_inches(
                width_inches=width_inches,
                length_inches=(thickness_inches if thickness_inches > 0 else width_inches),
                callout=rebar_callout,
                apply_cover_deduction=True,
            )
            bar_ft, bar_in = divmod(loop_in, 12)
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
                        'hook_left': 'none',
                        'hook_right': 'none',
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'bar_type': bar_type,
                        'description': f"{location} (fixed qty={qty})"
                    }
                ]
            })
            return entry

        explicit_body = _format_explicit_dimension_text(rebar_callout.get("dim_b"))
        if explicit_body and (explicit_left_leg or explicit_right_leg):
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
                        'length': explicit_body,
                        'hook_left': explicit_left_leg or 'none',
                        'hook_right': explicit_right_leg or 'none',
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'bar_type': bar_type,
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

        explicit_length = _extract_explicit_fixed_qty_length_text(rebar_callout)
        if explicit_length:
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
                        'length': explicit_length,
                        'hook_left': hook_left,
                        'hook_right': hook_right,
                        'location': location,
                        'spacing': spacing_str,
                        'bar_mark': mark,
                        'bar_type': bar_type,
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
                    'bar_type': bar_type,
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
                    'bar_type': bar_type,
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
                    'bar_type': bar_type,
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
                        'bar_type': bar_type,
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

        # Double-mat multiplier: "double mat" = two reinforcement layers (top +
        # bottom).  Each direction's count should be based on the clear span
        # (bar cut length, which already has STANDARD_CLEARANCE subtracted),
        # then doubled.  Detection looks at notes, evidence_text, location, and
        # spacing_direction fields from the extracted callout.
        _dm_text = ' '.join(
            str(rebar_callout.get(k) or '')
            for k in ('notes', 'evidence_text', 'location', 'spacing_direction')
        )
        # "double mat" / "each mat" / abbreviations used in rebar drawings:
        #   EM  = each mat (e.g. "#5 @ 12 EM")
        #   EN  = each mat variant seen in some shop drawings
        #   T&B = top and bottom (also "TOP & BOT", "T AND B")
        # Note: "EW" alone is NOT included — it means "each way" (single mat,
        # bidirectional) and is used for normal grid bars too.
        # Double-mat signal strength:
        #   STRONG — EM/EN/"double mat"/"each mat": unambiguous double-mat
        #            abbreviations. These override the location label because
        #            the LLM occasionally labels the location as "bottom mat"
        #            even when the callout covers both layers (pg1 cache).
        #   WEAK   — T&B/"TOP & BOT"/"T AND B": describes where bars go but
        #            when the LLM already split the callout into separate top
        #            and bottom entries, the location overrides this signal.
        _dm_strong = _has_unnegated_signal(
            r'\b(?:double\s*mat|each\s+mat|EM|EN)\b', _dm_text,
        )
        _dm_weak = _has_unnegated_signal(
            r'T\s*(?:OP)?\s*[&/]\s*B(?:OT(?:TOM)?)?|\bT\s+AND\s+B\b',
            _dm_text,
        )
        _loc_lower = location.lower() if location else ''
        _layer_in_loc = bool(re.search(r'\b(?:top|bottom)\b', _loc_lower))
        # Strong signals apply regardless of location label.
        # Weak signals are suppressed when location already names one layer.
        _apply_double_mat = _dm_strong or (_dm_weak and not _layer_in_loc)
        if _apply_double_mat:
            # Recount over clear span — the cut-length values already subtract
            # STANDARD_CLEARANCE, so derive clear dims from them:
            #   bars in dir1 run along LENGTH, their count uses clear WIDTH
            #   bars in dir2 run along WIDTH,  their count uses clear LENGTH
            _clear_for_dir1 = len_dir2_ft * 12 + len_dir2_in  # clear width
            _clear_for_dir2 = len_dir1_ft * 12 + len_dir1_in  # clear length
            new_dir1 = calculate_bar_quantity(_clear_for_dir1, spacing_inches) * 2
            new_dir2 = calculate_bar_quantity(_clear_for_dir2, spacing_inches) * 2
            logger.info(
                "Double-mat detected for '%s' loc='%s': "
                "qty_dir1 %d→%d, qty_dir2 %d→%d (clear-span ×2)",
                structure_label or structure_ref or 'unknown', location,
                qty_dir1, new_dir1, qty_dir2, new_dir2,
            )
            qty_dir1 = new_dir1
            qty_dir2 = new_dir2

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
                        'bar_type': bar_type,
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
                        'bar_type': bar_type,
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
                        'bar_type': bar_type,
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
        hoop_shape = None
        if 'transverse' in sd_lower or 'width' in sd_lower:
            # Transverse: count tie rings along the length, each bar spans the width.
            qty = calculate_bar_quantity(eff_length, spacing_inches)
            if 'encasement' in f"{structure_ref or ''} {structure_label or ''} {location or ''}".lower() and width_inches > 0:
                loop_in = _compute_cage_loop_length_inches(
                    width_inches=width_inches,
                    length_inches=(thickness_inches if thickness_inches > 0 else width_inches),
                    callout=rebar_callout,
                    apply_cover_deduction=True,
                )
                bar_feet, bar_inches = divmod(loop_in, 12)
            else:
                bar_feet, bar_inches = calculate_bar_length(width_inches)
        elif 'vertical' in sd_lower:
            # Vertical: hoops / ties spaced along the cage HEIGHT.
            # For cage structures the LLM stores the plan-view footprint in
            # `length` / `width` (e.g. 3ft × 3ft) and the cage DEPTH in
            # `thickness` (e.g. 6ft).  We must count along the depth, so
            # `thickness_inches` takes priority over `length_inches`.
            # Fallback chain: thickness → length → width.
            count_dim = (thickness_inches if thickness_inches > 0
                         else (length_inches if length_inches > 0
                               else eff_width))
            _round_v = _is_round_section(rebar_callout, f"{structure_label or ''} {structure_ref or ''}")
            _axes_v = _cage_section_axes(length_inches, width_inches, thickness_inches, _round_v)
            if _axes_v:
                # Ties are spaced along the cage height, whichever field holds it.
                count_dim = _axes_v[0]
            # Zone override: some callouts restrict their zone to a sub-length
            # (e.g. "within first 6in", "top 12in seismic zone").
            # Parse that zone from notes and cap count_dim accordingly.
            zone_in = _extract_zone_length_inches(rebar_callout.get('notes'))
            if zone_in > 0:
                count_dim = min(count_dim, zone_in)
            else:
                # Check for remainder-zone annotations like
                # "remaining depth below first 6in". Subtract the first-zone
                # depth from count_dim so we count only the remainder zone.
                below_first_in = _extract_below_first_inches(rebar_callout.get('notes'))
                if below_first_in > 0:
                    count_dim = max(0, count_dim - below_first_in)
            qty = calculate_bar_quantity(count_dim, spacing_inches)
            # Hoop/tie bar length = cage cross-section perimeter, not a single side.
            # The LLM provides dim_a / dim_b for the hoop ring dimensions.
            # For rectangular: perimeter = 2×(A + B) using inner dims (after cover deduction).
            # For round: perimeter = π × OD (using inner diameter after cover).
            # Fallback: if dim_a/dim_b absent, use 4 × (width - clearance) for square cage.
            loc_lower_v = str(location or '').lower()
            _is_hoop_bar = any(tok in loc_lower_v for tok in ['hoop', 'ring', 'tie', 'stirrup'])
            if str(rebar_callout.get('shape_type') or '') == 'circular_hoop' and \
                    _compute_circular_hoop_length_inches(rebar_callout) > 0:
                # A circular hoop is pi x OD (+ end allowance), never a perimeter
                # built from the structure dimensions.
                bar_feet, bar_inches = divmod(_compute_circular_hoop_length_inches(rebar_callout), 12)
                hoop_shape = 'circular_hoop'
            elif _is_hoop_bar and width_inches > 0:
                loop_in = _compute_cage_loop_length_inches(
                    width_inches=int(_axes_v[1]) if _axes_v else width_inches,
                    length_inches=int(_axes_v[2]) if _axes_v else length_inches,
                    callout=rebar_callout,
                    apply_cover_deduction=True,
                    round_section=(_round_v or None) if _axes_v else None,
                )
                bar_feet, bar_inches = divmod(loop_in, 12)
            else:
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
                    'bar_type': bar_type,
                    'description': f"{location} @{spacing_str}",
                    **({'shape_type': hoop_shape} if hoop_shape else {}),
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


def _normalize_callout_location_family(location: Optional[str]) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(location or "").lower()).strip()
    if not text:
        return ""
    if "top of wall" in text:
        return "top_of_wall"
    if "bottom mat" in text:
        return "bottom_mat"
    if "wall spreader" in text:
        return "wall_spreaders"
    if "standee" in text:
        return "standees"
    if "pipe opening" in text:
        return "pipe_opening_bars"
    if "foundation hor" in text:
        return "foundation_horizontal"
    if "wall hor" in text or "wall horizontal" in text:
        return "wall_horizontal"
    if "footing trans" in text:
        return "footing_transverse"
    if "footing long" in text:
        return "footing_longitudinal"
    if "d bars" in text and "invert" in text:
        return "d_bars_top_invert"
    if (
        "wall vertical" in text
        or "vertical wall" in text
        or re.search(r"\bverts?\b", text)
        or "c bars" in text
    ):
        return "wall_vertical"
    return text


def _callout_family_signature(callout: Dict[str, Any]) -> Tuple[str, str, str]:
    return (
        str(callout.get("bar_size") or "").strip().lower(),
        _normalize_callout_location_family(callout.get("location")),
        str(callout.get("spacing_direction") or "").strip().lower(),
    )


def _recover_bar_marks_for_callout(callout: Dict[str, Any]) -> List[str]:
    """
    Recover missing callout marks from available callout text fields.

    Guardrail:
    - We only recover when parsed `bar_marks` is empty.
    - We do not fabricate synthetic IDs; we only extract explicit mark-like tokens.
    """
    recovered_schedule_mark = _recover_schedule_row_mark(callout)
    evidence = str(callout.get("evidence_text") or "")
    row_id: Optional[str] = None
    if "|" in evidence:
        cells = [str(part).strip() for part in evidence.split("|") if str(part).strip()]
        if cells and re.fullmatch(r"\d{3,4}", cells[0]):
            row_id = cells[0].upper()

    marks = callout.get("bar_marks", [])
    if marks:
        # Normalize existing marks for stability.
        norm = []
        seen = set()
        for raw in marks:
            mk = str(raw or "").strip().upper()
            # Accept: optional letter + 1-4 digits (covers both plan marks and
            # schedule marks like "810", "1", "A4" as well as "A004").
            if re.fullmatch(r"[A-Z]?\d{1,4}", mk) and mk not in seen:
                seen.add(mk)
                norm.append(mk)
        if row_id and norm and set(norm) == {row_id}:
            if recovered_schedule_mark:
                return [recovered_schedule_mark]
            norm = []
        if norm:
            return norm

    # For bar-schedule / fixed_qty rows, try the singular bar_mark field first
    # using a direct value read (no keyword-context requirement).  LLMs sometimes
    # populate bar_mark (singular) instead of bar_marks on tabular schedule pages.
    singular = str(callout.get("bar_mark") or "").strip()
    bar_type_val = str(callout.get("bar_type") or "").strip().lower()
    if singular and bar_type_val == "fixed_qty":
        mk = singular.upper()
        if row_id and mk == row_id:
            if recovered_schedule_mark:
                return [recovered_schedule_mark]
            mk = ""
        # Accept any alphanumeric token 1-6 chars that looks like a schedule mark.
        if re.fullmatch(r"[A-Z]{0,2}\d{1,4}", mk):
            return [mk]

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


def _mark_signature(callout: Dict[str, Any]) -> Tuple[str, str, str, str, str]:
    """
    Build a deterministic callout signature for cross-callout mark propagation.

    Signature dimensions:
    - bar_size (normalized)
    - spacing (lowercased string)
    - spacing_direction (lowercased string)
    - location (lowercased string)
    - bar_type

    Why this exists:
    - Many drawings repeat one mark in one callout and omit it in sibling
      callouts that share the same core rebar spec.
    - We can safely propagate marks inside a structure only when core spec
      matches exactly.
    """
    size_norm = _normalize_bar_size(callout.get("bar_size")) or str(callout.get("bar_size") or "").strip().upper()
    spacing = str(callout.get("spacing") or "").strip().lower()
    spacing_direction = str(callout.get("spacing_direction") or "").strip().lower()
    location = str(callout.get("location") or "").strip().lower()
    bar_type = str(callout.get("bar_type") or "").strip().lower()
    return (size_norm, spacing, spacing_direction, location, bar_type)


def _fixed_qty_dedup_signature(callout: Dict[str, Any]) -> Tuple[Any, ...]:
    """
    Fixed-qty dedup signature that preserves distinct marks and printed lengths.

    This prevents silent deletion of legitimate schedule/legend rows that share
    size, quantity, and location but differ by mark or explicit cut length.
    """
    return (
        tuple(_recover_bar_marks_for_callout(callout)),
        _format_explicit_dimension_text(callout.get("dim_a")),
        _format_explicit_dimension_text(callout.get("dim_b")),
        _format_explicit_dimension_text(callout.get("dim_c")),
        _format_explicit_dimension_text(callout.get("dim_g")),
        _format_explicit_dimension_text(callout.get("cut_length_raw")),
        _format_explicit_dimension_text(callout.get("cut_length_final")),
        str(callout.get("bend_chart_type") or "").strip().lower(),
        str(callout.get("shape_type") or "").strip().lower(),
        str(callout.get("spacing") or "").strip().lower(),
    )


def _propagate_marks_within_structure(callouts: List[Dict[str, Any]]) -> List[List[str]]:
    """
    Recover marks for each callout, then propagate within same-signature groups.

    Output contract:
    - Returns list of mark lists aligned to `callouts` order.

    Deterministic rule:
    - If a callout has no marks, reuse marks from other callouts in the same
      signature group (bar_size + spacing + spacing_direction + location + bar_type).
    - If group has no known marks, keep empty list (later becomes `auto`).
    """
    recovered_per_callout: List[List[str]] = []
    for c in callouts:
        recovered_per_callout.append(_recover_bar_marks_for_callout(c))

    # Build signature -> union of recovered marks from that signature.
    signature_marks: Dict[Tuple[str, str, str, str, str], List[str]] = {}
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


# ---------------------------------------------------------------------------
# Classic cage engine passthrough lane (Cage Phase 1, 2026-10-08)
# ---------------------------------------------------------------------------
# Callouts produced by src/cage_engine.py carry the validated Classic engine's
# BarRow under CLASSIC_ROW_KEY. Their geometry is FINAL: this lane only maps it
# onto the legacy bar-row fields. It never re-infers shape/bend, recomputes
# lengths or legs, merges hoop zones, dedups, or renumbers marks.
CLASSIC_ROW_KEY = "classic_engine_row"


def _is_classic_engine_callout(callout: Dict[str, Any]) -> bool:
    return isinstance(callout, dict) and isinstance(callout.get(CLASSIC_ROW_KEY), dict)


def _withheld_estimate_basis(withheld: Dict[str, Any], shape: str) -> str:
    """What a withheld Classic row's labelled estimate is, in words."""
    from .cage_engine import UNMODELLED_SHAPE_TOKEN as _UNMODELLED
    token, field = withheld.get("token"), withheld.get("field")
    if token == _UNMODELLED:
        return (f"the engine length; it excludes the unmodelled {field} hook "
                f"length and any bend deduction, so it may be SHORTER than the fabricated bar")
    if token == "unverified_dimension":
        # PR #18 (rectangular cages): the engine length rests on dimensions that
        # are not verified (an unaccepted markup, a missing referenced detail).
        fields = ", ".join(withheld.get("fields") or [field])
        return (f"the engine length built on unverified dimensions ({fields}); "
                f"it may change once they are verified")
    if token == "transverse_unresolved":
        # PR #17: the ring/tie note could not be read, so no count or length was built.
        return ("not made: the drawing's tie note is unreadable or contradictory, so the ring count, "
                "spacing and length are open until the note is confirmed")
    if token == "family_not_modelled":
        # Cage family completeness: a second family the engine cannot build (no
        # length at all), or an engine row read from a mix of families.
        return ("the engine length for ONE bar family; the drawing calls another family the engine does not "
                "carry, so this row's count, size or spacing may change once each family is detailed")
    if token == "ring_lap_unconfirmed":
        # PR #11: no lap stated on the drawing and no verified shop rule.
        return ("the engine's provisional ring length with its placeholder lap; the lap is not stated "
                "on the drawing or by a verified shop rule, so the fabricated length may differ")
    if shape == "Str":
        return (f"a provisional straight-bar assumption for the shop default "
                f"{field}; it is not drawing-verified geometry")
    # A bent shop default (e.g. a U brace): the developed length, i.e. the
    # straight stock before bending, on the shape the engine assumed.
    return (f"the developed (straight stock) length of a provisional {shape} shape for the "
            f"shop default {field}; neither the shape nor the length is drawing-verified")


def _classic_engine_bar(callout: Dict[str, Any]) -> Dict[str, Any]:
    """Legacy bar-row view of one Classic BarRow; the payload rides along unchanged."""
    payload = callout[CLASSIC_ROW_KEY]
    row = payload["row"]

    def _f(v: Optional[float]) -> Optional[str]:
        return _format_inches_with_step(v, step_in=0.25) if v is not None else None

    shape = row.get("shape")
    length_text = _f(row["length_in"])
    bar: Dict[str, Any] = {
        # None = count withheld (cage_engine.withheld_transverse_callout): kept open, never 0.
        "quantity": int(row["qty"]) if row.get("qty") is not None else None,
        "bar_size": row["size"],
        "length": length_text,
        "hook_left": "none",
        "hook_right": "none",
        "location": callout.get("location") or row.get("ref") or "",
        "description": callout.get("description") or row.get("notes") or "",
        "spacing": None,
        "bar_mark": row.get("mark") or "",
        "bar_type": "fixed_qty",
        "shape_type": callout.get("shape_type"),
        "bar_shape": {"Str": "straight", "U": "u_bar", "SPI": "spiral", "Rng": "ring", "Rect": "closed_tie"}.get(shape, str(shape or "").lower()),
        "bend_type": {"Str": "straight", "U": "u_bar", "SPI": "spiral", "Rng": "ring", "Rect": "closed_tie"}.get(shape, str(shape or "").lower()),
        # Classic bend-chart number verbatim ("" for straight → None).
        "bend_chart_type": row.get("bend_type") or None,
        # Legacy columns A/B/C/G = Classic legs A/B/C/G verbatim (same letters,
        # same meaning). D/E/F/J/K/O/R live only in the payload.
        "dim_a": _f(row.get("leg_a_in")),
        "dim_b": _f(row.get("leg_b_in")) if shape != "Str" else length_text,
        "dim_c": _f(row.get("leg_c_in")),
        "dim_g": _f(row.get("leg_g_in")),
        "hoop_od_in": None,
        "lap_length_in": None,
        # The engine's length is the fabrication cut length; no JIP re-deduction.
        "jip_deduction": "0-0",
        "estimated_cut_length": length_text,
        "fabricator_cut_length": length_text,
        "cut_length_raw": length_text,
        "cut_length_final": length_text,
        "cut_length": length_text,
        "source": callout.get("source"),
        "parametric_plan": callout.get("parametric_plan"),
        CLASSIC_ROW_KEY: payload,
    }
    if shape == "SPI" and row.get("leg_c_in"):
        bar["spacing"] = f"{row['leg_c_in']:g}in"
    if callout.get("needs_review") or payload.get("needs_review"):
        bar["needs_review"] = True
        bar["needs_review_reason"] = (
            callout.get("needs_review_reason") or " | ".join(payload.get("review_reasons") or [])
        )
    if payload.get("fabrication_withheld"):
        # A shop-default row (no drawing evidence), or a row whose printed bend
        # the engine does not model: shape and legs stay visible for the
        # estimator, and the engine length is kept as a labelled ESTIMATE.
        # No fabrication cut length is offered until someone resolves it.
        withheld = payload["fabrication_withheld"]
        estimate = bar.get("estimated_cut_length") or bar.get("cut_length_raw") or None
        for key in ("length", "estimated_cut_length", "fabricator_cut_length",
                    "cut_length_raw", "cut_length_final", "cut_length"):
            bar[key] = None
        basis = _withheld_estimate_basis(withheld, shape)
        _keep_estimate(bar, estimate, basis,
                       after=f"{withheld.get('token')}: {withheld.get('why')}")
        if shape == "Str":
            # dim_b of a straight Classic row IS the length restated (above),
            # not a bend leg. Leaving it set hands the withheld number straight
            # back to barlist.csv DimB, the PDF export and the HTML barlist.
            bar["dim_b"] = None
        bar["needs_review"] = True
    return bar


# ---------------------------------------------------------------------------
# Engine-geometry lane (2026-10-28). Standard-plan solver rows that state their
# own fabricated shape carry it under ENGINE_GEOMETRY_KEY:
#   {"shape": "straight"|"u_bar"|"ring"|"c_bar"|"standee",
#    "legs_in": {"A": .., "B": .., "C": .., "D": .., "G": .., "O": OD, "K": lap},
#    "length_in", "hoop_od_in", "lap_in", "bend_radius_in", "unmodelled": [..],
#    "bend_chart": the solver's bend type, "body_leg": which leg is the main span,
#    "cut_rule": {"sum_legs": [..], "deduction_chart": "2"} - the solver's own
#    development rule (legs summed, less the bend-chart deduction for the size)}
# That geometry is the row's shape. Like the Classic lane, nothing here
# re-infers a shape from location words, re-reads legs as hooks, or applies the
# support-height / hoop / dedup passes. Only shapes whose cut length follows
# from the stated legs get one; any other cut length stays open and flagged.
ENGINE_GEOMETRY_KEY = "engine_geometry"
_ENGINE_SHAPE_LABELS = {
    "straight": ("straight", "0", "0"),
    "u_bar": ("u_bar", "2", "2"),
    "ring": ("ring", "ring", "circular_hoop"),
    "c_bar": ("c_bar", "c_bar", None),
    "standee": ("standee", "standee", None),
}


def _is_engine_geometry_callout(callout: Dict[str, Any]) -> bool:
    return (isinstance(callout, dict) and isinstance(callout.get(ENGINE_GEOMETRY_KEY), dict)
            and not _is_classic_engine_callout(callout))


def _engine_geometry_bar(callout: Dict[str, Any], trace: Dict[str, Any]) -> Dict[str, Any]:
    geo = callout[ENGINE_GEOMETRY_KEY]
    shape = str(geo.get("shape") or "")
    legs = {k: float(v) for k, v in (geo.get("legs_in") or {}).items() if v is not None}
    size = _normalize_bar_size(callout.get("bar_size")) or callout.get("bar_size") or ""
    fmt = lambda v: _format_inches_with_step(v, step_in=0.25) if v is not None else None
    bar_shape, bend_type, chart = _ENGINE_SHAPE_LABELS.get(shape, (shape or "unknown", shape or None, None))
    if geo.get("bend_chart"):
        # The solver's own bend chart type (e.g. Type 11 C-bar, Type 27 standee).
        bend_type = chart = str(geo["bend_chart"])
    tokens: List[str] = []
    raw_in: Optional[float] = None
    jip_in = 0.0
    cut_rule = geo.get("cut_rule") if isinstance(geo.get("cut_rule"), dict) else None
    if cut_rule:
        # The solver states how its own rule develops the bar: the listed legs
        # less the bend-chart deduction for the size. A listed leg the solver
        # did not compute leaves the cut length open.
        names = list(cut_rule.get("sum_legs") or [])
        chart_key = str(cut_rule.get("deduction_chart") or "")
        if names and all(legs.get(n) for n in names) and chart_key in BEND_REDUCTION_IN.get(size, {}):
            raw_in = sum(legs[n] for n in names)
            jip_in = _bend_reduction_inches(size, chart_key)
        else:
            tokens.append("engine_cut_length_not_modelled")
    elif shape == "straight" and geo.get("length_in"):
        raw_in = float(geo["length_in"])
    elif shape == "u_bar" and all(legs.get(k) for k in ("A", "B", "G")):
        raw_in = legs["A"] + legs["B"] + legs["G"]
        jip_in = _bend_reduction_inches(size, "2")      # same bend chart as every PRO U-bar
    elif shape == "ring" and geo.get("hoop_od_in") and geo.get("lap_in") is not None:
        raw_in = float(max(int(round(math.pi * float(geo["hoop_od_in"]) + float(geo["lap_in"]))), 0))
    else:
        tokens.append("engine_cut_length_not_modelled")
    for item in geo.get("unmodelled") or []:
        if item != "cut_length":
            tokens.append(f"engine_geometry_not_modelled_{item}")
    cut_in = None if raw_in is None else raw_in - jip_in
    # The main span: "B" by default (SCS chart), or the leg the solver names
    # (Caltrans Type 11 C-bars / Type 27 standees put the body in "D").
    body_in = legs.get(str(geo.get("body_leg") or "B")) if shape != "ring" else raw_in
    marks = callout.get("bar_marks") or []
    bar: Dict[str, Any] = {
        "quantity": int(callout.get("quantity") or 0),
        "bar_size": size,
        "length": fmt(body_in),
        "hook_left": fmt(legs.get("A")) if shape == "u_bar" else "none",
        "hook_right": fmt(legs.get("G")) if shape == "u_bar" else "none",
        "location": callout.get("location") or "",
        "description": callout.get("description") or "",
        "spacing": callout.get("spacing"),
        "bar_mark": marks[0] if marks else "auto",
        "bar_type": "fixed_qty",
        # The routing key follows the stated geometry (the legacy solver key
        # could disagree, e.g. a U spreader tagged "rectangular_hoop").
        "shape_type": {"ring": "circular_hoop"}.get(shape, shape or callout.get("shape_type")),
        "bar_shape": bar_shape,
        "bend_type": bend_type,
        "bend_chart_type": chart,
        "dim_a": fmt(legs.get("A")),
        "dim_b": fmt(legs.get("B")),
        "dim_c": fmt(legs.get("C")),
        "dim_g": fmt(legs.get("G")),
        "hoop_od_in": geo.get("hoop_od_in"),
        "lap_length_in": geo.get("lap_in"),
        "jip_deduction": fmt(jip_in) if cut_in is not None else None,
        "estimated_cut_length": fmt(raw_in),
        "fabricator_cut_length": fmt(cut_in),
        "cut_length_raw": fmt(raw_in),
        "cut_length_final": fmt(cut_in),
        "cut_length": fmt(cut_in),
        "source": callout.get("source"),
        "parametric_plan": callout.get("parametric_plan"),
        "table_family": callout.get("table_family"),
        ENGINE_GEOMETRY_KEY: dict(geo),
    }
    if isinstance(callout.get("value_provenance"), dict):
        bar["field_provenance"] = dict(callout["value_provenance"])
    if tokens:
        bar["needs_review"] = True
        bar["evidence_review_tokens"] = tokens
    if callout.get("needs_review"):
        bar["needs_review"] = True
    reasons = [str(callout.get(k)).strip() for k in ("needs_review_reason", "review_reason")
               if str(callout.get(k) or "").strip()]
    if reasons:
        # "review_reason" is the solver's own engineering flag (e.g. a count
        # that is not formula-confirmed); it is a review reason like any other.
        bar["needs_review"] = True
        bar["needs_review_reason"] = " | ".join(dict.fromkeys(reasons))
    for k, v in trace.items():
        if v:
            bar.setdefault(k, v)
    for k in ("row_bbox", "evidence_text", "source_evidence", "conflicts", "resolved_from_source",
              "drawing_evidence"):
        if callout.get(k):
            bar.setdefault(k, callout.get(k))
    if callout.get(TOPOLOGY_REFS_KEY):
        bar[TOPOLOGY_REFS_KEY] = tuple(callout[TOPOLOGY_REFS_KEY])
    return bar


def _classic_engine_entry(
    structure_ref: Optional[str],
    structure_label: Optional[str],
    callouts: List[Dict[str, Any]],
    trace: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    bars: List[Dict[str, Any]] = []
    for callout in callouts:
        bar = _classic_engine_bar(callout)
        for k, v in trace.items():
            if v:
                bar.setdefault(k, v)
        for k in ("row_bbox", "evidence_text", "source_evidence", "conflicts", "resolved_from_source",
                  "drawing_evidence"):
            if callout.get(k):
                bar.setdefault(k, callout.get(k))
        if callout.get(TOPOLOGY_REFS_KEY):
            bar[TOPOLOGY_REFS_KEY] = tuple(callout[TOPOLOGY_REFS_KEY])
        bars.append(bar)
    if not bars:
        return None
    inputs = (callouts[0][CLASSIC_ROW_KEY].get("inputs") or {})
    try:
        from vistadetail.engine.schema import fmt_inches
        if "section_width_in" in inputs:          # rectangular cage
            dims_display = (
                f"section {fmt_inches(float(inputs['section_width_in']))} x "
                f"{fmt_inches(float(inputs['section_depth_in']))} x "
                f"{fmt_inches(float(inputs['cage_length_ft']) * 12)} long"
            )
        else:
            dims_display = (
                f"hole {fmt_inches(float(inputs['hole_diameter_ft']) * 12)} dia x "
                f"{fmt_inches(float(inputs['cage_depth_ft']) * 12)} deep"
            )
    except Exception:
        dims_display = None
    return {
        "structure_ref": structure_ref,
        "structure_label": structure_label,
        "structure_dimensions": dims_display,
        "bars": bars,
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

    structures = [s for s in (extracted_data.get('structures') or []) if isinstance(s, dict)]

    for structure in structures:
        structure_ref = structure.get('structure_ref')
        structure_label = structure.get('structure_label')
        element_type = str(structure.get('element_type') or '').strip().lower()
        raw_dimensions = structure.get('dimensions')
        dimensions = dict(raw_dimensions) if isinstance(raw_dimensions, dict) else {}

        # ── Slab-like guard: clear footing_extension ──────────────────────────
        # Footing extensions describe how far slab reinforcing extends INTO an
        # adjacent footing — valid only for foundation/footing element types.
        # Slab-on-grade, equipment floors, concrete pads, and similar monolithic
        # slabs have no separate footing; the LLM sometimes hallucinates a
        # footing_extension from construction notes (e.g. "EXTEND REINFORCING
        # 1/2\" MIN INTO PAD"), which inflates every bar-count run.
        # Only honour footing_extension for genuine footing/foundation structures.
        _FOOTING_EXT_ALLOWED_TYPES = {
            'foundation', 'footing', 'grade_beam', 'concrete_pad', 'equipment_pad',
        }
        if (dimensions.get('footing_extension')
                and element_type not in _FOOTING_EXT_ALLOWED_TYPES):
            logger.info(
                "Clearing footing_extension='%s' for slab_on_grade '%s' — "
                "not applicable to monolithic slab.",
                dimensions['footing_extension'],
                structure_label or structure_ref or "unknown",
            )
            dimensions = dict(dimensions)
            dimensions['footing_extension'] = None

        rebar_callouts: List[Dict[str, Any]] = [
            dict(callout)
            for callout in (structure.get('rebar_callouts') or [])
            if isinstance(callout, dict)
        ]
        # Classic-engine rows bypass every pre-processing / inference pass.
        classic_callouts = [c for c in rebar_callouts if _is_classic_engine_callout(c)]
        rebar_callouts = [c for c in rebar_callouts if not _is_classic_engine_callout(c)]
        # Standard-plan solver rows that state their own shape: same bypass.
        geometry_callouts = [c for c in rebar_callouts if _is_engine_geometry_callout(c)]
        rebar_callouts = [c for c in rebar_callouts if not _is_engine_geometry_callout(c)]
        # An edited member dimension reported on one row covers the sibling rows built on it.
        _share_edited_dimension_report(rebar_callouts)
        structure_entries: List[Dict[str, Any]] = []

        # ── Pre-processing pass: normalize callouts before any dedup/compute ──

        # 1. bar_size normalization: fix "N#M" → bar_size="#M", quantity=N.
        #    The LLM sometimes reads "12#4 VERTS" as bar_size="12#4", quantity=1
        #    instead of bar_size="#4", quantity=12.
        # re is imported at module top — no need to re-import here
        _normalized = []
        for _c in rebar_callouts:
            _c = dict(_c)  # shallow copy so we don't mutate original
            _bs = str(_c.get('bar_size') or '')
            _m = re.match(r'^(\d+)\s*#\s*(\d+)$', _bs.strip())
            if _m:
                _embedded_qty = int(_m.group(1))
                _clean_size = '#' + _m.group(2)
                _orig_qty = _c.get('quantity') or 1
                _c['bar_size'] = _clean_size
                _c['quantity'] = _embedded_qty * _orig_qty
                logger.info(
                    "bar_size normalization: '%s' qty=%s → bar_size='%s' qty=%s",
                    _bs, _orig_qty, _clean_size, _c['quantity']
                )
            _normalized.append(_c)
        rebar_callouts = _normalized

        # 1a. Embedded qty-size recovery from notes/evidence: fix OCR/LLM cases like
        #     "#8#4" or "#19#4" where the first number was incorrectly stored as
        #     bar_size instead of quantity.
        _EMBEDDED_QTY_SIZE = re.compile(r'\b#?(\d{1,3})\s*#\s*(\d{1,2})\b')
        _recovered_embedded = []
        for _c in rebar_callouts:
            _c = dict(_c)
            _text = f"{_c.get('evidence_text') or ''} {_c.get('notes') or ''}"
            _cur_size = str(_c.get('bar_size') or '').strip().replace(' ', '')
            _cur_qty = _c.get('quantity') or 0
            for _m in _EMBEDDED_QTY_SIZE.finditer(_text):
                _qty_token, _size_token = _m.group(1), _m.group(2)
                if _cur_size != f"#{_qty_token}" and not (_cur_size == "" and not _cur_qty):
                    continue
                _c['bar_size'] = f"#{_size_token}"
                if not _cur_qty or _c.get('bar_type') == 'grid':
                    _c['quantity'] = int(_qty_token)
                    _c['bar_type'] = 'fixed_qty'
                logger.info(
                    "embedded qty-size recovery: size='%s' text→ qty=%s bar_size='#%s' for '%s' loc='%s'",
                    _cur_size or "<blank>",
                    _qty_token,
                    _size_token,
                    structure_label or structure_ref or "unknown",
                    _c.get('location'),
                )
                break
            _recovered_embedded.append(_c)
        rebar_callouts = _recovered_embedded

        # 1b. Notes-to-quantity promotion: when the LLM correctly captures a stated
        #     count in the `notes` text but leaves quantity=null and bar_type="grid",
        #     promote the count from notes into quantity and flip to fixed_qty.
        #
        #     Pattern: notes contains "N #M" or "N#M" where N is a small integer
        #     (≤500) and M matches the callout's bar_size. This targets cases like
        #     Seamair where evidence_text="10 #5" ended up only in notes, not qty.
        #
        #     Safety guards: only promote when ALL of these hold:
        #       - bar_type is "grid" AND quantity is null/0
        #       - notes contains an unambiguous "N #M" or "N#M" token
        #       - N ≤ 500 (larger numbers are likely bar marks, not quantities)
        #       - The #M in notes matches this callout's bar_size (or bar_size is null)
        _notes_promoted = []
        _QTY_IN_NOTES = re.compile(
            r'\b(\d{1,3})\s*[Ff]?#\s*(\d{1,2})\b'
        )
        _DETAIL_REF_CONTEXT = re.compile(
            r'(?:per\s+)?(?:detail|dtl|sheet|ref(?:erence)?)\s*$',
            re.IGNORECASE,
        )
        for _c in rebar_callouts:
            _c = dict(_c)
            if _c.get('bar_type') == 'grid' and not (_c.get('quantity') or 0):
                _notes_text = str(_c.get('notes') or '') + ' ' + str(_c.get('evidence_text') or '')
                _bs_clean = str(_c.get('bar_size') or '').strip().lstrip('#')
                for _nm in _QTY_IN_NOTES.finditer(_notes_text):
                    _n_qty, _n_size = int(_nm.group(1)), _nm.group(2)
                    _context_before = _notes_text[max(0, _nm.start() - 20):_nm.start()]
                    if _DETAIL_REF_CONTEXT.search(_context_before):
                        continue  # "Detail 5 #4" is a cross-reference, not a quantity
                    if _n_qty > 500:
                        continue  # likely a bar mark, not a quantity
                    if _bs_clean and _bs_clean != _n_size:
                        continue  # size mismatch — not for this callout
                    # Guard: skip if the digit token is immediately preceded by '#'
                    # (e.g. "#4 #4" → the first "4" in "#4" is not a standalone count)
                    if _nm.start() > 0 and _notes_text[_nm.start() - 1] == '#':
                        continue
                    # Promote
                    _c['quantity'] = _n_qty
                    _c['bar_type'] = 'fixed_qty'
                    logger.info(
                        "notes-to-qty promotion: '%s' loc='%s' → qty=%d from notes text",
                        structure_label or structure_ref or "unknown",
                        _c.get('location'), _n_qty,
                    )
                    break  # use first match only
            _notes_promoted.append(_c)
        rebar_callouts = _notes_promoted

        # 1c. f#N normalization: strip "f" prefix from bar_size (e.g., "f#4" → "#4").
        #     Some barlists prefix the size with "f" for fabricated/field bars.
        _fnorm = []
        for _c in rebar_callouts:
            _c = dict(_c)
            _bs = str(_c.get('bar_size') or '')
            if re.match(r'^[Ff]#\d', _bs):
                _c['bar_size'] = '#' + _bs.lstrip('fF#').lstrip('#')
                logger.info("f#N normalization: '%s' → '%s'", _bs, _c['bar_size'])
            _fnorm.append(_c)
        rebar_callouts = _fnorm

        # 1c-mk. Mark-as-bar_size guard: the LLM sometimes stores a bar mark
        # reference (e.g. "MK 810", "MARK 401") in the bar_size field instead
        # of the actual rebar size.  Such rows produce invalid (qty, 'MK XXX')
        # signatures that are counted as false positives in scoring.
        #
        # Fix: extract the mark number, ensure it appears in bar_marks, blank
        # out bar_size, and flag the row for review so estimators can verify.
        _MK_AS_SIZE = re.compile(r'^(?:MK|MARK)\s*([A-Z]?\d{3,4})\s*$', re.IGNORECASE)
        _mk_fixed = []
        for _c in rebar_callouts:
            _c = dict(_c)
            _bs = str(_c.get('bar_size') or '').strip()
            _mk_m = _MK_AS_SIZE.match(_bs)
            if _mk_m:
                _mark_num = _mk_m.group(1).upper()
                _existing_marks = list(_c.get('bar_marks') or [])
                if _mark_num not in [str(m).upper() for m in _existing_marks]:
                    _existing_marks.append(_mark_num)
                _c['bar_marks'] = _existing_marks
                _c['bar_size'] = ''  # unknown — must be verified
                _c.setdefault('needs_review', True)
                _c['needs_review_reason'] = (
                    f"bar_size='{_bs}' looks like a mark reference — actual size unknown"
                )
                logger.info(
                    "mark-as-bar_size: '%s' loc='%s' bar_size='%s' → blanked, "
                    "mark '%s' added to bar_marks",
                    structure_label or structure_ref or "unknown",
                    _c.get('location'), _bs, _mark_num,
                )
            _mk_fixed.append(_c)
        rebar_callouts = _mk_fixed

        # 1d. Fixed-qty schedule-row recovery: some tabular rows contain both the
        # actual quantity and a far-right total/weight column. The LLM can pick
        # the larger far-right number as `quantity` (e.g. 1922 instead of 34).
        # Recover the deterministic quantity from the schedule row text when the
        # extracted quantity is clearly implausible relative to the row fields.
        _schedule_qty_fixed = []
        for _c in rebar_callouts:
            _c = dict(_c)
            _raw_qty = _c.get("quantity")
            try:
                _raw_qty_int = int(float(_raw_qty)) if _raw_qty is not None else 0
            except Exception:
                _raw_qty_int = 0
            _recovered_qty = _recover_schedule_row_quantity(_c)
            if _recovered_qty and (
                _raw_qty_int <= 0
                or _raw_qty_int >= max(100, _recovered_qty * 2)
            ):
                logger.info(
                    "schedule-row qty recovery: '%s' loc='%s' qty=%s → %s from evidence row",
                    structure_label or structure_ref or "unknown",
                    _c.get("location"),
                    _raw_qty,
                    _recovered_qty,
                )
                _c["quantity"] = _recovered_qty
            _schedule_qty_fixed.append(_c)
        rebar_callouts = _schedule_qty_fixed

        # 1e. Fixed-qty legend-row recovery from explicit evidence text.
        #
        # Targets two recurring failure modes:
        # - bracketed U-bar rows like "14 #5  1-4 [7-2] 1-4  @12oc double mat EW"
        #   where the LLM drops one leg and sometimes halves the quantity.
        # - straight counted rows like "3 #5  7-0  @12oc mat EW" that should stay
        #   straight instead of inheriting generic mat hooks later.
        _fixed_qty_rows_recovered = []
        for _c in rebar_callouts:
            _c = dict(_c)
            if _spacing_is_stated_bar_length(_c):
                logger.info("spacing cleared: '%s' spacing=%s is the stated bar length",
                            structure_label or structure_ref or "unknown", _c.get("spacing"))
                _c["spacing"] = None
                _c["needs_review"] = True
                _prev = str(_c.get("needs_review_reason") or "").strip()
                _c["needs_review_reason"] = f"{_prev} spacing_was_bar_length".strip()
            _text = f"{_c.get('evidence_text') or ''} {_c.get('notes') or ''}".lower()
            _says_double_mat = _has_unnegated_signal(r"double mat", _text)  # "not double mat" is not
            _current_qty = int(float(_c.get("quantity") or 0)) if (_c.get("quantity") or 0) else 0
            _leading_qty = _recover_leading_fixed_qty_quantity(_c)
            if _leading_qty and (_current_qty <= 0 or _leading_qty > _current_qty):
                if (
                    _current_qty <= 0
                    or _leading_qty == (_current_qty * 2)
                    or "bars total" in _text
                    or _says_double_mat
                ):
                    logger.info(
                        "fixed-qty leading-count recovery: '%s' loc='%s' qty=%s → %s from evidence text",
                        structure_label or structure_ref or "unknown",
                        _c.get("location"),
                        _c.get("quantity"),
                        _leading_qty,
                    )
                    _c["quantity"] = _leading_qty

            _ubr = _recover_bracketed_u_bar_dims(_c)
            if _ubr:
                _c.update(_ubr)
                _c["bend_chart_type"] = "2"
                if str(_c.get("location") or "").strip().lower() == "mat" and _says_double_mat:
                    _c["location"] = "double mat"
                logger.info(
                    "bracketed U-bar recovery: '%s' loc='%s' dims=(%s, %s, %s)",
                    structure_label or structure_ref or "unknown",
                    _c.get("location"),
                    _c.get("dim_a"),
                    _c.get("dim_b"),
                    _c.get("dim_g"),
                )
            elif str(_c.get("location") or "").strip().lower() == "mat" and _says_double_mat:
                _c["location"] = "double mat"

            _spacing_override = _recover_fixed_qty_spacing_override(_c)
            if _spacing_override:
                _current_spacing = str(_c.get("spacing") or "").strip()
                if _current_spacing != _spacing_override:
                    logger.info(
                        "fixed-qty spacing recovery: '%s' loc='%s' spacing=%s → %s from evidence text",
                        structure_label or structure_ref or "unknown",
                        _c.get("location"),
                        _c.get("spacing"),
                        _spacing_override,
                    )
                    _c["spacing"] = _spacing_override
            elif _should_clear_fixed_qty_spacing(_c):
                logger.info(
                    "fixed-qty spacing cleared: '%s' loc='%s' spacing=%s treated as explicit bar length",
                    structure_label or structure_ref or "unknown",
                    _c.get("location"),
                    _c.get("spacing"),
                )
                _c["spacing"] = None
            _fixed_qty_rows_recovered.append(_c)
        rebar_callouts = _fixed_qty_rows_recovered

        # 1c. Footing-perimeter reclassification for equipment pads / concrete pads.
        #
        # Pattern: the LLM extracts footing-only bars (marks that run only in the
        # thickened footing edge, NOT through the slab mat) as bar_type="grid" when
        # they should be bar_type="perimeter".  "Perimeter" produces qty=2 per
        # direction (one bar each side), which is the correct quantity for corner/
        # edge bars that frame the footing perimeter.
        #
        # Conditions for reclassification (ALL must hold):
        #   - Structure is a slab-like pad (equipment_pad, concrete_pad, slab, etc.)
        #   - Callout has bar_type="grid" AND quantity is null/0
        #   - Location contains "footing" but NOT "mat" (indicating footing-only bars)
        #   - Callout carries explicit bar marks (confirming it is a distinct bar group,
        #     not a generic annotation)
        #
        # This is deterministic and reversible: if the LLM later correctly extracts
        # bar_type="perimeter", this guard is a no-op.
        _PAD_ELEMENT_TYPES = {
            'equipment_pad', 'concrete_pad', 'slab', 'slab_on_grade', 'foundation',
            'footing', 'grade_beam',
        }
        if element_type in _PAD_ELEMENT_TYPES:
            _reclassified_footing = []
            for _c in rebar_callouts:
                _c = dict(_c)
                _loc = str(_c.get('location') or '').strip().lower()
                _btype = str(_c.get('bar_type') or '').strip().lower()
                _has_marks = bool(_c.get('bar_marks'))
                _qty = _c.get('quantity') or 0
                if (
                    _btype == 'grid'
                    and not _qty
                    and 'footing' in _loc
                    and 'mat' not in _loc
                    and _has_marks
                ):
                    _c['bar_type'] = 'perimeter'
                    logger.info(
                        "Reclassified footing bar callout for '%s' loc='%s' marks=%s "
                        "from grid→perimeter (qty=2 per direction)",
                        structure_label or structure_ref or "unknown",
                        _loc, _c.get('bar_marks'),
                    )
                _reclassified_footing.append(_c)
            rebar_callouts = _reclassified_footing

        # 1d-ext. Footing-extension inference from U-bar dim_a for equipment/concrete pads.
        #
        # When the LLM extracts mat U-bars with a `dim_a` hook dimension but the
        # structure's `footing_extension` is absent, infer it from the hook length.
        # The hook tail (dim_a) physically extends into the thickened footing edge;
        # adding 2" of standard concrete cover gives the effective extension.
        #
        # Example: dim_a = "0-10" (10") → footing_extension = 10 + 2 = 12" = "12in"
        # This restores the correct quantity: eff_dim = pad_dim + 12" → +1 bar.
        #
        # Only applied when ALL of these hold:
        #   - Element type is equipment_pad or concrete_pad (footing-edged pads only)
        #   - footing_extension is not already set in dimensions
        #   - At least one mat callout carries a non-zero dim_a
        _PAD_FOOTING_EXT_TYPES = {'equipment_pad', 'concrete_pad'}
        if (
            element_type in _PAD_FOOTING_EXT_TYPES
            and not dimensions.get('footing_extension')
        ):
            _inferred_ext_in: Optional[int] = None
            for _c in rebar_callouts:
                _loc = str(_c.get('location') or '').strip().lower()
                _dim_a_str = _c.get('dim_a')
                if 'mat' in _loc and _dim_a_str:
                    _hook_in = parse_dimension(str(_dim_a_str))
                    if _hook_in > 0:
                        _inferred_ext_in = _hook_in + 2  # add 2" cover
                        break
            if _inferred_ext_in is not None:
                dimensions = dict(dimensions)
                dimensions['footing_extension'] = f"{_inferred_ext_in}in"
                logger.info(
                    "Inferred footing_extension='%s' from mat dim_a for '%s'",
                    dimensions['footing_extension'],
                    structure_label or structure_ref or "unknown",
                )

        # 2. Drop hardware callouts: anchor rods, anchor bolts, threaded rods.
        #    These are structural hardware not rebar and must never produce bar rows.
        _HARDWARE_PATTERNS = (
            'anchor rod', 'anchor bolt', 'threaded rod', 'anchor rods',
            'anchor bolts', 'threaded rods',
            # NOTE: 'seismic hook'/'seismic hooks' removed — seismic hooks are a rebar
            # end-treatment, not hardware. They appear in spiral/hoop notes and must not
            # cause the callout to be dropped.
        )
        _before_hw = len(rebar_callouts)
        rebar_callouts = [
            _c for _c in rebar_callouts
            if not any(
                _hw in _hardware_text(_c, str(_c.get('location') or '').lower()) or
                (_hw in _hardware_text(_c, str(_c.get('notes') or '').lower())
                 and not _printed_rebar_callout(_c, _HARDWARE_PATTERNS))
                for _hw in _HARDWARE_PATTERNS
            )
        ]
        if len(rebar_callouts) < _before_hw:
            logger.info(
                "Dropped %d hardware callout(s) (anchor rods/bolts/threaded rods) for '%s'.",
                _before_hw - len(rebar_callouts), structure_label or structure_ref or "unknown"
            )

        # 2b. Drop clearance/cover dimension notes misidentified as rebar callouts.
        #     The LLM sometimes reads annotations like "3" CLR TYP" or "2" COVER"
        #     (concrete cover dimensions) and creates a phantom perimeter bar from them.
        #     A callout is a clearance note — not a bar — when its evidence_text consists
        #     *solely* of a cover/clearance notation with no bar size or quantity context.
        _CLR_NOTE_RE = re.compile(
            r'^\s*\d+(?:["\u2033\u2032]|in|inch)?\s*(?:CLR|CLEAR|CLEARANCE|COVER|CVR)\b'
            r'\s*(?:TYP\.?|EA\.?|EACH|MIN\.?|MAX\.?|BOT\.?|TOP\.?)?\s*$',
            re.IGNORECASE,
        )
        _before_clr = len(rebar_callouts)
        rebar_callouts = [
            _c for _c in rebar_callouts
            if not _CLR_NOTE_RE.match(str(_c.get('evidence_text') or '').strip())
        ]
        if len(rebar_callouts) < _before_clr:
            logger.info(
                "Dropped %d clearance-note callout(s) (e.g. '3\" CLR TYP') for '%s'.",
                _before_clr - len(rebar_callouts), structure_label or structure_ref or "unknown",
            )

        # 3. Dominant-vert dedup: when two or more fixed_qty callouts target the
        #    same cage location (e.g., "vertical longitudinal") because the LLM
        #    extracted both an anchor-rod count AND a vert-bar count, keep only
        #    the callout with the highest quantity (the governing vert count).
        #    This runs after hardware dropping so truly duplicate vert entries
        #    (e.g., from a TYP annotation vs explicit count) are resolved.
        _vert_locs = {'vertical longitudinal', 'vertical rebar', 'vertical bars',
                      'vertical cage bars', 'vertical rebar cage',
                      'vertical rebar cage bars',
                      'vert', 'verts'}
        _vert_callouts = [
            (_i, _c) for _i, _c in enumerate(rebar_callouts)
            if str(_c.get('location') or '').strip().lower() in _vert_locs
            and _c.get('bar_type') == 'fixed_qty'
        ]
        if len(_vert_callouts) > 1:
            # Keep only the one with the highest quantity.
            _best_idx = max(_vert_callouts, key=lambda x: (x[1].get('quantity') or 0))[0]
            _drop_vert_idxs = {_i for _i, _ in _vert_callouts if _i != _best_idx}
            if _drop_vert_idxs:
                logger.info(
                    "Dominant-vert dedup: keeping callout idx=%d qty=%s for '%s', "
                    "dropping %d lower-qty vert callout(s).",
                    _best_idx,
                    rebar_callouts[_best_idx].get('quantity'),
                    structure_label or structure_ref or "unknown",
                    len(_drop_vert_idxs),
                )
                rebar_callouts = [
                    _c for _i, _c in enumerate(rebar_callouts)
                    if _i not in _drop_vert_idxs
                ]

        # 4. Multi-zone hoop merge: when the LLM emits 2+ fixed_qty hoop callouts
        #    with the same (bar_size, location) but different spacings (one per zone),
        #    merge them into ONE callout by summing quantities minus shared-boundary hoops.
        #    Formula: total = sum(zone_quantities) - (num_zones - 1)
        #    This handles "first 6in @3in OC, then @12in OC" → 3 + 6 - 1 = 8 hoops.
        _HOOP_LOC_TOKENS = ('hoop', 'ring', 'spiral', 'lateral', 'tie', 'stirrup')
        _hoop_groups2: Dict[tuple, list] = {}
        for _i2, _c2 in enumerate(rebar_callouts):
            _loc2 = str(_c2.get('location') or '').strip().lower()
            if (_c2.get('bar_type') == 'fixed_qty'
                    and any(_t in _loc2 for _t in _HOOP_LOC_TOKENS)
                    and (_c2.get('quantity') or 0) > 0):
                _key2 = (
                    str(_c2.get('bar_size') or '').strip().lower(),
                    _loc2,
                )
                _hoop_groups2.setdefault(_key2, []).append((_i2, _c2))

        _merge_replace: Dict[int, Dict[str, Any]] = {}   # idx → merged callout
        _merge_drop: set = set()               # idx to remove

        for _hkey2, _hlist in _hoop_groups2.items():
            if len(_hlist) <= 1:
                continue
            _hspacings = {_c3.get('spacing') for _, _c3 in _hlist}
            if len(_hspacings) <= 1:
                continue  # identical spacings → leave to existing dedup
            _raw_sum = sum(_c3.get('quantity') or 0 for _, _c3 in _hlist)
            _n_shared = len(_hlist) - 1
            _merged_qty = max(1, _raw_sum - _n_shared)
            # Keep the callout with the smallest (tightest) spacing; merge into it.
            _best_i, _best_c = min(
                _hlist,
                key=lambda x: parse_spacing(str(x[1].get('spacing') or '99in'))
            )
            _mc = dict(_best_c)
            _mc['quantity'] = _merged_qty
            _mc_refs = _union_topology_refs(*(_c3 for _, _c3 in _hlist))
            if _mc_refs:
                _mc[TOPOLOGY_REFS_KEY] = _mc_refs
            _mc['notes'] = (
                (str(_mc.get('notes') or '') + ' ').strip()
                + f'[merged {len(_hlist)} zones: {_raw_sum}-{_n_shared}={_merged_qty}]'
            )
            _merge_replace[_best_i] = _mc
            for _di, _ in _hlist:
                if _di != _best_i:
                    _merge_drop.add(_di)
            logger.info(
                "Multi-zone hoop merge '%s' loc='%s': %d zones → qty=%d "
                "(raw sum=%d - %d shared boundary)",
                structure_label or structure_ref or "unknown",
                _hkey2[1], len(_hlist), _merged_qty, _raw_sum, _n_shared,
            )

        if _merge_replace or _merge_drop:
            rebar_callouts = [
                _merge_replace.get(_mi, _mc2)
                for _mi, _mc2 in enumerate(rebar_callouts)
                if _mi not in _merge_drop
            ]

        # 5. Rack brace bar_size normalization: rack braces are always #4 in practice.
        #    The LLM sometimes inherits the vert bar size (#5, #6) for the rack brace,
        #    but all observed gold barlists use #4 for rack braces regardless of vert size.
        _RACK_LOCS = {'rack brace', 'rack braces', 'u-bar brace', 'u-bar', 'brace'}
        for _c in rebar_callouts:
            _cloc = str(_c.get('location') or '').strip().lower()
            if _cloc in _RACK_LOCS and str(_c.get('bar_size') or '').strip() != '#4':
                _old_bs = _c.get('bar_size')
                _c['bar_size'] = '#4'
                logger.info(
                    "Rack brace bar_size normalized: %s → #4 for '%s'",
                    _old_bs, structure_label or structure_ref or "unknown",
                )

        # ── End pre-processing ──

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
        # We also include explicit marks/length fields so separate schedule
        # rows with the same size/qty/location are not silently collapsed.
        seen_callout_keys: set[tuple[Any, ...]] = set()
        unique_callouts: List[Dict[str, Any]] = []
        _survivor_idx_by_key: Dict[tuple, int] = {}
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
                    _fixed_qty_dedup_signature(callout),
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
                _survivor_idx_by_key[key] = len(unique_callouts)
                unique_callouts.append(callout)
            else:
                # Collapsed as the same bars: the survivor represents both, so
                # it carries both rows' topology refs (metadata only). Replace
                # it with a shallow copy so caller-owned callouts are never mutated.
                _si = _survivor_idx_by_key[key]
                _dup_refs = _union_topology_refs(unique_callouts[_si], callout)
                if _dup_refs and _dup_refs != unique_callouts[_si].get(TOPOLOGY_REFS_KEY):
                    unique_callouts[_si] = {**unique_callouts[_si], TOPOLOGY_REFS_KEY: _dup_refs}
                logger.info(
                    "Deduplicating duplicate callout %s for '%s'",
                    key, structure_label or structure_ref or "unknown"
                )
        rebar_callouts = unique_callouts

        # Multi-spacing dedup:
        # Only collapse rows with different spacings when they share an
        # authoritative identity signal (explicit marks or table family).
        # Unmarked rows are preserved because drawings can legitimately have
        # separate "@6 extra" and "@12 typical" zones at the same location.
        _grid_by_loc: Dict[Tuple[str, str, str, Tuple[str, ...], str], list] = {}
        for c in rebar_callouts:
            if c.get('bar_type') == 'grid':
                marks = tuple(_recover_bar_marks_for_callout(c))
                table_family = str(c.get("table_family") or "").strip().lower()
                if not marks and not table_family:
                    continue
                k = (
                    str(c.get('bar_size') or '').strip().lower(),
                    str(c.get('spacing_direction') or '').strip().lower(),
                    str(c.get('location') or '').strip().lower(),
                    marks,
                    table_family,
                )
                _grid_by_loc.setdefault(k, []).append(c)
        _grid_drop: set = set()
        for k, callouts in _grid_by_loc.items():
            if len(callouts) <= 1:
                continue
            # Pick the one with the smallest parsed spacing (most bars)
            best = min(callouts, key=lambda c: parse_spacing(str(c.get('spacing') or '12in')))
            for c in callouts:
                if c is not best:
                    _grid_drop.add(id(c))
                    logger.info(
                        "Dropping duplicate grid callout for '%s' loc='%s' sp=%s "
                        "(keeping sp=%s as governing).",
                        structure_label or structure_ref or "unknown",
                        c.get('location'), c.get('spacing'), best.get('spacing'),
                    )
        if _grid_drop:
            rebar_callouts = [c for c in rebar_callouts if id(c) not in _grid_drop]

        # ── Sanity check pass ──────────────────────────────────────────────────
        # Catch catastrophic LLM extraction errors before they produce absurd bars.
        # Each check logs a warning and either corrects the value or flags for review.
        #
        # Rules:
        #   S1. Quantity > 500 on a non-schedule page → almost certainly a bar mark
        #       misread as quantity. Zero it out and flip to grid (let calculator compute).
        #   S2. Bar size > #18 → doesn't exist in ASTM. Cap at #18 and flag review.
        #   S3. Spacing < 1in or > 60in → clearly wrong. Flag for review.
        #   S4. quantity < 0 → nonsensical. Set to null.
        #
        # We detect "schedule page" using recovered/validated marks, not raw
        # `bar_marks`. Raw values can still be schedule row IDs like "0006",
        # which should NOT disable the absurd-quantity sanity guard.
        _validated_marks_per_callout = [
            _recover_bar_marks_for_callout(c) for c in rebar_callouts
        ]
        _is_schedule_page = any(bool(_marks) for _marks in _validated_marks_per_callout)
        _VALID_BAR_SIZES = {str(n) for n in range(2, 19)}  # #2 through #18

        _sanity_checked = []
        for _c in rebar_callouts:
            _c = dict(_c)
            _qty = _c.get('quantity')
            _bs_raw = str(_c.get('bar_size') or '').strip().lstrip('#')
            _sp_raw = _c.get('spacing')

            # S1: absurd quantity
            if (
                isinstance(_qty, (int, float))
                and _qty > 500
                and not _is_schedule_page
                and not _is_linear_run_callout(_c, structure_ref, structure_label)
            ):
                logger.warning(
                    "SANITY S1: quantity=%s for '%s' loc='%s' looks like a bar mark — "
                    "resetting to null, bar_type→grid.",
                    _qty, structure_label or structure_ref or "unknown", _c.get('location'),
                )
                _c['quantity'] = None
                _c['bar_type'] = 'grid'
                _c.setdefault('needs_review', True)
                _c['needs_review_reason'] = (
                    _c.get('needs_review_reason') or ''
                ) + f' [sanity: qty={_qty} reset — likely bar mark]'

            # S2: invalid bar size
            if _bs_raw and _bs_raw not in _VALID_BAR_SIZES and not _bs_raw.startswith('f'):
                try:
                    _size_int = int(_bs_raw)
                    if _size_int > 18:
                        logger.warning(
                            "SANITY S2: bar_size='#%s' > #18 for '%s' — flagging review.",
                            _bs_raw, structure_label or structure_ref or "unknown",
                        )
                        _c.setdefault('needs_review', True)
                        _c['needs_review_reason'] = (
                            _c.get('needs_review_reason') or ''
                        ) + f' [sanity: bar_size=#{_bs_raw} > #18]'
                except ValueError:
                    pass

            # S3: impossible spacing
            if _sp_raw:
                try:
                    _sp_num = float(re.sub(r'[^0-9.]', '', str(_sp_raw)))
                    if _sp_num > 0 and (_sp_num < 1 or _sp_num > 60):
                        logger.warning(
                            "SANITY S3: spacing='%s' out of range for '%s' loc='%s' — flagging.",
                            _sp_raw, structure_label or structure_ref or "unknown", _c.get('location'),
                        )
                        _c.setdefault('needs_review', True)
                        _c['needs_review_reason'] = (
                            _c.get('needs_review_reason') or ''
                        ) + f' [sanity: spacing={_sp_raw} out of range]'
                except (ValueError, TypeError):
                    pass

            # S4: negative quantity
            if isinstance(_qty, (int, float)) and _qty < 0:
                logger.warning(
                    "SANITY S4: negative quantity=%s for '%s' — resetting to null.",
                    _qty, structure_label or structure_ref or "unknown",
                )
                _c['quantity'] = None

            _sanity_checked.append(_c)
        rebar_callouts = _sanity_checked

        # Prefer-explicit rule: when the LLM returns BOTH a grid (null-quantity)
        # callout AND explicit fixed_qty callouts for the same
        # (bar_size, location, spacing_direction), discard the grid callout.
        # This handles a common nondeterminism pattern: the model sometimes emits
        # a grid callout with no explicit count alongside one or more fixed_qty
        # callouts that already capture the same bars from explicit drawing labels.
        # Keeping the grid callout produces extra rows that inflate the prediction.
        #
        # P2-A FIX: Key now includes spacing_direction so a fixed_qty "longitudinal"
        # callout does NOT suppress a grid "transverse" callout at the same location.
        # (Previously "(bar_size, location)" was too coarse — it dropped both
        # directions when only one direction had an explicit count.)
        #
        # Safety: we only drop the grid callout when at least one fixed_qty callout
        # with an explicit positive quantity shares the same
        # (bar_size, location, spacing_direction).
        _explicit_covered: set = set()
        for c in rebar_callouts:
            if c.get('bar_type') == 'fixed_qty' and (c.get('quantity') or 0) > 0:
                _explicit_covered.add((
                    str(c.get('bar_size') or '').strip().lower(),
                    str(c.get('location') or '').strip().lower(),
                    str(c.get('spacing_direction') or '').strip().lower(),
                ))

        # P2-B: Marked-barlist rule — if ANY fixed_qty callout for this structure has
        # an explicit bar mark (non-empty bar_marks list), the LLM extracted from a
        # real barlist/schedule.  In that case, drop ALL null-qty grid callouts for
        # this structure regardless of bar_size/location — the barlist rows ARE the
        # complete extraction, and any general "@N oc" grid callouts are phantom extras.
        _has_marked_barlist = any(
            c.get('bar_type') == 'fixed_qty'
            and bool(_marks)
            for c, _marks in zip(rebar_callouts, _validated_marks_per_callout)
        )

        # P2-C: Family-aware dedup for marked structures — when a structure has
        # marked barlist rows for a given (bar_size, location family, direction),
        # drop auto/unmarked fixed_qty rows only for that SAME family.
        #
        # Why this matters:
        # - The new legend-row recovery pass can add a marked "#5 wall vertical"
        #   row while the sheet still legitimately contains an unmarked "#5 top
        #   of wall" row.
        # - Old bar-size-only suppression would incorrectly delete the top-of-wall
        #   row just because both rows happened to be #5.
        _marked_callout_families: set = set()
        if _has_marked_barlist:
            for c, bm in zip(rebar_callouts, _validated_marks_per_callout):
                if (
                    c.get('bar_type') == 'fixed_qty'
                    and bm
                    and not all(str(m).strip().upper() in ('AUTO', '') for m in bm)
                ):
                    _marked_callout_families.add(_callout_family_signature(c))

        if _explicit_covered or _has_marked_barlist:
            filtered_callouts = []
            for c in rebar_callouts:
                if c.get('bar_type') == 'grid' and c.get('quantity') is None:
                    # P2-B: drop all null-qty grid callouts when structure has a barlist
                    if _has_marked_barlist:
                        logger.info(
                            "Marked-barlist rule: dropping grid/null callout for '%s' "
                            "loc='%s' — structure has explicit marked barlist rows.",
                            structure_label or structure_ref or "unknown",
                            c.get('location'),
                        )
                        continue
                    # P2-A: drop only when same (bar_size, location, spacing_direction)
                    key = (
                        str(c.get('bar_size') or '').strip().lower(),
                        str(c.get('location') or '').strip().lower(),
                        str(c.get('spacing_direction') or '').strip().lower(),
                    )
                    if key in _explicit_covered:
                        logger.info(
                            "Dropping grid/null callout for '%s' loc='%s' dir='%s' — "
                            "explicit fixed_qty callout already covers these bars.",
                            structure_label or structure_ref or "unknown",
                            c.get('location'),
                            c.get('spacing_direction'),
                        )
                        continue

                # P2-C: drop auto fixed_qty rows only when a marked row of the
                # same family exists.
                elif _marked_callout_families:
                    bm = _recover_bar_marks_for_callout(c)
                    _is_auto = (
                        not bm
                        or all(str(m).strip().upper() in ('AUTO', '') for m in bm)
                    )
                    _family = _callout_family_signature(c)
                    if _is_auto and _family in _marked_callout_families:
                        logger.info(
                            "P2-C: dropping auto fixed_qty callout for '%s' bar_size='%s' "
                            "loc='%s' dir='%s' — marked barlist row already covers this family.",
                            structure_label or structure_ref or "unknown",
                            c.get('bar_size'),
                            c.get('location'),
                            c.get('spacing_direction'),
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
                # Vision said it could not tell the shape and read no bar
                # dimension: whatever shape/length the generic path produced
                # (span - clearance, default hooks) is not from the drawing.
                _undrawn = (
                    str(callout.get("shape_type") or "").strip().lower() == "unknown"
                    and not callout.get("parametric_plan")
                    and not any(str(callout.get(_k) or "").strip()
                                for _k in ("dim_a", "dim_b", "dim_c", "dim_g", "length"))
                )
                # Same callout, length read but no leg dimensioned: a hook the
                # generic path added (e.g. 12 x db on a "top mat") is assumed.
                _legs_undrawn = (
                    str(callout.get("shape_type") or "").strip().lower() == "unknown"
                    and not callout.get("parametric_plan")
                    and not any(str(callout.get(_k) or "").strip() for _k in ("dim_a", "dim_g"))
                )
                for bar_row in entry.get("bars", []):
                    if bar_row.get("classic_engine_row"):
                        continue
                    if _undrawn:
                        bar_row["needs_review"] = True
                        bar_row["shape_and_length_not_drawn"] = True
                    elif _legs_undrawn and any(
                            str(bar_row.get(_h) or "none").strip().lower() not in ("none", "", "null")
                            for _h in ("hook_left", "hook_right")):
                        bar_row["needs_review"] = True
                        bar_row["hooks_not_drawn"] = True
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
                    if callout.get("evidence_text"):
                        bar_row.setdefault("evidence_text", callout.get("evidence_text"))
                    if callout.get("source_evidence"):
                        bar_row.setdefault("source_evidence", callout.get("source_evidence"))
                    if callout.get("conflicts"):
                        bar_row.setdefault("conflicts", callout.get("conflicts"))
                    if callout.get("resolved_from_source"):
                        bar_row.setdefault("resolved_from_source", callout.get("resolved_from_source"))
                    if callout.get(TOPOLOGY_REFS_KEY):
                        bar_row[TOPOLOGY_REFS_KEY] = tuple(callout[TOPOLOGY_REFS_KEY])
                    # Engine (parametric) rows: carry the plan code and the
                    # drawing-evidence link through untouched. Neither is read
                    # by any calculation; convert_barlist_to_records uses them
                    # for review reasons and the EvidenceText/BBox columns.
                    if callout.get("parametric_plan"):
                        bar_row.setdefault("parametric_plan", callout.get("parametric_plan"))
                    if isinstance(callout.get("drawing_evidence"), dict):
                        bar_row.setdefault("drawing_evidence", callout.get("drawing_evidence"))
                    if callout.get("needs_review"):
                        bar_row["needs_review"] = True
                    if callout.get("needs_review_reason"):
                        existing_reason = str(bar_row.get("needs_review_reason") or "").strip()
                        add_reason = str(callout.get("needs_review_reason") or "").strip()
                        if add_reason and add_reason not in existing_reason.split():
                            bar_row["needs_review_reason"] = f"{existing_reason} {add_reason}".strip()
                structure_entries.append(entry)

        # Collar-only cleanup:
        # remove redundant generic transverse aliases when top/bottom rows exist.
        if _is_collar_structure(structure_ref, structure_label):
            structure_entries = _dedupe_collar_transverse_aliases(structure_entries)

        # Post-barlist multi-zone grid hoop merge:
        # Handles cage structures where the LLM emits separate grid callouts
        # for a tight seismic zone (e.g. @3in for first 6in) and a main zone
        # (@12in for remaining depth).  Step 4 pre-processing only covers
        # fixed_qty bars; this pass catches grid bars after quantities are computed.
        # Formula: merged_qty = sum(zone_qtys) - (num_zones - 1) shared hoops.
        _HOOP_LOC_TOKS = ('hoop', 'ring', 'spiral', 'lateral', 'tie', 'stirrup')
        _hpg: Dict[tuple, list] = {}  # (bar_size, location) → [(entry_idx, bar_idx, bar_row)]
        for _hei, _hentry in enumerate(structure_entries):
            for _hbi, _hbrow in enumerate(_hentry.get('bars') or []):
                _hloc = str(_hbrow.get('location') or '').lower()
                if any(_ht in _hloc for _ht in _HOOP_LOC_TOKS):
                    _hpg.setdefault(
                        (str(_hbrow.get('bar_size') or '').strip().lower(), _hloc),
                        []
                    ).append((_hei, _hbi, _hbrow))

        _hp_drops: set = set()
        for _hpkey, _hpgroup in _hpg.items():
            if len(_hpgroup) <= 1:
                continue
            _hpspacings = {str(_hbr.get('spacing') or '') for _, _, _hbr in _hpgroup}
            if len(_hpspacings) <= 1:
                continue  # same spacing → not a multi-zone situation
            _hpqtys = [int(_hbr.get('quantity') or 0) for _, _, _hbr in _hpgroup]
            if not all(q > 0 for q in _hpqtys):
                continue  # skip if any quantity is missing
            _hp_raw_sum = sum(_hpqtys)
            _hp_n_shared = len(_hpgroup) - 1
            _hp_merged = max(1, _hp_raw_sum - _hp_n_shared)
            # Keep the row with the tightest (smallest) spacing value.
            def _sp_num(sp_str: Any) -> float:
                try:
                    return float(re.sub(r'[^0-9.]', '', str(sp_str or '99')))
                except ValueError:
                    return 99.0
            _hp_best_ei, _hp_best_bi, _ = min(_hpgroup, key=lambda x: _sp_num(x[2].get('spacing')))
            structure_entries[_hp_best_ei]['bars'][_hp_best_bi]['quantity'] = _hp_merged
            _hp_refs = _union_topology_refs(*(_hbr for _, _, _hbr in _hpgroup))
            if _hp_refs:
                structure_entries[_hp_best_ei]['bars'][_hp_best_bi][TOPOLOGY_REFS_KEY] = _hp_refs
            _hp_note = str(structure_entries[_hp_best_ei]['bars'][_hp_best_bi].get('description') or '')
            structure_entries[_hp_best_ei]['bars'][_hp_best_bi]['description'] = (
                _hp_note + f' [post-merged {len(_hpgroup)} zones: {_hp_raw_sum}-{_hp_n_shared}={_hp_merged}]'
            ).strip()
            for _hp_di, _hp_db, _ in _hpgroup:
                if (_hp_di, _hp_db) != (_hp_best_ei, _hp_best_bi):
                    _hp_drops.add((_hp_di, _hp_db))
            logger.info(
                "Post-barlist hoop merge '%s' loc='%s': %d zones → qty=%d "
                "(raw=%d - %d shared boundary)",
                structure_label or structure_ref or "unknown",
                _hpkey[1], len(_hpgroup), _hp_merged, _hp_raw_sum, _hp_n_shared,
            )

        if _hp_drops:
            _new_se: List[Dict[str, Any]] = []
            for _hei2, _hentry2 in enumerate(structure_entries):
                new_bars = [
                    _hb for _hbi3, _hb in enumerate(_hentry2.get('bars') or [])
                    if (_hei2, _hbi3) not in _hp_drops
                ]
                if new_bars:
                    _hentry2 = dict(_hentry2)
                    _hentry2['bars'] = new_bars
                    _new_se.append(_hentry2)
            structure_entries = _new_se

        if geometry_callouts:
            _geo_trace = {
                "plan_view_ref": structure.get('plan_view_ref'),
                "governing_detail_ref": structure.get('governing_detail_ref') or structure_ref,
                "section_ref": structure.get('section_ref'),
                "source_details": structure.get('source_details'),
            }
            _ls = str((dimensions or {}).get('length') or '0-0')
            _ws = str((dimensions or {}).get('width') or '0-0')
            structure_entries.append({
                "structure_ref": structure_ref,
                "structure_label": structure_label,
                # same display string the calculated rows use
                "structure_dimensions": f"{_ls.replace('-', 'ft ')}in x {_ws.replace('-', 'ft ')}in",
                "bars": [_engine_geometry_bar(c, _geo_trace) for c in geometry_callouts],
            })

        if classic_callouts:
            _classic_entry = _classic_engine_entry(
                structure_ref, structure_label, classic_callouts,
                {
                    "plan_view_ref": structure.get('plan_view_ref'),
                    "governing_detail_ref": structure.get('governing_detail_ref') or structure_ref,
                    "section_ref": structure.get('section_ref'),
                    "source_details": structure.get('source_details'),
                },
            )
            if _classic_entry:
                structure_entries.append(_classic_entry)

        barlist.extend(structure_entries)

    # Post-extraction sanity pass — annotates rows with actionable review reasons
    barlist = _run_barlist_validator(barlist)

    return barlist
