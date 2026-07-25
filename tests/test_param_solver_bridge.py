"""
Tests for the schema-extraction → solver bridge.

Covers the three joints added for the takeoff architecture:
  1. param_solver_bridge: params instance → flat solver dims (unit handling,
     unparseable/omitted values, unmapped plans).
  2. parametric_plans.best_label_match: label-only plan hinting.
  3. parametric_dispatcher fallback: label matches + no dims → dedicated
     param extraction is invoked, solver fires, and validation problems keep
     rows review-flagged. No LLM anywhere — the extractor is a stub.
"""
from __future__ import annotations

import pytest

from src.param_solver_bridge import archetype_for_plan, params_to_solver_dims
from src.parametric_plans import best_label_match
from src.parametric_dispatcher import apply_parametric_solvers


# ── 1. bridge conversion ─────────────────────────────────────────────────────

def test_rect_vault_params_convert_with_units():
    dims = params_to_solver_dims("VISTA_RECT_VAULT", {
        "outside_length": "8'-6\"",
        "outside_width": "6'-0\"",
        "overall_height": "7'-0\"",
        "wall_thickness": "8\"",
    })
    assert dims == {"L_ft": 8.5, "W_ft": 6.0, "H_ft": 7.0, "T_in": 8.0}


def test_unparseable_and_nonpositive_params_are_omitted_not_guessed():
    dims = params_to_solver_dims("VISTA_EQUIPMENT_PAD", {
        "pad_length": "SEE PLAN",     # unparseable → omitted
        "pad_width": "0'-0\"",        # non-positive → omitted
        "pad_thickness": "6\"",
    })
    assert dims == {"T_in": 6.0}


def test_nested_verbatim_form_accepted():
    dims = params_to_solver_dims("VISTA_EQUIPMENT_PAD", {
        "pad_length": {"verbatim": "10'-0\""},
        "pad_width": {"value": "4'-0\""},
        "pad_thickness": "8\"",
    })
    assert dims["L_ft"] == 10.0 and dims["W_ft"] == 4.0


def test_unmapped_plan_returns_empty():
    assert params_to_solver_dims("CALTRANS_D89A", {"anything": "8'"}) == {}
    assert archetype_for_plan("CALTRANS_D89A") is None
    assert archetype_for_plan("VISTA_RECT_VAULT") == "rect_vault"


# ── 2. label-only matching ───────────────────────────────────────────────────

def test_best_label_match_finds_vault_from_label_alone():
    hit = best_label_match("STORMWATER UTILITY VAULT DETAIL")
    assert hit is not None
    assert hit[0] == "VISTA_RECT_VAULT"
    # 0.4 is the "right type, dims missing" tier — exactly what the hint detects.
    assert hit[1] >= 0.35


def test_best_label_match_none_for_unknown_label():
    assert best_label_match("MISC STEEL LADDER DETAIL") is None


# ── 3. dispatcher fallback ───────────────────────────────────────────────────

def _vault_structure(**over):
    s = {
        "structure_label": "Utility Vault",
        "dimensions": None,          # the general pass captured nothing
        "rebar_callouts": [],
    }
    s.update(over)
    return s


def test_dispatcher_calls_param_extractor_when_label_matches_and_no_dims():
    calls = []

    def fake_extractor(struct, archetype):
        calls.append(archetype)
        return {
            "archetype": archetype,
            "params": {
                "outside_length": "8'-6\"",
                "outside_width": "6'-0\"",
                "overall_height": "7'-0\"",
                "wall_thickness": "8\"",
                "floor_thickness": "12\"",
                "wall_vertical": [{"bar_size": "#8", "spacing": "10\""}],
                "wall_horizontal": [{"bar_size": "#6", "spacing": "12\""}],
                "floor_mat": [{"bar_size": "#8", "spacing": "10\""}],
            },
            "problems": [],
            "conflicts": [],
            "needs_review": False,
        }

    out = apply_parametric_solvers(
        {"structures": [_vault_structure()]},
        param_extractor=fake_extractor,
    )
    assert calls == ["rect_vault"]
    s = out["structures"][0]
    assert s.get("param_extraction", {}).get("plan_hint") == "VISTA_RECT_VAULT"
    rows = s.get("rebar_callouts") or []
    assert rows, "solver should have produced rows from schema-extracted dims"
    assert all(r.get("parametric_plan") == "VISTA_RECT_VAULT" for r in rows)


def test_dispatcher_flags_rows_when_extraction_had_problems():
    def fake_extractor(struct, archetype):
        return {
            "archetype": archetype,
            "params": {
                "outside_length": "8'-6\"",
                "outside_width": "6'-0\"",
                "overall_height": "7'-0\"",
                "wall_thickness": "8\"",
                "floor_thickness": "12\"",
                "wall_vertical": [{"bar_size": "#8", "spacing": "10\""}],
                "wall_horizontal": [{"bar_size": "#6", "spacing": "12\""}],
                "floor_mat": [{"bar_size": "#8", "spacing": "10\""}],
            },
            "problems": ["outside_length: section disagrees with plan"],
            "conflicts": ["plan vs section length"],
            "needs_review": True,
        }

    out = apply_parametric_solvers(
        {"structures": [_vault_structure()]},
        param_extractor=fake_extractor,
    )
    rows = out["structures"][0].get("rebar_callouts") or []
    assert rows
    assert all(r.get("needs_review") is True for r in rows)
    assert all("schema param extraction" in str(r.get("review_reason", "")) for r in rows)


def test_dispatcher_skips_extractor_when_dims_already_present():
    def exploding_extractor(struct, archetype):  # pragma: no cover
        raise AssertionError("must not be called when dims are parseable")

    out = apply_parametric_solvers(
        {"structures": [_vault_structure(dimensions={"length": "8'-6\"", "width": "6'-0\"", "height": "7'-0\""})]},
        param_extractor=exploding_extractor,
    )
    # Either the solver fired from Vision dims or it passed through — but the
    # dedicated extraction call must never have happened.
    assert "param_extraction" not in out["structures"][0]


def test_dispatcher_skips_extractor_for_unmatched_label():
    calls = []

    def fake_extractor(struct, archetype):
        calls.append(archetype)
        return None

    apply_parametric_solvers(
        {"structures": [_vault_structure(structure_label="Misc steel ladder")]},
        param_extractor=fake_extractor,
    )
    assert calls == []


def test_dispatcher_without_extractor_behaves_as_before():
    out = apply_parametric_solvers({"structures": [_vault_structure()]})
    s = out["structures"][0]
    assert s.get("rebar_callouts") == []
    assert "param_extraction" not in s
