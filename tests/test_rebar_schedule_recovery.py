from __future__ import annotations

from src.rebar_calculator import (
    _recover_bar_marks_for_callout,
    _recover_schedule_row_quantity,
)


def test_schedule_row_quantity_uses_rightmost_size_cell() -> None:
    callout = {
        "bar_type": "fixed_qty",
        "bar_size": "#5",
        "quantity": 172,
        "evidence_text": "0003 | 5 | 5 | 32-11 | 172 | BURY BARS",
    }

    assert _recover_schedule_row_quantity(callout) == 5


def test_schedule_row_mark_replaces_row_id() -> None:
    callout = {
        "bar_type": "fixed_qty",
        "bar_size": "#8",
        "bar_marks": ["0006"],
        "evidence_text": "0006 | 34 | 34 | 8 | 21-2 | 810 | 1922 | #8@12 BOTT TRANSV",
    }

    assert _recover_bar_marks_for_callout(callout) == ["810"]


def test_schedule_row_id_is_not_treated_as_real_mark_when_no_mark_exists() -> None:
    callout = {
        "bar_type": "fixed_qty",
        "bar_size": "#5",
        "bar_marks": ["0003"],
        "evidence_text": "0003 | 5 | 5 | 32-11 | 172 | BURY BARS",
    }

    assert _recover_bar_marks_for_callout(callout) == []
