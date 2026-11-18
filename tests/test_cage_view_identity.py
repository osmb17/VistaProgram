"""Repeated uploads of one pole-foundation drawing must give one engineering interpretation.

Production, PRO v21 (2026-11-08, job CN_20261108_211409_…, Opus 5.5): the same
"14 Foot Pole Base" sheet that a cached read reconstructed into ONE cage came
back as 3 refused cage candidates + 2 visible structures with 4 rows -- 4 #6
verticals twice, 3 + 6 #3 ties from the generic calculator, and a CUT-READY
5'-6" vertical (the printed 66") that bypassed the cage contract.

The model put cage_params on different passes this time. Five reads of one
foundation, Detail B:

  pass  structure_ref                                   kind          facts
  0011  "PLAN VIEW"                                     cage_params   NO.6 BARS 4 PLACES, 3" (TYP)
  0017  "Pole foundation detail (detail number not     cage_params   4-NO.6 66" LONG, both tie notes,
         visible in crop)"                                            12" + 4'-0", 2"/4" clears; dia "ddedit"
  0022  "B"                                             cage_params   24" BASE (different font, override?)
  0027  "Detail B"                                      callouts only 4 #6, (3) #3, #3 @12 -- dims 5-0 x 2-0
  0028  "Detail B - Plan View"                          callouts only 4 #6

#23 associated only structures carrying cage_params, by identical raw detail
strings ("B" != "Detail B"); none of the three cage candidates was solvable
alone, so none could absorb the others; the two callout-only passes went to the
generic calculator as two independent structures.

Rules checked here (general; no job-specific case):
  * detail identity is the detail identifier ("Detail B", "DET. B", "B",
    "Detail B - Plan View" -> B), not the raw string;
  * a callout-only read of the same identified detail is a VIEW of that cage:
    its callouts become evidence, never a second structure's rows;
  * a read with no identifier joins the page's single identified cage detail
    of the same kind when none of its facts contradict that detail; with two
    identified details, or any contradiction, it stays separate;
  * numbered drawing notes ("Note 1: TIES SHALL HAVE ... 135 DEGREE HOOK")
    printed on another view reach the cage's hooked-tie reader;
  * edited / override diameter text is UNRESOLVED (ring cut withheld);
  * a cage that still refuses keeps every view's callouts as withheld review
    evidence (nothing silently dropped, nothing cut-ready).
Nothing is merged because bar values match; identity comes from detail ids.
"""
from __future__ import annotations

import copy
import glob
import json
from pathlib import Path

import pytest

from src.parametric_dispatcher import apply_parametric_solvers

VERTS = "rule_cage_verticals"
RINGS = "rule_cage_hoops_standard"
NOTE1 = ("Note 1: TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND WITH A SIX-BAR DIAMETER BUT NOT LESS "
         "THAN 3 INCH EXTENSION THAT ENGAGES THE LONGITUDAL REINFORCEMENT AND PROJECTS INTO THE INTERIOR "
         "OF THE STIRRUP OR HOOP.")


def _dim(v, auth="DESIGN", src=""):
    return {"verbatim": v, "authority": auth, "source_ref": src, "approval_ref": "", "candidates": []}


def _page():
    p0011 = {"structure_ref": "PLAN VIEW", "structure_label": "Circular pole foundation (pier) - Plan View",
             "element_type": "pier", "plan_view_ref": "PLAN VIEW", "governing_detail_ref": None, "section_ref": None,
             "page_number": 1, "dimensions": {},
             "rebar_callouts": [{"quantity": 4, "bar_size": "#6", "bar_type": "fixed_qty", "location": "vertical bars",
                                 "evidence_text": "NO.6 BARS 4 PLACES"}],
             "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "PLAN VIEW",
                             "cage_depth": _dim("", "UNKNOWN", "Not shown on PLAN VIEW"),
                             "hole_diameter": _dim("", "UNKNOWN", "Not dimensioned on PLAN VIEW"),
                             "side_cover": _dim("3\" (TYP)", "DESIGN", "PLAN VIEW, printed leader at lower right bar"),
                             "vertical_bars": [{"bar_size": "#6", "spacing": None, "verbatim": "NO.6 BARS 4 PLACES",
                                                "evidence_view": "PLAN VIEW"}],
                             "rings": [], "notes": ["No ties, hoops or spirals are shown in plan view."],
                             "cover_notes": ["3\" (TYP) clear cover to vertical bars"]}}
    p0017 = {"structure_ref": "Pole foundation detail (detail number not visible in crop)",
             "structure_label": "Pole Foundation (drilled pier with anchor bolts)", "element_type": "drilled_pier_cage",
             "governing_detail_ref": None, "plan_view_ref": None, "section_ref": None, "page_number": 1,
             "dimensions": {},
             "rebar_callouts": [
                 {"quantity": 4, "bar_size": "#6", "bar_type": "fixed_qty", "location": "vertical cage bars",
                  "evidence_text": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"},
                 {"quantity": 3, "bar_size": "#3", "bar_type": "fixed_qty", "location": "ties within top 5in",
                  "evidence_text": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1."},
                 {"quantity": None, "bar_size": "#3", "bar_type": "grid", "spacing": "12in", "location": "ties, typical",
                  "evidence_text": "#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1."}],
             "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "Pole foundation",
                             "cage_depth": _dim("12\" + 4'-0\" (5'-0\" total)", "DESIGN",
                                                "Elevation, left-side printed vertical dims: 12\" above grade, 4'-0\" below grade"),
                             "hole_diameter": _dim("ddedit (illegible/placeholder)", "UNKNOWN",
                                                   "Elevation, bottom dimension label shows CAD placeholder text 'ddedit'"),
                             "top_clear": _dim("2\"", "DESIGN", "Elevation, 2\" from top of concrete to first tie"),
                             "bottom_clear": _dim("4\"", "DESIGN", "Elevation, 4\" from bottom of pier to bottom tie"),
                             "vertical_bars": [{"bar_size": "#6", "spacing": None, "evidence_view": "elevation leader callout",
                                                "verbatim": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"}],
                             "rings": [{"bar_size": "#3", "spacing": None, "evidence_view": "elevation leader callout",
                                        "verbatim": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1."},
                                       {"bar_size": "#3", "spacing": "12in", "evidence_view": "elevation leader callout",
                                        "verbatim": "#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1."}],
                             "notes": ["Note 1 is referenced for ties but is not visible in this crop."],
                             "cover_notes": ["Provide 2\" sand cover on ground wire before pouring foundation.",
                                             "Foundation to be formed 6\" below finished grade."]}}
    p0022 = {"structure_ref": "B", "structure_label": "Light Standard Foundation Detail (round, 24in base)",
             "element_type": "pier", "governing_detail_ref": "B", "plan_view_ref": None, "section_ref": None,
             "page_number": 1, "dimensions": {}, "rebar_callouts": [],
             "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "Light Standard Foundation",
                             "hole_diameter": {"verbatim": "24\" BASE", "authority": "UNKNOWN", "approval_ref": "",
                                               "source_ref": "Detail B, under the bottom width dimension line. It is in a "
                                                             "different font from the rest of the detail, so it may be an "
                                                             "override added after the CAD text.",
                                               "candidates": [{"verbatim": "ddedit", "authority": "UNKNOWN",
                                                               "source_ref": "CAD placeholder above"}]},
                             "vertical_bars": [], "rings": [], "notes": [NOTE1],
                             "cover_notes": ["A 2\" dimension appears at the right side near the top crop; its use is unclear."]}}
    p0027 = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (Detail B) - Section/Elevation",
             "element_type": "pier", "governing_detail_ref": "Detail B", "plan_view_ref": None, "section_ref": None,
             "page_number": 1, "dimensions": {"length": "5-0", "width": "2-0", "thickness": None, "footing_extension": None},
             "rebar_callouts": [
                 {"quantity": 4, "bar_size": "#6", "bar_type": "fixed_qty", "location": "pier vertical bars at quarter points",
                  "evidence_text": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS", "dim_b": "5-6"},
                 {"quantity": 3, "bar_size": "#3", "bar_type": "fixed_qty", "location": "pier ties within top 5 in of concrete",
                  "evidence_text": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1."},
                 {"quantity": None, "bar_size": "#3", "bar_type": "grid", "spacing": "12in", "location": "pier ties typical",
                  "evidence_text": "#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1."}]}
    p0028 = {"structure_ref": "Detail B - Plan View", "structure_label": "Light Standard Foundation - Plan View",
             "element_type": "pier", "governing_detail_ref": "Detail B", "plan_view_ref": "PLAN VIEW", "section_ref": None,
             "page_number": 1, "dimensions": {"length": None, "width": None, "thickness": None, "footing_extension": None},
             "rebar_callouts": [{"quantity": 4, "bar_size": "#6", "bar_type": "fixed_qty",
                                 "location": "vertical bars in round pier foundation, 3in cover typical",
                                 "evidence_text": "NO.6 BARS 4 PLACES; 3\" (TYP)"}]}
    boxes = [{"structure_ref": r, "structure_label": l, "element_type": t, "page_number": 1, "dimensions": {},
              "rebar_callouts": []}
             for r, l, t in (("N16 Oldcastle Ground Box Detail", "N16 Oldcastle Ground Box (Side View)", "vault"),
                             ("I. Electrical Power Ground Box", "Electrical Power Ground Box (Top View)", "unknown"))]
    return {"job_id": "t", "structures": [p0011, boxes[0], p0017, boxes[1], p0022, p0027, p0028]}


def _records(ex):
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "t", 1)]


def _solved(ex):
    return [s for s in ex["structures"] if s.get("parametric_plan")]


def _cage_refusals(ex):
    return [s for s in ex["structures"] if str((s.get("engine_refusal") or {}).get("plan_code") or "").startswith("CAGE")]


def _row(rows, rule):
    return next(c for c in rows if c["classic_engine_row"]["row"]["source_rule"] == rule)


def _tok(c):
    return (c["classic_engine_row"].get("fabrication_withheld") or {}).get("token")


# ── identity ─────────────────────────────────────────────────────────────────
def test_five_reads_of_detail_b_resolve_to_one_cage():
    ex = apply_parametric_solvers(_page(), None)
    solved = _solved(ex)
    assert len(solved) == 1, [s.get("structure_ref") for s in solved]
    assert _cage_refusals(ex) == [], [s["engine_refusal"]["reason"] for s in _cage_refusals(ex)]
    cv = solved[0]["cage_views"]
    views = cv["views"]
    # named by the drawing's identifier; the read chosen as primary keeps its own ref on record
    assert solved[0]["structure_ref"] == "Detail B"
    assert cv["primary_ref_as_read"].startswith("Pole foundation detail")
    assert sorted(v["structure_ref"] for v in views) == sorted(["PLAN VIEW", "B", "Detail B", "Detail B - Plan View"])
    assert {v["association"] for v in views} == {"single_identified_detail", "same_detail_reference",
                                                 "same_detail_reference_callouts_only"}
    # every other read of the detail is marked as a view and ships nothing of its own
    for s in ex["structures"]:
        if s is not solved[0] and s.get("structure_ref") in {v["structure_ref"] for v in views}:
            assert s.get("view_of") and not s.get("rebar_callouts"), s["structure_ref"]


def test_no_duplicate_families_and_no_generic_rows():
    recs = _records(apply_parametric_solvers(_page(), None))
    sixes = [r for r in recs if r["bar_size"] == "#6"]
    assert len(sixes) == 1 and str(sixes[0]["quantity"]) == "4"
    threes = [r for r in recs if r["bar_size"] == "#3"]
    assert len(threes) == 1, [(r["quantity"], r["location"]) for r in threes]     # one engine ring row, not 3 + 6
    assert all(r.get("classic_engine_row") for r in recs), "no generic-calculator rows for this cage"


def test_nothing_is_cut_ready_and_the_reasons_name_the_evidence():
    ex = apply_parametric_solvers(_page(), None)
    rows = _solved(ex)[0]["rebar_callouts"]
    verts, rings = _row(rows, VERTS), _row(rows, RINGS)
    assert _tok(verts) == "unverified_dimension"
    assert '66"' in verts["needs_review_reason"] and '54"' in verts["needs_review_reason"]   # printed vs computed
    assert _tok(rings) in ("unverified_dimension", "ring_lap_unconfirmed")
    assert "hole_diameter_ft" in rings["needs_review_reason"]                               # override / ddedit text
    for r in _records(ex):
        assert r["cut_length_final"] in (None, ""), (r["bar_size"], r["cut_length_final"])


def test_note_1_on_another_view_makes_the_ties_hooked():
    rows = _solved(apply_parametric_solvers(_page(), None))[0]["rebar_callouts"]
    rings = _row(rows, RINGS)
    assert rings["classic_engine_row"]["row"]["bend_type"] == "T13"
    assert rings["classic_engine_row"]["provenance"]["transverse_type"]["class"] == "OBSERVED"


def test_the_observed_plan_view_cover_wins_over_a_ground_wire_note():
    rows = _solved(apply_parametric_solvers(_page(), None))[0]["rebar_callouts"]
    pv = _row(rows, RINGS)["classic_engine_row"]["provenance"]["cover_in"]
    assert (pv["class"], pv["value"]) == ("OBSERVED", 3.0)


# ── never merge on bar values alone ──────────────────────────────────────────
def test_two_identified_details_keep_an_unidentified_read_separate():
    page = _page()
    det_c = copy.deepcopy(page["structures"][6])                      # a second foundation, Detail C
    det_c.update(structure_ref="Detail C - Plan View", structure_label="Light Standard Foundation C - Plan View",
                 governing_detail_ref="Detail C")
    page["structures"].append(det_c)
    ex = apply_parametric_solvers(page, None)
    unnamed = next(s for s in ex["structures"] if str(s.get("structure_ref")).startswith("Pole foundation detail"))
    assert not unnamed.get("view_of"), "ambiguous: two identified details on the page"
    c = next(s for s in ex["structures"] if s.get("structure_ref") == "Detail C - Plan View")
    assert not c.get("view_of") and c.get("rebar_callouts"), "Detail C is not absorbed into Detail B"


def test_a_contradicting_unidentified_read_is_not_absorbed():
    page = _page()
    page["structures"][2]["cage_params"]["vertical_bars"][0] = {
        "bar_size": "#8", "verbatim": "(8) #8 VERT", "evidence_view": "elevation"}    # different family
    ex = apply_parametric_solvers(page, None)
    unnamed = next(s for s in ex["structures"] if str(s.get("structure_ref")).startswith("Pole foundation detail"))
    assert not unnamed.get("view_of")


def test_callout_only_structures_without_a_shared_detail_id_are_untouched():
    page = _page()
    page["structures"][5]["structure_ref"] = "Detail D"
    page["structures"][5]["governing_detail_ref"] = "Detail D"
    ex = apply_parametric_solvers(page, None)
    d = next(s for s in ex["structures"] if s.get("structure_ref") == "Detail D")
    assert not d.get("view_of") and len(d["rebar_callouts"]) == 3


def test_a_cage_that_still_refuses_keeps_every_views_callouts_as_withheld_evidence():
    page = _page()
    for i in (0, 2, 4):                                              # remove every depth the drawing gives
        page["structures"][i]["cage_params"].pop("cage_depth", None)
    ex = apply_parametric_solvers(page, None)
    refused = _cage_refusals(ex)
    assert len(refused) == 1
    withheld = refused[0]["engine_refusal"]["withheld_callouts"]
    sizes = sorted(c["bar_size"] for c in withheld)
    assert sizes.count("#6") >= 1 and sizes.count("#3") >= 1, sizes
    assert all(r["cut_length_final"] in (None, "") for r in _records(ex))


# ── the exact production read (private; skipped when absent) ─────────────────
_JOB = Path("/Users/osmb/VistaSteel/_private_benchmark/p0_ucsb_2026-11-08/job_v21/"
            "CN_20261108_211409_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1")
_OLD = Path("/Users/osmb/VistaSteel/_private_benchmark/p0_ucsb_2026-11-08/job/"
            "CN_20261108_200834_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1")


def _saved_page(job: Path):
    structs = []
    for f in sorted(glob.glob(str(job / "debug/calls/*bar_takeoff*/response_parsed.json"))):
        for s in json.loads(Path(f).read_text()).get("structures", []):
            structs.append({**s, "page_number": 1})
    return {"job_id": "replay", "structures": structs}


@pytest.mark.parametrize("job", [_JOB, _OLD], ids=["v21_upload", "first_upload"])
def test_saved_production_reads_give_one_cage_with_three_withheld_rows(job):
    if not job.exists():
        pytest.skip("private production job not present")
    ex = apply_parametric_solvers(_saved_page(job), None)
    assert len(_solved(ex)) == 1 and _cage_refusals(ex) == []
    recs = _records(ex)
    assert sorted((r["bar_size"], str(r["quantity"])) for r in recs) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert all(r["cut_length_final"] in (None, "") for r in recs)


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
