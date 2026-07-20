"""
Tests for the deterministic bend-dimension gate.

Why these exist (2026-06-17):
The bend chart in bend_types.py maps each bend type to the EXACT dimension
columns it may carry. A dimension written to the wrong column (e.g. a G value
on a Type 11, which has no G leg) is a silent, high-cost shop error. The gate
(`validate_bar_row_dims` + `_validate_bend_dims`) turns that into a review flag
instead of shipping it.

These lock the gate's contract:
  - valid columns pass clean
  - an out-of-chart column is flagged (and the value is preserved, not dropped)
  - unknown/blank bend types are not flagged
  - shop designations match case-insensitively
  - existing review flags are preserved (reasons appended)

No API calls, no PDF rendering — pure deterministic, fast.
"""

from __future__ import annotations

from vistadetail.engine.bend_types import validate_bar_row_dims
from vistadetail.engine.calculator import _validate_bend_dims
from vistadetail.engine.schema import BarRow


class _StubLog:
    """Minimal ReasoningLogger stand-in capturing warn() calls."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


# ---------------------------------------------------------------------------
# validate_bar_row_dims — pure function
# ---------------------------------------------------------------------------

def test_valid_columns_pass_clean():
    # Type 2 (U-bar) valid dims: A, B, G.
    warnings = validate_bar_row_dims(
        "2", {"leg_a_in": 12.0, "leg_b_in": 8.0, "leg_g_in": 4.0}
    )
    assert warnings == []


def test_invalid_column_is_flagged():
    # Type 11 has NO G column — a G value is out of chart.
    warnings = validate_bar_row_dims("11", {"leg_g_in": 5.0})
    assert len(warnings) == 1
    assert "G" in warnings[0]
    assert "11" in warnings[0]


def test_type2_rejects_c_column():
    # Type 2 dims are A, B, G — C is not valid.
    warnings = validate_bar_row_dims(
        "2", {"leg_a_in": 12.0, "leg_c_in": 6.0}
    )
    assert len(warnings) == 1
    assert "C" in warnings[0]


def test_unknown_bend_type_not_flagged():
    # No chart entry → cannot validate columns → do not block.
    assert validate_bar_row_dims("999", {"leg_g_in": 5.0}) == []
    assert validate_bar_row_dims("", {"leg_g_in": 5.0}) == []


def test_shop_type_matches_case_insensitively():
    # "s1" should resolve to the S1 chart (A,B,C,D,G,H). O is not in S1.
    warnings = validate_bar_row_dims("s1", {"leg_o_in": 10.0})
    assert len(warnings) == 1
    assert "O" in warnings[0]
    # And a valid S1 column passes.
    assert validate_bar_row_dims("s1", {"leg_a_in": 3.0}) == []


def test_none_values_never_flagged():
    # Columns that are empty (None) are never flagged, even if invalid for type.
    warnings = validate_bar_row_dims(
        "11", {"leg_g_in": None, "leg_a_in": 12.0}
    )
    assert warnings == []


# ---------------------------------------------------------------------------
# _validate_bend_dims — BarRow gate behavior
# ---------------------------------------------------------------------------

def test_gate_flags_bad_row_and_preserves_value():
    # Type 11 with a G value — invalid column.
    bad = BarRow(mark="C1", size="#5", qty=4, length_in=100.0,
                 shape="L", bend_type="11", leg_g_in=5.0)
    log = _StubLog()
    _validate_bend_dims([bad], log)

    assert bad.review_flag, "row with invalid column should be flagged"
    assert "bend-dim mismatch" in bad.review_flag
    # The offending value is preserved, not silently dropped.
    assert bad.leg_g_in == 5.0
    assert len(log.warnings) == 1


def test_gate_leaves_valid_rows_untouched():
    good = BarRow(mark="U1", size="#4", qty=10, length_in=80.0,
                  shape="U", bend_type="2",
                  leg_a_in=12.0, leg_b_in=8.0, leg_g_in=4.0)
    log = _StubLog()
    _validate_bend_dims([good], log)

    assert good.review_flag == ""
    assert log.warnings == []


def test_gate_preserves_existing_review_flag():
    bad = BarRow(mark="C1", size="#5", qty=4, length_in=100.0,
                 shape="L", bend_type="11", leg_g_in=5.0,
                 review_flag="manual: verify spacing")
    _validate_bend_dims([bad], _StubLog())

    assert bad.review_flag.startswith("manual: verify spacing")
    assert "bend-dim mismatch" in bad.review_flag


def test_gate_skips_bars_without_bend_type():
    # Straight bars carry no bend type — never flagged.
    straight = BarRow(mark="", size="#5", qty=6, length_in=240.0,
                      shape="Str", bend_type="", leg_g_in=5.0)
    log = _StubLog()
    _validate_bend_dims([straight], log)

    assert straight.review_flag == ""
    assert log.warnings == []
