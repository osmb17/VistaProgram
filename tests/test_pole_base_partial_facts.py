"""Pole-base cage read from a real drawing must not collapse to zero rows.

Real failure (PRO job on the UCSB "14 Foot Pole Base Detail" sheet, Opus 5.5,
2026-11-08): five cage candidates withheld, 12 rows withheld, ZERO bars. The
drawing's own text (LIGHT STANDARD FDN. DET. B and its PLAN VIEW):

    PLAN VIEW:   NO.6 BARS 4 PLACES
    SECTION:     4-NO.6 BARS 66" LONG AT QUARTER POINTS
                 (3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE, SEE NOTE 1.
                 #3 REBAR TIES AT 12" O.C. TYPICAL, SEE NOTE 1.
                 12" (above grade)   4'-0" (below grade)   2" top   4" bottom   3" (TYP)
                 ddedit ROUND / 24" BASE        (edited CAD text)
    NOTE 1:      TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND ...

Where the facts were lost on main 90d7253 (reproduced offline, no model call):
  * "4-NO.6 BARS" -> no count read (the count reader needs a "#") -> the whole
    cage refused: required facts missing ['vert_count'].
  * cage depth 5'-0" = 12" + 4'-0" labelled DESIGN -> a BLOCKING input problem
    -> the whole cage withheld before the engine ran.
  * "ddedit ROUND 24\" BASE" -> 24" taken as a verified hole diameter.
  * the printed 66" vertical length was never read; the engine's 54" would have
    shipped without a word.

The rules checked here: every bar family the drawing names stays in the
barlist with its size and printed count; a derived or edited dimension runs
UNRESOLVED and withholds only the cuts built on it; a printed length that
disagrees with the computed one is kept, both values shown, cut withheld;
complementary facts from the plan view and the section of the SAME detail are
combined, with each fact's view recorded; distinct foundations are not merged.
Nothing is invented: no count, no diameter, no cut length.
"""
from __future__ import annotations

import copy
import json

import pytest

from src.cage_engine import solve_circular_cage
from src.param_solver_bridge import _stated_count
from src.parametric_dispatcher import _cage_params_to_dims, apply_parametric_solvers

UNVERIFIED = "unverified_dimension"
NOTE1 = ("1. TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND WITH A SIX-BAR DIAMETER BUT NOT LESS "
         "THAN 3 INCH EXTENSION THAT ENGAGES THE LONGITUDAL REINFORCEMENT AND PROJECTS INTO THE INTERIOR "
         "OF THE STIRRUP OR HOOP.")
VERTS = {"bar_size": "#6", "verbatim": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS", "evidence_view": "SECTION"}
RINGS = [{"bar_size": "#3", "verbatim": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1.",
          "evidence_view": "SECTION"},
         {"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1.",
          "evidence_view": "SECTION"}]
SECTION = {
    "archetype": "drilled_shaft_cage", "structure_label": "LIGHT STANDARD FDN. DET. B",
    "cage_depth": {"verbatim": "12\" + 4'-0\"", "authority": "DESIGN",
                   "source_ref": "section: 12\" above finished grade plus 4'-0\" below (summed)"},
    "hole_diameter": {"verbatim": "24\" BASE", "authority": "DESIGN",
                      "source_ref": "section bottom: 'ddedit ROUND 24\" BASE' (edited text)"},
    "vertical_bars": [VERTS], "rings": copy.deepcopy(RINGS),
    "top_clear": {"verbatim": "2\"", "authority": "DESIGN"},
    "bottom_clear": {"verbatim": "4\"", "authority": "DESIGN"},
    "side_cover": {"verbatim": "3\" (TYP)", "authority": "DESIGN", "source_ref": "PLAN VIEW"},
    "notes": [NOTE1], "cover_notes": [],
}


def _tok(c):
    return (c["classic_engine_row"].get("fabrication_withheld") or {}).get("token")


def _by_rule(out, rule):
    return next(c for c in out if c["classic_engine_row"]["row"]["source_rule"] == rule)


# ── stage: structured extraction (bridge) ────────────────────────────────────
@pytest.mark.parametrize("text, n", [
    ("4-NO.6 BARS 66\" LONG AT QUARTER POINTS", 4),
    ("NO.6 BARS 4 PLACES", 4),
    ("4 - NO. 6 BARS", 4),
    ("(4) NO.6 VERT", 4),
    ("#6 BARS 4 PLACES", 4),
    ("NO.6 BARE SOLID COPPER GROUND WIRE", None),      # no count, and not rebar anyway
    ("#3 REBAR TIES AT 12\" O.C. TYPICAL", None),      # a spacing is never a count
])
def test_count_reads_no_dot_size_forms(text, n):
    assert _stated_count({"verbatim": text}) == n


def test_derived_and_edited_dimensions_are_unresolved_not_blocking():
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(SECTION))
    assert plan == "CAGE_DRILLED_PIER"
    assert info["blocking"] == [], "a derived or edited dimension must not block the whole cage"
    assert dims["_provenance"]["cage_depth_ft"] == "UNRESOLVED"
    assert dims["_provenance"]["hole_diameter_ft"] == "UNRESOLVED"
    assert "arithmetic" in dims["_evidence"]["cage_depth_ft"] or "derived" in dims["_evidence"]["cage_depth_ft"]
    assert "ddedit" in dims["_evidence"]["hole_diameter_ft"]
    assert dims["vert_count"] == 4 and dims["vert_bar_size"] == "#6"
    assert dims["_printed_vert_length_in"]["value"] == 66.0
    assert any("derived" in p or "arithmetic" in p for p in info["problems"])   # still a review item


# ── stage: contract + engine ─────────────────────────────────────────────────
def test_cage_runs_with_families_kept_and_cuts_withheld():
    dims, _, _ = _cage_params_to_dims(copy.deepcopy(SECTION))
    out = solve_circular_cage(dims)
    verts = _by_rule(out, "rule_cage_verticals")
    rings = _by_rule(out, "rule_cage_hoops_standard")
    assert (verts["quantity"], verts["bar_size"]) == (4, "#6")
    assert rings["bar_size"] == "#3" and rings["quantity"] and rings["classic_engine_row"]["row"]["bend_type"] == "T13"
    assert _tok(verts) == UNVERIFIED
    # the ring row is also withheld; the unstated lap is reported first (same order as the rect contract)
    assert _tok(rings) in (UNVERIFIED, "ring_lap_unconfirmed")
    why = verts["needs_review_reason"]
    assert "cage_depth_ft" in why and ("66" in why), why       # the derivation and the printed length are named
    assert "hole_diameter_ft" in rings["needs_review_reason"]
    assert not verts["classic_engine_row"]["dimension_authority"]["approval_ready"]


def test_printed_vertical_length_is_kept_beside_the_computed_one():
    """66\" printed vs 60 - 2 - 4 = 54\" computed: neither wins, both shown, cut withheld."""
    p = copy.deepcopy(SECTION)
    p["cage_depth"] = {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": "section overall"}
    p["hole_diameter"] = {"verbatim": "2'-0\"", "authority": "DESIGN"}
    out = solve_circular_cage(_cage_params_to_dims(p)[0])
    verts = _by_rule(out, "rule_cage_verticals")
    row = verts["classic_engine_row"]["row"]
    assert row["length_in"] == 54.0                           # the engine value is not overwritten
    assert _tok(verts) == UNVERIFIED
    assert "66" in verts["needs_review_reason"] and "54" in verts["needs_review_reason"]
    rings = _by_rule(out, "rule_cage_hoops_standard")
    assert _tok(rings) in (None, "ring_lap_unconfirmed")      # the ring row is not touched by a vertical conflict


def test_printed_vertical_length_that_agrees_is_evidence_not_a_flag():
    p = copy.deepcopy(SECTION)
    p["cage_depth"] = {"verbatim": "6'-0\"", "authority": "DESIGN"}
    p["hole_diameter"] = {"verbatim": "2'-0\"", "authority": "DESIGN"}
    p["top_clear"], p["bottom_clear"] = {"verbatim": "3\""}, {"verbatim": "3\""}
    out = solve_circular_cage(_cage_params_to_dims(p)[0])
    verts = _by_rule(out, "rule_cage_verticals")
    assert verts["classic_engine_row"]["row"]["length_in"] == 66.0
    assert _tok(verts) is None
    assert "66" in (verts["classic_engine_row"]["provenance"].get("vert_length_in") or {}).get("evidence", "")


# ── stage: cross-view association (dispatcher) ───────────────────────────────
def _page():
    """The page as a read would split it: the section (full facts), the plan view
    (count and cover only), the two precast ground-box details, and a second,
    distinct foundation that happens to share the bar notes."""
    section = {"structure_ref": "LIGHT STANDARD FDN. DET. B", "structure_label": "Light standard foundation, detail B",
               "element_type": "pier", "page_number": 1, "plan_view_ref": "PLAN VIEW", "section_ref": "DET. B",
               "dimensions": {"length": "2-0", "width": "2-0", "thickness": "5-0"}, "rebar_callouts": [],
               "cage_params": copy.deepcopy(SECTION)}
    section["cage_params"]["vertical_bars"] = [{"bar_size": "#6", "verbatim": "NO.6 BARS, 66\" LONG AT QUARTER POINTS",
                                                "evidence_view": "SECTION"}]   # count NOT in this view's text
    plan = {"structure_ref": "LIGHT STANDARD FDN. DET. B", "structure_label": "Plan view, light standard foundation",
            "element_type": "pier", "page_number": 1, "plan_view_ref": "PLAN VIEW", "section_ref": "DET. B",
            "dimensions": {}, "rebar_callouts": [],
            "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "PLAN VIEW",
                            "vertical_bars": [{"bar_size": "#6", "verbatim": "NO.6 BARS 4 PLACES", "evidence_view": "PLAN VIEW"}],
                            "rings": [], "side_cover": {"verbatim": "3\" (TYP)", "authority": "DESIGN"},
                            "notes": [], "cover_notes": []}}
    boxes = [{"structure_ref": f"N16 Oldcastle Ground Box Detail ({k})", "structure_label": f"{k} ground box",
              "element_type": "ground_box", "page_number": 1, "dimensions": {"length": "1-6", "width": "1-0"},
              "rebar_callouts": []} for k in ("Electrical Power", "Data/Camera")]
    other = {"structure_ref": "LIGHT STANDARD FDN. DET. C", "structure_label": "Light standard foundation, detail C",
             "element_type": "pier", "page_number": 1, "plan_view_ref": "PLAN VIEW", "section_ref": "DET. C",
             "dimensions": {}, "rebar_callouts": [],
             "cage_params": {**copy.deepcopy(SECTION), "structure_label": "LIGHT STANDARD FDN. DET. C",
                             "cage_depth": {"verbatim": "8'-0\"", "authority": "DESIGN"},
                             "hole_diameter": {"verbatim": "3'-0\"", "authority": "DESIGN"}}}
    return {"job_id": "t", "structures": [plan, section, *boxes, other]}


def test_plan_and_section_of_one_detail_are_combined_once():
    out = apply_parametric_solvers(_page(), None)
    s = out["structures"]
    solved = [x for x in s if x.get("parametric_plan") == "CAGE_DRILLED_PIER"]
    assert [x["structure_ref"] for x in solved] == ["LIGHT STANDARD FDN. DET. B", "LIGHT STANDARD FDN. DET. C"]
    det_b = solved[0]
    verts = _by_rule(det_b["rebar_callouts"], "rule_cage_verticals")
    assert verts["quantity"] == 4, "the count printed on the PLAN VIEW completes the section's family"
    assert "PLAN VIEW" in json.dumps(det_b["cage_params"].get("_views") or det_b.get("cage_views")), \
        "each borrowed fact records the view it came from"
    plan = next(x for x in s if x["structure_label"].startswith("Plan view"))
    assert not plan.get("rebar_callouts") and not plan.get("engine_refusal")
    assert plan.get("view_of") == "LIGHT STANDARD FDN. DET. B"
    # distinct foundation (DET. C) keeps its own depth: not merged
    det_c = solved[1]
    assert det_c["rebar_callouts"] and det_c["cage_params"]["cage_depth"]["verbatim"] == "8'-0\""
    # precast ground boxes: untouched, no cage item
    for b in s:
        if b["element_type"] == "ground_box":
            assert not b.get("rebar_callouts") and (b.get("engine_refusal") or {}).get("plan_code") is None


def test_conflicting_view_values_are_not_merged():
    page = _page()
    page["structures"][0]["cage_params"]["cage_depth"] = {"verbatim": "6'-0\"", "authority": "DESIGN"}
    out = apply_parametric_solvers(page, None)
    det_b = next(x for x in out["structures"] if x["structure_ref"] == "LIGHT STANDARD FDN. DET. B"
                 and isinstance(x.get("cage_views"), dict))
    conflicts = det_b["cage_views"]["conflicts"]
    assert any(c["field"] == "cage_depth_ft" and c["view"] == "PLAN VIEW" for c in conflicts), conflicts
    assert det_b["cage_params"]["cage_depth"]["verbatim"] == "12\" + 4'-0\"", "no verbatim is rewritten"
    # the cage still runs (families kept) but nothing built on the depth is cut-ready,
    # and the reason names both views and both values
    verts = _by_rule(det_b["rebar_callouts"], "rule_cage_verticals")
    assert _tok(verts) == UNVERIFIED
    why = verts["needs_review_reason"]
    assert "PLAN VIEW" in why and "6.0" in why and "5.0" in why, why
    pv = verts["classic_engine_row"]["provenance"]["cage_depth_ft"]
    assert len(pv["candidates"]) == 2, "both observations are kept on the contract"


def test_an_inferred_view_value_never_contests_an_observed_one():
    """Real read: a clipped-section fragment inferred 2\" cover from "2\" sand cover on
    the ground wire"; the primary prints 3\" (TYP). An inference from another view
    is not a competing observation: no conflict, cover stays 3\" OBSERVED, the
    inference is recorded as ignored."""
    page = _page()
    plan, section = page["structures"][0], page["structures"][1]
    # the primary prints its cover; the other view only has a note the bridge would infer from
    section["cage_params"]["side_cover"] = {"verbatim": "3\" (TYP)", "authority": "DESIGN", "source_ref": "PLAN VIEW leader"}
    plan["cage_params"].pop("side_cover", None)
    plan["cage_params"]["cover_notes"] = ["2\" sand cover on the ground wire before pouring"]
    out = apply_parametric_solvers(page, None)
    det_b = next(x for x in out["structures"] if isinstance(x.get("cage_views"), dict))
    cv = det_b["cage_views"]
    assert cv["conflicts"] == [], cv["conflicts"]
    assert cv.get("ignored_inferred") and cv["ignored_inferred"][0]["field"] == "cover_in"
    rings = _by_rule(det_b["rebar_callouts"], "rule_cage_hoops_standard")
    pv = rings["classic_engine_row"]["provenance"]["cover_in"]
    assert (pv["class"], pv["value"]) == ("OBSERVED", 3.0)
    assert "disagree" not in rings["needs_review_reason"] and "competing values" not in rings["needs_review_reason"]


# ── full chain: records exist, nothing fabricated ────────────────────────────
def test_full_chain_yields_rows_not_an_empty_job():
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    out = apply_parametric_solvers(_page(), None)
    refusals = [s["engine_refusal"] for s in out["structures"] if isinstance(s.get("engine_refusal"), dict)
                and str(s["engine_refusal"].get("plan_code") or "").startswith("CAGE")]
    assert refusals == [], "no cage on this page is refused outright"
    recs = [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)]
    det_b = [r for r in recs if "DET. B" in str(r.get("structure_ref"))]
    assert {(r["bar_size"], str(r["quantity"])) for r in det_b} >= {("#6", "4")}
    assert any(r["bar_size"] == "#3" for r in det_b)
    assert sum(1 for r in det_b if r["bar_size"] == "#6") == 1, "the plan view adds no duplicate vertical family"
    for r in det_b:
        if r["bar_size"] in ("#6", "#3"):
            assert r["cut_length_final"] in (None, ""), (r["bar_size"], r["cut_length_final"])
            reason = r["needs_review_reason"] or ""
            assert "cage_depth_ft" in reason, reason               # the derived depth is named on every dependent row
            if r["bar_size"] == "#6":
                assert UNVERIFIED in reason and "66" in reason


# ── the real five-pass shape (synthetic text; no model prose) ────────────────
# The production job read this one-page sheet in five passes, each returning a
# cage structure for the SAME foundation: a page pass that saw only the PLAN
# VIEW, a cropped pass of the section with its title clipped, a page pass of
# "Detail B" cropped at the top with no bars, a crop of the plan view labelled
# "Detail B … (Plan View)" quoting the ties "from page context", and a crop of
# the "Detail B" elevation with every fact. Two ground-box details had no bars.
def _vision(size, qty, loc, **kw):
    return {"bar_size": size, "quantity": qty, "bar_type": "fixed_qty", "location": loc, **kw}


def _real_shape_page(clipped_depth="12\" + 4'-0\""):
    base = {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": []}
    plan_page = {"structure_ref": "PLAN VIEW", "structure_label": "Circular pole foundation with anchor bolts",
                 "element_type": "drilled_pier_cage", "page_number": 1, "plan_view_ref": "PLAN VIEW", "dimensions": {},
                 "rebar_callouts": [_vision("#6", 4, "vertical cage bars")],
                 "cage_params": {**base, "structure_label": "PLAN VIEW",
                                 "cage_depth": {"verbatim": "not shown", "authority": "UNKNOWN"},
                                 "hole_diameter": {"verbatim": "not shown", "authority": "UNKNOWN"},
                                 "vertical_bars": [{"bar_size": "#6", "verbatim": "NO.6 BARS 4 PLACES", "evidence_view": "PLAN VIEW"}],
                                 "rings": [], "side_cover": {"verbatim": "3\" (TYP)", "authority": "DESIGN"},
                                 "notes": ["No hoops or spirals are shown on the plan view"]}}
    clipped = {"structure_ref": "Pole Foundation Section (detail title clipped)", "structure_label": "Pole foundation section",
               "element_type": "drilled_pier_cage", "page_number": 1, "dimensions": {},
               "rebar_callouts": [_vision("#6", 4, "vertical cage bars", length="5-6"), _vision("#3", 3, "top ties"),
                                  _vision("#3", None, "typical ties", spacing="12in")],
               "cage_params": {**base, "structure_label": "Pole Foundation Section",
                               "cage_depth": {"verbatim": clipped_depth, "authority": "DESIGN", "source_ref": "section, 12\" and 4'-0\" summed"},
                               "hole_diameter": {"verbatim": "ddedit", "authority": "UNKNOWN", "source_ref": "garbled CAD field"},
                               "vertical_bars": [VERTS], "rings": copy.deepcopy(RINGS),
                               "top_clear": {"verbatim": "2\"", "authority": "DESIGN"},
                               "bottom_clear": {"verbatim": "4\"", "authority": "DESIGN"},
                               "cover_notes": ["2\" sand cover on ground wire below foundation"]}}
    detail_b_empty = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (round pier)",
                      "element_type": "pier", "page_number": 1, "governing_detail_ref": "B", "dimensions": {}, "rebar_callouts": [],
                      "cage_params": {**base, "structure_label": "Detail B",
                                      "cage_depth": {"verbatim": "", "authority": "UNKNOWN", "source_ref": "cropped at top"},
                                      "hole_diameter": {"verbatim": "24\" BASE", "authority": "UNKNOWN", "source_ref": "different font, possible later edit"},
                                      "vertical_bars": [], "rings": [], "side_cover": {"verbatim": "2\"", "authority": "DESIGN"},
                                      "notes": [NOTE1]}}
    plan_crop = {"structure_ref": "Detail B - LIGHT STANDARD FDN. DET. (Plan View)", "structure_label": "Light Standard Foundation (round pier)",
                 "element_type": "pier", "page_number": 1, "plan_view_ref": "PLAN VIEW", "governing_detail_ref": "Detail B", "dimensions": {},
                 "rebar_callouts": [_vision("#6", 4, "vertical cage bars"), _vision("#3", 3, "ties - top zone"),
                                    _vision("#3", None, "ties - typical", spacing="12in")],
                 "cage_params": {**base, "structure_label": "Detail B plan view",
                                 "cage_depth": {"verbatim": "not shown in plan view crop", "authority": "UNKNOWN"},
                                 "hole_diameter": {"verbatim": "ROUND 24in BASE", "authority": "UNKNOWN", "source_ref": "garbled text above suggests the diameter was edited"},
                                 "vertical_bars": [{"bar_size": "#6", "verbatim": "NO.6 BARS 4 PLACES", "evidence_view": "PLAN VIEW"}],
                                 "rings": [{"bar_size": "#3", "verbatim": "(3) #3 ties within top 5in", "evidence_view": "Detail B elevation (page context, not in crop)"},
                                           {"bar_size": "#3", "spacing": "12in", "verbatim": "#3 ties at 12in O.C. TYPICAL", "evidence_view": "Detail B elevation (page context, not in crop)"}],
                                 "side_cover": {"verbatim": "3\" (TYP)", "authority": "DESIGN"}}}
    elevation = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (round pier)",
                 "element_type": "pier", "page_number": 1, "governing_detail_ref": "Detail B", "dimensions": {},
                 "rebar_callouts": [_vision("#6", 4, "vertical bars at quarter points", length="5-6"),
                                    _vision("#3", 3, "ties within top 5in"), _vision("#3", None, "ties at 12in O.C.", spacing="12in")],
                 "cage_params": {**base, "structure_label": "Detail B elevation",
                                 "cage_depth": {"verbatim": "12\" + 4'-0\"", "authority": "DESIGN", "source_ref": "elevation, 12\" above grade, 4'-0\" below"},
                                 "hole_diameter": {"verbatim": "24\" ROUND BASE", "authority": "UNKNOWN", "source_ref": "'24\" BASE' beneath garbled overlay text, appears edited"},
                                 "vertical_bars": [dict(VERTS, evidence_view="Detail B elevation leader")],
                                 "rings": [dict(r, evidence_view="Detail B elevation leader") for r in RINGS],
                                 "top_clear": "2\"", "bottom_clear": "4\"",
                                 "notes": [NOTE1], "cover_notes": ["2\" from the top of concrete to the first tie",
                                                                   "2\" sand cover on the ground wire at the base"]}}
    boxes = [{"structure_ref": "N16", "structure_label": "N16 Oldcastle Ground Box Detail (Side View)", "element_type": "vault",
              "page_number": 1, "governing_detail_ref": "N16", "dimensions": {}, "rebar_callouts": []},
             {"structure_ref": "Data/Camera Ground Box", "structure_label": "Data/Camera Ground Box (Top View)", "element_type": "unknown",
              "page_number": 1, "dimensions": {}, "rebar_callouts": []}]
    return {"job_id": "t", "structures": [plan_page, boxes[0], clipped, detail_b_empty, boxes[1], plan_crop, elevation]}


def _solve_page(page):
    from src.bar_takeoff import convert_barlist_to_records
    from src.engine_review import reconcile_withheld_cages
    from src.rebar_calculator import generate_full_barlist
    out = apply_parametric_solvers(page, None)
    review = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in out["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "t", 1)
    bars, review = reconcile_withheld_cages(recs, review)
    return out, [r.model_dump() for r in bars], review


def test_five_passes_of_one_foundation_become_one_cage():
    out, bars, review = _solve_page(_real_shape_page())
    cages = [s for s in out["structures"] if s.get("parametric_plan") == "CAGE_DRILLED_PIER"]
    assert len(cages) == 1 and cages[0]["structure_label"].startswith("Light Standard Foundation")
    assert cages[0]["cage_params"]["structure_label"] == "Detail B elevation", "the view with parsed facts is primary"
    views = {v["structure_ref"]: v["association"] for v in cages[0]["cage_views"]["views"]}
    # (2026-11-08, pro/cage-view-identity: the clipped section names no identifier and
    #  the page has exactly one identified detail, so it now joins by that rule first;
    #  same cage, same rows. PLAN VIEW states a cover that differs from Detail B's
    #  printed 2", so only the fragment rule against the solved cage takes it.)
    assert views == {"PLAN VIEW": "same_facts_fragment",
                     "Pole Foundation Section (detail title clipped)": "single_identified_detail",
                     "Detail B": "same_detail_reference",
                     "Detail B - LIGHT STANDARD FDN. DET. (Plan View)": "same_detail_reference"}
    assert [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")] == [], "no cage refusal remains"
    # the printed 3" (TYP) cover replaces the 2" sand-cover inference
    assert cages[0]["cage_views"]["facts_from_views"]["cover_in"] == {"view": "PLAN VIEW", "value": 3.0, "replaced_inferred": 2.0}
    assert sorted((b["quantity"], b["bar_size"]) for b in bars) == sorted([("4", "#6"), ("7", "#3"), ("2", "#4")]) or \
        sorted((str(b["quantity"]), b["bar_size"]) for b in bars) == sorted([("4", "#6"), ("7", "#3"), ("2", "#4")])
    for b in bars:
        assert b["cut_length_final"] in (None, ""), (b["bar_size"], b["cut_length_final"])


def test_demoted_views_vision_callouts_never_reach_the_barlist():
    """Before the fix a demoted view kept its model callouts and the calculator
    shipped them: 4 #6 with cut 5-6 from a callout, beside the engine rows."""
    out, bars, _ = _solve_page(_real_shape_page())
    assert not any("5-6" in str(b.get("cut_length_final") or "") for b in bars)
    assert sum(1 for b in bars if b["bar_size"] == "#6") == 1
    for s in out["structures"]:
        if s.get("view_of"):
            assert s["rebar_callouts"] == []
    kept = [v["model_callouts"] for v in next(s for s in out["structures"] if s.get("cage_views"))["cage_views"]["views"]]
    assert any(c.get("length") == "5-6" for cs in kept for c in cs), "the view's callouts are kept as evidence"


def test_fragment_with_a_differing_value_stays_separate():
    out, _, review = _solve_page(_real_shape_page(clipped_depth="6'-0\""))
    clipped = next(s for s in out["structures"] if s["structure_ref"].startswith("Pole Foundation Section"))
    assert not clipped.get("view_of")
    assert (clipped.get("engine_refusal") or {}).get("status") == "ENGINE_REFUSED"     # hole diameter unreadable
    assert sum(1 for s in out["structures"] if s.get("parametric_plan") == "CAGE_DRILLED_PIER") == 1


def test_negated_spiral_note_does_not_make_a_spiral():
    from src.param_solver_bridge import _cage_extras
    ex = _cage_extras({"vertical_bars": [{"bar_size": "#6", "verbatim": "NO.6 BARS 4 PLACES"}], "rings": [],
                       "notes": ["No hoops or spirals are shown on the plan view; check the elevation"]})
    assert ex.get("transverse_type") != "Spiral"
    ex2 = _cage_extras({"vertical_bars": [], "rings": [], "notes": ["Spiral requires 1 1/2 turns at top and bottom"]})
    assert ex2.get("transverse_type") == "Spiral"


def test_a_plan_view_item_does_not_own_detail_b_rows():
    from src.engine_review import reconcile_withheld_cages, same_structure
    item = {"page_number": 1, "structure_ref": "PLAN VIEW", "structure_label": "Circular pole foundation",
            "status": "ENGINE_REFUSED", "plan_code": "CAGE_DRILLED_PIER", "withheld_callouts": [{"bar_size": "#6"}]}
    assert not same_structure(item, 1, "Detail B - LIGHT STANDARD FDN. DET. (Plan View)", "Light Standard Foundation (round pier)")
    assert same_structure(item, 1, "PLAN VIEW", "Circular pole foundation")           # identity still matches
    bar = {"page_number": 1, "structure_ref": "Detail B - LIGHT STANDARD FDN. DET. (Plan View)",
           "structure_label": "Light Standard Foundation (round pier)", "bar_size": "#6", "quantity": 4}
    kept, items = reconcile_withheld_cages([bar], [item])
    assert kept == [bar] and not items[0].get("cross_pass_rows")


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
