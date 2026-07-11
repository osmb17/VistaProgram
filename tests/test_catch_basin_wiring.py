"""
Wiring tests for the DRAFT catch-basin path in VistaProgram.

The template itself is tested upstream (vistadetail/tests/test_catch_basin_draft.py,
vendored from RebarGenerator). These lock the VistaProgram plumbing around it:

  - dispatcher: caltrans_params plan_code CATCH_BASIN/RECT_VAULT/VAULT routes
    to VISTA_RECT_VAULT and produces the engine's counted, review-flagged rows
  - adapter: convention placeholders (default_ok) fall back to template
    defaults; missing real geometry still refuses to solve
  - archetype_eval: the Yara case is registered and scoreable (it MEASURES the
    A1-A11 convention gap — no F1 value is asserted)

No API calls — pure deterministic, fast.
"""

from __future__ import annotations


def _yara_caltrans_params(**over):
    p = {
        "plan_code": "CATCH_BASIN",
        "outside_length_ft": 13.167,
        "outside_width_ft": 7.0,
        "overall_height_ft": 4.75,
        "wall_thickness_in": 18.0,
        "floor_thickness_in": 12.0,
        "floor_bar_size": "#8",
        "floor_spacing_in": 10.0,
        "wall_vert_size": "#8",
        "wall_vert_spacing_in": 10.0,
        "wall_horiz_size": "#6",
        "wall_horiz_spacing_in": 12.0,
    }
    p.update(over)
    return p


def _dispatch(params):
    from src.parametric_dispatcher import apply_parametric_solvers

    extracted = {"structures": [{
        "structure_ref": "CB", "structure_label": "STORMWATER CATCH BASIN VAULT",
        "element_type": "catch_basin",
        "caltrans_params": params,
        "dimensions": {}, "rebar_callouts": [],
    }]}
    return apply_parametric_solvers(extracted, None)["structures"][0]


def test_dispatcher_routes_catch_basin_to_rect_vault_solver():
    s = _dispatch(_yara_caltrans_params())
    assert s.get("parametric_plan") == "VISTA_RECT_VAULT"
    callouts = s.get("rebar_callouts") or []
    assert len(callouts) == 5  # 2 mats + verts + 2 horiz runs
    assert all(c.get("bar_type") == "fixed_qty" for c in callouts)
    # every draft row surfaces its review flag through the callout notes
    assert all("DRAFT" in (c.get("notes") or "") for c in callouts)


def test_plan_code_aliases_all_route():
    for code in ("CATCH_BASIN", "RECT_VAULT", "VAULT", "VISTA_RECT_VAULT"):
        s = _dispatch(_yara_caltrans_params(plan_code=code))
        assert s.get("parametric_plan") == "VISTA_RECT_VAULT", code


def test_convention_placeholders_default_but_geometry_is_required():
    # Convention placeholders (mat_hook_return_in etc.) were NOT provided above
    # and defaulted (default_ok). Real geometry must still be required:
    s = _dispatch({k: v for k, v in _yara_caltrans_params().items()
                   if k != "outside_width_ft"})
    assert s.get("parametric_plan") is None, "missing geometry must refuse to solve"


def test_yara_eval_case_registered_and_scoreable():
    from src.archetype_eval import DEFAULT_CASES, evaluate_archetype_case

    case = next(c for c in DEFAULT_CASES if c.label.startswith("catch_basin__yara"))
    res = evaluate_archetype_case(case)
    assert res["status"] == "ok"
    assert res["gen_rows"] == 5
    # gold = Dane's 9-row transcription; the case exists to MEASURE the
    # convention gap, so we assert scoreability, never a target F1.
    assert res["gold_qty_size_items"] == 9
    assert isinstance(res["qty_size_f1"], float)
