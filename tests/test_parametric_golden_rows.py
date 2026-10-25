"""
Golden-row tests for the parametric chain:
    caltrans_params → dispatcher → solver → rebar_calculator → barlist rows

Why these exist (2026-06-10):
Three bugs shipped that each *looked* fixed while silently producing wrong
output — the worst being solver rows without `bar_type`, which the calculator
defaulted to "grid" and re-derived Dane-validated quantities as directional
spacing grids (21 wrong rows instead of 11 right ones on the D89A headwall).
A smoke test of the dispatcher alone missed it because the corruption happened
one layer later, in the calculator.

These tests lock the FULL deterministic chain. If any of them fail, do not
"fix" the test — the chain regressed. See AUDIT.md (P1/P3) and HANDOFF.md.

No API calls, no PDF rendering — pure deterministic, fast.
"""

from __future__ import annotations

import pytest

from src.caltrans_headwall import solve_d89a_headwall
from src.parametric_dispatcher import apply_parametric_solvers, _stamp_parametric
from src.rebar_calculator import generate_full_barlist


# ---------------------------------------------------------------------------
# Golden tables — Dane-validated D89A quantities (CalTrans 2025 standard plan).
# (quantity, bar_size, mark, location) per row, in solver output order.
# ---------------------------------------------------------------------------

GOLDEN_D89A_8FT_36IN_H71 = [
    (9,  "#5", "",    "footing bottom transverse"),
    (12, "#6", "",    "footing top invert"),
    (14, "#4", "",    "footing longitudinal"),
    (2,  "#6", "600", "pipe hoops"),
    (8,  "#4", "",    "pipe opening"),
    (12, "#4", "",    "wall vertical"),
    (12, "#5", "500", "wall vertical"),
    (22, "#4", "",    "wall horizontal"),
    (3,  "#5", "",    "top of wall"),
    (8,  "#4", "401", "wall spreaders"),
    (8,  "#4", "400", "standees"),
]

GOLDEN_D89A_10FT_48IN_H90 = [
    (11, "#5", "",    "footing bottom transverse"),
    (15, "#6", "",    "footing top invert"),
    (18, "#4", "",    "footing longitudinal"),
    (2,  "#6", "600", "pipe hoops"),
    (10, "#5", "",    "pipe opening"),
    (10, "#4", "",    "wall vertical"),
    (14, "#5", "500", "wall vertical"),
    (28, "#4", "",    "wall horizontal"),
    (3,  "#5", "",    "top of wall"),
    (10, "#4", "401", "wall spreaders"),
    (10, "#4", "400", "standees"),
]


def _sig(rows):
    return [
        (
            r["quantity"],
            r["bar_size"],
            ",".join(r.get("bar_marks") or []),
            r["location"],
        )
        for r in rows
    ]


def _headwall_structure(callouts=None):
    return {
        "structures": [
            {
                "structure_ref": "Headwall D89a Cal Trans Standard 2025",
                "structure_label": "Headwall D89a - 8ft long, 36in Pipe",
                "element_type": "headwall",
                "caltrans_params": {"plan_code": "D89A", "L_ft": 8, "D_in": 36, "H_in": 71},
                "dimensions": {"length": "8ft 0in", "width": "5ft 4in", "thickness": "10"},
                "rebar_callouts": callouts or [],
            }
        ]
    }


# ---------------------------------------------------------------------------
# 1. Solver goldens
# ---------------------------------------------------------------------------

def test_d89a_solver_golden_8ft_36in() -> None:
    rows = solve_d89a_headwall(L_ft=8, D_in=36, H_in=71)
    assert _sig(rows) == GOLDEN_D89A_8FT_36IN_H71


def test_d89a_solver_golden_10ft_48in() -> None:
    """Generalization case — different from the 8ft/36in prompt example."""
    rows = solve_d89a_headwall(L_ft=10, D_in=48, H_in=90)
    assert _sig(rows) == GOLDEN_D89A_10FT_48IN_H90


def test_d89a_solver_rows_declare_fixed_qty() -> None:
    """Regression: rows without bar_type get re-derived as spacing grids by
    the calculator (bar_type defaults to 'grid' in rebar_calculator)."""
    for r in solve_d89a_headwall(L_ft=8, D_in=36, H_in=71):
        assert r.get("bar_type") == "fixed_qty", f"missing fixed_qty on {r['location']}"


# ---------------------------------------------------------------------------
# 2. Dispatcher behavior
# ---------------------------------------------------------------------------

def test_dispatcher_replaces_on_caltrans_params() -> None:
    out = apply_parametric_solvers(_headwall_structure(), None)
    s = out["structures"][0]
    assert s.get("parametric_plan") == "CALTRANS_D89A"
    assert _sig(s["rebar_callouts"]) == GOLDEN_D89A_8FT_36IN_H71


def test_dispatcher_fires_despite_good_vision_coverage() -> None:
    """Regression: the Vision-coverage skip must NOT suppress the explicit
    caltrans_params path (the prompt asks Vision to also extract callouts
    for cross-checking, so good coverage is the normal case)."""
    marked_callouts = [
        {"bar_size": "#4", "quantity": 14, "location": "footing bottom transverse",
         "bar_type": "fixed_qty", "bar_marks": [str(400 + i)]}
        for i in range(6)  # ≥ VISION_COVERAGE_THRESHOLD well-marked callouts
    ]
    out = apply_parametric_solvers(_headwall_structure(marked_callouts), None)
    s = out["structures"][0]
    assert s.get("parametric_plan") == "CALTRANS_D89A"
    assert len(s["rebar_callouts"]) == 11


def test_stamp_parametric_defaults_bar_type_for_counted_rows() -> None:
    """Boundary safety net for ALL solvers (incl. future ones)."""
    stamped = _stamp_parametric({"quantity": 7, "bar_size": "#4"}, "X", "parametric_replace")
    assert stamped["bar_type"] == "fixed_qty"
    # A row with no usable quantity must NOT be forced to fixed_qty.
    stamped_null = _stamp_parametric({"quantity": None, "bar_size": "#4"}, "X", "parametric_replace")
    assert stamped_null.get("bar_type") != "fixed_qty"


# ---------------------------------------------------------------------------
# 3. Full chain through the calculator — the layer the smoke test missed
# ---------------------------------------------------------------------------

def test_calculator_preserves_solver_quantities_end_to_end() -> None:
    out = apply_parametric_solvers(_headwall_structure(), None)
    flat = [bar for s in generate_full_barlist(out) for bar in s["bars"]]

    assert len(flat) == 11, (
        f"expected 11 barlist rows, got {len(flat)} — if >11, the calculator "
        "is grid-expanding parametric rows again (bar_type regression)"
    )
    got = {(b["location"], b["quantity"]) for b in flat}
    expected = {(loc, qty) for qty, _size, _mark, loc in GOLDEN_D89A_8FT_36IN_H71}
    assert got == expected

    # Every row must still be fixed_qty after calculation.
    assert all(b.get("bar_type") == "fixed_qty" for b in flat)

    # Marks must survive: 400/401/500/600 present, exactly once each.
    marks = sorted(b["bar_mark"] for b in flat if b.get("bar_mark") not in (None, "", "auto"))
    assert marks == ["400", "401", "500", "600"]


# ---------------------------------------------------------------------------
# 4. Sibling solvers declare fixed_qty (same latent bug class)
# ---------------------------------------------------------------------------

def test_g2_inlet_rows_declare_fixed_qty() -> None:
    from src.caltrans_g2_inlet import solve_g2_inlet

    rows = solve_g2_inlet(Y_ft=3, Y_in=6, X_ft=4, X_in=2, VH_ft=5, VH_in=0, variant="standard")
    assert rows, "G2 solver returned no rows for its own self-test case"
    for r in rows:
        assert r.get("bar_type") == "fixed_qty", f"missing fixed_qty on {r.get('location')}"


def test_cage_rows_declare_fixed_qty() -> None:
    from src.caltrans_cage import solve_cage

    # Classic Circular Cage engine (src/cage_engine.py): the ring bar size is a
    # required drawing fact — the old solver's hard-coded #4 is gone.
    rows = solve_cage(cage_depth_ft=12, hole_diameter_ft=3.0, vert_count=21,
                      vert_bar_size="#5", ring_bar_size="#4", ring_spacing_in=3)
    assert rows, "cage solver returned no rows for its own self-test case"
    for r in rows:
        assert r.get("bar_type") == "fixed_qty", f"missing fixed_qty on {r.get('location')}"


# ---------------------------------------------------------------------------
# 5. RebarGenerator-backed solvers (vendored vistadetail.engine via
#    src/vista_engine_adapter.py) — added 2026-06-10
# ---------------------------------------------------------------------------

VISTA_PLAN_CODES = [
    "VISTA_COLLAR", "VISTA_EQUIPMENT_PAD", "VISTA_SLAB_ON_GRADE",
    "VISTA_FLAT_SLAB", "VISTA_SEATWALL", "VISTA_CONCRETE_HEADER",
    "VISTA_PIPE_ENCASEMENT", "VISTA_WINGWALL",
]


def test_vista_engine_solvers_registered() -> None:
    from src.parametric_plans import list_solvers, _ensure_solvers_loaded

    _ensure_solvers_loaded()
    codes = {s.plan_code for s in list_solvers()}
    for code in VISTA_PLAN_CODES:
        assert code in codes, f"{code} not registered"


def test_collar_golden_through_full_chain() -> None:
    """Piru Canyon-style collar 9'-2" × 4'-8": engine formula gives
    6 #4 @ 8-8 long-way and 12 #4 @ 4-2 short-way (#4@9oc, 3in cover)."""
    extracted = {"structures": [{
        "structure_ref": "Concrete Collar", "structure_label": "Piru Canyon Rd concrete collar",
        "element_type": "collar",
        "caltrans_params": {"plan_code": "COLLAR", "length_ft": 9.167, "width_ft": 4.667},
        "dimensions": {}, "rebar_callouts": [],
    }]}
    out = apply_parametric_solvers(extracted, None)
    assert out["structures"][0].get("parametric_plan") == "VISTA_COLLAR"
    flat = [b for s in generate_full_barlist(out) for b in s["bars"]]
    got = {(b["quantity"], b["bar_size"], b["cut_length_final"]) for b in flat}
    assert got == {(6, "#4", "8-8"), (12, "#4", "4-2")}
    assert all(b["bar_type"] == "fixed_qty" for b in flat)


def test_vista_solver_refuses_to_fabricate_geometry() -> None:
    """A template UI default must never substitute for an unread dimension.
    Collar with only length provided → solver must NOT fire."""
    extracted = {"structures": [{
        "structure_ref": "X", "structure_label": "concrete collar detail",
        "element_type": "collar",
        "dimensions": {"length_ft": 9.167}, "rebar_callouts": [],
    }]}
    out = apply_parametric_solvers(extracted, None)
    assert "parametric_plan" not in out["structures"][0]


def test_vista_solver_allows_flag_defaults() -> None:
    """Inert defaults (hooks/edge bars/standees off, company cover) may default;
    geometry and the drawn reinforcement may not. Since 2026-10-23 the pad plan
    runs the Classic slab engine, so geometry alone no longer yields #4 @ 12"."""
    from src.parametric_plans import solve_by_code

    assert solve_by_code("VISTA_EQUIPMENT_PAD",
                         {"length_ft": 8.5, "width_ft": 4.083, "thickness_in": 6}) is None
    r = solve_by_code("VISTA_EQUIPMENT_PAD", {"length_ft": 8.5, "width_ft": 4.083, "thickness_in": 6,
                                              "bar_size": "#4", "spacing_in": 12.0})
    assert r is not None and r.bar_rows
    assert all(row["bar_type"] == "fixed_qty" and row["quantity"] for row in r.bar_rows)


def test_dispatcher_backfills_dimensions_from_caltrans_params() -> None:
    """With an empty Vision dimensions dict, the parametric path must still
    produce rows (calculator drops fixed_qty rows for dimension-less
    structures). Known limitation: D89A standees need a structure dim that
    caltrans_params cannot synthesize — 10 of 11 rows is the floor here;
    with real Vision dims the golden 11-row test above applies."""
    extracted = {"structures": [{
        "structure_ref": "HW", "structure_label": "Headwall D89a", "element_type": "headwall",
        "caltrans_params": {"plan_code": "D89A", "L_ft": 8, "D_in": 36, "H_in": 71},
        "dimensions": {}, "rebar_callouts": [],
    }]}
    out = apply_parametric_solvers(extracted, None)
    flat = [b for s in generate_full_barlist(out) for b in s["bars"]]
    assert len(flat) >= 10, f"empty-dims fallback produced only {len(flat)} rows"
