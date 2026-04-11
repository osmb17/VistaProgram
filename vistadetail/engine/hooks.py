"""
Deterministic hook extension and development length tables.

All values per ACI 318-19 and Caltrans BDS (2022 amendments).
These are NEVER derived from an LLM — they are hardcoded constants.

Units: inches
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Standard 90° hook — added length beyond straight bar (tail extension)
# ACI 318-19 Table 25.3.2 — minimum tail extension for 90° hooks
# Values shown are the hook addition per end (one end only)
# ---------------------------------------------------------------------------

HOOK_90_ADD_IN: dict[str, float] = {
    "#3":  4.5,
    "#4":  6.0,
    "#5":  7.5,
    "#6":  9.0,
    "#7": 10.5,
    "#8": 12.0,
    "#9": 13.5,
    "#10": 15.0,
    "#11": 16.5,
}

# ---------------------------------------------------------------------------
# Standard 180° hook — added length
# ACI 318-19 Table 25.3.2 — 4db extension beyond bend, min 2.5 in
# ---------------------------------------------------------------------------

HOOK_180_ADD_IN: dict[str, float] = {
    "#3":  3.0,
    "#4":  4.0,
    "#5":  5.0,
    "#6":  6.0,
    "#7":  7.0,
    "#8":  8.0,
    "#9":  9.0,
    "#10": 10.0,
    "#11": 11.0,
}

# ---------------------------------------------------------------------------
# Seismic / special hook (135° stirrup/tie hook)
# ACI 318-19 Section 25.3.4
# ---------------------------------------------------------------------------

HOOK_SEISMIC_ADD_IN: dict[str, float] = {
    "#3":  3.0,
    "#4":  4.0,
    "#5":  5.0,
    "#6":  6.0,
    "#7":  7.0,
    "#8":  8.0,
    "#9":  9.0,
}

# ---------------------------------------------------------------------------
# Nominal bar diameter (inches)
# ---------------------------------------------------------------------------

BAR_DIAMETER_IN: dict[str, float] = {
    "#3":  0.375,
    "#4":  0.500,
    "#5":  0.625,
    "#6":  0.750,
    "#7":  0.875,
    "#8":  1.000,
    "#9":  1.128,
    "#10": 1.270,
    "#11": 1.410,
}

# ---------------------------------------------------------------------------
# Nominal bar area (sq in)
# ---------------------------------------------------------------------------

BAR_AREA_IN2: dict[str, float] = {
    "#3":  0.11,
    "#4":  0.20,
    "#5":  0.31,
    "#6":  0.44,
    "#7":  0.60,
    "#8":  0.79,
    "#9":  1.00,
    "#10": 1.27,
    "#11": 1.56,
}

# ---------------------------------------------------------------------------
# Weight per linear foot (lb/ft)
# ---------------------------------------------------------------------------

BAR_WEIGHT_LB_FT: dict[str, float] = {
    "#3":  0.376,
    "#4":  0.668,
    "#5":  1.043,
    "#6":  1.502,
    "#7":  2.044,
    "#8":  2.670,
    "#9":  3.400,
    "#10": 4.303,
    "#11": 5.313,
}

# ---------------------------------------------------------------------------
# Combined lookup table: HOOK_TABLE[hook_type][bar_size] → add inches
# ---------------------------------------------------------------------------

HOOK_TABLE: dict[str, dict[str, float]] = {
    "std_90":    HOOK_90_ADD_IN,
    "std_180":   HOOK_180_ADD_IN,
    "seismic":   HOOK_SEISMIC_ADD_IN,
    "none":      {s: 0.0 for s in HOOK_90_ADD_IN},
}


def hook_add(hook_type: str, bar_size: str) -> float:
    """Return inches to add per hooked end for this hook type and bar size."""
    table = HOOK_TABLE.get(hook_type)
    if table is None:
        raise ValueError(f"Unknown hook type: {hook_type!r}")
    add = table.get(bar_size)
    if add is None:
        raise ValueError(f"Unknown bar size: {bar_size!r}")
    return add


def bar_diameter(bar_size: str) -> float:
    """Nominal diameter in inches."""
    d = BAR_DIAMETER_IN.get(bar_size)
    if d is None:
        raise ValueError(f"Unknown bar size: {bar_size!r}")
    return d


def development_length_tension(bar_size: str, fc_psi: float = 4000, fy_psi: float = 60000,
                                 cover_in: float = 2.0, epoxy: bool = False) -> float:
    """
    Basic tension development length per ACI 318-19 Section 25.5.2.
    Uses simplified formula (no transverse reinforcement).
    Returns inches.
    """
    import math
    db = bar_diameter(bar_size)
    psi_t = 1.0   # top bar factor (conservative; not top bar)
    psi_e = 1.5 if epoxy else 1.0
    psi_s = 0.8 if bar_size in ("#3", "#4", "#5", "#6") else 1.0
    lam = 1.0     # normal weight concrete

    # cb = smaller of cover or half clear spacing; conservatively use cover
    cb = cover_in
    cb_over_db = min(cb / db, 2.5)  # cap per ACI

    numerator = (3 / 40) * (fy_psi / (lam * math.sqrt(fc_psi)))
    denominator = (cb_over_db / psi_t / psi_e / psi_s)  # simplified
    ld = numerator * psi_t * psi_e * psi_s * db / (lam * math.sqrt(fc_psi))
    # Full ACI 25.5.2.1a formula:
    ld = ((3 * fy_psi * psi_t * psi_e * psi_s) /
          (40 * lam * math.sqrt(fc_psi) * (cb_over_db + 0))) * db
    ld = max(ld, 12.0)  # ACI minimum 12 in
    return round(ld, 2)
