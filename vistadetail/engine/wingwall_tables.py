"""
Caltrans 2025 Standard Plan reinforcement tables for Box Culvert Wingwalls.

This module holds the *data* (lookup tables) used by the unified Wingwall
template. Rules import from here so the numbers live in one verifiable place.

Sheets (each table verified against the plan crop with the user before entry):
  B3-1A  Retaining Wall Type 1, Case 1 (level / varied live load surcharge)
  B3-1B  Retaining Wall Type 1, Case 2 (2:1 slope)
  B3-1C  Retaining Wall Type 1, Case 3 (1.5:1 slope)
  D84    Box Culvert Wingwalls Types A, B, C  (straight; stem = Ret. Wall T1)
  D85    Box Culvert Wingwalls Types D, E

Per D84 Note 1, the stem reinforcement for the straight Types A/B/C is the
Retaining Wall Type 1 detailed on B3-1A/B/C. The wingwall flare type (A/B/C)
and the design load case (1/2/3) are independent: the user picks the load
case, which selects which B3-1 table governs:
    Case 1 -> B3-1A   Case 2 -> B3-1B   Case 3 -> B3-1C

Conventions
-----------
* Each case table is a dict of field -> list, with every list aligned to
  DESIGN_H_FT (one entry per tabulated Design H). This mirrors the plan's
  rows exactly, so a code line can be diffed against a sheet row.
* Linear dimensions are stored as the plan's feet-inch strings and converted
  to inches by ft_in(). None means the cell is blank ("-") on the sheet.
* Bar callouts are stored as "#N" strings or None.
* "S" (transverse bar spacing) is stored as integer inches.
* Zone 1 / Zone 2 "S" bars are stored as "#N@SS" strings.

VERIFICATION STATUS (2026-07-03):
  B3-1A/B/C  All three tables verified cell-by-cell against the 2025 Standard
  Plan PDFs (7-1-25 sheets): deterministic geometric text extraction diffed
  against the stored values, then every flagged cell re-read independently by
  vision. 18 cells corrected (4 in A, 14 in B — including a one-column shift
  of the B h2 row); C was clean.
  D85 Type E table  CONFIRMED.
"""

from __future__ import annotations

# Tabulated Design H values (feet) shared by all three B3-1 case tables.
DESIGN_H_FT = [4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36]


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def ft_in(value: str | int | float | None) -> float | None:
    """
    Convert a plan dimension to inches.

    Accepts:
      "6'-9\""  -> 81.0      "1'-1\""  -> 13.0
      "11.5\""  -> 11.5      "8\""     -> 8.0
      12 / 12.0 -> 12.0      (already inches)
      None / "-" / ""        -> None
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = value.strip()
    if s in ("", "-", "–"):   # "-" or en-dash
        return None
    s = s.replace('"', "").strip()
    if "'" in s:
        feet_part, _, inch_part = s.partition("'")
        feet = float(feet_part.strip())
        inch_part = inch_part.replace("-", " ").strip()
        inches = float(inch_part) if inch_part else 0.0
        return feet * 12.0 + inches
    return float(s)


def select_design_h(actual_h_ft: float) -> int:
    """
    Pick the governing tabulated Design H for an actual wall height.

    Plan rule (B3-1 design conditions / D84 Note 5):
      "Design H may be exceeded by 6 inches before going to the next size."
    So a wall is allowed to run 0.5 ft over a tabulated size before the next
    size is required. Returns the tabulated H (ft).
    """
    for h in DESIGN_H_FT:
        if actual_h_ft <= h + 0.5:
            return h
    return DESIGN_H_FT[-1]   # taller than table -> largest size (caller warns)


def lookup_case_row(case: int, actual_h_ft: float) -> dict:
    """
    Return the reinforcement/dimension row for a B3-1 case at a given height.

    case: 1, 2, or 3  ->  B3-1A / B3-1B / B3-1C
    Keys returned match the field names in the case tables below; dimension
    values are converted to inches, bars left as "#N"/None, S as int inches.
    """
    table = _CASE_TABLES.get(case)
    if table is None:
        raise ValueError(f"Unknown B3-1 design load case: {case!r} (expected 1, 2, or 3)")
    if not table:
        raise NotImplementedError(
            f"B3-1 Case {case} table not yet entered (pending plan crop)."
        )
    h = select_design_h(actual_h_ft)
    idx = DESIGN_H_FT.index(h)
    row = {"design_h_ft": h}
    for field, values in table.items():
        raw = values[idx]
        if field in _DIM_FIELDS:
            row[field] = ft_in(raw)
        elif field == "S":
            row[field] = raw            # int inches
        else:
            row[field] = raw            # bar string or zoneN_S string or None
    return row


_DIM_FIELDS = {"W", "C", "B", "F", "T", "h1", "h2", "h3"}


# ---------------------------------------------------------------------------
# B3-1A  —  CASE 1  (level / varied live load surcharge)   CONFIRMED
# Each list aligned to DESIGN_H_FT = 4,6,8,10,12,14,16,18,20,22,24,26,28,30,32,34,36
# ---------------------------------------------------------------------------

B3_1A_CASE1 = {
    "W":       ["6'-9\"", "6'-6\"", "6'-7\"", "7'-4\"", "8'-3\"", "9'-3\"", "9'-9\"", "10'-8\"", "11'-8\"", "12'-9\"", "13'-9\"", "14'-10\"", "15'-11\"", "17'-3\"", "18'-3\"", "19'-3\"", "20'-3\""],
    "C":       ["2'-6\"", "2'-6\"", "2'-4\"", "2'-4\"", "2'-6\"", "3'-0\"", "3'-3\"", "3'-8\"", "3'-8\"", "3'-9\"", "4'-0\"", "4'-4\"", "4'-8\"", "5'-3\"", "5'-6\"", "6'-0\"", "6'-6\""],
    "B":       ["4'-3\"", "4'-0\"", "4'-3\"", "5'-0\"", "5'-9\"", "6'-3\"", "6'-6\"", "7'-0\"", "8'-0\"", "9'-0\"", "9'-9\"", "10'-6\"", "11'-3\"", "12'-0\"", "12'-9\"", "13'-3\"", "13'-9\""],
    "F":       ["1'-4\"", "1'-4\"", "1'-4\"", "1'-4\"", "1'-6\"", "1'-8\"", "1'-8\"", "1'-9\"", "1'-9\"", "1'-11\"", "2'-2\"", "2'-5\"", "2'-10\"", "3'-3\"", "3'-6\"", "4'-7\"", "4'-9\""],
    "T":       ["11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "1'-1\"", "1'-1\""],
    "batter":  ["0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.625:12", "0.625:12", "0.75:12", "1:12", "1:12", "1.2:12", "1.2:12"],
    "S":       [12, 12, 12, 11, 9, 8, 6, 5, 6, 5, 5, 5, 5, 5, 6, 10, 8],
    "a":       [None, None, None, None, None, None, None, None, None, None, None, None, None, None, "#7", "#6", "#6"],
    "b":       [None, None, None, None, None, None, None, None, "#7", "#6", "#6", "#6", "#6", "#6", "#9", "#9", "#8"],
    "c":       ["#6", "#6", "#6", "#6", "#6", "#6", "#7", "#7", "#8", "#8", "#8", "#9", "#9", "#9", "#10", "#11", "#11"],
    "d":       ["#5", "#5", "#5", "#6", "#6", "#6", "#6", "#6", "#8", "#7", "#8", "#9", "#9", "#9", "#10", "#11", "#11"],
    "h1":      [None, None, None, None, None, None, "9'-5\"", "9'-7\"", "12'-8\"", "12'-7\"", "13'-7\"", "14'-8\"", "15'-8\"", "15'-8\"", "19'-5\"", "16'-6\"", "14'-8\""],
    "h2":      [None, None, None, None, None, None, None, None, "14'-2\"", "16'-10\"", "17'-7\"", "20'-5\"", "21'-11\"", "23'-8\"", "21'-9\"", "21'-6\"", "21'-6\""],
    "h3":      [None, None, None, None, None, None, None, None, None, None, None, None, None, None, "24'-10\"", "24'-5\"", "26'-4\""],
    "zone1_S": ["#4@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@12", "#5@12", "#5@12", "#5@12"],
    "zone2_S": ["#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#4@12", "#5@12", "#5@12", "#5@12", "#5@12", "#5@12", "#5@12", "#6@12", "#6@12", "#7@12", "#7@12"],
    # Case 1 has NO toe/heel stirrup-count rows (those exist only in Cases 2 & 3).
}


# ---------------------------------------------------------------------------
# B3-1B  —  CASE 2  (2:1 slope)   CONFIRMED (pending final user check)
# Aligned to DESIGN_H_FT. Includes toe/heel stirrup-count rows (Cases 2 & 3).
# ---------------------------------------------------------------------------

B3_1B_CASE2 = {
    "W":       ["6'-6\"", "6'-6\"", "7'-8\"", "8'-9\"", "10'-0\"", "11'-7\"", "14'-0\"", "16'-3\"", "16'-3\"", "17'-6\"", "19'-0\"", "20'-3\"", "21'-6\"", "22'-9\"", "23'-6\"", "24'-6\"", "25'-6\""],
    "C":       ["2'-3\"", "2'-3\"", "2'-10\"", "3'-0\"", "3'-6\"", "3'-10\"", "4'-9\"", "5'-0\"", "5'-0\"", "5'-6\"", "5'-9\"", "6'-3\"", "6'-6\"", "6'-9\"", "7'-0\"", "7'-6\"", "8'-0\""],
    "B":       ["4'-3\"", "4'-3\"", "4'-10\"", "5'-9\"", "6'-6\"", "7'-9\"", "9'-3\"", "11'-3\"", "11'-3\"", "12'-0\"", "13'-3\"", "14'-0\"", "15'-0\"", "16'-0\"", "16'-6\"", "17'-0\"", "17'-6\""],
    "F":       ["1'-6\"", "1'-6\"", "2'-0\"", "2'-3\"", "2'-6\"", "2'-8\"", "2'-10\"", "3'-0\"", "3'-4\"", "3'-6\"", "3'-6\"", "3'-7\"", "3'-7\"", "3'-9\"", "3'-9\"", "4'-0\"", "4'-4\""],
    "T":       ["11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "1'-0\"", "1'-0\"", "1'-1\"", "1'-4\"", "1'-6\"", "1'-10\"", "2'-1\"", "2'-9\"", "3'-7\""],
    "batter":  ["0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.625:12", "0.875:12", "0.875:12", "1.125:12", "1.125:12", "1.125:12", "1.125:12", "1.2:12", "1.2:12", "1.2:12", "1.2:12"],
    "S":       [16, 14, 10, 7, 7, 7, 7, 7, 7, 6, 6, 10, 8, 8, 7, 7, 7],
    "a":       [None, None, None, None, None, None, None, None, None, "#5", "#5", "#5", "#5", "#5", "#5", "#5", "#5"],
    "b":       [None, None, None, None, None, None, "#6", "#6", "#6", "#7", "#7", "#7", "#7", "#7", "#7", "#7", "#7"],
    "c":       ["#5", "#5", "#6", "#6", "#7", "#8", "#8", "#9", "#10", "#10", "#11", "#11", "#11", "#11", "#11", "#11", "#11"],
    "d":       ["#5", "#6", "#5", "#6", "#6", "#7", "#8", "#10", "#10", "#10", "#10", "#10", "#10", "#10", "#10", "#10", "#10"],
    "h1":      [None, None, None, "8'-3\"", "10'-0\"", "10'-7\"", "12'-2\"", "12'-11\"", "13'-8\"", "12'-7\"", "13'-9\"", "14'-6\"", "15'-0\"", "16'-3\"", "17'-0\"", "17'-9\"", "18'-8\""],
    "h2":      [None, None, None, None, None, None, "15'-1\"", "17'-8\"", "20'-3\"", "19'-4\"", "21'-9\"", "21'-9\"", "21'-4\"", "22'-3\"", "22'-6\"", "23'-0\"", "23'-6\""],
    "h3":      [None, None, None, None, None, None, None, None, None, "20'-4\"", "22'-1\"", "22'-7\"", "22'-10\"", "23'-10\"", "28'-7\"", "30'-1\"", "31'-0\""],
    "toe_stirrups":  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 6],
    "heel_stirrups": [0, 0, 0, 0, 0, 0, 0, 2, 3, 4, 6, 7, 7, 8, 8, 8, 8],
    "zone1_S": ["#4@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@12", "#5@12", "#5@12", "#6@12", "#6@12", "#7@12", "#7@12"],
    "zone2_S": ["#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@12", "#5@12", "#5@12", "#6@12", "#6@12", "#6@12", "#7@12", "#7@12", "#7@12", "#8@12", "#8@12"],
}


# ---------------------------------------------------------------------------
# B3-1C  —  CASE 3  (1.5:1 slope)   CONFIRMED (typed by user from sheet)
# Aligned to DESIGN_H_FT. Includes toe/heel stirrup-count rows.
# ---------------------------------------------------------------------------

B3_1C_CASE3 = {
    "W":       ["5'-9\"", "6'-0\"", "6'-9\"", "8'-2\"", "9'-9\"", "11'-1\"", "12'-6\"", "13'-5\"", "14'-5\"", "15'-4\"", "16'-3\"", "17'-6\"", "19'-3\"", "20'-0\"", "21'-0\"", "22'-3\"", "23'-6\""],
    "C":       ["1'-9\"", "2'-0\"", "2'-3\"", "2'-8\"", "3'-0\"", "3'-6\"", "3'-9\"", "4'-3\"", "4'-9\"", "5'-0\"", "5'-3\"", "6'-0\"", "7'-6\"", "7'-9\"", "8'-0\"", "8'-6\"", "9'-3\""],
    "B":       ["4'-0\"", "4'-0\"", "4'-6\"", "5'-6\"", "6'-9\"", "7'-7\"", "8'-9\"", "9'-2\"", "9'-8\"", "10'-4\"", "11'-0\"", "11'-6\"", "11'-9\"", "12'-3\"", "13'-0\"", "13'-9\"", "14'-3\""],
    "F":       ["1'-4\"", "1'-4\"", "1'-4\"", "1'-4\"", "1'-6\"", "1'-8\"", "1'-10\"", "2'-1\"", "2'-2\"", "2'-3\"", "2'-10\"", "2'-10\"", "2'-10\"", "3'-0\"", "3'-3\"", "3'-3\"", "3'-3\""],
    "T":       ["11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "11.5\"", "1'-3\"", "1'-6\"", "1'-8\"", "2'-1\""],
    "batter":  ["0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.5:12", "0.75:12", "0.875:12", "0.75:12", "1:12", "1.125:12", "1.2:12", "1.2:12", "1.2:12", "1.2:12"],
    "S":       [16, 16, 14, 8, 8, 7, 6, 6, 6, 6, 7, 7, 6, 6, 6, 5, 8],
    "a":       [None, None, None, None, None, None, None, None, None, None, None, None, None, None, "#5", "#6", "#6"],
    "b":       [None, None, None, None, None, None, "#5", "#5", "#5", "#6", "#7", "#7", "#7", "#7", "#8", "#9", "#9"],
    "c":       ["#5", "#5", "#6", "#5", "#7", "#6", "#7", "#8", "#8", "#9", "#10", "#10", "#10", "#10", "#10", "#10", "#11"],
    "d":       ["#5", "#5", "#6", "#6", "#8", "#7", "#10", "#9", "#8", "#9", "#11", "#10", "#10", "#10", "#11", "#11", "#11"],
    "h1":      [None, None, None, "7'-3\"", "10'-6\"", "9'-8\"", "11'-2\"", "12'-7\"", "13'-4\"", "14'-6\"", "17'-10\"", "18'-5\"", "17'-4\"", "18'-4\"", "19'-1\"", "16'-10\"", "16'-9\""],
    "h2":      [None, None, None, None, None, None, "13'-11\"", "16'-8\"", "18'-1\"", "19'-5\"", "22'-2\"", "23'-4\"", "23'-4\"", "24'-10\"", "23'-7\"", "19'-7\"", "19'-6\""],
    "h3":      [None, None, None, None, None, None, None, None, None, None, None, None, None, None, "28'-1\"", "27'-5\"", "27'-8\""],
    "toe_stirrups":  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 4, 4, 5, 5, 6, 6],
    "heel_stirrups": [0, 0, 0, 0, 0, 0, 0, 3, 3, 4, 5, 5, 5, 5, 5, 5, 5],
    "zone1_S": ["#4@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#4@12", "#5@12", "#5@12", "#5@12", "#6@12", "#6@12"],
    "zone2_S": ["#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#5@18", "#4@12", "#5@12", "#5@12", "#5@12", "#5@12", "#6@12", "#6@12", "#7@12", "#7@12", "#7@12", "#7@12"],
}


_CASE_TABLES = {1: B3_1A_CASE1, 2: B3_1B_CASE2, 3: B3_1C_CASE3}


# ---------------------------------------------------------------------------
# D85  —  Type E stepped wingwall reinforcement table        CONFIRMED
# Indexed by the Type E "H" column (Note 2: for H not shown, use next greater).
# ---------------------------------------------------------------------------

D85_TYPE_E_H_FT = [3, 4, 5, 6, 7, 8, 10, 12, 14]

D85_TYPE_E = {
    "k_bar":          ["#4", "#4", "#5", "#5", "#5", "#5", "#5", "#5", "#5"],
    "k_spacing_in":   [12, 12, 12, 10, 9, 8, 7, 5, 4],
    "L_bar":          ["#5", "#5", "#6", "#6", "#7", "#7", "#7", "#7", "#7"],
    "L_num_each_wall":[2, 2, 3, 3, 3, 3, 3, 3, 3],
}


def lookup_type_e_row(actual_h_ft: float) -> dict:
    """Return the Type E k/L bar schedule for a given wall height (D85).

    D85 Note 2: "For 'H' not shown, use reinforcement for next greater
    height" — strictly next-greater (no 6" allowance; that rule is B3-1/D84).
    """
    h = next((h for h in D85_TYPE_E_H_FT if actual_h_ft <= h), D85_TYPE_E_H_FT[-1])
    idx = D85_TYPE_E_H_FT.index(h)
    return {
        "design_h_ft": h,
        "k_bar":           D85_TYPE_E["k_bar"][idx],
        "k_spacing_in":    D85_TYPE_E["k_spacing_in"][idx],
        "L_bar":           D85_TYPE_E["L_bar"][idx],
        "L_num_each_wall": D85_TYPE_E["L_num_each_wall"][idx],
    }
