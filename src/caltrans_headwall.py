"""
CalTrans Headwall Parametric Solver
=====================================
Computes bar counts and cut lengths for CalTrans Standard Plan headwalls
on circular pipe culverts.

Currently implemented plans
---------------------------
  CALTRANS_D89A — Straight Reinforced Concrete Headwalls, Circular Pipe Culverts
                  (CalTrans Standard Plans 2025, D89A–D89C)

To add a new headwall plan type (e.g. D89B skewed headwalls):
  1. Add its dimensional and count tables near the bottom of this file.
  2. Create a new solver class inheriting StandardPlanSolver.
  3. Call register_solver(MyNewSolver()) at module level.

This module is part of the parametric_plans engine.  Each solver self-registers
so match_standard_plan() can invoke it automatically when a matching structure
label and dimensions are detected.

STATUS OF D89A FORMULAS
-----------------------
✓ Confirmed from two Vista reference barlists:
    - 8ft / 36in pipe / H=5'11"  (SB County Schoolhouse Road, 3-12-26)
    - 10ft / 48in pipe / H=7'6"  (SB County Oak Valley, 3-18-26)

⚠ Requires full D89A standard plan table (CalTrans 2025, pages D89A–D89C):
    - vert_count, c_bar_count, wall_horz_count → come from the plan's bar
      schedule table keyed on H and D; only two data points available.
    - H, T, B, F, C dimensional parameters for each (D, H_fill) combination.
      For now: hardcoded for the two known cases; nearest-neighbour fallback
      used for untested combinations.

DIMENSIONS REQUIRED (D89A)
--------------------------
    L_ft  — total headwall length in feet (e.g. 8, 10)
    D_in  — circular pipe inside diameter in inches (e.g. 36, 48)
    H_in  — design height in inches from the D89A table (e.g. 71, 90)

USAGE
-----
    # Direct call
    from src.caltrans_headwall import solve_d89a_headwall
    rows = solve_d89a_headwall(L_ft=8, D_in=36, H_in=71)

    # Via engine (preferred — works for any registered plan type)
    from src.parametric_plans import match_standard_plan
    result = match_standard_plan("D89A Headwall 8ft", {"L_ft": 8, "D_in": 36, "H_in": 71})

Each returned row is a dict matching barlist.csv column schema.
"""

from __future__ import annotations
import math
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# D89A standard table: (pipe_D_in,) → standard design height H_in (inches)
# Source: CalTrans Standard Plans 2025, Plan D89A, table page 247.
# One canonical H per pipe diameter for CASE I loading.
# ---------------------------------------------------------------------------
_D89A_STANDARD_H: Dict[int, int] = {
    # D_in: H_in (standard design height from CalTrans 2025 D89A table)
    12: 47,   # 3'-11"
    15: 50,   # 4'-2"
    18: 53,   # 4'-5"
    21: 56,   # 4'-8"
    24: 59,   # 4'-11"
    27: 62,   # 5'-2"
    30: 65,   # 5'-5"
    33: 68,   # 5'-8"
    36: 71,   # 5'-11"  ← confirmed vs Vista SB County Schoolhouse Rd barlist
    39: 74,   # 6'-2"
    42: 77,   # 6'-5"
    45: 80,   # 6'-8"
    48: 83,   # 6'-11"
}

# ---------------------------------------------------------------------------
# D89A dimensional table: (pipe_D_in, H_design_in) → (T, B, C, F) all in inches
# Source: CalTrans Standard Plans 2025, Plan D89A, table page 247.
# T=wall thickness, B=footing base width, C=footing toe projection,
# F=footing depth, W=B+C (total footing width, derived).
# ⚠ Non-standard H values (e.g. 48"/H=90" from Vista Oak Valley job) are
#   handled by nearest-neighbour fallback; they are NOT in the CalTrans table.
# ---------------------------------------------------------------------------
_D89A_DIM_TABLE: Dict[Tuple[int, int], Dict[str, int]] = {
    # (D_in, H_in): {"T": …, "B": …, "C": …, "F": …}  all inches
    (12, 47): {"T": 10, "B": 46, "C": 12, "F": 12},   # 3'-10" / 1'-0" / 1'-0"
    (15, 50): {"T": 10, "B": 46, "C": 12, "F": 12},   # 3'-10" / 1'-0" / 1'-0"
    (18, 53): {"T": 10, "B": 48, "C": 12, "F": 12},   # 4'-0"  / 1'-0" / 1'-0"
    (21, 56): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"
    (24, 59): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"
    (27, 62): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"
    (30, 65): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"
    (33, 68): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"
    (36, 71): {"T": 10, "B": 48, "C": 16, "F": 12},   # 4'-0"  / 1'-4" / 1'-0"  ✓ confirmed
    (39, 74): {"T": 12, "B": 48, "C": 18, "F": 14},   # 4'-0"  / 1'-6" / 1'-2"
    (42, 77): {"T": 12, "B": 48, "C": 18, "F": 14},   # 4'-0"  / 1'-6" / 1'-2"
    (45, 80): {"T": 12, "B": 51, "C": 18, "F": 14},   # 4'-3"  / 1'-6" / 1'-2"
    (48, 83): {"T": 12, "B": 54, "C": 18, "F": 14},   # 4'-6"  / 1'-6" / 1'-2"
    # Non-standard: Vista Oak Valley job (48" pipe, extra fill height)
    # H=90" is above CalTrans table max for 48"; nearest-neighbour will use (48,83).
    (48, 90): {"T": 12, "B": 68, "C": 16, "F": 12},   # ⚠ Vista-observed only, not in CalTrans table
}

# ---------------------------------------------------------------------------
# D89A bar-count table: (pipe_D_in, H_design_in) → counts for table-driven rows
# These counts are NOT derivable from a simple closed-form formula; they come
# from the structural design (spacing × span).  Only two Vista-confirmed cases
# are populated; others fallback to nearest-neighbour.
# ---------------------------------------------------------------------------
_D89A_COUNT_TABLE: Dict[Tuple[int, int], Dict[str, int]] = {
    # (D_in, H_in): {"vert": …, "c_bar": …, "wall_horz": …}
    (36, 71): {"vert": 12, "c_bar": 12, "wall_horz": 22},  # ✓ confirmed
    (48, 90): {"vert": 10, "c_bar": 14, "wall_horz": 28},  # ✓ confirmed (non-standard H)
}

# ---------------------------------------------------------------------------
# D89A bar specification tables keyed by (D_in, H_in)
# "c" BARS = C-shaped wall bars (run transversely, spacing along wall length)
# "d" BARS = footing/mat bars   (run transversely, spacing along wall length)
# Source: CalTrans Standard Plans 2025, Plan D89A, table page 247.
# ---------------------------------------------------------------------------
_C_BAR_SPEC: Dict[Tuple[int, int], Tuple[str, int]] = {
    # (D_in, H_in): (bar_size, spacing_in)
    (12, 47): ("#4", 12), (15, 50): ("#4", 12), (18, 53): ("#4", 12),
    (21, 56): ("#4", 12), (24, 59): ("#4", 12), (27, 62): ("#4", 12),
    (30, 65): ("#4", 12), (33, 68): ("#4", 12),
    (36, 71): ("#5", 12),  # ✓ confirmed
    (39, 74): ("#5", 12), (42, 77): ("#5", 12),
    (45, 80): ("#5",  9), (48, 83): ("#5",  9),
    (48, 90): ("#5",  9),  # ⚠ Vista non-standard H, using same spec as (48,83)
}
_D_BAR_SPEC: Dict[Tuple[int, int], Tuple[str, int]] = {
    # (D_in, H_in): (bar_size, spacing_in)
    (12, 47): ("#5", 12), (15, 50): ("#5", 12), (18, 53): ("#5", 12),
    (21, 56): ("#5",  8), (24, 59): ("#5",  8), (27, 62): ("#5",  8),
    (30, 65): ("#5",  8), (33, 68): ("#6",  8),
    (36, 71): ("#6",  8),  # ✓ confirmed
    (39, 74): ("#6",  8), (42, 77): ("#6",  6),
    (45, 80): ("#6",  6), (48, 83): ("#6",  6),
    (48, 90): ("#6",  6),  # ⚠ Vista non-standard H
}

# Legacy aliases — keep old-style single-key lookups working
def _C_BAR_SIZE_lookup(key: Tuple[int, int]) -> str:
    return _C_BAR_SPEC.get(key, ("#5", 12))[0]

def _D_BAR_SIZE_lookup(key: Tuple[int, int]) -> str:
    return _D_BAR_SPEC.get(key, ("#6", 8))[0]

_PIPE_OPENING_BAR_SIZE: Dict[Tuple[int, int], str] = {
    # Pipe opening bars: size grows with pipe diameter
    (12, 47): "#4", (15, 50): "#4", (18, 53): "#4",
    (21, 56): "#4", (24, 59): "#4", (27, 62): "#4",
    (30, 65): "#4", (33, 68): "#4",
    (36, 71): "#4",  # ✓ confirmed
    (39, 74): "#4", (42, 77): "#5",
    (45, 80): "#5", (48, 83): "#5",
    (48, 90): "#5",  # ⚠ Vista non-standard H
}


def _nearest_key(D_in: int, H_in: int) -> Tuple[int, int]:
    """Find the closest table key to (D_in, H_in) by Euclidean distance."""
    best = min(_D89A_DIM_TABLE.keys(),
               key=lambda k: (k[0] - D_in) ** 2 + (k[1] - H_in) ** 2)
    return best


def _dim_params(D_in: int, H_in: int) -> Dict[str, int]:
    """
    Return dimensional parameters (T, B, C, F) for a given (D, H).
    Exact match preferred; otherwise interpolates between two known cases.
    Linear interpolation on B and T with respect to D is used when the exact
    (D, H) pair is not in the table.
    """
    key = (D_in, H_in)
    if key in _D89A_DIM_TABLE:
        return dict(_D89A_DIM_TABLE[key])
    # Nearest-neighbour fallback (rough; add more table entries for accuracy)
    nk = _nearest_key(D_in, H_in)
    return dict(_D89A_DIM_TABLE[nk])


def _count_params(D_in: int, H_in: int) -> Dict[str, int]:
    """Return table-driven bar counts (vert, c_bar, wall_horz)."""
    key = (D_in, H_in)
    if key in _D89A_COUNT_TABLE:
        return dict(_D89A_COUNT_TABLE[key])
    nk = _nearest_key(D_in, H_in)
    return dict(_D89A_COUNT_TABLE[nk])


# ---------------------------------------------------------------------------
# Confirmed formula helpers (independent of table)
# ---------------------------------------------------------------------------

def _to_ft_in(total_in: float) -> str:
    """Convert total inches to 'F-I' string, e.g. 90 → '7-6'."""
    total_in = round(total_in)
    ft = total_in // 12
    inch = total_in % 12
    return f"{ft}-{inch}"


def _bottom_mat_count(L_in: int) -> int:
    """count = L_in / 12 + 1  (bars at 12" o.c. along wall length)"""
    return L_in // 12 + 1


def _d_bar_count(L_in: int) -> int:
    """count = L_in / 8  (D-bars at 8" o.c. along wall length)"""
    return L_in // 8


def _foundation_horz_count(H_in: int) -> int:
    """
    count = floor(H1/6) + 1 where H1 = H + 12"
    Horizontal bars in the wall at 6" vertical spacing through total height H1.
    Confirmed for both reference cases.
    """
    H1 = H_in + 12
    return H1 // 6 + 1


def _transverse_bar_length(ftg_w_in: float, end_cover_in: float = 2.0) -> int:
    """
    Bottom-mat bars, D-bars, and pipe-opening bars run transversely *across the
    footing width*; cut length = footing width − cover at each end.

    Driving this off the drawing's true footing width (rather than the D89A
    table) keeps it correct on any footing:
      8ft D89A footing  W = 5'-4" (64")  → 64 − 4 = 60" = 5'-0"  ✓ confirmed
      D89B "DS 9" footing W = 3'-3" (39") → 39 − 4 = 35" = 2'-11" ✓ drawing
    """
    return int(round(ftg_w_in - 2 * end_cover_in))


def _vert_length(H_in: int) -> int:
    """
    Vertical bar cut length ≈ H + 18", rounded up to the next 6" increment.
    Reference cases: 36in/H=71 → 90"=7'6" ✓; 48in/H=90 → 108"=9'0" ✓.
    """
    raw = H_in + 18
    return math.ceil(raw / 6) * 6


def _c_bar_A(H_in: int) -> int:
    """
    Straight portion (A dimension) of the C-bar.
    Formula: round up (H1 - 3") to the next 2" increment, where H1 = H + 12".
    Reference cases:
      36in/H=71 → H1=83 → (83-3)=80 → ceil(80/2)*2 = 80  = 6'8" ✓
      48in/H=90 → H1=102 → (102-3)=99 → ceil(99/2)*2 = 100 = 8'4" ✓
    """
    H1 = H_in + 12
    raw = H1 - 3
    return math.ceil(raw / 2) * 2


def _c_bar_leg(T: int) -> int:
    """
    C-bar c = d dimension = T + 4" (2" cover each face of wall).
    36in case: 10+4=14=1'2" ✓; 48in case: 12+4=16=1'4" ✓.
    """
    return T + 4


def _hoop_OD(D_in: int) -> int:
    """Hoop outside diameter = D + 6" (3" cover each side)."""
    return D_in + 6


def _spreader_A(T: int) -> float:
    """
    Spreader (mk401) clear span ≈ T - 1.5" (inside face cover each side).
    36in: 10-1.5=8.5 ✓; 48in: 12-1.5=10.5 (barlist shows 10, rounding to 0.5").
    """
    return round((T - 1.5) * 2) / 2  # nearest 0.5"


def _spreader_leg(D_in: int) -> int:
    """
    Spreader leg = D / 6.
    36in: 6" ✓; 48in: 8" ✓.
    """
    return D_in // 6


def _standee_leg(D_in: int) -> float:
    """
    Standee leg ≈ D/6 - 0.5"
    36in: 6-0.5=5.5" ✓; 48in: 8-0.5=7.5 (barlist shows 7.0, close).
    """
    return D_in / 6 - 0.5


# ---------------------------------------------------------------------------
# Main solver
# ---------------------------------------------------------------------------

def solve_d89a_headwall(
    L_ft: int,
    D_in: int,
    H_in: int,
    ftg_w_in: Optional[float] = None,
    l_in: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Return a barlist for a D89A straight headwall given wall length, pipe
    diameter, and design height (all from the standard plan table / drawings).

    Args:
        L_ft:  Total headwall length in feet (e.g. 8 or 10).
        D_in:  Circular pipe inside diameter in inches (e.g. 36 or 48).
        H_in:  Design height in inches from the D89A table (e.g. 71 for 5'11").
        ftg_w_in: Optional actual footing width (inches) read off the drawing
                  (e.g. 39 for FTG W = 3'-3").  When given, transverse footing
                  bars are cut to width − 4"; otherwise the D89A table is used.

    Returns:
        List of bar-row dicts with keys matching barlist.csv schema.
        Cut lengths are stored in ``dim_b`` (straight bars) or as structured
        shape fields (C-bars, hoops).  ``source`` is set to "caltrans_headwall".
    """
    # Exact length in inches when supplied (e.g. l_in=177 for 14'-9"); otherwise
    # whole feet.  L_ft_eff feeds the per-foot counts so they track the true length.
    L_in = int(l_in) if l_in is not None else L_ft * 12
    L_ft_eff = max(1, int(round(L_in / 12)))

    # Lookup / derive dimensional parameters
    dims = _dim_params(D_in, H_in)
    T: int = dims["T"]
    B: int = dims["B"]
    C: int = dims["C"]
    F: int = dims["F"]
    H1 = H_in + 12

    # Table-driven counts
    cnts = _count_params(D_in, H_in)
    vert_count: int = cnts["vert"]
    c_bar_count: int = cnts["c_bar"]
    wall_horz_count: int = cnts["wall_horz"]

    # Confirmed formula counts
    bot_mat_count = _bottom_mat_count(L_in)
    d_bar_count = _d_bar_count(L_in)
    fhorz_count = _foundation_horz_count(H_in)
    pipe_open_count = L_ft_eff
    spreader_count = L_ft_eff
    standee_count = L_ft_eff

    # Bar lengths
    # Transverse footing bars span the footing width.  When the drawing's actual
    # FTG W is supplied, use it (width − 2" cover each end); otherwise fall back
    # to the legacy D89A-table value B+F, which is confirmed for the 36"/48"
    # reference cases.  The fallback is byte-for-byte unchanged so no existing
    # output moves until a real FTG W is plumbed in.
    if ftg_w_in is not None:
        transv_len = _transverse_bar_length(float(ftg_w_in))
    else:
        transv_len = B + F   # legacy table fallback (60" @36"/71", 80" @48"/90")
    vert_len = _vert_length(H_in)                # e.g. 90" = 7'6"
    wall_horz_len = L_in - 6                     # e.g. 8ft → 7'6" (3" cover each end)
    fhorz_len = L_in - 6                         # same
    top_len = L_in - 6                           # same

    cbar_A = _c_bar_A(H_in)
    cbar_leg = _c_bar_leg(T)
    hoop_OD = _hoop_OD(D_in)

    spreader_a = _spreader_A(T)
    spreader_leg_len = _spreader_leg(D_in)
    standee_leg_len = _standee_leg(D_in)

    # Bar sizes from CalTrans table (fall back to nearest key)
    _key = (D_in, H_in)
    _nk  = _nearest_key(D_in, H_in)
    c_spec        = _C_BAR_SPEC.get(_key) or _C_BAR_SPEC.get(_nk, ("#5", 12))
    d_spec        = _D_BAR_SPEC.get(_key) or _D_BAR_SPEC.get(_nk, ("#6",  8))
    c_size        = c_spec[0]
    d_bar_size    = d_spec[0]
    pipe_open_size = _PIPE_OPENING_BAR_SIZE.get(_key) or _PIPE_OPENING_BAR_SIZE.get(_nk, "#4")

    def row(
        qty: int,
        size: str,
        mark: str,
        location: str,
        description: str,
        dim_b: Optional[str] = None,
        dim_a: Optional[str] = None,
        shape_type: Optional[str] = None,
        hoop_od_in: Optional[float] = None,
        lap_length_in: Optional[float] = None,
        **extra: Any,
    ) -> Dict[str, Any]:
        r: Dict[str, Any] = {
            "quantity": qty,
            "bar_size": size,
            "bar_marks": [mark] if mark else [],
            "location": location,
            "description": description,
            "source": "caltrans_headwall",
            # bar_type MUST be "fixed_qty": these quantities come from the
            # Dane-validated solver tables. Without it, rebar_calculator
            # defaults to "grid" and re-derives qty as spacing grids
            # (AUDIT P1 — the 21-wrong-rows incident).
            "bar_type": "fixed_qty",
            "confidence": 1.0,
        }
        if dim_b is not None:
            r["dim_b"] = dim_b
        if dim_a is not None:
            r["dim_a"] = dim_a
        if shape_type is not None:
            r["shape_type"] = shape_type
        if hoop_od_in is not None:
            r["hoop_od_in"] = hoop_od_in
        if lap_length_in is not None:
            r["lap_length_in"] = lap_length_in
        r.update(extra)
        return r

    # Where each value comes from (BarRecord.field_provenance). STANDARD_PLAN =
    # read from the D89A table / typical section; DRAWING = the job inputs read
    # off the drawing (L, D, H); COMPANY_STANDARD = Vista count tables, length
    # formulas and shop items the standard plan does not state. A company value
    # is labelled, never presented as drawing-derived.
    job = {"class": "DRAWING", "basis": f"L={L_in}in, D={D_in}in, H={H_in}in read off the drawing"}

    def prov(**fields: Dict[str, str]) -> Dict[str, Any]:
        return {"job_inputs": job, **fields}

    SP, CS = "STANDARD_PLAN", "COMPANY_STANDARD"
    straight = lambda L: {"shape": "straight", "length_in": float(L), "legs_in": {"B": float(L)}}

    rows: List[Dict[str, Any]] = [
        # 1. "c" bars (transverse) — CalTrans "c" BARS, spacing c_spec[1] along L
        #    Confirmed: 36"/71" → #5 @ 12" → 9 bars (L//12+1) ✓
        row(bot_mat_count, c_spec[0], "", "footing bottom transverse",
            f"c-bars transverse @{c_spec[1]}oc",
            dim_b=_to_ft_in(transv_len),
            table_family="c",
            engine_geometry=straight(transv_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A table 'c' bar size (solver maps 'c' to the footing bottom transverse)"},
                quantity={"class": CS, "basis": f"L/{c_spec[1]} + 1 at the 'c' spacing"},
                length={"class": CS, "basis": "D89A table B + F" if ftg_w_in is None else "footing width - 4in"})),

        # 2. "d" bars (transverse) — CalTrans "d" BARS, spacing d_spec[1] along L
        #    Confirmed: 36"/71" → #6 @ 8" → 12 bars (L//8) ✓
        row(d_bar_count, d_spec[0], "", "footing top invert",
            f"d-bars transverse @{d_spec[1]}oc",
            dim_b=_to_ft_in(transv_len),
            table_family="d",
            engine_geometry=straight(transv_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A table 'd' bar size"},
                quantity={"class": CS, "basis": f"L/{d_spec[1]} (company count rule at the 'd' spacing)"},
                length={"class": CS, "basis": "D89A table B + F" if ftg_w_in is None else "footing width - 4in"})),

        # 3. Foundation horizontal — run along L, one bar per 6" of H1
        row(fhorz_count, "#4", "", "footing longitudinal",
            "Foundation Horz",
            dim_b=_to_ft_in(fhorz_len),
            engine_geometry=straight(fhorz_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A section '#4 BARS'"},
                quantity={"class": CS, "basis": "floor(H1/6) + 1, H1 = H + 12in"},
                length={"class": CS, "basis": "L - 6in (3in cover each end)"})),

        # 4. Hoops mk600 — 2 circular hoops (one at each end of pipe opening)
        row(2, "#6", "600", "pipe hoops",
            "Hoops mk 600",
            shape_type="circular_hoop",
            hoop_od_in=float(hoop_OD),
            lap_length_in=36.0,
            engine_geometry={"shape": "ring", "hoop_od_in": float(hoop_OD), "lap_in": 36.0,
                             "legs_in": {"O": float(hoop_OD), "K": 36.0}},
            value_provenance=prov(
                bar_size={"class": CS, "basis": "company pipe-hoop size"},
                quantity={"class": CS, "basis": "2 hoops per pipe opening"},
                geometry={"class": CS, "basis": "OD = D + 6in; 3'-0\" lap"})),

        # 5. Pipe opening bars — transverse, spacing 12" along L
        row(pipe_open_count, pipe_open_size, "", "pipe opening",
            "Pipe Opening Bars",
            dim_b=_to_ft_in(transv_len),
            engine_geometry=straight(transv_len),
            value_provenance=prov(
                bar_size={"class": CS, "basis": "company pipe-opening size table"},
                quantity={"class": CS, "basis": "one per foot of L"},
                length={"class": CS, "basis": "transverse footing bar length"})),

        # 6. Vertical bars @12oc — table-driven count, run along H
        row(vert_count, "#4", "", "wall vertical",
            "Vert @12oc",
            dim_b=_to_ft_in(vert_len),
            engine_geometry=straight(vert_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A section '#4 @ 12'"},
                quantity={"class": CS, "basis": "Vista D89A count table"},
                length={"class": CS, "basis": "H + 18in rounded up to 6in"})),

        # 7. C-bars mk500 @9oc — table-driven count, C-shaped bent vertical
        row(c_bar_count, c_size, "500", "wall vertical",
            "C-bars Vert @9oc mk 500",
            shape_type="c_bar",
            dim_a=_to_ft_in(cbar_A),
            dim_b=_to_ft_in(cbar_leg),  # c = d legs
            table_family="c",
            # Main straight A and the c / d legs as the solver states them; the
            # bend radius is the one printed on the D89A typical section. The
            # cut length of this bend is not modelled (left open, flagged).
            engine_geometry={"shape": "c_bar",
                             "legs_in": {"B": float(cbar_A), "C": float(cbar_leg), "D": float(cbar_leg)},
                             "bend_radius_in": 9.0,
                             "unmodelled": ["cut_length"]},
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A table 'c' bar size"},
                quantity={"class": CS, "basis": "Vista D89A count table (@9 oc)"},
                geometry={"class": CS, "basis": "main = H1 - 3in rounded up to 2in; c = d = T + 4in"},
                bend_radius={"class": SP, "basis": "D89A typical section R = 9in"})),

        # 8. Wall horizontal bars
        row(wall_horz_count, "#4", "", "wall horizontal",
            "Wall horz",
            dim_b=_to_ft_in(wall_horz_len),
            engine_geometry=straight(wall_horz_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A section '#4 @ 12'"},
                quantity={"class": CS, "basis": "Vista D89A count table"},
                length={"class": CS, "basis": "L - 6in (3in cover each end)"})),

        # 9. Top of wall bars — 3 #5 along top
        row(3, "#5", "", "top of wall",
            "Top of wall",
            dim_b=_to_ft_in(top_len),
            engine_geometry=straight(top_len),
            value_provenance=prov(
                bar_size={"class": SP, "basis": "D89A section '#5, Tot 3 along top of wall'"},
                quantity={"class": SP, "basis": "D89A section 'Tot 3'"},
                length={"class": CS, "basis": "L - 6in (3in cover each end)"})),

        # 10. Wall spreaders mk401 (U-bar, one per L-foot)
        row(spreader_count, "#4", "401", "wall spreaders",
            "Wall spreaders mk 401",
            shape_type="rectangular_hoop",
            dim_a=_to_ft_in(spreader_a),
            dim_b=_to_ft_in(spreader_leg_len),
            # U-bar: two legs of spreader_leg, gut = clear span.
            engine_geometry={"shape": "u_bar",
                             "legs_in": {"A": float(spreader_leg_len), "B": float(spreader_a),
                                         "G": float(spreader_leg_len)}},
            value_provenance=prov(
                bar_size={"class": CS, "basis": "company spreader size"},
                quantity={"class": CS, "basis": "one per foot of L"},
                geometry={"class": CS, "basis": "gut = T - 1.5in; legs = D/6"})),

        # 11. Standees mk400 (one per L-foot)
        row(standee_count, "#4", "400", "standees",
            "Standees mk 400",
            dim_a="0-5",            # A dim: 5" (constant per reference cases)
            dim_b=_to_ft_in(standee_leg_len),
            # The solver states the top (5in) and the leg; feet are not
            # modelled, so no cut length is given.
            engine_geometry={"shape": "standee",
                             "legs_in": {"A": float(standee_leg_len), "B": 5.0, "G": float(standee_leg_len)},
                             "unmodelled": ["feet", "cut_length"]},
            value_provenance=prov(
                bar_size={"class": CS, "basis": "company standee size"},
                quantity={"class": CS, "basis": "one per foot of L"},
                geometry={"class": CS, "basis": "top 5in; legs = D/6 - 0.5in"})),
    ]
    return rows


# ---------------------------------------------------------------------------
# StandardPlanSolver implementation — integrates with parametric_plans.py
# ---------------------------------------------------------------------------

class D89AHeadwallSolver:
    """
    CalTrans Standard Plan D89A — Straight Reinforced Concrete Headwalls
    for Circular Pipe Culverts.

    Required dimensions dict keys:
        L_ft  (int)  — total headwall length in feet
        D_in  (int)  — pipe inside diameter in inches
        H_in  (int)  — design height in inches (from D89A table)

    Optional:
        L_in  (int)  — overrides L_ft*12 if provided
    """

    plan_code = "CALTRANS_D89A"
    plan_description = "CalTrans Std Plan D89A — RC Headwall, Circular Pipe Culvert"

    # Keywords that suggest this plan applies
    _LABEL_KEYWORDS = ["d89a", "headwall", "head wall", "culvert headwall"]
    _PIPE_KEYWORDS = ["pipe", "circular pipe", "rcp", "cmp"]

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        """
        Score 0.0–1.0.  Requires:
          • Label contains "d89a" or ("headwall" + "pipe/culvert" context), AND
          • Dimensions include L_ft (or L_in), D_in, H_in
        """
        from src.parametric_plans import label_contains_any

        label_lower = structure_label.lower()
        has_d89a_label = "d89a" in label_lower
        has_headwall = label_contains_any(structure_label, ["headwall", "head wall"])
        has_pipe_context = label_contains_any(structure_label, self._PIPE_KEYWORDS)

        has_dims = (
            ("L_ft" in dimensions or "L_in" in dimensions)
            and "D_in" in dimensions
            and "H_in" in dimensions
        )

        if has_d89a_label and has_dims:
            return 0.95
        if has_headwall and has_pipe_context and has_dims:
            return 0.75
        if has_headwall and has_dims:
            return 0.55
        if has_d89a_label:
            return 0.40   # label match but missing dims
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        L_ft = int(dimensions.get("L_ft") or dimensions["L_in"] // 12)
        D_in = int(dimensions["D_in"])
        H_in = int(dimensions["H_in"])
        raw_ftg_w = (
            dimensions.get("ftg_w_in")
            or dimensions.get("FTG_W")
            or dimensions.get("footing_width_in")
        )
        ftg_w_in = float(raw_ftg_w) if raw_ftg_w is not None else None
        raw_l_in = dimensions.get("l_in") or dimensions.get("L_in")
        l_in = int(round(float(raw_l_in))) if raw_l_in is not None else None
        return solve_d89a_headwall(
            L_ft=L_ft, D_in=D_in, H_in=H_in, ftg_w_in=ftg_w_in, l_in=l_in
        )


# Self-register when this module is imported
def _register() -> None:
    try:
        from src.parametric_plans import register_solver
        register_solver(D89AHeadwallSolver())
    except ImportError:
        pass  # parametric_plans not yet available (e.g. during standalone testing)

_register()


# ---------------------------------------------------------------------------
# Thin self-test — run with: python -m src.caltrans_headwall
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import json

    for L, D, H, label in [
        (8,  36, 71, "8ft / 36in / H=5'11\""),
        (10, 48, 90, "10ft / 48in / H=7'6\""),
    ]:
        print(f"\n{'='*60}")
        print(f"  {label}")
        print(f"{'='*60}")
        rows = solve_d89a_headwall(L, D, H)
        for r in rows:
            qty   = r["quantity"]
            size  = r["bar_size"]
            mark  = ",".join(r.get("bar_marks") or []) or "—"
            loc   = r["location"]
            desc  = r["description"]
            dima  = r.get("dim_a", "")
            dimb  = r.get("dim_b", "")
            od    = r.get("hoop_od_in", "")
            print(f"  {qty:>3} {size:<3}  mk{mark:<5}  {desc:<35}  "
                  f"A={dima or '—':>5}  B={dimb or '—':>5}  "
                  f"{'OD='+str(od) if od else '':>8}")
