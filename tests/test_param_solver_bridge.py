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
from src.parametric_plans import best_label_match, solve_by_code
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
    # since 2026-10-23 the pad plan also carries the slab bridge's provenance /
    # review keys ("_..."); the solver-facing values are unchanged
    assert {k: v for k, v in dims.items() if not k.startswith("_")} == {"T_in": 6.0}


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
    assert all("schema param extraction" in str(r.get("needs_review_reason", "")) for r in rows)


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


# ── 4. drilled-shaft cage (nested reads + stated count) ──────────────────────

def _cage_params(**over):
    p = {
        "structure_label": "DRILLED PIER CAGE",
        "cage_depth": "5ft",
        "hole_diameter": "3ft",
        "vertical_bars": [{"bar_size": "#5", "verbatim": "8 #5 VERT EQ SP",
                           "evidence_view": "SECTION A"}],
        "rings": [{"bar_size": "#4", "spacing": '16" O.C.',
                   "verbatim": '#4 RINGS @ 16" O.C.', "evidence_view": "SECTION A"}],
    }
    p.update(over)
    return p


def test_cage_bridge_reads_nested_count_size_and_spacing():
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", _cage_params())
    prov = dims.pop("_provenance")
    evidence = dims.pop("_evidence")
    assert dims == {
        "cage_depth_ft": 5.0,
        "hole_diameter_ft": 3.0,
        "vert_bar_size": "#5",
        "vert_count": 8,
        # The ring note is read by the Classic engine's own callout reader
        # into its ring_schedule (it replaces the single structured spacing).
        "ring_schedule": "bal@16",
        "ring_bar_size": "#4",          # now passed on: the Classic engine takes it
    }
    assert evidence == {"ring_schedule": '#4 RINGS @ 16" O.C.'}
    assert all(prov[k] == "OBSERVED" for k in dims)
    assert archetype_for_plan("CAGE_DRILLED_PIER") == "drilled_shaft_cage"


def test_cage_bridge_reads_spiral_turns_cover_with_provenance():
    p = _cage_params(rings=[{"bar_size": "#4", "spacing": '3"', "verbatim": 'SPIRAL #4 @ 3" SPACING'}],
                     cover_notes=['3" CLR'], notes=["continuous spiral, 1 1/2 turns top and bottom"])
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert dims["transverse_type"] == "Spiral" and dims["spiral_end_turns"] == 1.5
    assert dims["cover_in"] == 3.0
    assert dims["_provenance"]["transverse_type"] == "OBSERVED"
    assert dims["_provenance"]["cover_in"] == "INFERRED"


def test_cage_bridge_hooked_rings_are_t13_and_plain_rings_stay_unstated():
    hooked = _cage_params(rings=[{"bar_size": "#4", "spacing": '6"', "verbatim": '#4 HOOKED HOOPS @ 6"'}])
    assert params_to_solver_dims("CAGE_DRILLED_PIER", hooked)["transverse_type"] == "T13 Rings"
    # Plain rings: end type not stated → left to the contract (COMPANY_STANDARD T3, flagged).
    assert "transverse_type" not in params_to_solver_dims("CAGE_DRILLED_PIER", _cage_params())


@pytest.mark.parametrize("verbatim,expected", [
    ("8 #5 VERT EQ SP", 8),
    ("(12) #8 VERTICALS", 12),
    ("6-#6 LONGITUDINAL", 6),
    ("10 - #7 VERT BARS", 10),
])
def test_cage_count_parsed_from_stated_forms(verbatim, expected):
    p = _cage_params(vertical_bars=[{"bar_size": "#5", "verbatim": verbatim,
                                     "evidence_view": "SEC"}])
    assert params_to_solver_dims("CAGE_DRILLED_PIER", p)["vert_count"] == expected


def test_cage_spacing_is_never_mistaken_for_a_count():
    # "#5 @ 12" states a spacing, not a count: the number follows the size.
    p = _cage_params(vertical_bars=[{"bar_size": "#5", "verbatim": '#5 VERTICALS @ 12" O.C.',
                                     "evidence_view": "SEC"}])
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert "vert_count" not in dims


def test_cage_without_stated_count_refuses_rather_than_inferring():
    p = _cage_params(vertical_bars=[{"bar_size": "#5", "verbatim": '#5 VERTICALS @ 12" O.C.',
                                     "evidence_view": "SEC"}])
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    # Deriving a count from circumference/spacing needs a bar-circle convention
    # that is still open (DANE_QUESTIONS C) — the solver must decline.
    assert solve_by_code("CAGE_DRILLED_PIER", dims) is None


def test_cage_solver_runs_from_bridged_dims():
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", _cage_params())
    result = solve_by_code("CAGE_DRILLED_PIER", dims)
    assert result is not None
    rows = result.bar_rows
    qty_size = {(int(r["quantity"]), r["bar_size"]) for r in rows}
    assert (8, "#5") in qty_size                      # 8 stated verticals
    assert (4, "#4") in qty_size                      # Classic engine ring count (5ft hole, @16")
    assert all(r.get("classic_engine_row") for r in rows)
