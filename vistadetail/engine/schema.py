"""
Core data types for the VistaDetail rebar engine.

BarRow     — one mark/size/qty/length entry in the generated bar list
InputField — describes a user-facing input slot in a template
Params     — validated, typed parameter bundle passed to rule functions
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Bar size constants
# ---------------------------------------------------------------------------

BAR_SIZES = ["#3", "#4", "#5", "#6", "#7", "#8", "#9", "#10", "#11"]

HOOK_TYPES = ["std_90", "std_180", "none"]


# ---------------------------------------------------------------------------
# Input field descriptor
# ---------------------------------------------------------------------------

@dataclass
class InputField:
    name: str
    dtype: type                          # float | int | str | bool
    label: str = ""                      # human-readable label for Excel
    min: float | None = None
    max: float | None = None
    choices: list[str] | None = None     # for enum-style fields
    choice_labels: dict[str, str] | None = None  # optional display text per choice value
    default: Any = None
    hint: str = ""                       # shown as tooltip in Excel
    group: str = ""                      # optional section header (shown when group changes)
    optional: bool = False               # if True, a blank/missing value is allowed (→ None)

    def _describe(self, v: Any) -> str:
        """Render a value the way the user typed it.

        A dimension field reads back in feet-inches (1'-6", not 1.5) — the
        message an estimator gets should speak their units.
        """
        if self.dtype == float and self.name.endswith("_ft"):
            try:
                return fmt_inches(float(v) * 12.0)
            except (TypeError, ValueError):
                pass
        return str(v)

    def validate(self, value: Any) -> Any:
        """Cast and validate a raw value. Raises ValueError on failure."""
        if self.choices is not None and self.dtype == str:
            # String choices are strict — e.g. bar size, grate type, plan type, yes/no
            if str(value) not in self.choices:
                raise ValueError(
                    f"{self.name}: '{value}' not in {self.choices}"
                )
            return self.dtype(str(value))

        # Numeric (int/float) fields with choices are free-form — choices are
        # just the standard plan values; any value is accepted (nearest-neighbour
        # lookup handles off-table inputs in the rules).
        try:
            v = self.dtype(value)
        except (TypeError, ValueError):
            raise ValueError(f"{self.name}: cannot cast '{value}' to {self.dtype.__name__}")

        who = self.label or self.name
        if self.min is not None and v < self.min:
            raise ValueError(f"{who}: {self._describe(v)} < min "
                             f"{self._describe(self.min)}")
        if self.max is not None and v > self.max:
            raise ValueError(f"{who}: {self._describe(v)} > max "
                             f"{self._describe(self.max)}")

        return v


# ---------------------------------------------------------------------------
# Params — validated parameter bundle
# ---------------------------------------------------------------------------

class Params:
    """Typed, validated parameter bundle.  Attributes set dynamically by template."""

    def __init__(self, validated: dict[str, Any]):
        for k, v in validated.items():
            setattr(self, k, v)
        self._raw = validated

    def to_dict(self) -> dict[str, Any]:
        return dict(self._raw)

    def get(self, key: str, default: Any = None) -> Any:
        return self._raw.get(key, default)


# ---------------------------------------------------------------------------
# BarRow — one entry in the generated bar list
# ---------------------------------------------------------------------------

@dataclass
class BarRow:
    mark: str                           # e.g. "H1", "V1", "C1"
    size: str                           # e.g. "#5"
    qty: int
    length_in: float                    # always stored in inches internally
    shape: str = "Str"                  # "Str", "L", "U", "Hook"
    bend_type: str = ""                 # Caltrans/CRSI bend type number, e.g. "2", "11"
    leg_a_in: float | None = None       # bend chart A dimension
    leg_b_in: float | None = None       # bend chart B dimension
    leg_c_in: float | None = None       # bend chart C dimension
    leg_d_in: float | None = None       # bend chart D dimension
    # "UI/PDF only" below means the dimension does NOT reach to_row(), so it is
    # absent from the CSV/Excel export. to_row() carries A, B, C, D, G, J, K, O.
    leg_e_in: float | None = None       # bend chart E dimension (UI/PDF only)
    leg_f_in: float | None = None       # bend chart F dimension (UI/PDF only)
    leg_g_in: float | None = None       # bend chart G dimension
    leg_o_in: float | None = None       # bend chart O dimension
    leg_k_in: float | None = None       # bend chart K dimension
    leg_j_in: float | None = None       # bend chart J dimension
    leg_r_in: float | None = None       # bend chart R dimension / inside radius (UI/PDF only)
    notes: str = ""
    ref: str = ""                       # Feature F: shop drawing reference pin (e.g. "Sht 3, Det 4/S3")
    source_rule: str = ""               # which rule produced this row
    review_flag: str = ""                # non-empty = needs detailer review
    # The rule's OWN mark ("V1", "HP1", "BM1"), captured before
    # _apply_numeric_marks overwrites `mark` with a sequential number. `mark` is
    # positional (first #5 bent bar → "500") so it shifts whenever a bar above it
    # changes size or order; `rule_mark` does not, which makes (source_rule,
    # rule_mark) the only stable way for the view layer to name a bar.
    # Deliberately absent from to_row(): this is view metadata, not barlist output.
    rule_mark: str = ""

    # ── Formatted accessors ──────────────────────────────────────────────

    @property
    def length_ft_in(self) -> str:
        """Return length as feet-inches string, e.g. 13'-6"."""
        return fmt_inches(self.length_in)

    @property
    def leg_a_ft_in(self) -> str:
        return fmt_inches(self.leg_a_in) if self.leg_a_in is not None else ""

    @property
    def leg_b_ft_in(self) -> str:
        return fmt_inches(self.leg_b_in) if self.leg_b_in is not None else ""

    @property
    def leg_c_ft_in(self) -> str:
        return fmt_inches(self.leg_c_in) if self.leg_c_in is not None else ""

    @property
    def leg_d_ft_in(self) -> str:
        return fmt_inches(self.leg_d_in) if self.leg_d_in is not None else ""

    @property
    def leg_e_ft_in(self) -> str:
        return fmt_inches(self.leg_e_in) if self.leg_e_in is not None else ""

    @property
    def leg_f_ft_in(self) -> str:
        return fmt_inches(self.leg_f_in) if self.leg_f_in is not None else ""

    @property
    def leg_g_ft_in(self) -> str:
        return fmt_inches(self.leg_g_in) if self.leg_g_in is not None else ""

    @property
    def leg_o_ft_in(self) -> str:
        return fmt_inches(self.leg_o_in) if self.leg_o_in is not None else ""

    @property
    def leg_k_ft_in(self) -> str:
        return fmt_inches(self.leg_k_in) if self.leg_k_in is not None else ""

    @property
    def leg_j_ft_in(self) -> str:
        return fmt_inches(self.leg_j_in) if self.leg_j_in is not None else ""

    @property
    def leg_r_ft_in(self) -> str:
        return fmt_inches(self.leg_r_in) if self.leg_r_in is not None else ""

    def to_row(self) -> list[Any]:
        """Flat list for writing to Excel / CSV. Dimension columns match the
        on-screen barlist: A, B, C, D, G, J, K, O."""
        return [
            self.mark,
            self.size,
            self.qty,
            self.length_ft_in,
            self.shape,
            self.bend_type,
            self.leg_a_ft_in,
            self.leg_b_ft_in,
            self.leg_c_ft_in,
            self.leg_d_ft_in,
            self.leg_g_ft_in,
            self.leg_j_ft_in,
            self.leg_k_ft_in,
            self.leg_o_ft_in,
            self.notes,
            self.ref,            # Feature F: shop drawing reference pin
            self.review_flag,
        ]


# ---------------------------------------------------------------------------
# Utility formatters
# ---------------------------------------------------------------------------

def fmt_inches(total_in: float) -> str:
    """Convert decimal inches to feet-inches string: 81.0 → 6'-9"."""
    if total_in is None:
        return ""
    feet = int(total_in // 12)
    inches = total_in % 12
    # round to nearest 1/8 inch
    frac = round(inches * 8) / 8
    # carry over if rounding pushes inches to 12 (e.g. 59.996 → 5'-0" not 4'-12")
    if frac >= 12.0:
        feet += 1
        frac = 0.0
    if frac == int(frac):
        inch_str = f'{int(frac)}"'
    else:
        whole = int(frac)
        num = round((frac - whole) * 8)
        # reduce fraction: 4/8 → 1/2, 2/8 → 1/4, 6/8 → 3/4, etc.
        from math import gcd
        g = gcd(num, 8)
        num, den = num // g, 8 // g
        inch_str = f'{whole} {num}/{den}"' if whole else f'{num}/{den}"'
    if feet == 0:
        return f'0\'-{inch_str}'
    return f"{feet}'-{inch_str}"


def fmt_ft(ft: float) -> str:
    """Round to nearest 1/8-inch and format as feet-inches."""
    return fmt_inches(ft * 12)
