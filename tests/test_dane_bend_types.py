"""Dane's 2026-10-23 bend-type labels (vistadetail/engine/dane_bend_types.py, from Classic).
Only the label and the leg letters move: length, quantity and shape never change."""
from __future__ import annotations

import dataclasses

import pytest

from vistadetail.engine.dane_bend_types import dane_bend_type_review, to_dane_bend_type
from vistadetail.engine.schema import BarRow


def _bar(**kw):
    base = {f.name: None for f in dataclasses.fields(BarRow)}
    base.update(mark="1", size="#4", qty=2, length_in=60.0, shape="U", bend_type="2", notes="", source_rule="rule_x",
                review_flag="")
    base.update(kw)
    return BarRow(**base)


def test_long_tail_u_becomes_17_with_tails_in_b_and_d():
    b = _bar(leg_a_in=12.0, leg_b_in=30.0, leg_g_in=12.0)
    assert to_dane_bend_type(b)
    assert (b.bend_type, b.leg_a_in, b.leg_b_in, b.leg_c_in, b.leg_d_in, b.leg_g_in) == ("17", None, 12.0, 30.0, 12.0, None)
    assert (b.length_in, b.qty, b.shape) == (60.0, 2, "U")


def test_short_tail_u_stays_type_2():
    b = _bar(leg_a_in=8.0, leg_b_in=30.0, leg_g_in=8.0)
    assert not to_dane_bend_type(b) and b.bend_type == "2" and b.leg_a_in == 8.0


def test_mixed_tail_u_stays_and_is_flagged():
    b = _bar(leg_a_in=8.0, leg_b_in=30.0, leg_g_in=14.0)
    assert not to_dane_bend_type(b) and dane_bend_type_review(b)


@pytest.mark.parametrize("bend_type", ["1", ""])
def test_l_bar_becomes_17_long_leg_in_c_short_in_b(bend_type):
    b = _bar(shape="L", bend_type=bend_type, leg_a_in=87.0, leg_b_in=12.0)
    assert to_dane_bend_type(b)
    assert (b.bend_type, b.leg_a_in, b.leg_b_in, b.leg_c_in, b.leg_d_in) == ("17", None, 12.0, 87.0, None)


def test_l_bar_typed_8_is_left_alone():
    b = _bar(shape="L", bend_type="8", leg_a_in=87.0, leg_b_in=12.0)
    assert not to_dane_bend_type(b) and b.bend_type == "8"


@pytest.mark.parametrize("rule", ["rule_cage_rack_braces", "rule_rect_cage_braces"])
def test_cage_braces_are_never_relabelled(rule):
    b = _bar(source_rule=rule, leg_a_in=24.0, leg_b_in=23.0, leg_g_in=24.0)
    assert not to_dane_bend_type(b) and b.bend_type == "2"


def test_relabel_is_idempotent():
    b = _bar(leg_a_in=12.0, leg_b_in=30.0, leg_g_in=12.0)
    to_dane_bend_type(b)
    assert not to_dane_bend_type(b) and b.leg_c_in == 30.0
