"""What a cage extent reading measures (src/cage_dimension_referent.py), end to end.

Every input here is synthetic: typed cage_params built to break one general rule, never a
copy of a customer drawing. The reading strings in ``test_recorded_reading_shapes`` keep the
SHAPE of what three model providers wrote for G06 / G07 on 2026-11-11.

Each case must either reach the supported result or keep the uncertainty and withhold the
cut lengths built on it. Cases marked "existing guard" pin behaviour that was already safe.
"""
from __future__ import annotations

import copy

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.cage_dimension_referent import read_dimensions, resolve_cage_extents, resolve_extent
from src.engine_review import reconcile_withheld_cages
from src.param_extract import normalize_dim, validate_params_instance
from src.parametric_dispatcher import apply_parametric_solvers, associate_cage_views
from src.rebar_calculator import generate_full_barlist


def _circ(ref, **cp):
    base = {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": [],
            "cage_depth": {"verbatim": "20'-0\"", "authority": "DESIGN"},
            "hole_diameter": {"verbatim": "3'-0\"", "authority": "DESIGN"},
            "top_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
            "bottom_clear": {"verbatim": "3\" CLR", "authority": "DESIGN"},
            "side_cover": {"verbatim": "3\" CLR", "authority": "DESIGN"}, "lap": "LAP 1'-6\"",
            "vertical_bars": [{"bar_size": "#6", "verbatim": "(12) #6 VERT", "evidence_view": "SECTION"}],
            "rings": [{"bar_size": "#4", "spacing": "12\"", "verbatim": "#4 RINGS @ 12\" O.C.", "evidence_view": "SECTION"}]}
    base.update(cp)
    return {"structure_label": f"Drilled pier cage {ref}", "structure_ref": ref, "element_type": "pier",
            "page_number": 1, "dimensions": {}, "rebar_callouts": [], "cage_params": base}


def _rect(ref, **cp):
    base = {"archetype": "rectangular_cage", "notes": [], "cover_notes": [], "section_width": "2'-6\"",
            "section_depth": "2'-6\"", "cage_length": {"verbatim": "5'-3\"", "authority": "DESIGN"},
            "top_clear": "3\"", "bottom_clear": "3\"", "side_cover": "3\"", "tie_ear": "4\"",
            "longitudinal_bars": [{"bar_size": "#6", "verbatim": "(12) #6 VERT", "evidence_view": "SECTION"}],
            "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": "#4 CLOSED TIES @ 12\" O.C.",
                      "evidence_view": "SECTION"}]}
    base.update(cp)
    return {"structure_label": f"Pier cage {ref}", "structure_ref": ref, "element_type": "pier", "page_number": 1,
            "dimensions": {}, "rebar_callouts": [], "cage_params": base}


def _run(structs, associate=False):
    """The cage path as the page pass runs it: (solved structures, rows, refusals)."""
    structs = copy.deepcopy(structs)
    if associate:
        structs = associate_cage_views(structs)
    ex = apply_parametric_solvers({"structures": structs}, None)
    review = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    solved = [s for s in ex["structures"] if not s.get("view_of")]
    recs = convert_barlist_to_records(generate_full_barlist({**ex, "structures": solved}), "t", 1)
    bars, review = reconcile_withheld_cages(recs, review)
    rows = []
    for b in bars:
        d = b.model_dump()
        rows.append({"ref": d.get("structure_ref"), "qty": d.get("quantity"), "size": d.get("bar_size"),
                     "shape": d.get("bar_shape"), "cut": d.get("cut_length_final") or "",
                     "est": d.get("estimated_cut_length"), "reason": d.get("needs_review_reason") or "",
                     "withheld": ((d.get("classic_engine_row") or {}).get("fabrication_withheld") or {}).get("token")})
    return ex["structures"], rows, review


def _row(rows, shape, ref=None):
    return next(r for r in rows if r["shape"] == shape and (ref is None or r["ref"] == ref))


# ── the reader ────────────────────────────────────────────────────────────────

def test_first_match_parsing_blends_two_dimensions_and_the_referent_reader_does_not():
    """The defect: one number assembled from two different dimensions."""
    text = "24\" MIN EMBED, 5'-3\" pier"
    assert normalize_dim(text) == 84.0                     # 5 ft from one dimension + 24 in from the other
    rec = resolve_extent("cage_length", text)
    assert rec["status"] == "single" and rec["runs_on"]["value_in"] == 63.0
    assert rec["related"] == ["24\" (24\" MIN EMBED)"]


@pytest.mark.parametrize("text,values", [
    ("5ft 3in", [63.0]), ("10ft", [120.0]), ("2'-8 1/2\"", [32.5]), ("66\" LONG", [66.0]), ("20'", [240.0]),
    ("11-0", []), ("NOT SHOWN", []), ("#4 @ 12", []),
])
def test_read_dimensions_tokens(text, values):
    assert [r["value_in"] for r in read_dimensions(text)] == values


@pytest.mark.parametrize("text,status,runs_on", [
    # shapes of real recorded readings of one drawing's stacked vertical dimensions
    ("11'-0\" total (1'-0\" above finished surface + 10'-0\" below)", "unresolved", 132.0),
    ("10'-0\" pier depth (11'-0\" total from finished surface; 25\" MIN EMBEDMENT FROM TOP OF NUT; "
     "1'-0\" above finished surface to base plate)", "unresolved", 120.0),
    # ... and of a pier whose only printed height is the part above grade
    ("5ft 3in above grade + 4'-0\" min embedment below finish grade", "unresolved", 63.0),
    ("24\" MIN EMBED", "withdrawn", None),
    ("3\" CLR", "withdrawn", None),
    ("10'-0\" MIN", "unresolved", 120.0),
    ("5'-3\"", "single", 63.0),
    ("5'-3\" (24\" MIN EMBED)", "single", 63.0),
    ("10'-0\" below finished surface", "single", 120.0),     # one value: a segment word alone proves nothing
])
def test_recorded_reading_shapes(text, status, runs_on):
    rec = resolve_extent("cage_depth", {"verbatim": text, "authority": "DESIGN"})
    assert rec["status"] == status
    assert (rec["runs_on"] or {}).get("value_in") == runs_on


def test_a_single_printed_value_is_left_exactly_as_read():
    params = {"cage_depth": {"verbatim": "20'-0\"", "authority": "DESIGN", "source_ref": "SECTION"}}
    before = copy.deepcopy(params)
    recs, unverified, problems = resolve_cage_extents("drilled_shaft_cage", params)
    assert params == before and unverified == [] and problems == [] and recs[0]["status"] == "single"


def test_canonical_reader_fields_are_accepted_by_the_schema_check():
    cp = {k: v for k, v in _circ("X", cage_depth={"verbatim": "10'-0\"", "authority": "DESIGN", "measures": "member",
                                                 "from": "FINISHED SURFACE", "to": "BOTTOM OF PIER"},
                                 axis_dimensions=[{"verbatim": "1'-0\"", "measures": "segment"}])["cage_params"].items()
          if k != "archetype"}
    assert validate_params_instance("drilled_shaft_cage", cp) == []
    assert validate_params_instance("drilled_shaft_cage", {**cp, "made_up": 1}) == ["drilled_shaft_cage: unknown field 'made_up'"]


def test_axis_dims_prompt_is_opt_in(monkeypatch):
    from src.bar_takeoff_strategy import _selected_prompt_sections
    from src.prompts_bar_takeoff_archetypes import ARCHETYPE_PROMPTS, CAGE_AXIS_DIMS_PROMPT
    monkeypatch.delenv("VISTA_CAGE_AXIS_DIMS", raising=False)
    assert _selected_prompt_sections(["cage"])[0] == ARCHETYPE_PROMPTS["cage"]       # default: byte-identical
    monkeypatch.setenv("VISTA_CAGE_AXIS_DIMS", "1")
    assert _selected_prompt_sections(["cage"])[0] == ARCHETYPE_PROMPTS["cage"] + CAGE_AXIS_DIMS_PROMPT


# ── adversarial 1: a dimension belonging to the concrete, not the cage ───────

def test_valid_cages_are_unchanged():
    _, rows, review = _run([_circ("C0"), _rect("R0")])
    assert review == []
    assert (_row(rows, "straight", "C0")["cut"], _row(rows, "ring")["cut"]) == ("19-6", "9-4.25")
    assert (_row(rows, "straight", "R0")["cut"], _row(rows, "closed_tie")["cut"]) == ("4-9", "8-8")


@pytest.mark.parametrize("depth", [
    {"verbatim": "11'-0\" total (1'-0\" above finished surface + 10'-0\" below)", "authority": "UNKNOWN"},
    {"verbatim": "10'-0\" pier depth (11'-0\" total; 1'-0\" above finished surface)", "authority": "DESIGN"},
])
def test_stacked_vertical_dimensions_never_release_a_vertical_cut(depth):
    structs, rows, review = _run([_circ("C1", cage_depth=depth)])
    assert review == []                                    # every family stays visible
    verts = _row(rows, "straight")
    assert verts["cut"] == "" and verts["withheld"] == "unverified_dimension" and verts["qty"] == "12"
    assert "different printed dimensions" in verts["reason"] and "11'-0\"" in verts["reason"] and "10'-0\"" in verts["reason"]
    rec = structs[0]["cage_params_extraction"]["dimension_referents"][0]
    assert rec["status"] == "unresolved" and {r["value_in"] for r in rec["readings"]} >= {120.0, 132.0, 12.0}
    assert structs[0]["cage_params"]["cage_depth"]["verbatim"] == depth["verbatim"]     # the read is not rewritten


def test_reader_declared_cage_length_is_not_a_member_length():
    _, rows, _ = _run([_circ("C1b", cage_depth={"verbatim": "9'-6\"", "authority": "DESIGN", "measures": "cage"})])
    verts = _row(rows, "straight")
    assert verts["cut"] == "" and "cage's own length" in verts["reason"]


def test_axis_dimensions_without_datums_withhold_and_with_datums_release():
    axis = [{"verbatim": "1'-0\"", "measures": "segment"}, {"verbatim": "10'-0\"", "measures": "member"}]
    _, rows, _ = _run([_circ("C1c", cage_depth={"verbatim": "11'-0\"", "authority": "DESIGN"}, axis_dimensions=axis)])
    assert _row(rows, "straight")["cut"] == "" and "other dimensions along the cage axis" in _row(rows, "straight")["reason"]
    stated = {"verbatim": "10'-0\"", "authority": "DESIGN", "measures": "member",
              "from": "FINISHED SURFACE", "to": "BOTTOM OF PIER"}
    _, rows, _ = _run([_circ("C1d", cage_depth=stated, axis_dimensions=axis)])
    assert _row(rows, "straight")["cut"] == "9-6"           # 10'-0" less 3" + 3", every input printed


def test_a_stated_minimum_is_not_a_measured_extent():
    _, rows, _ = _run([_circ("L", cage_depth="10'-0\" MIN")])
    assert _row(rows, "straight")["cut"] == "" and "stated minimum" in _row(rows, "straight")["reason"]


# ── adversarial 2: a 24" embedment note near a 5'-3" cage-length dimension ───

def test_embedment_candidate_is_evidence_not_a_conflict():
    """Before: 5'-3" with a "24\" MIN EMBED" candidate was a dimension-authority CONFLICT and
    the whole cage was refused (no rows). The printed 5'-3" is the only cage length read."""
    structs, rows, review = _run([_rect("R2a", cage_length={
        "verbatim": "5'-3\"", "authority": "DESIGN", "candidates": [{"verbatim": "24\" MIN EMBED", "authority": "DESIGN"}]})])
    assert review == []
    assert _row(rows, "straight")["cut"] == "4-9" and _row(rows, "straight")["qty"] == "12"
    info = structs[0]["cage_params_extraction"]
    assert any("not other values of the cage extent" in p for p in info["problems"])
    assert info["dimension_referents"][0]["related"] == ["24\" MIN EMBED"]


def test_embedment_note_alone_is_never_a_cage_length():
    """Until 2026-11-18 this cage was refused whole (zero rows). The embedment note is still
    never a cage length; the printed verticals and ties are now listed with no length."""
    _, rows, review = _run([_rect("R2b", cage_length="24\" MIN EMBED")])
    assert rows and all(not r["cut"] and not r["est"] for r in rows)       # no length from the embedment note
    assert len(review) == 1 and review[0]["status"] == "CAGE_LENGTH_WITHHELD" and review[0]["withholds_bars"] is False
    assert any("embedment / clearance requirement" in p for p in review[0]["problems"] or [])  # the reason is carried


def test_embedment_and_length_in_one_string_use_the_length_only():
    _, rows, _ = _run([_rect("R2c", cage_length="24\" MIN EMBED, 5'-3\" pier")])
    assert _row(rows, "straight")["cut"] == "4-9"           # 5'-3" less 3" + 3"; the blend would give 6'-6"


def test_above_grade_height_plus_minimum_embedment_runs_withheld():
    """Before: a second embedment candidate refused the cage; without it the 5'-3" above-grade
    height ran as an OBSERVED design length."""
    _, rows, review = _run([_rect("R2d", cage_length={
        "verbatim": "5ft 3in above finish grade + 4'-0\" min embedment below finish grade", "authority": "UNKNOWN",
        "candidates": [{"verbatim": "24\" MIN EMBED (separate callout)", "authority": "DESIGN"}]})])
    assert review == []
    verts = _row(rows, "straight")
    assert verts["cut"] == "" and verts["est"] == "4-9" and "one segment of a member that continues" in verts["reason"]
    ties = _row(rows, "closed_tie")                         # legs come from the section, so the cut stands;
    assert "the cage extent is not stated" in ties["reason"]   # the COUNT runs over that length: flagged


# ── adversarial 3: two separate cages on the same sheet (existing guard) ─────

def test_two_cages_on_one_sheet_stay_two_structures():
    a = _circ("Detail A")
    b = _circ("Detail B", cage_depth={"verbatim": "12'-0\" total (2'-0\" above grade + 10'-0\" below)", "authority": "UNKNOWN"},
              vertical_bars=[{"bar_size": "#8", "verbatim": "(8) #8 VERT", "evidence_view": "SECTION"}])
    structs, rows, review = _run([a, b], associate=True)
    assert review == [] and {r["ref"] for r in rows} == {"Detail A", "Detail B"}
    assert _row(rows, "straight", "Detail A")["cut"] == "19-6"                   # A is not touched by B's reading
    assert _row(rows, "straight", "Detail B")["cut"] == "" and _row(rows, "straight", "Detail B")["qty"] == "8"


# ── adversarial 4: a continuous spiral and separate hoop callouts (existing guard) ──

def test_spiral_and_hoops_both_stay_visible_and_withheld():
    _, rows, _ = _run([_circ("C4", rings=[
        {"bar_size": "#5", "spacing": "4in", "verbatim": "(3) #5 HOOPS @ 4\" O.C. AT TOP", "evidence_view": "SECTION"},
        {"bar_size": "#4", "spacing": "3in", "verbatim": "#4 SPIRAL @ 3\" PITCH", "evidence_view": "SECTION"}])])
    transverse = [r for r in rows if r["shape"] in ("ring", "spiral")]
    assert {r["shape"] for r in transverse} == {"ring", "spiral"}
    assert all(r["cut"] == "" and r["withheld"] == "family_not_modelled" for r in transverse)


# ── adversarial 5: conflicting dimensions between plan and section ───────────

def test_plan_and_section_that_disagree_release_nothing():
    plan, section = _circ("Detail 4 - Plan"), _circ("Detail 4 - Section", cage_depth={"verbatim": "12'-0\"", "authority": "DESIGN"})
    _, rows, review = _run([plan, section], associate=True)
    assert rows == [] and len(review) == 1 and "CONFLICT" in review[0]["reason"]


def test_an_embedment_candidate_on_one_view_does_not_refuse_views_that_agree():
    plan = _circ("Detail 4 - Plan", cage_depth={"verbatim": "20'-0\"", "authority": "DESIGN", "candidates": [
        {"verbatim": "25\" MIN EMBEDMENT FROM TOP OF NUT", "authority": "DESIGN"}]})
    _, rows, review = _run([plan, _circ("Detail 4 - Section")], associate=True)
    assert review == [] and {r["ref"] for r in rows} == {"Detail 4 - Plan"} and _row(rows, "straight")["cut"] == "19-6"


# ── adversarial 6: an annotation proposing a change without approved authority ──

def test_markup_candidate_is_not_applied_and_a_markup_value_is_withheld():
    printed = {"verbatim": "20'-0\"", "authority": "DESIGN",
               "candidates": [{"verbatim": "18'-0\"", "authority": "MARKUP", "source_ref": "red handwritten"}]}
    _, rows, _ = _run([_circ("C6", cage_depth=printed)])
    assert _row(rows, "straight")["cut"] == "19-6"           # the printed design value stands
    _, rows, _ = _run([_circ("C6b", cage_depth={"verbatim": "18'-0\"", "authority": "MARKUP", "source_ref": "red handwritten"})])
    assert _row(rows, "straight")["cut"] == "" and "MARKUP value nobody has accepted" in _row(rows, "straight")["reason"]


def test_typed_text_over_a_raster_drawing_is_a_markup_whatever_the_read_calls_it(tmp_path):
    """A dimension typed onto a scanned drawing was added after the drawing was made. A read
    that calls it DESIGN is corrected to MARKUP: nothing built on it is released."""
    fitz = pytest.importorskip("fitz")
    from src import cage_investigator as inv
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 60, 80))
    pix.clear_with(200)
    page.insert_image(fitz.Rect(50, 100, 450, 700), pixmap=pix)                 # the "scanned" detail
    page.insert_text((300, 400), "5ft 3in", fontsize=18)                        # typed on top of it
    page.insert_text((470, 60), "SHEET S-1", fontsize=10)                       # typed beside it
    pdf = tmp_path / "overlay.pdf"
    doc.save(str(pdf))

    for read in ({"verbatim": "5'-3\"", "authority": "DESIGN", "source_ref": "ELEVATION"}, "5'-3\""):
        s = _rect("R6", cage_length=copy.deepcopy(read))
        findings: list = []
        evidence = inv.collect_page_evidence(pdf, 1, [], [s])
        assert inv.contest_typed_overlays([s], evidence, findings) == 1
        assert s["cage_params"]["cage_length"]["authority"] == "MARKUP"
        assert s["cage_params"]["cage_length"]["verbatim"] == "5'-3\""           # the value is not changed
        assert [f["check"] for f in findings] == ["typed_overlay_dimension"] and findings[0]["question"]
        _, rows, _ = _run([s])
        assert _row(rows, "straight")["cut"] == "" and "MARKUP value nobody has accepted" in _row(rows, "straight")["reason"]

    untouched = _rect("R6c", cage_length={"verbatim": "6'-0\"", "authority": "DESIGN"})   # not the typed value
    assert inv.contest_typed_overlays([untouched], inv.collect_page_evidence(pdf, 1, [], [untouched]), []) == 0
    assert untouched["cage_params"]["cage_length"]["authority"] == "DESIGN"


def test_text_on_a_vector_sheet_is_not_an_overlay(tmp_path):
    fitz = pytest.importorskip("fitz")
    from src import cage_investigator as inv
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.draw_rect(fitz.Rect(50, 100, 450, 700))
    page.insert_text((300, 400), "5'-3\"", fontsize=12)
    pdf = tmp_path / "vector.pdf"
    doc.save(str(pdf))
    s = _rect("R6v")
    assert inv.contest_typed_overlays([s], inv.collect_page_evidence(pdf, 1, [], [s]), []) == 0


# ── adversarial 7-9: existing guards the referent rule must not weaken ──────

def test_tie_callout_with_no_lap_or_hook_stated_never_gets_a_cut_length():
    _, rows, _ = _run([_circ("C7", lap="", rings=[{"bar_size": "#4", "spacing": "12\"", "verbatim": "#4 TIES @ 12\" O.C.",
                                                   "evidence_view": "SECTION"}])])
    ring = _row(rows, "ring")
    assert ring["cut"] == "" and ring["withheld"] == "ring_lap_unconfirmed" and ring["qty"] == "20"


def test_unspecified_bar_quantity_is_never_inferred():
    _, rows, review = _run([_circ("C8", vertical_bars=[{"bar_size": "#6", "verbatim": "#6 VERT", "evidence_view": "SECTION"}])])
    assert rows == [] and "vert_count" in review[0]["reason"]


def test_ambiguous_spacing_zone_boundaries_are_flagged_on_the_ring_row():
    _, rows, _ = _run([_circ("C9", rings=[{"bar_size": "#4", "spacing": "6\"", "evidence_view": "SECTION",
                                           "verbatim": "#4 TIES @ 6\" O.C. TOP AND BOTTOM, @ 12\" O.C. BETWEEN"}])])
    assert "unresolved: ring_schedule" in _row(rows, "ring")["reason"]
