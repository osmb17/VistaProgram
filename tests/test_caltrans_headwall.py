"""
Parametric unit tests for the CalTrans D89A headwall solver.

Focus: transverse footing-bar cut length.

  * Reference cases (36"/H=71" and 48"/H=90") are confirmed against Vista
    barlists and must stay byte-for-byte stable when no footing width is given.
  * When the drawing's actual FTG W is supplied, transverse footing bars are
    cut to (width - 2" cover each end).  Verified against the SM3273 "DS 9"
    D89B headwall (FTG W = 3'-3" -> 2'-11" bars).
"""

from src.caltrans_headwall import (
    solve_d89a_headwall,
    D89AHeadwallSolver,
    _transverse_bar_length,
)


def _bottom_transverse(rows):
    """First row is the footing bottom-mat transverse ('c') bars."""
    r = rows[0]
    assert "transverse" in r["description"].lower()
    return r["dim_b"]


# ── Reference cases: must remain unchanged (no ftg width supplied) ──────────

def test_reference_36_71_transverse_unchanged():
    rows = solve_d89a_headwall(L_ft=8, D_in=36, H_in=71)
    assert _bottom_transverse(rows) == "5-0"


def test_reference_48_90_transverse_unchanged():
    rows = solve_d89a_headwall(L_ft=10, D_in=48, H_in=90)
    assert _bottom_transverse(rows) == "6-8"


# ── Drawing-driven footing width corrects the cut length ───────────────────

def test_actual_footing_width_drives_transverse_length():
    # SM3273 "DS 9": 36" pipe, H=5'11", FTG W = 3'-3" (39") -> 2'-11" (35")
    rows = solve_d89a_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
    assert _bottom_transverse(rows) == "2-11"


def test_supplying_table_width_reproduces_reference():
    # Passing the true D89A footing width (64") must match the table fallback.
    rows = solve_d89a_headwall(L_ft=8, D_in=36, H_in=71, ftg_w_in=64)
    assert _bottom_transverse(rows) == "5-0"


def test_transverse_helper_cover():
    # width - 2" cover each end
    assert _transverse_bar_length(39) == 35
    assert _transverse_bar_length(64) == 60


# ── Solver class plumbs FTG W through from the dimensions dict ──────────────

def test_solver_class_reads_ftg_w_alias():
    s = D89AHeadwallSolver()
    rows = s.solve({"L_ft": 15, "D_in": 36, "H_in": 71, "FTG_W": 39})
    assert _bottom_transverse(rows) == "2-11"


# ── D89B solver (standard, grounded) ───────────────────────────────────────

from src.caltrans_d89b_headwall import solve_d89b_headwall
from src.parametric_plans import solve_by_code


def _row(rows, frag):
    for r in rows:
        if frag.lower() in r["description"].lower():
            return r
    raise AssertionError(f"no row matching {frag!r}")


def test_d89b_transverse_uses_actual_footing_width():
    # SM3273 DS 9: FTG W = 3'-3" (39") -> 2'-11"; DS 16c: 3'-0" (36") -> 2'-8"
    ds9 = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
    ds16 = solve_d89b_headwall(L_ft=12, D_in=30, H_in=62, ftg_w_in=36)
    assert _row(ds9, "trans footing")["dim_b"] == "2-11"
    assert _row(ds16, "trans footing")["dim_b"] == "2-8"


def test_d89b_top_of_wall_length_is_L_minus_4():
    rows = solve_d89b_headwall(L_ft=12, D_in=30, H_in=62, ftg_w_in=36)
    assert _row(rows, "top of wall")["dim_b"] == "11-8"   # 150-4 = 146 = 12-2? -> L_ft*12-4


def test_d89b_cbar_size_from_table():
    # H=71 -> c_s #5 ; H=44 -> c_s #4
    hi = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
    lo = solve_d89b_headwall(L_ft=10, D_in=18, H_in=44, ftg_w_in=30)
    assert _row(hi, "c-bars")["bar_size"] == "#5"
    assert _row(lo, "c-bars")["bar_size"] == "#4"


def test_d89b_uncertain_rows_are_flagged_for_review():
    rows = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
    assert _row(rows, "foundation longitudinal").get("review_reason")
    assert _row(rows, "wall horizontal").get("review_reason")


def test_d89b_does_not_emit_bundle_or_diag_bars():
    rows = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
    descs = " ".join(r["description"].lower() for r in rows)
    assert "bndl" not in descs and "diag" not in descs


def test_dispatcher_routes_d89b_to_its_own_solver():
    res = solve_by_code("CALTRANS_D89B", {"L_ft": 15, "D_in": 36, "H_in": 71, "ftg_w_in": 39})
    assert res is not None and res.plan_code == "CALTRANS_D89B"
    assert _row(res.bar_rows, "trans footing")["dim_b"] == "2-11"


# ── Exact length (l_in) wiring ─────────────────────────────────────────────

def test_d89b_l_in_gives_exact_counts():
    # 14'-9" = 177" → bottom-transverse & verts = 177//12+1 = 15 (not 16 from L_ft=15)
    exact = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39, l_in=177)
    assert _row(exact, "trans footing")["quantity"] == 15
    assert _row(exact, "vert wall")["quantity"] == 15
    assert _row(exact, "top of wall")["dim_b"] == "14-5"   # 177-4 = 173 = 14-5


def test_d89a_l_in_optional_and_backward_compatible():
    # Confirmed case with no l_in must be unchanged; l_in=96 reproduces it.
    base = solve_d89a_headwall(8, 36, 71)
    with_lin = solve_d89a_headwall(8, 36, 71, l_in=96)
    assert base[0]["quantity"] == with_lin[0]["quantity"] == 9
