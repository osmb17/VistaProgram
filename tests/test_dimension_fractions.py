"""Fractional-inch dimension parsing (src.export._parse_dim_token_to_inches, used by
param_extract.normalize_dim and the solver bridge).

Regression for G01: the inch search used to read a fraction's DENOMINATOR as the
inch value, so 31'-7 1/2" became 31'-2" (374 in) before reaching the slab template.
Formats that were already correct are pinned unchanged; strings that are not a
readable architectural dimension return None (never a guess). No API calls.
"""
from __future__ import annotations

import pytest

from src.export import _parse_dim_token_to_inches, _parse_structure_dims_text
from src.param_extract import normalize_dim
from src.param_solver_bridge import params_to_solver_dims


# ── the G01 defect ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("verbatim", ["31'-7 1/2\"", "31'-7½\"", "31'-7-1/2\"", "31' 7 1/2\"",
                                      "31ft 7 1/2in", "31-7 1/2", "31'-7.5\"", "31-7.5"])
def test_g01_long_dimension_is_379_5_inches(verbatim):
    assert normalize_dim(verbatim) == 379.5


@pytest.mark.parametrize("verbatim", ["20'-10\"", "20-10", "20ft 10in", "20' 10\""])
def test_g01_short_dimension_is_250_inches(verbatim):
    assert normalize_dim(verbatim) == 250.0


def test_g01_bridge_receives_the_full_length():
    dims = params_to_solver_dims("VISTA_SLAB_ON_GRADE",
                                 {"pad_length": "31'-7 1/2\"", "pad_width": "20'-10\"", "pad_thickness": "6\""})
    # exact feet since the Classic slab bridge (2026-10-19); no mats -> no reinforcement keys
    assert {k: v for k, v in dims.items() if not k.startswith("_")} == {"L_ft": 31.625, "W_ft": 250 / 12, "T_in": 6.0}
    # VISTA_EQUIPMENT_PAD runs the same Classic slab bridge since 2026-10-23: exact feet,
    # and no reinforcement keys without mats (the solver then refuses)
    pad = params_to_solver_dims("VISTA_EQUIPMENT_PAD", {"pad_length": "31'-7 1/2\"", "pad_width": "20'-10\""})
    assert {k: v for k, v in pad.items() if not k.startswith("_")} == {"L_ft": 31.625, "W_ft": 250 / 12}


# ── fractions ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("verbatim,inches", [
    ("7 1/2\"", 7.5), ("7-1/2\"", 7.5), ("1/2\"", 0.5), ("1/4\"", 0.25), ("3/4\"", 0.75),
    ("1 1/2\"", 1.5), ("2 1/2\" CLR", 2.5), ("3/4\" CLR", 0.75), ("0'-3/4\"", 0.75),
    ("4'-0 3/8\"", 48.375), ("5'-11 7/8\"", 71.875), ("10'-0 1/4\"", 120.25), ("2'-6 5/8\"", 30.625),
    ("1'-0 1/16\"", 12.0625), ("8-6 1/2", 102.5), ("3 1/2 in", 3.5),
    ("¾\"", 0.75), ("6¼\"", 6.25), ("2'-6⅝\"", 30.625), ("1'-⅛\"", 12.125),
])
def test_architectural_fractions(verbatim, inches):
    assert normalize_dim(verbatim) == pytest.approx(inches)


def test_signed_elevation_with_fraction():
    assert normalize_dim("EL. -4'-8 1/2\"") == -56.5


# ── existing formats keep their behaviour ──────────────────────────────────

@pytest.mark.parametrize("verbatim,inches", [
    ("13'-2\"", 158.0), ("1'-6\"", 18.0), ("10\" O.C.", 10.0), ("8-6", 102.0), ("3ft", 36.0),
    ("EL. -4'-8\"", -56.0), ("EL. 0'-1\"", 1.0), ("2'-10\"", 34.0), ("24\" I.D.", 24.0), ("3.5\"", 3.5),
    ("36in", 36.0), ("102in", 102.0), ("8ft 6in", 102.0), ("6\"", 6.0), ("6in", 6.0), ("18", 18.0),
    ("#4@18\"", 18.0), ("2'-0\" x 1'-6 1/2\"", 24.0),   # unchanged: does not start with a fraction
])
def test_existing_formats_unchanged(verbatim, inches):
    assert normalize_dim(verbatim) == inches


@pytest.mark.parametrize("verbatim", [6, 18, 3.5])
def test_whole_and_decimal_numbers(verbatim):
    assert normalize_dim(verbatim) == float(verbatim)


def test_structure_dimensions_text_unchanged():
    assert _parse_structure_dims_text("31ft 7.5in x 20ft 10in")["length_in"] == 379.5
    assert _parse_structure_dims_text("8-6 x 4-0")["width_in"] == 48.0


# ── invalid or ambiguous: None, never a guess ──────────────────────────────

@pytest.mark.parametrize("verbatim", [
    "5/4\"",        # improper fraction of an inch
    "7/0\"",        # zero denominator
    "2 1/2'",       # fraction of a foot: not supported
    "1/2",          # bare fraction, no unit (could be a ratio)
    "7 1/2",        # no unit and no feet
    "abc", "", None, "SEE NOTE 3",
])
def test_invalid_or_ambiguous_return_none(verbatim):
    assert normalize_dim(verbatim) is None


def test_token_parser_directly():
    assert _parse_dim_token_to_inches("31'-7 1/2\"") == 379.5
    assert _parse_dim_token_to_inches("8ft 6in") == 102.0
    assert _parse_dim_token_to_inches("5/4\"") is None
