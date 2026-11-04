"""PR #3 (fabrication cut-length withholding) + PR #7 (opt-in J-hook verticals).

Both PRs branched from main and both withhold a cut length on the SAME row, by
different rules:

  PR #3  `printed_bend_not_modelled` - the drawing prints a bend the engine's
         shape does not build, so the engine length is SHORT of the real bar.
  PR #7  `engine_cut_length_withheld` - with CNSTRUCT_CAGE_VERT_JHOOK on, the
         engine emits shape "Hook" with length_in 0.0 and establishes no length
         at all.

PR #7 deliberately keeps the `vertical_end_hook` ambiguity "so draft PR #3's
trigger still fires", so after the merge BOTH fire on the hooked vertical. The
merge is textually clean, but PR #7's `if engine_held and not withheld` then
never ran and two of its own flag-on tests failed (32/32 on PR #7 alone, 30/32
merged). classic_payload now reports both reasons and lets the engine's
statement win the `fabrication_withheld` record, because on a "Hook" row PR #3's
wording would mislead: there is no engine length to be short.

Nothing here turns the flag on in the default suite beyond the cases that say so,
and nothing asserts a hook leg, bend deduction or weight for a provisional bar.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import (
    ENGINE_CUT_WITHHELD_TOKEN,
    UNMODELLED_SHAPE_TOKEN,
    build_contract,
    classic_payload,
    engine_cut_withheld,
    fabrication_withheld,
    run_classic_engine,
)
from src.param_solver_bridge import VERT_JHOOK_FLAG
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

ROUTED = json.loads((Path(__file__).parent / "fixtures" / "cage_xerox_1027"
                     / "routed_bar_takeoff_response.json").read_text())
_CUT_KEYS = ("cut_length", "cut_length_final", "fabricator_cut_length",
             "estimated_cut_length", "cut_length_raw", "length")


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def _vertical(monkeypatch, flag_on: bool):
    if flag_on:
        monkeypatch.setenv(VERT_JHOOK_FLAG, "1")
    else:
        monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    recs = _records(ROUTED)
    return recs, next(r for r in recs if r["bar_size"] == "#5")


def _payload(hook: bool):
    """The cage verticals payload, with or without the J-hook input."""
    dims = {"cage_depth_ft": 6.0, "hole_diameter_ft": 2.0, "vert_bar_size": "#5",
            "vert_count": 4, "ring_bar_size": "#3", "ring_spacing_in": 12.0,
            "_provenance": {},
            "_ambiguities": [{"field": "vertical_end_hook", "class": "UNRESOLVED",
                              "affects": ["verts"],
                              "why": '"STANDARD 180 deg J-HOOK AT BOTTOM OF VERTICAL REBAR"'}]}
    if hook:
        from src.param_solver_bridge import VERT_JHOOK_VALUE
        dims["vert_hook"] = VERT_JHOOK_VALUE
        dims["_provenance"]["vert_hook"] = "OBSERVED"
    c = build_contract(dims)
    rows, warnings = run_classic_engine(c["inputs"])
    vert = next(r for r in rows if r.source_rule == "rule_cage_verticals")
    return vert, c, classic_payload(vert, c, warnings)


# ── 1. flag off: PR #3, untouched ─────────────────────────────────────────────

def test_flag_off_vertical_is_exactly_pr3(monkeypatch):
    recs, v = _vertical(monkeypatch, flag_on=False)
    assert v["bar_shape"] == "straight" and v["bend_chart_type"] is None
    assert v["quantity"] in (4, "4") and v["bar_size"] == "#5"
    for k in _CUT_KEYS:
        assert v[k] in (None, ""), k
    assert v["dim_b"] in (None, "")                      # PR #3's DimB leak fix
    assert UNMODELLED_SHAPE_TOKEN in v["needs_review_reason"]
    assert ENGINE_CUT_WITHHELD_TOKEN not in v["needs_review_reason"]
    assert "J-HOOK" in v["needs_review_reason"]          # evidence still on the row
    assert len(recs) == 3                               # no family gained or lost


def test_flag_off_engine_withholding_never_fires(monkeypatch):
    monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    vert, c, p = _payload(hook=False)
    assert vert.shape == "Str" and vert.length_in == 66.0
    assert engine_cut_withheld(vert) is None            # scoped to shape "Hook"
    assert p["fabrication_withheld"]["token"] == UNMODELLED_SHAPE_TOKEN


def test_flag_off_rings_still_ship_a_cut_length(monkeypatch):
    _, _ = _vertical(monkeypatch, flag_on=False)
    rings = [r for r in _records(ROUTED) if r["bar_size"] == "#3"]
    assert rings and all(r["cut_length"] for r in rings)
    assert not any(ENGINE_CUT_WITHHELD_TOKEN in (r["needs_review_reason"] or "")
                   for r in rings)


# ── 2. flag on: both rules fire, both are reported ────────────────────────────

def test_hook_row_reports_both_withholding_reasons():
    vert, c, p = _payload(hook=True)
    assert (vert.shape, vert.length_in) == ("Hook", 0.0)
    joined = " ".join(p["review_reasons"])
    assert ENGINE_CUT_WITHHELD_TOKEN in joined, "PR #7's reason went missing"
    assert UNMODELLED_SHAPE_TOKEN in joined, "PR #3's reason went missing"


def test_the_engine_statement_wins_the_withheld_record():
    # On a "Hook" row PR #3's wording ("the engine length is short of the
    # fabricated bar") would mislead: there is no engine length at all.
    _, _, p = _payload(hook=True)
    assert p["fabrication_withheld"]["token"] == ENGINE_CUT_WITHHELD_TOKEN
    assert p["fabrication_withheld"]["field"] == "vert_hook"


def test_pr3_rule_still_fires_on_its_own_for_the_hook_row():
    vert, c, _ = _payload(hook=True)
    affected = [a for a in c["assumptions"] if vert.source_rule in a["affects"]]
    direct = fabrication_withheld(vert, c["provenance"], affected)
    assert direct and direct["token"] == UNMODELLED_SHAPE_TOKEN   # ambiguity kept


def test_flag_on_hook_row_invents_no_geometry_or_weight():
    _, _, p = _payload(hook=True)
    assert p["fmt"]["length"] is None and p["weight_lb"] is None
    assert p["row"]["leg_a_in"] is None                  # no hook leg
    assert p["row"]["leg_b_in"] == 66.0                  # straight body B kept
    assert p["row"]["bend_type"] == ""                   # no single-hook chart claimed


def test_flag_on_vertical_keeps_identity_and_withholds_every_cut_length(monkeypatch):
    recs, v = _vertical(monkeypatch, flag_on=True)
    assert len(recs) == 3
    assert v["quantity"] in (4, "4") and v["bar_size"] == "#5"
    assert v["bar_shape"] == "j_hook" and v["bend_chart_type"] is None
    for k in _CUT_KEYS:
        assert v[k] in (None, ""), k
    assert v["jip_deduction"] is None and v["dim_a"] in (None, "")
    assert v["dim_b"] == "5-6"            # body B survives: PR #3 clears dim_b only for "Str"
    assert v["needs_review"]


def test_pr3_dim_b_clearing_does_not_eat_the_hook_body_leg(monkeypatch):
    # PR #3 blanks dim_b only when shape == "Str" (there it restates the length).
    # On a "Hook" row dim_b is a real leg and must survive the withholding.
    _, off = _vertical(monkeypatch, flag_on=False)
    _, on = _vertical(monkeypatch, flag_on=True)
    assert off["dim_b"] in (None, "") and on["dim_b"] == "5-6"


# ── 3. the weight split (PR #3) still classifies the hook row ─────────────────

@pytest.mark.parametrize("flag_on", [False, True], ids=["flag_off", "flag_on"])
def test_withheld_weight_bucket_covers_the_vertical_either_way(tmp_path, monkeypatch, flag_on):
    from src.export import export_classic_barlist
    if flag_on:
        monkeypatch.setenv(VERT_JHOOK_FLAG, "1")
    else:
        monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    out = apply_parametric_solvers(copy.deepcopy(ROUTED), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    assert export_classic_barlist(recs, tmp_path)
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    by_mark = {b["row"]["mark"]: b for b in s["bars"]}
    vert = next(b for b in s["bars"] if b["row"]["size"] == "#5")
    assert vert["fabrication_withheld"] is not None       # never settled steel
    assert s["total_weight_lb"] == round(s["fabrication_ready_weight_lb"]
                                         + s["withheld_weight_lb"], 2)
    assert s["fabrication_ready_weight_lb"] == by_mark["300"]["weight_lb"]
    if flag_on:
        # the engine published no weight for the hook row, so it adds nothing
        assert vert["weight_lb"] is None
    else:
        assert vert["weight_lb"] > 0                      # PR #3: a lower bound


# ── 4. unweighed_marks: a row with NO weight is named, never folded into 0 ────

def _classic(tmp_path, monkeypatch, flag_on):
    from src.export import export_classic_barlist
    if flag_on:
        monkeypatch.setenv(VERT_JHOOK_FLAG, "1")
    else:
        monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    out = apply_parametric_solvers(copy.deepcopy(ROUTED), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    tmp_path.mkdir(parents=True, exist_ok=True)
    assert export_classic_barlist(recs, tmp_path)
    return json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]


def test_flag_off_structure_claims_nothing_about_unweighed_steel(tmp_path, monkeypatch):
    s = _classic(tmp_path, monkeypatch, flag_on=False)
    # every row has a weight, so the key is absent rather than an empty list
    assert "unweighed_marks" not in s
    assert s["total_weight_lb"] == round(s["fabrication_ready_weight_lb"]
                                         + s["withheld_weight_lb"], 2)


def test_flag_on_names_the_row_whose_weight_the_engine_never_established(tmp_path, monkeypatch):
    s = _classic(tmp_path, monkeypatch, flag_on=True)
    vert = next(b for b in s["bars"] if b["row"]["size"] == "#5")
    assert vert["weight_lb"] is None                      # no weight invented
    assert s["unweighed_marks"] == [vert["row"]["mark"]]
    # the three weights still balance over the rows that HAVE a weight
    assert s["total_weight_lb"] == round(s["fabrication_ready_weight_lb"]
                                         + s["withheld_weight_lb"], 2)
    # and the hook row contributed nothing to either bucket (not a settled zero)
    off = _classic(tmp_path / "off", monkeypatch, flag_on=False)
    assert s["withheld_weight_lb"] < off["withheld_weight_lb"]


def test_a_weightless_row_that_is_not_withheld_is_not_claimed_as_unweighed(tmp_path, monkeypatch):
    # unweighed_marks reports UNRESOLVED steel. A row with no weight and no
    # withholding record is not that, and must not be listed.
    from src.export import export_classic_barlist
    monkeypatch.delenv(VERT_JHOOK_FLAG, raising=False)
    out = apply_parametric_solvers(copy.deepcopy(ROUTED), None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "T", 1)
    for r in recs:
        p = r.classic_engine_row
        if p and p["row"]["size"] == "#3":
            p["weight_lb"], p["fabrication_withheld"] = None, None
    assert export_classic_barlist(recs, tmp_path)
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    assert "unweighed_marks" not in s
