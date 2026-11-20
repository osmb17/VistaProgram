"""Spiral finishing geometry as distinct, sourced parameters.

A spiral's length is turns x pi x OD, plus the end hooks when the drawing prints them:
    active turns      = spiral height / pitch
    finishing turns   = extra turns at the top and at the bottom
    total turns       = ceil(active + 2 x finishing)
    end hooks         = 2 x hook tail

Real case (round drilled pier family): the drawing prints "1 1/2 TURNS TOP AND BOTTOM" and
"135 deg SEISMIC HOOKS AT END OF SPIRAL". PRO builds 42 turns = 263'-10 3/4" and withholds it
because the hook is not modelled. The estimator's sheet has 270'-2", which is exactly 43 turns:
2 finishing turns each end, his shop practice, and no hook tail in the number.

Confirmed by the estimator (answers returned 2026-11-18): 2 finishing turns top and bottom;
135 degree end hooks; hook tail 4" for #3, 4.5" for #4, 5" for #5.

What this change does: it keeps each parameter separate with its source, adds the hook tails as
their own component from the scoped shop rule, and puts the printed-versus-shop difference on
the row. What it does not do: it never replaces a printed finishing-turn count with the shop's,
never invents a hook tail for a bar size the rule does not cover, and never releases the cut.
The Classic engine's own row is unchanged.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

import src.spiral_finish as sf
from src.cage_engine import CLASSIC_ROW_KEY, solve_circular_cage
from src.param_solver_bridge import params_to_solver_dims

FIX = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"
PRINTED_42 = 42 * math.pi * 24.0          # 263'-10 3/4"
SHOP_43 = 43 * math.pi * 24.0             # 270'-2"


def _params():
    return copy.deepcopy(json.loads(FIX.read_text())["cage_params"])


def _strip(obj, words):
    if isinstance(obj, dict):
        return {k: _strip(v, words) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip(v, words) for v in obj if not (isinstance(v, str) and any(w in v.upper() for w in words))]
    if isinstance(obj, str) and any(w in obj.upper() for w in words):
        return "SPIRAL #4 @ 3\" SPACING" if "SPIRAL" in obj.upper() else ""
    return obj


def _spiral(params):
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", params))
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["shape"] == "SPI")


# ── the registry ────────────────────────────────────────────────────────────

def test_shop_rules_record_who_when_source_and_only_what_was_confirmed():
    hook, turns = sf.verified_hook_rule(), sf.verified_turns_rule()
    for rule in (hook, turns):
        assert rule.rule_id and rule.verified_by and rule.verified_on and rule.source
    assert hook.angle_deg == 135 and hook.tail_in == {"#3": 4.0, "#4": 4.5, "#5": 5.0}
    assert hook.tail_for("#6") is None                                   # not confirmed: never extrapolated
    assert turns.turns_each_end == 2.0 and turns.applies_when == "drawing_silent"


# ── the printed drawing: every parameter separate, with its source ───────────────────────

def test_parameters_are_kept_apart_and_sourced():
    f = _spiral(_params())["spiral_finish"]
    assert (f["pitch_in"], f["od_in"], f["height_in"]) == (3.0, 24.0, 115.0)
    assert f["active_turns"] == pytest.approx(115.0 / 3.0)
    assert f["finishing_turns_each_end"] == {"value": 1.5, "source": "drawing"}
    assert f["total_turns"] == 42
    assert f["body_length_in"] == pytest.approx(PRINTED_42)


def test_hook_tails_are_their_own_component_from_the_scoped_rule():
    hook = _spiral(_params())["spiral_finish"]["hook"]
    assert hook["printed"] is True and hook["angle_deg"] == 135
    assert hook["tail_in"] == 4.5 and hook["tail_source"] == "verified_shop_rule"
    assert hook["rule_id"] == sf.verified_hook_rule().rule_id
    assert hook["allowance_in"] == 9.0                                   # two tails
    assert "135" in hook["text"]                                         # the printed note is kept


def test_length_with_hooks_adds_only_the_two_tails():
    f = _spiral(_params())["spiral_finish"]
    assert f["length_with_hooks_in"] == pytest.approx(PRINTED_42 + 9.0)


def test_printed_turns_are_used_and_the_shop_practice_is_shown_as_a_difference():
    payload = _spiral(_params())
    f = payload["spiral_finish"]
    shop = f["shop_practice"]
    assert shop["turns_each_end"] == 2.0 and shop["total_turns"] == 43
    assert shop["body_length_in"] == pytest.approx(SHOP_43)              # the estimator's 270'-2"
    assert shop["differs_from_drawing"] is True and shop["applied"] is False
    assert payload["row"]["length_in"] == pytest.approx(PRINTED_42)      # the printed 1 1/2 turns still build the row
    assert payload["provenance"]["spiral_end_turns"]["class"] == "OBSERVED"
    assert any("1.5" in q and "2" in q for q in f["open_questions"])


def test_the_cut_stays_withheld_and_the_row_says_why():
    payload = _spiral(_params())
    assert payload["fabrication_withheld"]                               # nothing here releases a spiral
    line = next(r for r in payload["review_reasons"] if r.startswith("spiral finish:"))
    for text in ("42 turns", "1.5", "4.5\"", sf.verified_hook_rule().rule_id, "43 turns"):
        assert text in line, text


# ── the drawing is silent: the shop rule names the default, it does not release it ───────────

def test_silent_drawing_shows_the_shop_turns_as_the_source_of_the_default():
    payload = _spiral(_strip(_params(), ("TURN", "HOOK")))
    f = payload["spiral_finish"]
    assert f["finishing_turns_each_end"]["value"] == 2.0
    assert f["finishing_turns_each_end"]["source"] == "engine_default"
    assert f["shop_practice"]["differs_from_drawing"] is False and f["shop_practice"]["agrees_with_default"] is True
    assert "rule_id" not in payload["provenance"]["spiral_end_turns"]    # the rule vouches for nothing by itself
    assert f["hook"]["printed"] is False and f["hook"]["allowance_in"] == 0.0
    assert f["length_with_hooks_in"] == pytest.approx(SHOP_43)


# ── a bar size the rule does not cover ──────────────────────────────────────────────────

def test_no_hook_tail_is_invented_for_an_unconfirmed_bar_size():
    p = _params()
    p["rings"][0]["bar_size"] = "#6"
    p["rings"][0]["verbatim"] = p["rings"][0]["verbatim"].replace("#4", "#6")
    hook = _spiral(p)["spiral_finish"]["hook"]
    assert hook["printed"] is True and hook["tail_in"] is None and hook["allowance_in"] == 0.0
    assert hook["tail_source"] == "not_established"


# ── everything else on the cage is untouched ────────────────────────────────────────────

def test_verticals_and_braces_carry_no_spiral_record():
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _params()))
    for r in rows:
        if r[CLASSIC_ROW_KEY]["row"]["shape"] != "SPI":
            assert "spiral_finish" not in r[CLASSIC_ROW_KEY]


# ── a printed count that differs from the shop convention needs a reviewer ───────────────
# Owner decision, 2026-11-19: the shop's 2 finishing turns are a company convention. When the
# drawing prints a different count, show both and release no cut until a reviewer authorizes one.

def _no_hook(params):
    return _strip_only_hook(params)


def _strip_only_hook(obj):
    if isinstance(obj, dict):
        return {k: _strip_only_hook(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_only_hook(v) for v in obj if not (isinstance(v, str) and "HOOK" in v.upper())]
    if isinstance(obj, str) and "HOOK" in obj.upper():
        return ""
    return obj


def test_printed_turns_that_differ_from_the_convention_withhold_the_cut_even_without_a_hook():
    payload = _spiral(_no_hook(_params()))                               # 1 1/2 printed, no hook on the drawing
    assert payload["spiral_finish"]["hook"]["printed"] is False
    w = payload["fabrication_withheld"]
    assert w and w["field"] == "spiral_end_turns" and w["token"] == "unverified_dimension"
    for text in ("1.5", "2", sf.verified_turns_rule().rule_id, "reviewer"):
        assert text in w["why"], text
    assert payload["row"]["length_in"] == pytest.approx(PRINTED_42)      # the printed count still builds the estimate


def test_printed_turns_equal_to_the_convention_are_not_held_for_it():
    p = _no_hook(_params())
    p["rings"][0]["verbatim"] = p["rings"][0]["verbatim"].replace("1 1/2 TURNS", "2 TURNS")
    p["rings"][0]["distribution"] = ""
    payload = _spiral(p)
    assert payload["provenance"]["spiral_end_turns"]["value"] == 2.0
    assert (payload.get("fabrication_withheld") or {}).get("field") != "spiral_end_turns"


def test_a_reviewer_authorization_on_the_turns_lifts_that_hold():
    from src.cage_engine import fabrication_withheld
    from types import SimpleNamespace
    row = SimpleNamespace(shape="SPI", source_rule="rule_cage_hoops_standard", size="#4")
    prov = {"spiral_end_turns": {"class": "OBSERVED", "value": 1.5, "accepted_by": "reviewer-1"}}
    assert fabrication_withheld(row, prov, []) is None
