"""
CalTrans D89B Headwall Parametric Solver
========================================
Standard CalTrans D89B headwall (Cases II & III — lighter loading, narrower
footing than D89A).  Sibling to ``caltrans_headwall.py`` (D89A).

GROUNDING
---------
Formulas are ported from the Vista-gold-confirmed headwall rules
(RebarGenerator ``vistadetail/engine/rules/headwall_rules.py``) and adapted to
the VistaProgram barlist-row dict schema.  The D89B dimension/size table
(``_D89B_ROWS``) is copied verbatim from that confirmed source.

Two grounding rules drive this solver:
  1. Footing geometry comes from the drawing's ACTUAL ``FTG W`` when supplied
     (``ftg_w_in``).  The standard-plan table ``W`` is only a fallback — real
     submittals (e.g. SM3273) use footings narrower than the table.  Transverse
     footing/D-bar/pipe-opening lengths are ``W - 4"`` (2" cover each end),
     confirmed on SM3273 DS 9 (W=3'-3"→2'-11") and DS 16c (W=3'-0"→2'-8").
  2. Vertical-wall and C-bar counts use ``L//12 + 1`` — grounded in the
     drawings' own "#4 @ 12 oc" callouts and matching DS 9/DS 16c to ±1.

DELIBERATELY NOT MODELED (flagged, never invented)
--------------------------------------------------
  * The supplemental bundle family seen on Atlas submittals — ``ADDL VERTS
    BNDL BF/FF``, ``ADDL HORIZ BNDL T&B``, corner ``DIAGS`` — follows no
    formula confirmable from available barlists.  Omitted, not guessed.
  * D89B longitudinal-footing and wall-horizontal counts are NOT closed-form
    across observed submittals; those rows carry a ``review_reason`` so an
    estimator verifies them rather than trusting a hallucinated count.

USAGE
-----
    from src.caltrans_d89b_headwall import solve_d89b_headwall
    rows = solve_d89b_headwall(L_ft=15, D_in=36, H_in=71, ftg_w_in=39)
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from src.parametric_plans import StandardPlanSolver, to_ft_in


# ---------------------------------------------------------------------------
# D89B dimensional + bar-size table (verbatim from confirmed headwall_rules.py)
# H=design wall height (in); T=wall thickness; W=B+C footing width; C=toe;
# B=heel; F=footing depth; c_s/c_p=C-bar size/spacing; d_s/d_p=D-bar size/spacing
# ---------------------------------------------------------------------------
_D89B_ROWS: List[Dict[str, Any]] = [
    {"H": 32, "T": 10, "W": 27, "C": 6,  "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 2'-8"
    {"H": 35, "T": 10, "W": 27, "C": 6,  "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 2'-11"
    {"H": 38, "T": 10, "W": 27, "C": 6,  "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 3'-2"
    {"H": 41, "T": 10, "W": 30, "C": 6,  "B": 24, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 3'-5"
    {"H": 44, "T": 10, "W": 30, "C": 6,  "B": 24, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 3'-8"
    {"H": 47, "T": 10, "W": 30, "C": 6,  "B": 24, "F": 14, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 3'-11"
    {"H": 50, "T": 10, "W": 36, "C": 9,  "B": 27, "F": 14, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 4'-2"
    {"H": 56, "T": 10, "W": 36, "C": 9,  "B": 27, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p": 9},   # 4'-8"
    {"H": 59, "T": 10, "W": 39, "C": 9,  "B": 30, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p": 9},   # 4'-11"
    {"H": 62, "T": 10, "W": 45, "C": 12, "B": 33, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p": 9},   # 5'-2"
    {"H": 65, "T": 10, "W": 48, "C": 12, "B": 36, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p": 9},   # 5'-5"
    {"H": 68, "T": 10, "W": 50, "C": 12, "B": 38, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#6", "d_p": 12},  # 5'-8"
    {"H": 71, "T": 12, "W": 50, "C": 12, "B": 38, "F": 14, "c_s": "#5", "c_p": 9,  "d_s": "#6", "d_p": 9},   # 5'-11"
    {"H": 74, "T": 12, "W": 54, "C": 12, "B": 42, "F": 14, "c_s": "#5", "c_p": 9,  "d_s": "#6", "d_p": 9},   # 6'-2"
    {"H": 77, "T": 12, "W": 57, "C": 15, "B": 42, "F": 14, "c_s": "#5", "c_p": 9,  "d_s": "#6", "d_p": 9},   # 6'-5"
]

_D89B_MAX_H = _D89B_ROWS[-1]["H"]

# Pipe-opening bar size (grows with diameter) — from confirmed headwall_rules.py
_PIPE_OPEN_SIZE: Dict[tuple, str] = {
    (12, 47): "#4", (15, 50): "#4", (18, 53): "#4", (21, 56): "#4",
    (24, 59): "#4", (27, 62): "#4", (30, 65): "#4", (33, 68): "#4",
    (36, 71): "#4", (39, 74): "#4", (42, 77): "#5", (45, 80): "#5", (48, 83): "#5",
}


def _inches(ft_in: str) -> float:
    """'2-11' -> 35.0 (the solver's own to_ft_in strings)."""
    ft, _, inch = str(ft_in).partition("-")
    return int(ft) * 12 + float(inch or 0)


def _d89b_row(h_in: float) -> Dict[str, Any]:
    """Return the first D89B row whose H >= h_in (clamp to last)."""
    for row in _D89B_ROWS:
        if row["H"] >= h_in:
            return row
    return _D89B_ROWS[-1]


def _pipe_open_size(D_in: int, H_in: int) -> str:
    key = (D_in, H_in)
    if key in _PIPE_OPEN_SIZE:
        return _PIPE_OPEN_SIZE[key]
    best = min(_PIPE_OPEN_SIZE, key=lambda k: (k[0] - D_in) ** 2 + (k[1] - H_in) ** 2)
    return _PIPE_OPEN_SIZE[best]


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------

def solve_d89b_headwall(
    L_ft: int,
    D_in: int,
    H_in: int,
    ftg_w_in: Optional[float] = None,
    ftg_thk_in: Optional[float] = None,
    pipe_qty: int = 1,
    l_in: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Return the core barlist for a standard CalTrans D89B headwall.

    Args:
        L_ft:       Headwall length (ft).
        D_in:       Pipe inside diameter (in).  Ignored when pipe_qty == 0.
        H_in:       Design wall height (in) — keys the D89B table.
        ftg_w_in:   Actual footing width (in) from the drawing.  Strongly
                    preferred over the table; drives transverse bar lengths.
        ftg_thk_in: Actual footing thickness/depth (in); falls back to table F.
        pipe_qty:   Number of pipe openings (>=1 → pipe case; 0 → no pipe bars).

    Rows whose D89B count is not formula-confirmed carry ``review_reason``.
    The supplemental bundle/DIAG family is intentionally omitted.
    """
    L_in = int(l_in) if l_in is not None else L_ft * 12
    L_ft_eff = max(1, int(round(L_in / 12)))   # per-foot counts track true length
    row = _d89b_row(H_in)
    T = int(row["T"])
    F = int(round(ftg_thk_in)) if ftg_thk_in is not None else int(row["F"])
    W_eff = float(ftg_w_in) if ftg_w_in is not None else float(row["W"])
    c_s = row["c_s"]
    d_s = row["d_s"]
    d_p = int(row["d_p"])

    has_pipe = pipe_qty >= 1
    trans_len = int(round(W_eff - 4))          # 2" cover each end — confirmed
    vert_count = L_in // 12 + 1                 # @12 oc along L — confirmed ±1
    cbar_body = math.ceil((H_in + 9) / 2) * 2   # = ceil((H1-3)/2)*2, H1=H+12
    cbar_B = T + 3                              # inner leg (confirmed)
    cbar_C = 15                                 # outer/footing leg = 1'-3" (confirmed)

    def row_dict(
        qty: int, size: str, location: str, description: str,
        *, mark: str = "", dim_b: Optional[str] = None, dim_a: Optional[str] = None,
        shape_type: Optional[str] = None, hoop_od_in: Optional[float] = None,
        lap_length_in: Optional[float] = None, confidence: float = 1.0,
        review_reason: Optional[str] = None,
        engine_geometry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        r: Dict[str, Any] = {
            "quantity": qty,
            "bar_size": size,
            "bar_marks": [mark] if mark else [],
            "location": location,
            "description": description,
            "source": "caltrans_d89b",
            # bar_type MUST be "fixed_qty": solver-counted rows. Without it,
            # rebar_calculator defaults to "grid" and re-derives quantities
            # as spacing grids (AUDIT P1 — the 21-wrong-rows incident).
            "bar_type": "fixed_qty",
            "confidence": confidence,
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
        if review_reason is not None:
            r["review_reason"] = review_reason
        # The shape this row is (rebar_calculator ENGINE_GEOMETRY_KEY): every
        # leg the solver computes, carried to the barlist without re-inference.
        r["engine_geometry"] = engine_geometry if engine_geometry is not None else (
            {"shape": "straight", "length_in": float(_inches(dim_b)), "legs_in": {"B": float(_inches(dim_b))}}
            if dim_b is not None and shape_type is None else None)
        if r["engine_geometry"] is None:
            del r["engine_geometry"]
        return r

    rows: List[Dict[str, Any]] = []

    # 1. Transverse footing bars (bottom mat) — #4 @12oc, len = W-4   [confirmed]
    rows.append(row_dict(
        L_in // 12 + 1, "#4", "footing bottom transverse",
        "Trans footing @12oc", dim_b=to_ft_in(trans_len)))

    # 2. Top-invert D-bars — size/spacing from table, len = W-4        [confirmed]
    rows.append(row_dict(
        L_in // d_p, d_s, "footing top invert",
        f"D-bars @{d_p}oc", dim_b=to_ft_in(trans_len), confidence=0.9))

    # 3. Longitudinal footing bars — count not closed-form on D89B     [REVIEW]
    rows.append(row_dict(
        (H_in + 12) // 6 + 1, "#4", "footing longitudinal",
        "Foundation longitudinal", dim_b=to_ft_in(L_in - 6),
        confidence=0.55,
        review_reason="D89B footing-longitudinal count is the standard "
                      "(H+12)//6+1; observed Atlas submittals differ — verify."))

    if has_pipe:
        # 4. Pipe hoops mk600 — 2 per pipe                              [confirmed]
        rows.append(row_dict(
            2 * pipe_qty, "#6", "pipe hoops", "Pipe hoops mk600",
            shape_type="circular_hoop", hoop_od_in=float(D_in + 6),
            lap_length_in=36.0,
            # O = hoop outside diameter (D + 6"), K = lap (headwall_rules PH).
            engine_geometry={"shape": "ring", "hoop_od_in": float(D_in + 6), "lap_in": 36.0,
                             "legs_in": {"O": float(D_in + 6), "K": 36.0}}))
        # 5. Pipe-opening bars — size from table, qty = L_ft, len = W-4 [confirmed]
        rows.append(row_dict(
            L_ft_eff, _pipe_open_size(D_in, H_in), "pipe opening",
            "Pipe opening bars", dim_b=to_ft_in(trans_len), confidence=0.8))

    # 6. Vertical wall bars (front face) — #4 @12oc                    [grounded]
    rows.append(row_dict(
        vert_count, "#4", "wall vertical", "Vert wall @12oc",
        dim_b=to_ft_in(math.ceil((H_in + 18) / 6) * 6), confidence=0.85))

    # 7. C-bars (back-face verts) — size from table, asymmetric hairpin [grounded]
    rows.append(row_dict(
        vert_count, c_s, "wall vertical",
        f"C-bars @12oc (B={to_ft_in(cbar_B)} C={to_ft_in(cbar_C)})",
        shape_type="c_bar", dim_a=to_ft_in(cbar_body), dim_b=to_ft_in(cbar_B),
        confidence=0.85,
        # Type 11 C-bar (headwall_rules CB): D = body, B = inner leg, C = outer
        # leg, R = 9". Its cut length is that rule's: D + B + C less the
        # two-bend chart deduction for the bar size.
        engine_geometry={"shape": "c_bar", "bend_chart": "11", "bend_radius_in": 9.0, "body_leg": "D",
                         "legs_in": {"D": float(cbar_body), "B": float(cbar_B), "C": float(cbar_C)},
                         "cut_rule": {"sum_legs": ["D", "B", "C"], "deduction_chart": "2",
                                      "source": "headwall_rules.rule_hw_c_bars"}}))

    # 8. Longitudinal wall bars (each-face horizontal) — count REVIEW
    rows.append(row_dict(
        (H_in // 6) + 1, "#4", "wall horizontal", "Wall horizontal EF",
        dim_b=to_ft_in(L_in - 4), confidence=0.5,
        review_reason="D89B wall-horizontal (EF) count is not formula-confirmed; "
                      "verify against the drawing's spacing."))

    # 9. Top-of-wall bars — 3 #5, len = L-4                            [confirmed]
    rows.append(row_dict(
        3, "#5", "top of wall", "Top of wall", dim_b=to_ft_in(L_in - 4)))

    # 10. Wall spreaders mk401 — #4, A=G=6", B=T-5"                    [confirmed]
    rows.append(row_dict(
        L_ft_eff, "#4", "wall spreaders", "Wall spreaders mk401",
        shape_type="rectangular_hoop", dim_a="0-6", dim_b=to_ft_in(T - 5),
        confidence=0.8,
        # Type 2 U: A = G = 6", B = T - 5" (headwall_rules WS).
        engine_geometry={"shape": "u_bar", "bend_chart": "2",
                         "legs_in": {"A": 6.0, "B": float(T - 5), "G": 6.0}}))

    # 11. Mat standees mk400 — only when footing deep enough for a bar  [confirmed]
    standee_C = F - 7.5
    if standee_C >= 5.0:
        rows.append(row_dict(
            L_ft_eff, "#4", "standees", "Mat standees mk400",
            shape_type="s_standee", dim_a="0-5", dim_b=to_ft_in(standee_C),
            confidence=0.7,
            # S standee (Type 27): the solver computes the 5" base span D and the
            # inner legs C = E; it does not compute the outer legs, so no cut
            # length is given.
            engine_geometry={"shape": "standee", "bend_chart": "27", "body_leg": "D",
                             "legs_in": {"D": 5.0, "C": float(standee_C)},
                             "unmodelled": ["outer_legs", "cut_length"]}))

    return rows


# ---------------------------------------------------------------------------
# StandardPlanSolver implementation
# ---------------------------------------------------------------------------

class D89BHeadwallSolver(StandardPlanSolver):
    """CalTrans Standard Plan D89B — RC headwall, Cases II & III."""

    plan_code = "CALTRANS_D89B"
    plan_description = "CalTrans Std Plan D89B — RC Headwall (Cases II & III)"

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        from src.parametric_plans import label_contains_any
        label_lower = structure_label.lower()
        has_d89b = "d89b" in label_lower
        has_headwall = label_contains_any(structure_label, ["headwall", "head wall"])
        has_dims = (
            ("L_ft" in dimensions or "L_in" in dimensions)
            and "D_in" in dimensions and "H_in" in dimensions
        )
        if has_d89b and has_dims:
            return 0.95
        if has_d89b:
            return 0.40
        if has_headwall and has_dims:
            return 0.50   # weaker than D89A's headwall match; prefer explicit label
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        L_ft = int(dimensions.get("L_ft") or dimensions["L_in"] // 12)
        D_in = int(dimensions.get("D_in") or 0)
        H_in = int(dimensions["H_in"])
        raw_w = (dimensions.get("ftg_w_in") or dimensions.get("FTG_W")
                 or dimensions.get("footing_width_in"))
        raw_t = (dimensions.get("ftg_thk_in") or dimensions.get("FTG_THK")
                 or dimensions.get("footing_thickness_in"))
        pipe_qty = int(dimensions.get("pipe_qty") or (1 if D_in else 0))
        raw_l_in = dimensions.get("l_in") or dimensions.get("L_in")
        l_in = int(round(float(raw_l_in))) if raw_l_in is not None else None
        return solve_d89b_headwall(
            L_ft=L_ft, D_in=D_in, H_in=H_in,
            ftg_w_in=float(raw_w) if raw_w is not None else None,
            ftg_thk_in=float(raw_t) if raw_t is not None else None,
            pipe_qty=pipe_qty, l_in=l_in,
        )


def _register() -> None:
    try:
        from src.parametric_plans import register_solver
        register_solver(D89BHeadwallSolver())
    except ImportError:
        pass


_register()


if __name__ == "__main__":
    for L, D, H, w, label in [
        (15, 36, 71, 39, "DS 9  — 36in / H=5'11\" / FTG W=3'-3\""),
        (12, 30, 62, 36, "DS 16c — 30in / H=5'2\" / FTG W=3'-0\""),
    ]:
        print(f"\n{'='*60}\n  {label}\n{'='*60}")
        for r in solve_d89b_headwall(L, D, H, ftg_w_in=w):
            flag = "  ⚠REVIEW" if r.get("review_reason") else ""
            print(f"  {r['quantity']:>3} {r['bar_size']:<3} {r['description']:<34} "
                  f"B={r.get('dim_b','-'):>5}{flag}")
