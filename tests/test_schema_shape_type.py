"""
Tests for BarRecord.shape_type type-safety (src/schema.py).

shape_type is the first-class routing key into the cut-length calculator.
It used to be a bare Optional[str], so a typo ("circluar_hoop") validated
fine and then silently fell through to legacy keyword inference — a wrong
cut length with no error anywhere. These tests lock the Literal down.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.schema import BarRecord, ShapeType, _SHAPE_TYPE_ALIASES


CANONICAL = [
    "straight",
    "l_bar",
    "bent_type_2",
    "bent_type_11",
    "bent_type_27",
    "circular_hoop",
    "rectangular_hoop",
    "unknown",
]


def _bar(**kw) -> BarRecord:
    """Minimal valid BarRecord; kw overrides."""
    base = dict(
        job_id="job1",
        page_number=1,
        bar_mark="400",
        evidence_text="12 #4 @12oc",
    )
    base.update(kw)
    return BarRecord(**base)


# ── 1. every legal value is accepted ─────────────────────────────────────────

def test_shape_type_literal_is_exactly_the_eight_documented_values():
    from typing import get_args
    assert set(get_args(ShapeType)) == set(CANONICAL)
    assert len(CANONICAL) == 8


@pytest.mark.parametrize("value", CANONICAL)
def test_every_canonical_shape_type_is_accepted(value):
    assert _bar(shape_type=value).shape_type == value


def test_shape_type_is_optional():
    assert _bar().shape_type is None
    assert _bar(shape_type=None).shape_type is None


def test_blank_shape_type_still_means_not_stated():
    # Previously "" and "   " were accepted as-is and read as falsy downstream
    # (export_html_barlist does `(b.shape_type or "")`). Keep that meaning.
    assert _bar(shape_type="").shape_type is None
    assert _bar(shape_type="   ").shape_type is None


# ── 2. invalid values are rejected ───────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    "circluar_hoop",     # typo of circular_hoop
    "bent_type_3",       # not a routed chart type
    "hoop",              # legacy free-text keyword, never a shape_type
    "rect_hoop",
    "spiral",
    "L-BAR extra",
])
def test_invalid_shape_type_is_rejected(bad):
    with pytest.raises(ValidationError):
        _bar(shape_type=bad)


def test_non_string_shape_type_is_rejected():
    with pytest.raises(ValidationError):
        _bar(shape_type=27)


# ── 3. values the pipeline actually emits today still validate ───────────────

@pytest.mark.parametrize("alias,canonical", sorted(_SHAPE_TYPE_ALIASES.items()))
def test_legacy_solver_aliases_are_canonicalized_not_rejected(alias, canonical):
    # caltrans_headwall.py / caltrans_d89b_headwall.py emit these today and
    # they flow straight into BarRecord via convert_barlist_to_records().
    assert _bar(shape_type=alias).shape_type == canonical


@pytest.mark.parametrize("value", CANONICAL)
def test_casing_and_whitespace_are_tolerated(value):
    assert _bar(shape_type=f"  {value.upper()}  ").shape_type == value


def test_solver_emitted_shape_types_all_validate():
    """Guard: every shape_type literal in the parametric solvers must validate."""
    import pathlib
    import re

    pat = re.compile(r'shape_type\s*=\s*"([a-z0-9_]+)"')
    seen = set()
    for f in pathlib.Path("src").glob("caltrans_*.py"):
        seen.update(pat.findall(f.read_text()))
    assert seen, "expected to find shape_type literals in the caltrans solvers"
    for value in sorted(seen):
        _bar(shape_type=value)  # must not raise


# ── 4. serialization stays contract-compatible ───────────────────────────────

def test_shape_type_serializes_as_a_plain_string():
    d = _bar(shape_type="circular_hoop").model_dump()
    assert d["shape_type"] == "circular_hoop"
    assert isinstance(d["shape_type"], str)


def test_model_dump_keys_unchanged_by_shape_type_value():
    # The field set is the contract; narrowing the type must not add/drop keys.
    a = set(_bar().model_dump().keys())
    b = set(_bar(shape_type="straight").model_dump().keys())
    assert a == b
    assert "shape_type" in a


def test_round_trip_through_dump_and_reload():
    rec = _bar(shape_type="bent_type_2", bar_size="#4", quantity="12")
    again = BarRecord(**rec.model_dump())
    assert again.shape_type == "bent_type_2"
    assert again.model_dump() == rec.model_dump()


def test_json_schema_exposes_the_enum():
    schema = BarRecord.model_json_schema()
    dumped = str(schema)
    for value in CANONICAL:
        assert value in dumped
