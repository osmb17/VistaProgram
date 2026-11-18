"""Rack braces on a circular cage: a verified shop rule releases the row.

Vista's estimator confirmed (answers returned 2026-11-18, on eight circular
cage examples): rack braces are always added, 2 per cage, #4, 1'-0" legs,
and the middle ("gut") leg is the ring OD less two brace-bar diameters.
That is exactly what the engine already builds by default. Until now the row
was withheld as an unconfirmed shop default on every cage.

The rule lives in a registry with who / when / source. It releases only a row
that is exactly what the rule says; anything else stays withheld.
"""
from __future__ import annotations

import pytest

import src.shop_rules as shop_rules
from src.cage_engine import CLASSIC_ROW_KEY, SHOP_DEFAULT_TOKEN, solve_circular_cage
from src.param_solver_bridge import params_to_solver_dims


def _params(**kw):
    p = {"cage_depth": "10'-0\"", "hole_diameter": "2'-0\"",
         "vertical_bars": [{"bar_size": "#5", "verbatim": "(8) #5 VERT. REINF."}],
         "rings": [{"bar_size": "#3", "spacing": '12"', "verbatim": '#3 TIES @ 12" O.C.'}],
         "lap": '2\'-0" LAP', "top_clear": '3" CLR', "bottom_clear": '3" CLR',
         "side_cover": {"verbatim": '3" CLR', "authority": "DESIGN", "source_ref": "Section view"}}
    p.update(kw)
    return p


def _brace(dims_over=None):
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", _params())
    dims.update(dims_over or {})
    rows = solve_circular_cage(dims)
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_rack_braces")


def test_registry_rule_records_who_when_and_source():
    rule = shop_rules.verified_brace_rule()
    assert rule is not None
    assert rule.rule_id and rule.verified_by and rule.verified_on and rule.source
    assert (rule.count, rule.bar_size, rule.leg_in, rule.brace_type) == (2, "#4", 12.0, "U-bar")


def test_a_rule_without_its_confirmation_is_rejected():
    with pytest.raises(ValueError):
        shop_rules.ShopBraceRule(rule_id="X", verified_by="", verified_on="2026-11-18", source="s",
                                 count=2, bar_size="#4", leg_in=12.0, brace_type="U-bar")


def test_default_brace_row_is_released_under_the_verified_rule():
    payload = _brace()
    row = payload["row"]
    assert (row["qty"], row["size"], row["leg_a_in"], row["leg_g_in"]) == (2, "#4", 12.0, 12.0)
    assert row["leg_b_in"] == pytest.approx(18.0 - 2 * 0.5)          # gut = OD - 2 brace-bar diameters
    assert not payload.get("fabrication_withheld")
    rule = shop_rules.verified_brace_rule()
    assert payload["provenance"]["brace_count"]["rule_id"] == rule.rule_id
    assert any(rule.rule_id in r and rule.verified_by in r for r in payload["review_reasons"])


def test_without_a_verified_rule_the_row_is_still_withheld(monkeypatch):
    monkeypatch.setattr(shop_rules, "VERIFIED_SHOP_BRACE_RULES", ())
    w = _brace().get("fabrication_withheld")
    assert w and w["token"] == SHOP_DEFAULT_TOKEN and w["field"] == "brace_count"


def test_a_brace_that_is_not_what_the_rule_says_stays_withheld():
    # A 2'-0" leg that reached the engine without drawing evidence is not the confirmed 1'-0" practice.
    w = _brace({"brace_leg_in": 24.0, "_provenance": {"brace_leg_in": "COMPANY_STANDARD"}}).get("fabrication_withheld")
    assert w and w["token"] == SHOP_DEFAULT_TOKEN


def test_rectangular_cage_braces_are_not_covered():
    from src.cage_engine import _SHOP_DEFAULT_ROWS
    assert "rule_rect_cage_braces" in _SHOP_DEFAULT_ROWS                 # still a withheld shop default
    assert shop_rules.verified_brace_rule().applies_to == ("rule_cage_rack_braces",)


# ── the real pipeline on a saved production read, with the rule in force ───────
# Private gate, skipped when the saved production jobs are absent (nothing private is in Git).

def test_saved_production_read_keeps_the_brace_held_because_the_ring_od_was_not_read(tmp_path, monkeypatch):
    """On this pole base the production read did not settle the ring OD, so it
    (and the brace gut cut to it) runs on the engine default. The rule names the
    brace as confirmed practice and still does not release the cut."""
    from tests.test_page_cage_pipeline_replay import _JOBS, _replay
    _items, rows = _replay(_JOBS["upload_211409"], tmp_path, monkeypatch)
    by_size = {r["BarSize"]: r for r in rows}
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    for size in ("#3", "#4", "#6"):
        assert not by_size[size]["CutLengthFinal"], size
    reason = by_size["#4"]["NeedsReviewReason"]
    assert shop_rules.verified_brace_rule().rule_id in reason and "did not come from the drawing" in reason


# ── the rule vouches for the brace, not for the ring OD it is cut to ─────────────

def test_brace_stays_withheld_when_the_ring_od_is_not_a_drawing_fact():
    """Gut = OD - 2 bar diameters. A recorded read with a different cover gave a
    gut 2" longer; the rule must not release a brace cut to an OD nobody read."""
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", _params(side_cover=None))
    rows = solve_circular_cage(dims)
    payload = next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_rack_braces")
    assert payload["provenance"]["cover_in"]["class"] != "OBSERVED"        # the read really has no cover
    w = payload.get("fabrication_withheld")
    assert w and w["token"] == SHOP_DEFAULT_TOKEN
    assert "OD" in w["why"] and "cover" in w["why"]


# ── cover must be labelled as cover: a bare dimension is not verified cover ───────────

def _brace_with_cover(**cover):
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", _params(**cover)))
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_rack_braces")


@pytest.mark.parametrize("text", ['3" CLR.', '3" CLR', '3" CLEAR', '3" MIN. COVER', 'COVER = 3"', '3" clear side cover',
                                  '3" MINIMUM BETWEEN STEEL AND BELOW GRADE OUTSIDE OF CONCRETE'])
def test_labelled_cover_text_is_accepted(text):
    ok, _why = shop_rules.cover_is_labelled({"class": "OBSERVED", "value": 3.0, "verbatim": text})
    assert ok, text


@pytest.mark.parametrize("pv,why", [
    ({"class": "OBSERVED", "value": 2.0, "verbatim": '2"'}, "no cover"),                      # the misread
    ({"class": "OBSERVED", "value": 3.0, "verbatim": '3"'}, "no cover"),
    ({"class": "OBSERVED", "value": 2.0, "verbatim": 'PROVIDE 2" SAND COVER ON GROUND WIRE'}, "no cover"),
    ({"class": "OBSERVED", "value": 3.0, "verbatim": None, "evidence": 'PLAN VIEW: 3" (TYP)'}, "no cover"),
    ({"class": "INFERRED", "value": 3.0, "verbatim": None}, "no drawing text"),
    ({"class": "OBSERVED", "value": 3.0, "verbatim": '3" CLR',
      "candidates": [{"verbatim": '3" CLR'}, {"verbatim": '2" CLR'}]}, "conflict"),
    ({"class": "UNRESOLVED", "value": 3.0, "verbatim": '3" CLR'}, "not resolved"),
])
def test_unlabelled_missing_or_conflicting_cover_is_rejected(pv, why):
    ok, reason = shop_rules.cover_is_labelled(pv)
    assert not ok and why in reason


def test_cross_view_evidence_counts_when_it_is_labelled():
    ok, _ = shop_rules.cover_is_labelled({"class": "OBSERVED", "value": 3.0, "verbatim": None,
                                          "evidence": 'SECTION A: 3" CLR (replaces the primary view)'})
    assert ok


def test_a_bare_dimension_reported_as_cover_does_not_release_the_brace():
    """Recorded misread (pole base, another model): a bare 2" beside the foundation in the
    elevation was filed as the side cover, class OBSERVED / DESIGN. The ring OD came out 2"
    larger and the brace was released 2" long."""
    payload = _brace_with_cover(side_cover={"verbatim": '2"', "authority": "DESIGN",
                                            "source_ref": "elevation, dimension shown at side of foundation base"})
    assert payload["provenance"]["cover_in"]["class"] == "OBSERVED"       # the read does claim it
    w = payload.get("fabrication_withheld")
    assert w and w["token"] == SHOP_DEFAULT_TOKEN and w["field"] == "cover_in"
    assert '2"' in w["why"] and "not labelled" in w["why"]
    assert payload["row"]["leg_b_in"] == pytest.approx(20.0 - 1.0)        # geometry untouched: still shown, not released


def test_a_cover_from_a_general_notes_list_does_not_release_the_brace():
    w = _brace_with_cover(side_cover=None, cover_notes=['2"']).get("fabrication_withheld")
    assert w and w["field"] == "cover_in" and "no drawing text" in w["why"]


def test_labelled_cover_on_a_ring_cage_releases_the_brace():
    payload = _brace_with_cover()
    assert payload["provenance"]["cover_in"]["verbatim"] == '3" CLR'
    assert not payload.get("fabrication_withheld")


# ── spiral piers: the written 1'-0" leg conflicts with the reference barlists (2'-0") ─────

def _g06_brace():
    import copy
    import json
    from pathlib import Path
    fix = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"
    params = copy.deepcopy(json.loads(fix.read_text())["cage_params"])
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", params))
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["source_rule"] == "rule_cage_rack_braces")


def test_g06_cover_is_labelled_and_passes_the_cover_check():
    ok, _ = shop_rules.cover_is_labelled(_g06_brace()["provenance"]["cover_in"])
    assert ok                                                            # '3" CLR' in the section


def test_g06_brace_stays_withheld_while_the_leg_length_is_disputed():
    """The estimator wrote 1'-0" legs for this pier; his five reference barlists for the same
    pier family show 2'-0". Neither is taken as authoritative: the row stays a withheld
    shop default and says why."""
    payload = _g06_brace()
    assert "rule_id" not in payload["provenance"]["brace_count"]
    w = payload.get("fabrication_withheld")
    assert w and w["token"] == SHOP_DEFAULT_TOKEN
    assert any("1'-0\"" in r and "2'-0\"" in r for r in payload["review_reasons"])
    assert payload["row"]["leg_a_in"] == 12.0                             # engine geometry unchanged


def test_rule_scope_names_the_open_conflict():
    rule = shop_rules.verified_brace_rule()
    assert rule.excluded_transverse == ("Spiral",) and "2'-0\"" in rule.open_question
