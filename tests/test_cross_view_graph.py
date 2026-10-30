"""Phase 1 cross-view relationship graph: report-only.

Fixtures are saved model responses (no model calls), a hand transcription of
the SB3126 slab schedule, the G09 A_RECONCILED gold (as a reference, never as
drawing truth) and synthetic cases.
"""
import copy
import dataclasses
import json
import logging
from pathlib import Path

import pytest

from src.coordinate_frames import Frame
from src.cross_view_graph import (QuantityProvenance, build_graph, load_structures, parse_printed,
                                  REL_SAME, REL_ZONE, REL_CONFLICT, REL_DEFINED, REL_COMPLEMENT,
                                  REL_UNRESOLVED)

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures"
SB_SECTIONS = FX / "sb3126" / "page2_only_sections_vision.json"
SB_DETAIL1 = FX / "sb3126" / "phase3_detail1_vision.json"
SB_SCHEDULE = FX / "cross_view" / "sb3126_slab_schedule.json"
G09 = FX / "g09_tank_pad" / "vision_structure.json"
G09_GOLD = ROOT / "benchmark" / "gauntlet" / "gold" / "G09_sb3153_p1_tank_pad.json"
SYN = FX / "cross_view" / "synthetic_cases.json"


def _sb_graph():
    sched = json.loads(SB_SCHEDULE.read_text())
    return build_graph(structures_by_source=[("sb3126_p2_sections", 2, load_structures(SB_SECTIONS)),
                                             ("sb3126_p2_detail1", 2, load_structures(SB_DETAIL1))],
                       schedule_entries=[("sb3126_p2_schedule", 2, sched["entries"])])


def _g09_graph():
    gold = json.loads(G09_GOLD.read_text())
    return build_graph(structures_by_source=[("g09_p1", 1, load_structures(G09))],
                       reference=("G09_gold", "A_RECONCILED", gold["families"]))


def _syn(name):
    cases = json.loads(SYN.read_text())["cases"]
    return build_graph(structures_by_source=[("syn_" + name, 1, cases[name])])


class G:
    def __init__(self, graph):
        self.g = graph
        self.obs = {o["obs_id"]: o for o in graph["observations"]}

    def find(self, text, view=None, nth=None):
        hits = [o for o in self.g["observations"] if o["evidence_text"] == text
                and (view is None or (o["view_id"] or "").endswith(view))]
        if nth is not None:
            return hits[nth]
        assert len(hits) == 1, (text, view, len(hits))
        return hits[0]

    def rels(self, a, b=None, type=None):
        out = []
        for r in self.g["relationships"]:
            ids = {r["a"], r["b"]}
            if a["obs_id"] in ids and (b is None or b["obs_id"] in ids) and (type is None or r["type"] == type):
                out.append(r)
        return out

    def rel(self, a, b):
        rs = self.rels(a, b)
        assert len(rs) == 1, rs
        return rs[0]


@pytest.fixture(scope="module")
def sb():
    return G(_sb_graph())


@pytest.fixture(scope="module")
def g09():
    return G(_g09_graph())


# ------------------------------------------------------------------ observation identity

def test_sb3126_sections_have_established_views(sb):
    labels = {v["label"]: v["kind"] for v in sb.g["views"]}
    assert labels["SECTION B-B"] == "section" and labels["SECTION C-C"] == "section"
    assert labels["SLAB DIMENSIONS & REINFORCING SCHEDULE"] == "schedule"
    assert sb.g["summary"]["observations_without_view"] == 0


def test_observation_keeps_verbatim_evidence_and_field_sources(sb):
    o = sb.find('#6 1\'-6" x 1\'-5" @ 18"', "SECTION-B-B")
    assert o["page"] == 2 and o["structure_ref"] == "SECTION B-B"
    assert o["size"] == {"value": "#6", "source": "printed", "raw": None}
    assert o["spacing_in"]["value"] == 18.0 and o["spacing_in"]["source"] == "printed"
    assert o["printed_dims"] == ["1-6", "1-5"]
    assert o["model_notes"].startswith("L-bar")            # interpretation kept separately
    assert "printed_quantity" in o["unresolved"]            # nothing invented


def test_g09_multi_view_structure_does_not_get_a_guessed_view(g09):
    calls = [o for o in g09.g["observations"] if o["obs_kind"] == "callout"]
    assert calls and all(o["view_id"] is None for o in calls)
    assert all("view" in o["unresolved"] for o in calls)
    assert set(calls[0]["candidate_views"]) == {"PLAN VIEW", "TRANSVERSE SECTION"}
    assert g09.g["views"] == []


def test_size_inferred_by_model_is_not_marked_printed(g09):
    o = g09.find("34 MK 814 AT SIDE", nth=0)
    assert o["size"]["value"] == "#8" and o["size"]["source"] == "model"
    assert "size_printed" in o["unresolved"]


def test_crop_coordinates_are_not_promoted_to_page_without_a_frame(sb):
    o = sb.find('#8 CONT (TOTAL 3)', "SECTION-C-C")
    assert o["bbox"]["xywh"] == [700, 1050, 320, 160]
    assert o["bbox"]["page_relative"] is False
    assert o["bbox"]["frame_id"].startswith("unverified:")
    assert o["page_bbox"] is None


def test_page_bbox_only_from_a_verified_frame_chain():
    structs = json.loads(SYN.read_text())["cases"]["size_spacing_only_different_zones"][:1]
    page = Frame("page_1:raster", 2000, 1000, "PAGE_RASTER_PIXELS")
    crop = Frame("crop", 500, 500, "CROP_PIXELS", page, 2.0, 2.0, 100.0, 40.0)
    g = build_graph(structures_by_source=[("s", 1, structs)], frames={"s": crop})
    o = [x for x in g["observations"] if x["obs_kind"] == "callout"][0]
    assert o["bbox"]["xywh"] == [10, 10, 50, 10] and o["page_bbox"] == [120.0, 60.0, 100.0, 20.0]
    orphan = Frame("crop", 500, 500, "CROP_PIXELS")               # no page ancestor
    g = build_graph(structures_by_source=[("s", 1, structs)], frames={"s": orphan})
    assert [x for x in g["observations"] if x["obs_kind"] == "callout"][0]["page_bbox"] is None


def test_observation_ids_are_stable_and_unique():
    a, b = _sb_graph(), _sb_graph()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    ids = [o["obs_id"] for o in a["observations"]]
    assert len(ids) == len(set(ids))
    # two rows from one printed callout (EW mat) keep separate ids
    ew = [o for o in a["observations"] if o["evidence_text"] == '#6 @ 12" MAX EACH WAY'
          and o["view_id"].endswith("SECTION-B-B")]
    assert len(ew) == 2 and ew[0]["obs_id"] != ew[1]["obs_id"]


def test_printed_parser_reads_only_printed_tokens():
    p = parse_printed('#8 CONT (L="L"-6")')
    assert p["size"] == "#8" and p["length_expression"] == "L-6in" and "dims" not in p
    p = parse_printed("ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B ... TYP. 8 SPOTS")
    assert p["quantity"] == 4 and p["layer"] == "both" and p["multiplier"] == "TYP. 8 SPOTS"
    assert p["dims"] == ["8-0"]
    assert parse_printed("#5 X 15-4 TOP SUPPORT MK 512").get("layer") is None
    assert parse_printed("(A) BARS")["mark"] == "A"


# ------------------------------------------------------------------ SB3126 relationships

def test_sb3126_top_of_wall_8_is_a_cross_view_candidate_not_a_merge(sb):
    bb = sb.find('#8 CONT (L="L"-6")', "SECTION-B-B")
    cc = sb.find('#8 CONT (L="L"-6")', "SECTION-C-C")
    r = sb.rel(bb, cc)
    assert r["type"] == REL_SAME and r["confidence"] != "high"
    assert "same_printed_length_expression" in r["evidence"]["supports"]
    assert "candidate only" in " ".join(r["ambiguity"])


def test_sb3126_top_of_wall_8_vs_ledge_total_3_are_different_zones(sb):
    ledge = sb.find('#8 CONT (TOTAL 3)', "SECTION-C-C")
    for view in ("SECTION-B-B", "SECTION-C-C"):
        tow = sb.find('#8 CONT (L="L"-6")', view)
        assert sb.rel(tow, ledge)["type"] == REL_ZONE
    assert ledge["printed_quantity"]["value"] == 3


def test_sb3126_curb_cont_candidate_despite_clipped_text(sb):
    bb = sb.find("#6 CONT (BETWEEN CURB GA", "SECTION-B-B")
    cc = sb.find("#6 CONT (BETWEEN CURB GAPS)", "SECTION-C-C")
    r = sb.rel(bb, cc)
    assert r["type"] == REL_SAME and "same_printed_location_descriptor" in r["evidence"]["supports"]


def test_sb3126_two_c_c_6_u_bars_stay_separate_zones(sb):
    top = sb.find('#6 1\'-6" FULL HT. @ 12"', "SECTION-C-C")
    ledge = sb.find('#6 FULL HT. @ 12" 1\'-6"', "SECTION-C-C")
    r = sb.rel(top, ledge)
    assert r["type"] == REL_ZONE and r["rule"] == "R4_zone"


def test_sb3126_identical_full_ht_text_across_views_stays_unresolved(sb):
    bb = sb.find('#6 1\'-6" FULL HT. @ 12"', "SECTION-B-B")
    cc = sb.find('#6 1\'-6" FULL HT. @ 12"', "SECTION-C-C")
    r = sb.rel(bb, cc)
    assert r["evidence"]["text_equal"] is True
    assert r["type"] == REL_UNRESOLVED


def test_sb3126_each_way_mat_size_spacing_text_never_makes_a_family(sb):
    ew = [o for o in sb.g["observations"] if o["evidence_text"] == '#6 @ 12" MAX EACH WAY']
    for r in sb.g["relationships"]:
        if r["a"] in {o["obs_id"] for o in ew} and r["b"] in {o["obs_id"] for o in ew}:
            assert r["type"] in (REL_ZONE, REL_UNRESOLVED), r
    same_dir_cross = [r for r in sb.g["relationships"] if r["rule"] == "R1_R2_no_distinctive_support"]
    assert len(same_dir_cross) == 2


def test_sb3126_dowel_leg_conflict_preserves_both_readings(sb):
    bb = sb.find('#6 1\'-6" x 1\'-5" @ 18"', "SECTION-B-B")
    cc = sb.find('#6 1\'-3" @ 18" 1\'-6"', "SECTION-C-C")
    r = sb.rel(bb, cc)
    assert r["type"] == REL_CONFLICT
    assert sorted(map(tuple, [sorted(d) for d in r["evidence"]["printed_dims"]])) == \
        [("1-3", "1-6"), ("1-5", "1-6")]
    assert bb["printed_dims"] == ["1-6", "1-5"] and cc["printed_dims"] == ["1-3", "1-6"]


def test_sb3126_a_bars_defined_in_slab_schedule(sb):
    a = sb.find("(A) BARS", "DETAIL-1-B0-13-13-1")
    rs = sb.rels(a, type=REL_DEFINED)
    assert len(rs) == 1 and rs[0]["evidence"]["definition"] == '(A) BARS: #10 @ 6"'
    assert rs[0]["evidence"]["definition_source"] == "transcribed"
    assert a["size"]["value"] is None          # the definition is linked, not copied in


def test_sb3126_variable_L_link_flags_scope_ambiguity(sb):
    for view in ("SECTION-B-B", "SECTION-C-C"):
        tow = sb.find('#8 CONT (L="L"-6")', view)
        rs = sb.rels(tow, type=REL_COMPLEMENT)
        assert len(rs) == 1 and rs[0]["confidence"] == "low"
        assert rs[0]["evidence"]["definition"] == "\"L\": 22'-0\""
        assert rs[0]["ambiguity"]


# ------------------------------------------------------------------ G09 relationships

def test_g09_810_top_and_bottom_are_different_zones_never_same(g09):
    t = g09.find("34 MK 810 @12 (T)")
    b = g09.find("34 MK 810 @12 (B)")
    r = g09.rel(t, b)
    assert r["type"] == REL_ZONE and r["rule"] == "R3_layer" and r["confidence"] == "high"
    assert r["evidence"]["text_equal"] is False and r["evidence"]["layer_source"] == ["printed", "printed"]


def test_g09_814_two_sides_are_separate_locations(g09):
    s1, s2 = g09.find("34 MK 814 AT SIDE", nth=0), g09.find("34 MK 814 AT SIDE", nth=1)
    r = g09.rel(s1, s2)
    assert r["type"] == REL_ZONE and r["rule"] == "R4_location"
    assert s1["zone_position"]["value"] is None        # "top long side" is plan orientation


def test_g09_814_printed_34_vs_reconciled_6_is_kept_as_a_conflict(g09):
    for i in (0, 1):
        o = g09.find("34 MK 814 AT SIDE", nth=i)
        assert o["printed_quantity"]["value"] == 34
        rs = [r for r in g09.rels(o, type=REL_CONFLICT) if r["rule"] == "R_reference_quantity"]
        assert len(rs) == 1
        ev = rs[0]["evidence"]
        assert ev["printed_quantity"] == 34 and ev["reference_quantity"] == 6
        assert ev["printed_total_over_locations"] == 68 and ev["reference_trust"] == "A_RECONCILED"
        assert "reference is not drawing truth" in rs[0]["ambiguity"]


def test_g09_814_length_comes_from_a_plan_dimension(g09):
    o = g09.find("34 MK 814 AT SIDE", nth=0)
    rs = g09.rels(o, type=REL_COMPLEMENT)
    assert len(rs) == 1
    ev = rs[0]["evidence"]
    assert ev["dimension"]["name"] == "length" and ev["dimension"]["value"] == "33-5"
    assert ev["dimension"]["view_hint"] == "PLAN VIEW"
    assert ev["dimension_view"] is None and rs[0]["confidence"] == "low"


def test_g09_reference_agreement_bases(g09):
    o813 = g09.find("3 MK 813 AT SIDE", nth=0)
    r = [r for r in g09.rels(o813) if r["rule"] == "R_reference_mark"][0]
    assert r["evidence"]["agreement_basis"] == "total_over_locations"
    o615 = g09.find("12 MK 615 TYP. 8 SPOTS")
    r = [r for r in g09.rels(o615) if r["rule"] == "R_reference_mark"][0]
    assert r["evidence"]["agreement_basis"] == "printed_x_multiplier"
    o512 = g09.find("#5 X 15-4 TOP SUPPORT MK 512 STANDEES")
    assert [r["type"] for r in g09.rels(o512) if r["rule"].startswith("R_reference")] == [REL_UNRESOLVED]


def test_g09_tank_ab_count_scope_left_unresolved(g09):
    o = g09.find("ADD'L REBAR AT TANK AB'S 4#6 X 8-0 T&B ... TYP. 8 SPOTS")
    assert "count_scope" in o["unresolved"] and o["printed_quantity"]["value"] == 4
    assert o["model_quantity"] == 32                    # model's number kept, not adopted


def test_g09_marks_without_printed_size_are_listed_as_missing_definitions(g09):
    missing = {m["mark"] for m in g09.g["missing_definitions"]}
    assert {"810", "811", "813", "814", "615"} <= missing


# ------------------------------------------------------------------ synthetic

def test_synthetic_size_spacing_only_never_same_family():
    g = G(_syn("size_spacing_only_different_zones"))
    assert [r["type"] for r in g.g["relationships"]] == [REL_ZONE]


def test_synthetic_matching_text_and_zone_alone_is_unresolved():
    g = G(_syn("text_only_same_zone"))
    rs = g.g["relationships"]
    assert len(rs) == 1 and rs[0]["type"] == REL_UNRESOLVED and rs[0]["evidence"]["text_equal"] is True


def test_synthetic_same_mark_conflicting_dims():
    g = G(_syn("same_mark_conflicting_dims"))
    rs = g.g["relationships"]
    assert len(rs) == 1 and rs[0]["type"] == REL_CONFLICT
    assert sorted(sum(rs[0]["evidence"]["printed_dims"], [])) == ["3-0", "3-6"]


def test_synthetic_missing_view_is_not_guessed():
    g = G(_syn("missing_view"))
    o = g.find('#6 @ 10"', nth=0)
    assert o["view_id"] is None and "view" in o["unresolved"]
    rs = g.g["relationships"]
    assert len(rs) == 1 and rs[0]["type"] == REL_UNRESOLVED and rs[0]["rule"] == "R6_view_missing"


def test_synthetic_top_and_bottom_in_one_view():
    g = G(_syn("top_bottom_same_view"))
    rs = g.g["relationships"]
    assert len(rs) == 1 and rs[0]["type"] == REL_ZONE and rs[0]["rule"] == "R3_layer"


def test_synthetic_undefined_mark_is_reported_missing():
    g = _syn("undefined_mark")
    assert [m["mark"] for m in g["missing_definitions"]] == ["C"]
    assert not [r for r in g["relationships"] if r["type"] == REL_DEFINED]


def test_list_valued_text_fields_from_saved_responses_are_tolerated():
    # Shape seen in saved G06 responses: source_details is a list.
    struct = {"structure_ref": "DRILLED PIER", "source_details": ["TOP VIEW", "DRILLED PIER FOOTING-RBP section"],
              "dimensions": {"length": "3-0"},
              "rebar_callouts": [{"evidence_text": "#5 @ 12\"", "bar_size": "#5", "spacing": "12in",
                                  "location": ["pier", "vertical"], "bar_marks": []}]}
    before = copy.deepcopy(struct)
    g = build_graph(structures_by_source=[("x", 1, [struct])])
    assert struct == before and g["summary"]["callouts"] == 1


def test_no_relationship_ever_claims_identity_or_merges(sb, g09):
    for gr in (sb.g, g09.g):
        assert gr["report_only"] is True
        for r in gr["relationships"]:
            assert r["type"] != REL_SAME or r["confidence"] in ("medium", "low")
            assert "merge" not in r["evidence"]


# ------------------------------------------------------------------ quantity provenance contract

def test_quantity_provenance_defaults_add_nothing():
    q = QuantityProvenance(drawing_quantity=42, final_quantity=42)
    assert q.estimator_adjustment == 0 and q.validate() == []


def test_quantity_provenance_rejects_unexplained_or_inconsistent_adjustments():
    assert QuantityProvenance(drawing_quantity=42, estimator_adjustment=2, final_quantity=44).validate()
    ok = QuantityProvenance(drawing_quantity=42, estimator_adjustment=2, final_quantity=44,
                            adjustment_reason="edge bars", adjustment_source="dane")
    assert ok.validate() == []
    bad = QuantityProvenance(drawing_quantity=42, estimator_adjustment=2, final_quantity=45,
                             adjustment_reason="x", adjustment_source="dane")
    assert "final_quantity" in " ".join(bad.validate())
    assert QuantityProvenance(estimator_adjustment=1.5).validate()


def test_graph_carries_no_quantity_adjustments(sb, g09):
    for gr in (sb.g, g09.g):
        text = json.dumps(gr)
        assert "estimator_adjustment" not in text and "final_quantity" not in text


# ------------------------------------------------------------------ report-only invariance

def _barlist(struct_doc):
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records
    d = copy.deepcopy(struct_doc)
    if "structures" not in d:
        d = {"structures": [d]}
    d.setdefault("job_id", "R")
    res = apply_parametric_solvers(copy.deepcopy(d), None)
    return convert_barlist_to_records(generate_full_barlist(copy.deepcopy(res)), "R", 1)


@pytest.mark.parametrize("path", [G09, SB_SECTIONS, SB_DETAIL1])
def test_building_the_graph_does_not_change_the_barlist_or_export(path, tmp_path):
    from src.export import export_bar_takeoff
    logging.disable(logging.CRITICAL)
    try:
        doc = json.loads(path.read_text())
        before_doc = copy.deepcopy(doc)
        recs_before = _barlist(doc)
        (tmp_path / "before").mkdir()
        (tmp_path / "after").mkdir()
        export_bar_takeoff(recs_before, tmp_path / "before")
        structs = doc["structures"] if "structures" in doc else [doc]
        build_graph(structures_by_source=[("x", 1, structs)])
        assert doc == before_doc                                  # inputs untouched
        recs_after = _barlist(doc)
        export_bar_takeoff(recs_after, tmp_path / "after")
    finally:
        logging.disable(logging.NOTSET)
    dump = lambda r: r.model_dump() if hasattr(r, "model_dump") else dataclasses.asdict(r)
    assert len(recs_before) > 0
    assert [dump(r) for r in recs_before] == [dump(r) for r in recs_after]
    before = sorted(p.name for p in (tmp_path / "before").iterdir())
    assert before == sorted(p.name for p in (tmp_path / "after").iterdir())
    for name in before:
        assert (tmp_path / "before" / name).read_bytes() == (tmp_path / "after" / name).read_bytes()


def test_graph_module_is_not_wired_into_the_barlist_path():
    src = (ROOT / "src")
    text = (src / "cross_view_graph.py").read_text()
    for mod in ("bar_takeoff", "rebar_calculator", "pipeline", "parametric_dispatcher", "export"):
        assert "import %s" % mod not in text and "from .%s" % mod not in text and "from src.%s" % mod not in text
    for f in src.glob("*.py"):
        if f.name != "cross_view_graph.py":
            assert "cross_view_graph" not in f.read_text(), f.name
