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

Owner decision, 2026-11-22: 2 finishing turns at each end is Vista's confirmed MVP shop
convention. The calculation always uses it (rule VISTA-SPIRAL-TURNS-001), never the model's
choice. A different count printed on the drawing is kept as evidence and the cut waits for an
authorized reviewer; it is never silently overridden. Finishing turns, laps and hook tails stay
separate parameters. No hook tail is invented for a bar size the hook rule does not cover.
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
    assert turns.turns_each_end == 2.0 and turns.applies_when == "always"


# ── the printed drawing: every parameter separate, with its source ───────────────────────

def test_parameters_are_kept_apart_and_sourced():
    f = _spiral(_params())["spiral_finish"]
    assert (f["pitch_in"], f["od_in"], f["height_in"]) == (3.0, 24.0, 115.0)
    assert f["active_turns"] == pytest.approx(115.0 / 3.0)
    ft = f["finishing_turns_each_end"]
    assert (ft["value"], ft["source"]) == (2.0, "shop_convention")
    assert ft["printed"]["value"] == 1.5                                 # the drawing's count is kept as evidence
    assert f["total_turns"] == 43
    assert f["body_length_in"] == pytest.approx(SHOP_43)


def test_hook_tails_are_their_own_component_from_the_scoped_rule():
    hook = _spiral(_params())["spiral_finish"]["hook"]
    assert hook["printed"] is True and hook["angle_deg"] == 135
    assert hook["tail_in"] == 4.5 and hook["tail_source"] == "verified_shop_rule"
    assert hook["rule_id"] == sf.verified_hook_rule().rule_id
    assert hook["allowance_in"] == 9.0                                   # two tails
    assert "135" in hook["text"]                                         # the printed note is kept


def test_length_with_hooks_adds_only_the_two_tails():
    f = _spiral(_params())["spiral_finish"]
    assert f["length_with_hooks_in"] == pytest.approx(SHOP_43 + 9.0)


def test_the_convention_builds_the_row_and_the_printed_count_is_kept_as_evidence():
    payload = _spiral(_params())
    f = payload["spiral_finish"]
    shop = f["shop_practice"]
    assert shop["turns_each_end"] == 2.0 and shop["total_turns"] == 43
    assert shop["differs_from_drawing"] is True and shop["applied"] is True
    assert payload["row"]["length_in"] == pytest.approx(SHOP_43 + 9.0)   # 2 each end + two 4 1/2" #4 hook tails
    pv = payload["provenance"]["spiral_end_turns"]
    assert pv["value"] == 2.0 and pv["rule_id"] == sf.verified_turns_rule().rule_id
    assert pv["printed"]["value"] == 1.5


def test_the_cut_stays_withheld_and_the_row_says_why():
    payload = _spiral(_params())
    assert payload["fabrication_withheld"]                               # nothing here releases a spiral
    line = next(r for r in payload["review_reasons"] if r.startswith("spiral finish:"))
    for text in ("43 turns", "1.5", "4.5\"", sf.verified_hook_rule().rule_id, sf.verified_turns_rule().rule_id):
        assert text in line, text


# ── the drawing is silent: the confirmed convention governs ─────────────────────────────

def test_silent_drawing_runs_on_the_confirmed_convention_and_is_not_held_for_it():
    payload = _spiral(_strip(_params(), ("TURN", "HOOK")))
    f = payload["spiral_finish"]
    assert (f["finishing_turns_each_end"]["value"], f["finishing_turns_each_end"]["source"]) == (2.0, "shop_convention")
    assert "printed" not in f["finishing_turns_each_end"]
    assert payload["provenance"]["spiral_end_turns"]["rule_id"] == sf.verified_turns_rule().rule_id
    assert f["hook"]["printed"] is False and f["hook"]["allowance_in"] == 0.0
    assert payload["row"]["length_in"] == pytest.approx(SHOP_43)
    assert (payload.get("fabrication_withheld") or {}).get("field") != "spiral_end_turns"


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
    for text in ("1.5", "2", sf.verified_turns_rule().rule_id, "authorized reviewer"):
        assert text in w["why"], text
    assert payload["row"]["length_in"] == pytest.approx(SHOP_43)         # the convention builds the estimate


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
    prov = {"spiral_end_turns": {"class": "COMPANY_STANDARD", "value": 2.0, "rule_id": sf.verified_turns_rule().rule_id,
                                 "printed": {"value": 1.5, "class": "OBSERVED"}, "accepted_by": "reviewer-1"}}
    assert fabrication_withheld(row, prov, []) is None


def test_without_the_authorization_the_printed_difference_holds_the_cut():
    from src.cage_engine import fabrication_withheld
    from types import SimpleNamespace
    row = SimpleNamespace(shape="SPI", source_rule="rule_cage_hoops_standard", size="#4")
    prov = {"spiral_end_turns": {"class": "COMPANY_STANDARD", "value": 2.0, "rule_id": sf.verified_turns_rule().rule_id,
                                 "printed": {"value": 1.5, "class": "OBSERVED"}}}
    assert fabrication_withheld(row, prov, [])["field"] == "spiral_end_turns"


def test_conflicting_printed_counts_are_kept_and_held():
    p = _no_hook(_params())
    p["notes"] = list(p["notes"]) + ["SPIRAL: 2 TURNS TOP AND BOTTOM"]   # two different printed counts
    payload = _spiral(p)
    assert payload["row"]["length_in"] == pytest.approx(SHOP_43)
    assert payload["fabrication_withheld"]["field"] == "spiral_end_turns"
    assert payload["provenance"]["spiral_end_turns"]["printed"]["class"] == "UNRESOLVED"


def test_the_convention_does_not_touch_laps_or_hook_tails():
    f = _spiral(_params())["spiral_finish"]
    assert f["hook"]["allowance_in"] == 9.0                              # hooks: their own rule, unchanged
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _params()))
    for r in rows:
        assert "ring_lap_in" not in (r[CLASSIC_ROW_KEY].get("provenance") or {}) or \
            r[CLASSIC_ROW_KEY]["provenance"]["ring_lap_in"].get("rule_id") != sf.verified_turns_rule().rule_id


# ── confirmed hook tails are part of the spiral's length ───────────────────────────────
# Owner, 2026-11-22: hooks by bar size, #3 = 4", #4 = 4 1/2", #5 = 5" (VISTA-SPIRAL-HOOK-001, 135 deg).

@pytest.mark.parametrize("size,tail", [("#3", 4.0), ("#4", 4.5), ("#5", 5.0)])
def test_a_printed_hook_the_rule_covers_is_in_the_length_and_does_not_hold_the_cut(size, tail):
    p = _strip(_params(), ("TURN",))                                     # silent turns: only the hook is in question
    p["rings"][0]["bar_size"] = size
    p["rings"][0]["verbatim"] = p["rings"][0]["verbatim"].replace("#4", size)
    payload = _spiral(p)
    f = payload["spiral_finish"]
    assert f["hook"]["printed"] and f["hook"]["tail_in"] == tail and f["hook"]["in_length"] is True
    assert payload["row"]["length_in"] == pytest.approx(f["body_length_in"] + 2 * tail)
    assert payload["provenance"]["spiral_end_hook"]["rule_id"] == sf.verified_hook_rule().rule_id
    assert not payload["fabrication_withheld"], payload["fabrication_withheld"]


def test_a_hook_at_another_printed_angle_is_not_covered_and_stays_held():
    p = _strip(_params(), ("TURN",))
    p["notes"] = [n.replace("135", "90") for n in p["notes"]]
    payload = _spiral(p)
    assert "spiral_end_hook" not in payload["provenance"]
    assert payload["fabrication_withheld"]["field"] == "spiral_end_hook"


def test_an_uncovered_bar_size_gets_no_tail_and_stays_held():
    p = _strip(_params(), ("TURN",))
    p["rings"][0]["bar_size"] = "#6"
    p["rings"][0]["verbatim"] = p["rings"][0]["verbatim"].replace("#4", "#6")
    payload = _spiral(p)
    assert payload["fabrication_withheld"]["field"] == "spiral_end_hook"
    assert payload["row"]["length_in"] == pytest.approx(payload["spiral_finish"]["body_length_in"])


# ── rack braces on spiral cages: 2'-0" legs as an estimate, held ─────────────────────────
# Owner, 2026-11-22. The estimator's sheets show 1'-0" legs on every ring cage and 2'-0" on every
# spiral pier; what sets the leg (spiral vs hoops, height, diameter, job) is not confirmed. Spiral
# cages show the 2'-0" estimate and the cut is held; ring cages keep the 1'-0" leg.

def _brace(payloads):
    return next(r[CLASSIC_ROW_KEY] for r in payloads if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_rack_braces")


def test_spiral_cage_brace_shows_2_0_legs_and_is_held():
    b = _brace(solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _params())))
    row = b["row"]
    assert (row["leg_a_in"], row["leg_g_in"]) == (24.0, 24.0)
    assert row["leg_b_in"] == 23.0                                       # gut = OD - 2 bar diameters, unchanged
    assert row["length_in"] == pytest.approx(71.0)                       # 5'-11"
    w = b["fabrication_withheld"]
    assert w and w["field"] == "brace_leg_in"
    assert "2'-0\"" in w["why"] and "not confirmed" in w["why"]
    pv = b["provenance"]["brace_leg_in"]
    assert pv["value"] == 24.0 and pv["value_origin"] == "spiral_estimate" and not pv.get("rule_id")


def test_ring_cage_brace_keeps_the_1_0_leg():
    p = _strip(_params(), ("TURN", "HOOK"))
    p["rings"] = [{"bar_size": "#4", "spacing": "12in", "distribution": "", "verbatim": '#4 HOOPS @ 12" O.C.',
                   "evidence_view": "section"}]
    p["notes"] = [n for n in p["notes"] if "spiral" not in n.lower()]
    p["lap"] = "2'-0\" LAP"
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert str(dims.get("transverse_type")).lower() != "spiral"
    b = _brace(solve_circular_cage(dims))
    assert (b["row"]["leg_a_in"], b["row"]["leg_g_in"]) == (12.0, 12.0)
    assert b["provenance"]["brace_leg_in"].get("value_origin") != "spiral_estimate"


def test_a_reviewer_authorization_lifts_the_spiral_brace_hold():
    from src.cage_engine import fabrication_withheld
    from types import SimpleNamespace
    row = SimpleNamespace(shape="U", source_rule="rule_cage_rack_braces", size="#4")
    prov = {"brace_leg_in": {"class": "COMPANY_STANDARD", "value": 24.0, "value_origin": "spiral_estimate",
                             "accepted_by": "reviewer-1"}}
    assert (fabrication_withheld(row, prov, []) or {}).get("field") != "brace_leg_in"
