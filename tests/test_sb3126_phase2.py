"""SB3126 Phase 2: estimator reference fixture, prediction/reference page
separation, scoped formula resolution and the reference comparison."""

import copy
import json
import os
from pathlib import Path

import pytest

from benchmark.reference.compare import compare
from benchmark.reference.prediction_input import assert_separated, write_prediction_pdf
from src.drawing_variables import parse_formula, resolve_formula

ROOT = Path(__file__).resolve().parents[1]
CASE = json.loads((ROOT / "benchmark/reference/cases/sb3126_headwall.json").read_text())
REF = json.loads((ROOT / "benchmark/expected/sb3126_reference.json").read_text())
PDF_CANDIDATES = [ROOT / CASE["pdf"], Path(os.environ.get("VISTA_DATA_ROOT", "/nonexistent")) / CASE["pdf"],
                  Path("/Users/osmb/VistaSteel/VistaProgram") / CASE["pdf"]]
PDF = next((p for p in PDF_CANDIDATES if p.exists()), None)


# ── reference fixture ───────────────────────────────────────────────────────

def test_all_47_estimator_lines_and_the_printed_weight_are_recovered():
    assert REF["status"] == "ESTIMATOR_SHOP_BARLIST_NOT_DANE_APPROVED"
    assert [ln["item"] for ln in REF["lines"]] == [f"{i:04d}" for i in range(1, 48)]
    assert REF["checks"] == {"lines": 47, "bar_lines": 30, "sum_total_lbs": 10315, "printed_weight_lbs": "10315"}


@pytest.mark.parametrize("item,want", [
    ("0005", {"mult": "2", "qty": "22", "total_qty": "44", "size": "5", "length": "8-0½", "mark": "510", "total_lbs": "369"}),
    ("0031", {"total_qty": "1", "size": "8", "length": "21-6", "mark": None, "total_lbs": "57", "remarks": "#8 AT TOW"}),
    ("0036", {"total_qty": "66", "size": "10", "length": "21-8", "remarks": "#10@6 BOTT TRANSV"}),
    ("0040", {"mult": "9", "qty": "5", "total_qty": "45", "size": "4", "length": "3-7", "mark": "422"}),
    ("0047", {"mult": "3", "qty": "2", "total_qty": "6", "size": "6", "length": "2-4", "remarks": None}),
])
def test_reference_lines_are_transcribed_as_printed(item, want):
    ln = next(x for x in REF["lines"] if x["item"] == item)
    assert {k: ln[k] for k in want} == want
    assert len(ln["bbox"]) == 4


def test_section_notes_are_kept_not_reconciled():
    tow = next(x for x in REF["lines"] if x["item"] == "0031")
    assert tow["section"] == "HEADWALL" and tow["section_notes"] == ["L = 21-5", "H = 8-8"]   # 21-6 bar, L 21-5: kept as printed


def test_bend_diagrams_are_tied_to_their_marks():
    s = REF["shapes"]
    assert s["611"]["legs"] == {"B": "1-6", "C": "8-6", "D": "1-6"}
    assert s["623"]["legs"] == {"B": "1-6", "C": "1-5"}
    assert s["821"]["legs"] == {"B": "22-4", "R": "10-1½", "O": "18-1"}
    assert set(s) == {"422", "510", "611", "612", "613", "614", "615", "616", "617", "618", "619", "620", "623", "821"}


@pytest.mark.skipif(PDF is None, reason="SB3126 drawing not available (data/gold is not in git)")
def test_reader_reproduces_the_fixture_from_the_pdf():
    from benchmark.reference.asa_barlist import read_asa_barlist
    r = read_asa_barlist(str(PDF), 1)
    assert r["lines"] == REF["lines"] and r["shapes"] == REF["shapes"]


# ── prediction / reference separation ──────────────────────────────────────

def test_case_never_lists_a_page_as_both_input_and_reference():
    assert_separated(CASE)
    with pytest.raises(ValueError):
        assert_separated(dict(CASE, prediction_pages=[1, 2]))


@pytest.mark.skipif(PDF is None, reason="SB3126 drawing not available (data/gold is not in git)")
def test_prediction_pdf_holds_only_the_engineering_page(tmp_path):
    import fitz
    out = tmp_path / "pred.pdf"
    assert write_prediction_pdf(PDF, CASE["prediction_pages"], out) == [2]
    doc = fitz.open(str(out))
    text = "".join(pg.get_text() for pg in doc)
    assert doc.page_count == 1
    assert "SECTION" in text.upper()
    for leaked in ("Total Lbs", "10315", "STIRRUPS", "BURY BARS"):          # page-1 bar list
        assert leaked not in text


# ── scoped formula resolution ───────────────────────────────────────────────

DEFS = CASE["drawing_variables"]


def test_formula_parsing_never_drops_the_variable():
    assert parse_formula('"L"-6"') == {"vars": [("+", "L")], "const_in": -6.0}
    assert parse_formula('"T"+2"') == {"vars": [("+", "T")], "const_in": 2.0}
    assert parse_formula("6\"") is None


def test_slab_schedule_L_is_not_applied_inside_the_headwall_sections():
    r = resolve_formula('"L"-6"', "SECTION B-B", DEFS)
    assert r["status"] == "out_of_scope" and "value_in" not in r
    assert r["candidates"][0]["value"] == "22'-0\""


def test_in_scope_and_sheet_wide_definitions_resolve():
    r = resolve_formula('"L"-6"', "SLAB DIMENSIONS & REINFORCING SCHEDULE", DEFS)
    assert r["status"] == "resolved" and r["value_in"] == 258           # 21-6
    sheet = [dict(DEFS[0], scope={"kind": "sheet"})]
    assert resolve_formula('"L"-6"', "SECTION B-B", sheet)["value_in"] == 258


def test_conflicting_or_missing_definitions_stay_unresolved():
    two = [dict(DEFS[0], scope={"kind": "sheet"}), dict(DEFS[0], value="21'-5\"", scope={"kind": "sheet"})]
    assert resolve_formula('"L"-6"', "SECTION B-B", two)["status"] == "ambiguous"
    assert resolve_formula('"H"+1"', "SECTION B-B", DEFS)["status"] == "undefined"


# ── comparison (Phase 1 live section replay) ───────────────────────────────

def _phase1_predictions():
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    fix = json.loads((ROOT / "tests/fixtures/sb3126/page2_sections_vision.json").read_text())
    calc = generate_full_barlist({"job_id": "SB3126", "structures": copy.deepcopy(fix["structures"])})
    return [r.model_dump() for r in convert_barlist_to_records(calc, "SB3126", 2)]


def test_comparison_classifies_every_reference_family():
    rep = compare(REF, _phase1_predictions(), CASE)
    fam = {f["id"]: f["categories"] for f in rep["families"]}
    assert rep["reference_bar_lines"] == 30 and rep["reference_lbs"] == 10315
    for rid in ("footing_longl", "footing_stirrups", "bury_bars", "top_support", "standees"):
        assert fam[rid] == ["reference_only"]
    assert "duplicate_candidates" in fam["tow_bar"] and "unresolved_geometry" in fam["tow_bar"]
    assert "duplicate_candidates" in fam["wall_each_way"]
    assert fam["slab_a_bars"] == ["missing"] and fam["slab_ew"] == ["missing"]   # not in the B-B/C-C replay
    assert "shape_discrepancy" in fam["curb_dowels"] or "unresolved_geometry" in fam["curb_dowels"]
    covered = {i for f in rep["families"] for i in f["reference"]["items"]}
    bar_items = {ln["item"] for ln in REF["lines"] if ln["kind"] == "bar"}
    assert covered == bar_items                                         # every reference line classified


def test_report_states_the_formula_status_per_view():
    rep = compare(REF, _phase1_predictions(), CASE)
    tow = next(f for f in rep["families"] if f["id"] == "tow_bar")
    assert [(f["usage_ref"], f["status"]) for f in tow["formula"]] == [
        ("SECTION B-B", "out_of_scope"), ("SECTION C-C", "out_of_scope")]
    assert tow["reference"]["lengths"] == ["21-6"]            # 22'-0" - 6" if the slab L applied; not assumed


# ── page-2-only live run (harness prediction input) ─────────────────────────

def _page2_only_records():
    from src.bar_takeoff import convert_barlist_to_records
    from src.rebar_calculator import generate_full_barlist
    fix = json.loads((ROOT / "tests/fixtures/sb3126/page2_only_sections_vision.json").read_text())
    calc = generate_full_barlist({"job_id": "SB3126", "structures": copy.deepcopy(fix["structures"])})
    return [r.model_dump() for r in convert_barlist_to_records(calc, "SB3126", 1)]


def test_vertical_bar_in_a_section_gets_no_length_from_its_cross_section():
    vert = next(r for r in _page2_only_records()
                if r["structure_ref"] == "SECTION B-B" and r["location"] == "wall vertical")
    assert vert["dim_b"] is None and vert["cut_length"] is None          # live run: 0-4 from the 10" width
    prov = json.loads(vert["field_provenance_json"])["length"]
    assert prov["source"] == "not_on_view" and prov["unused_calculation"] == "0-4"


def test_same_callout_read_differently_in_two_views_names_the_fields():
    rows = [r for r in _page2_only_records() if r["evidence_text"] == "#6 1'-6\" FULL HT. @ 12\""]
    assert {r["structure_ref"]: r["bar_shape"] for r in rows} == {"SECTION B-B": "right_angle",
                                                                    "SECTION C-C": "u_bar"}
    for r in rows:
        assert "read differently: bar_shape" in r["needs_review_reason"]


def test_live_barlist_comparison_snapshot():
    import csv
    with open(ROOT / "tests/fixtures/sb3126/page2_only_live_barlist.csv", newline="") as f:
        preds = list(csv.DictReader(f))
    rep = compare(REF, preds, CASE)
    fam = {f["id"]: f["categories"] for f in rep["families"]}
    assert len(preds) == 15
    assert "prediction_only" not in rep["summary"]                       # every live row is claimed
    assert fam["slab_ew"] == ["missing"]                                  # Detail 1 "#5 @ 12" EW" not extracted
    assert "reference_only_geometry" in fam["over_culvert"]               # arc 821 drawn only on the reference
    assert "shape_discrepancy" not in fam["over_culvert"]
    culvert = next(f for f in rep["families"] if f["id"] == "over_culvert")
    assert all(p["bar_shape"] != "arc" for p in culvert["prediction"])     # nothing copied from the reference
    assert "unresolved_geometry" in fam["slab_a_bars"]
    assert all(f == ["reference_only"] for k, f in fam.items()
               if k in ("footing_longl", "footing_stirrups", "bury_bars", "top_support", "standees"))
