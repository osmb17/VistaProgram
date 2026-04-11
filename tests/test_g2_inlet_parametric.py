"""
Parametric unit tests for the G2 drainage inlet solver.

Standard variant validated against 10 ds400 G2 barlist PDFs.
Expanded variant validated against 12 Ex.g2.inlet.exp.* barlist PDFs
  (X=3'0"=36", Y=4'6"=54", T=11", various H values).
"""

import math
import pytest
from src.caltrans_g2_inlet import solve_g2_inlet


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get(rows, description_fragment):
    """Return first row whose description contains the fragment."""
    for r in rows:
        if description_fragment.lower() in r["description"].lower():
            return r
    return None


def _qty(rows, description_fragment):
    r = _get(rows, description_fragment)
    assert r is not None, f"No row found containing {description_fragment!r}"
    return r["quantity"]


# ---------------------------------------------------------------------------
# Standard G2 — 3'0" × 3'0", T=9"
# Formulas validated against 10 ds400.ex*.g2.barlist.pdf references.
# ---------------------------------------------------------------------------

STD_BASE = dict(Y_ft=3, Y_in=0, X_ft=3, X_in=0, T_in=9)


@pytest.mark.parametrize("VH_ft,VH_in,exp_below", [
    (5, 0, 20),   # H=60:  2*ROUNDUP(36/5)+4 = 20
    (6, 0, 24),   # H=72:  2*ROUNDUP(48/5)+4 = 24
    (7, 0, 28),   # H=84:  2*ROUNDUP(60/5)+4 = 28
    (8, 0, 34),   # H=96:  2*ROUNDUP(72/5)+4 = 34
])
def test_std_horizontal_below_zone(VH_ft, VH_in, exp_below):
    rows = solve_g2_inlet(**STD_BASE, VH_ft=VH_ft, VH_in=VH_in)
    assert _qty(rows, "Horizontal Y — below") == exp_below
    assert _qty(rows, "Horizontal X — below") == exp_below


def test_std_horizontal_top_zone_fixed():
    rows = solve_g2_inlet(**STD_BASE, VH_ft=6)
    assert _qty(rows, "Horizontal Y — top 2ft") == 12
    assert _qty(rows, "Horizontal X — top 2ft") == 12


def test_std_bottom_mat():
    # Y=36", X=36", T=9" → X_horz=Y_horz=48" → ROUNDUP(48/5)=10
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "Mat Y-direction") == 10
    assert _qty(rows, "Mat X-direction") == 10


def test_std_wall_verticals():
    # X_horz=Y_horz=48 → ROUNDUP((96-48+48+6)/5)=ROUNDUP(102/5)=21
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "Wall Verticals") == 21


def test_std_grate_verticals():
    # ROUNDUP((48+52)/5) = 20
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "grate side") == 20


def test_std_hoops():
    # ROUNDUP(Y_horz/5) = ROUNDUP(48/5) = 10
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "Hoops") == 10


def test_std_l1_bars():
    # ROUNDUP(Y_horz/5) = 10
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "L1 bars") == 10


def test_std_ab_bars():
    # hoop_gut = 36+9-29 = 16; A=ROUNDUP(16/5)=4, B=ROUNDUP(16/6)=3
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert _qty(rows, "A bars") == 4
    assert _qty(rows, "B bars") == 3


def test_std_no_top_in_standard():
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    assert all("top section" not in r.get("description", "").lower() for r in rows)


def test_std_cut_length_vert():
    # VH_vert = H + 4 = 60 + 4 = 64" → "5-4"
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    vert = _get(rows, "Wall Verticals")
    assert vert is not None
    assert vert.get("dim_b") == "5-4"


def test_std_num_structures_multiplier():
    # Rows that use * n: below-zone horizontals and L1/hoop bars.
    rows1 = solve_g2_inlet(**STD_BASE, VH_ft=6, num_structures=1)
    rows3 = solve_g2_inlet(**STD_BASE, VH_ft=6, num_structures=3)
    # below-zone horizontals scale exactly with n
    h1 = _qty(rows1, "Horizontal Y — below")
    h3 = _qty(rows3, "Horizontal Y — below")
    assert h3 == h1 * 3
    # L1 bars scale with n
    l1_1 = _qty(rows1, "L1 bars")
    l1_3 = _qty(rows3, "L1 bars")
    assert l1_3 == l1_1 * 3


def test_std_source_and_confidence():
    rows = solve_g2_inlet(**STD_BASE, VH_ft=5)
    for r in rows:
        assert r["source"] == "g2_inlet_parametric"
        assert r["confidence"] == 1.0


# ---------------------------------------------------------------------------
# Expanded G2 — 3'0" × 4'6", T=11"
# Validated against 12 Ex.g2.inlet.exp.t11.* barlist PDFs.
# All non-horizontal counts are H-independent.
# ---------------------------------------------------------------------------

EXP_BASE = dict(Y_ft=4, Y_in=6, X_ft=3, X_in=0, T_in=11, variant="expanded")


def test_exp_bottom_mat():
    # X_horz=52, Y_horz=70 → ROUNDUP(52/5)=11, ROUNDUP(70/5)=14
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    assert _qty(rows, "Mat X-direction") == 11
    assert _qty(rows, "Mat Y-direction") == 14


def test_exp_wall_verticals():
    # main: ROUNDUP((2*52+70)/4.5) = ROUNDUP(174/4.5) = 39
    # grate: ROUNDUP(70/4.5) = 16
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    assert _qty(rows, "Wall Verticals") == 39
    assert _qty(rows, "grate side") == 16


def test_exp_verticals_are_size6():
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    vert = _get(rows, "Wall Verticals")
    assert vert["bar_size"] == "#6"


def test_exp_outside_corner_l1_l2():
    # L1: ROUNDUP(70/6)=12, L2: 2*ROUNDUP(52/6)=18
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    assert _qty(rows, "L1 bars") == 12
    assert _qty(rows, "L2 bars") == 18


def test_exp_hoops_l1_l2():
    # L1: ROUNDUP(70/5)=14, L2: 2*ROUNDUP(52/5)=22
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    assert _qty(rows, "L1 Hoops") == 14
    assert _qty(rows, "L2 Hoops") == 22


def test_exp_ab_bars():
    # hoop_gut=18; A_L1=ROUNDUP(18/5)=4, B_L1=ROUNDUP(18/6)=3
    # notched_gut=27; A_L2=ROUNDUP(27/5)=6, B_L2=6
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    assert _qty(rows, "A bars — L1") == 4
    assert _qty(rows, "B bars — L1") == 3
    assert _qty(rows, "A bars — L2") == 6
    assert _qty(rows, "B bars — L2") == 6


@pytest.mark.parametrize("VH_ft,VH_in,exp_horz", [
    (4,  0, 28),   # H=48:  2*floor(48/4)+4 = 28
    (5,  0, 34),   # H=60:  34
    (6,  0, 40),   # H=72:  40
    (7,  0, 46),   # H=84:  46
    (8,  0, 52),   # H=96:  52
    (9,  0, 58),   # H=108: 58
    (10, 0, 64),   # H=120: 64
    (11, 0, 70),   # H=132: 70
    (12, 0, 76),   # H=144: 76
    (13, 0, 82),   # H=156: 82
])
def test_exp_horizontal_count(VH_ft, VH_in, exp_horz):
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=VH_ft, VH_in=VH_in)
    assert _qty(rows, "Horizontal Y-direction") == exp_horz
    assert _qty(rows, "Horizontal X-direction") == exp_horz


def test_exp_horizontals_are_size6():
    rows = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    h = _get(rows, "Horizontal Y-direction")
    assert h["bar_size"] == "#6"


def test_exp_counts_are_h_independent_except_horizontals():
    """All counts except horizontals must be the same for any H."""
    rows_h5 = solve_g2_inlet(**EXP_BASE, VH_ft=5)
    rows_h8 = solve_g2_inlet(**EXP_BASE, VH_ft=8)

    h_independent_frags = [
        "Mat X", "Mat Y", "Wall Verticals", "grate side",
        "L1 bars", "L2 bars", "L1 Hoops", "L2 Hoops",
        "A bars — L1", "B bars — L1", "A bars — L2", "B bars — L2",
    ]
    for frag in h_independent_frags:
        assert _qty(rows_h5, frag) == _qty(rows_h8, frag), \
            f"{frag!r} should be H-independent"


def test_exp_no_bottom_mat_top_variant():
    rows = solve_g2_inlet(Y_ft=3, Y_in=0, X_ft=3, X_in=0, VH_ft=5, T_in=9, variant="top")
    assert all("Mat" not in r["description"] for r in rows)


# ---------------------------------------------------------------------------
# Engine integration — match_standard_plan dispatches to solver
# ---------------------------------------------------------------------------

def test_engine_matches_g2_label():
    from src.parametric_plans import match_standard_plan
    result = match_standard_plan(
        "G2 Inlet 3ft x 4.5ft",
        {"Y_ft": 4, "Y_in": 6, "X_ft": 3, "X_in": 0, "VH_ft": 5, "T_in": 11, "variant": "expanded"},
    )
    assert result is not None
    assert result.plan_code == "G2_INLET"
    assert result.confidence >= 0.9
    assert len(result.bar_rows) > 0


def test_engine_no_match_without_label():
    from src.parametric_plans import match_standard_plan
    result = match_standard_plan(
        "Unknown Structure",
        {"Y_ft": 3, "X_ft": 3, "VH_ft": 5},
    )
    assert result is None
