"""A calculated or drawn length must come from a dimension that measures that bar
(src/rebar_calculator._check_length_referent).

Failing-before cases are the two recorded Gemini 3.1 Pro reads of the G07 square pier
(tests/fixtures/g07_gemini31_generic): no cage read reached the cage engine, and the generic
calculator released 12 #6 verticals at 2'-0" = the pier's 2'-6" plan width less clearance,
beside a 5'-3" height. Everything else here is synthetic.
"""
from __future__ import annotations

import csv
import io
import json
import tempfile
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.export import export_all
from src.rebar_calculator import (LENGTH_REFERENT_TOKEN, _extract_length_hint_inches, generate_bar_list_entry,
                                  generate_full_barlist)

FX = Path(__file__).parent / "fixtures" / "g07_gemini31_generic"
FAB = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")
PIER = {"length": "2-6", "width": "2-6", "thickness": "5-3", "footing_extension": None}


def _callout(**kw):
    base = {"bar_size": "#6", "quantity": 12, "spacing": None, "spacing_direction": None, "location": "pier vertical",
            "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "straight", "dim_a": None, "dim_b": None,
            "dim_g": None, "notes": "", "evidence_text": "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"}
    base.update(kw)
    return base


def _bars(callout, dims=PIER):
    entry = generate_bar_list_entry("A", "Pier", dict(dims), callout)
    return (entry or {}).get("bars") or []


def _recorded(run):
    return json.loads((FX / f"bar_takeoff_response_{run}.json").read_text())


# ── failing before: the recorded reads ───────────────────────────────────────

@pytest.mark.parametrize("run", ["r2", "r3"])
def test_recorded_gemini_g07_verticals_are_not_cut_from_the_plan_width(run):
    bars = [b for e in generate_full_barlist(_recorded(run)) for b in e["bars"]]
    verts = next(b for b in bars if b["bar_size"] == "#6")
    assert verts["quantity"] == 12 and verts["bar_shape"] == "straight"         # the partial row is kept
    assert verts["length"] == "" and not verts.get("dim_b")                     # before: "2-0"
    assert LENGTH_REFERENT_TOKEN in verts["evidence_review_tokens"]
    prov = verts["field_provenance"]["length"]
    assert prov["source"] == "withheld" and prov["unused_calculation"] == "2-0"
    assert prov["calculated_from"] in ("length", "width") and prov["runs_along_value"] == "5-3"
    assert prov["why"].startswith("a vertical bar runs along the height (5-3)")


@pytest.mark.parametrize("run", ["r2", "r3"])
def test_recorded_rows_reach_the_csv_with_no_cut_length_and_their_evidence(run, tmp_path):
    recs = convert_barlist_to_records(generate_full_barlist(_recorded(run)), "t", 1)
    export_all([], tmp_path, bar_records=recs, engine_review=[])
    rows = list(csv.DictReader((tmp_path / "barlist.csv").open()))
    verts = next(r for r in rows if r["BarSize"] == "#6")
    assert verts["Quantity"] == "12" and verts["EvidenceText"] == "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"
    assert verts["Length"] == "" and verts["DimB"] == "" and not any(verts[f] for f in FAB)
    assert verts["EstimatedCutLength"] == ""                 # no estimate is offered: the end condition is unknown
    assert LENGTH_REFERENT_TOKEN in verts["NeedsReviewReason"] and verts["NeedsReview"] == "True"
    assert "2-0" not in [verts[c] for c in verts if c not in ("FieldProvenanceJson", "StructureDimensions")]


# ── the rule, and what it must leave alone ───────────────────────────────────

def test_a_vertical_bar_is_untouched_when_the_calculated_run_is_the_height():
    cube = {"length": "5-3", "width": "5-3", "thickness": "5-3"}
    (bar,) = _bars(_callout(), cube)
    assert bar["length"] == "4-9" and not bar.get("evidence_review_tokens")


def test_a_printed_vertical_length_is_kept():
    (bar,) = _bars(_callout(dim_b="4-9", evidence_text="(12) #6 VERT x 4'-9\" LONG"))
    assert bar["length"] == "4-9" and bar["field_provenance"]["length"]["source"] == "drawn"
    assert LENGTH_REFERENT_TOKEN not in (bar.get("evidence_review_tokens") or [])


@pytest.mark.parametrize("callout", [
    _callout(location="top mat", bar_type="grid", quantity=None, spacing="12in",
             evidence_text="#5 @ 12\" O.C. EACH WAY"),
    _callout(location="wall bars", evidence_text="(12) #5 HORIZ AND VERT EACH FACE"),
    _callout(location="longitudinal bars", evidence_text="(12) #6 CONT. LONGITUDINAL"),
    _callout(location="pier ties", evidence_text="#4 TIES @ 12\" VERT. SPACING", shape_type="rectangular_hoop",
             bar_size="#4", quantity=6),
])
def test_bars_that_do_not_run_vertically_are_not_touched(callout):
    for bar in _bars(callout, {"length": "10-0", "width": "8-0", "thickness": "1-0"}):
        assert LENGTH_REFERENT_TOKEN not in (bar.get("evidence_review_tokens") or [])


# ── embedment / clearance text ───────────────────────────────────────────────

def test_a_drawn_length_that_is_only_an_embedment_note_is_not_a_bar_length():
    (bar,) = _bars(_callout(location="dowels", quantity=4, bar_size="#5", dim_b="2-0",
                            evidence_text="(4) #5 DOWELS, 24\" MIN EMBED"), {"length": "4-0", "width": "4-0"})
    assert bar["quantity"] == 4 and bar["length"] == "" and LENGTH_REFERENT_TOKEN in bar["evidence_review_tokens"]
    prov = bar["field_provenance"]["length"]
    assert prov["unused_calculation"] == "2-0" and "MIN EMBED" in prov["stated_as"]


def test_a_cover_dimension_read_as_the_length_is_not_a_bar_length():
    (bar,) = _bars(_callout(location="dowels", quantity=4, bar_size="#5", dim_b="0-3",
                            evidence_text="(4) #5 DOWELS, 3\" CLR"), {"length": "4-0", "width": "4-0"})
    assert bar["length"] == "" and LENGTH_REFERENT_TOKEN in bar["evidence_review_tokens"]


@pytest.mark.parametrize("evidence", [
    "(8) #5 DOWELS x 2'-0\" LONG, 6\" MIN EMBED",          # a printed length beside an embedment note
    "(8) #5 DOWELS 2'-0\" LONG EMBED 6\" INTO FOOTING",    # "LONG" on the value itself, embedment in the same clause
    "(8) #5 DOWELS 2'-0\" LG. W/ 3\" CLR",
    "(8) #5 DOWELS",                                        # the value is not in the callout text: cannot tell
])
def test_valid_embedment_reinforcement_keeps_its_printed_length(evidence):
    (bar,) = _bars(_callout(location="dowels", quantity=8, bar_size="#5", dim_b="2-0", evidence_text=evidence),
                   {"length": "4-0", "width": "4-0"})
    assert bar["length"] == "2-0" and bar["quantity"] == 8
    assert LENGTH_REFERENT_TOKEN not in (bar.get("evidence_review_tokens") or [])


@pytest.mark.parametrize("notes,inches", [
    ("24\" MIN EMBED", 0), ("3\" CLR", 0), ("2\" COVER (TYP)", 0),
    ("bars 3'-0\" long, 3\" CLR", 36), ("3'-0\" long", 36), ("", 0),
])
def test_notes_length_hint_ignores_requirement_clauses(notes, inches):
    assert _extract_length_hint_inches(notes) == inches


# ── API, revisions and exports ───────────────────────────────────────────────

@pytest.fixture()
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from src.cnstruct_api import create_app
    from src.cnstruct_store import JobStore

    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    with tempfile.TemporaryDirectory() as d:
        job_dir = Path(d) / "J_REF"
        recs = convert_barlist_to_records(generate_full_barlist(_recorded("r3")), "J_REF", 1)
        export_all([], job_dir, bar_records=recs, engine_review=[])
        db = Path(d) / "t.db"
        make = lambda: create_app(out_root=Path(d) / "jobs", db_path=db,  # noqa: E731
                                  redis_url="local://inproc", queue_name="t")
        JobStore(db).create_job("J_REF", "g07.pdf", str(Path(d) / "p.pdf"), str(job_dir), "m", False)
        with TestClient(make(), raise_server_exceptions=False) as c:
            yield c


def _rows(c):
    body = c.get("/api/v1/jobs/J_REF/rows").json()
    return body["rows"] if isinstance(body, dict) else body


def _verts(c):
    return next((i, r) for i, r in enumerate(_rows(c)) if r["BarSize"] == "#6")


def test_api_serves_the_row_with_no_cut_length_and_accept_does_not_create_one(api):
    _, row = _verts(api)
    assert row["Quantity"] in ("12", 12) and not row["Length"] and not any(row[f] for f in FAB)
    assert LENGTH_REFERENT_TOKEN in row["NeedsReviewReason"]
    assert api.post("/api/v1/jobs/J_REF/accept").status_code == 200
    _, row = _verts(api)
    assert not row["Length"] and not any(row[f] for f in FAB)                   # nothing to release
    assert LENGTH_REFERENT_TOKEN in row["NeedsReviewReason"]


def test_exports_print_no_length_for_the_row(api):
    openpyxl = pytest.importorskip("openpyxl")
    bl = list(openpyxl.load_workbook(io.BytesIO(api.get("/api/v1/jobs/J_REF/export/xlsx").content))["Barlist"]
              .iter_rows(values_only=True))
    h = bl[0]
    r = next(x for x in bl[1:] if x[h.index("BarSize")] == "#6")
    assert r[h.index("Length")] in (None, "") and all(r[h.index(f)] in (None, "") for f in FAB)
    assert LENGTH_REFERENT_TOKEN in r[h.index("NeedsReviewReason")]
    raw = list(csv.DictReader(io.StringIO(api.get("/api/v1/jobs/J_REF/download/barlist.csv").text)))
    v = next(x for x in raw if x["BarSize"] == "#6")
    assert not v["Length"] and not any(v[f] for f in FAB)


def test_a_reviewer_typed_length_is_the_only_way_the_row_gets_one(api):
    """Same policy as every other open straight row: a person supplies the length, with a note,
    and it is recorded as a revision. Nothing calculated is revived."""
    idx, _ = _verts(api)
    r = api.post(f"/api/v1/jobs/J_REF/rows/{idx}/review",
                 json={"action": "revise", "fields": {"Length": "4-9"}, "note": "per detail 1/S3.1", "corrector": "dane"})
    assert r.status_code == 200, r.text
    _, row = _verts(api)
    assert row["Length"] == "4-9" and "2-0" not in [row[f] for f in FAB]


# ── a closed rectangular tie with no end allowance ──────────────────────────

def test_recorded_closed_stirrup_is_not_released_as_one_straight_bar(tmp_path):
    """Gemini G07 r3: "#4 CLOSED STIRRUPS @ 12\" O.C." (rectangular_hoop, spaced vertically)
    came out as 1 #4 straight, cut 8'-0" = the bare perimeter inside default cover."""
    recs = convert_barlist_to_records(generate_full_barlist(_recorded("r3")), "t", 1)
    export_all([], tmp_path, bar_records=recs, engine_review=[])
    tie = next(r for r in csv.DictReader((tmp_path / "barlist.csv").open()) if r["BarSize"] == "#4")
    assert tie["Length"] == "" and not any(tie[f] for f in FAB) and tie["BarShape"] != "straight"
    assert "tie_end_hooks_not_detailed" in tie["NeedsReviewReason"]
    assert tie["EvidenceText"].startswith("#4 CLOSED STIRRUPS @ 12")
    prov = json.loads(tie["FieldProvenanceJson"])["length"]
    assert prov["unused_calculation"] == "8-0" and prov["end_treatment"] == "not stated"


def _tie(**kw):
    return _callout(**{"bar_size": "#4", "quantity": None, "spacing": "12in", "spacing_direction": "vertical",
                       "location": "pier ties", "bar_type": "grid", "shape_type": "rectangular_hoop",
                       "evidence_text": "#4 CLOSED TIES @ 12\" O.C.", **kw})


def test_a_closed_tie_at_the_bare_perimeter_is_withheld_even_with_a_stated_lap():
    (bar,) = _bars(_tie(lap_length_in=24))
    assert bar["length"] == "" and "tie_end_hooks_not_detailed" in bar["evidence_review_tokens"]
    assert bar["field_provenance"]["length"]["end_treatment"] == "lap 24 in, not applied"
    assert bar["quantity"] == 6 and bar["bar_shape"] == "closed_tie"


def test_a_closed_tie_with_a_printed_length_is_untouched():
    (bar,) = _bars(_tie(dim_b="9-4", evidence_text="#4 TIES 9'-4\" LONG"))
    assert bar["length"] == "9-4" and "tie_end_hooks_not_detailed" not in (bar.get("evidence_review_tokens") or [])


# ── a spacing run plus a zone count is not one count ────────────────────────

@pytest.mark.parametrize("run,unused", [("r2", 6), ("r3", 1)])
def test_recorded_stirrup_count_is_left_open_not_presented_as_calculated(run, unused, tmp_path):
    """"#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN TOP 5\" OF PIER": r3 counted the 12\" spacing
    over the 5\" zone (1 tie for a 5'-3\" pier); r2 summed two plan directions (6)."""
    recs = convert_barlist_to_records(generate_full_barlist(_recorded(run)), "t", 1)
    export_all([], tmp_path, bar_records=recs, engine_review=[])
    tie = next(r for r in csv.DictReader((tmp_path / "barlist.csv").open()) if r["BarSize"] == "#4")
    assert tie["Quantity"] in ("", "0") and "tie_zone_count_not_applied" in tie["NeedsReviewReason"]
    q = json.loads(tie["FieldProvenanceJson"])["quantity"]
    assert q["source"] == "not_established" and q["unused_calculation"] == unused and "WITHIN TOP" in q["zone_clause"]
    assert "(2) WITHIN TOP 5" in tie["EvidenceText"]


@pytest.mark.parametrize("evidence", ["#4 CLOSED TIES @ 12\" O.C.", "#4 TIES @ 3\" O.C. WITHIN TOP 12\""])
def test_a_tie_callout_with_one_spacing_statement_keeps_its_calculated_count(evidence):
    (bar,) = _bars(_tie(evidence_text=evidence))
    assert bar["quantity"] and "tie_zone_count_not_applied" not in (bar.get("evidence_review_tokens") or [])


def test_token_is_registered_in_the_fabrication_gate_once_it_exists():
    """PR #32 adds src/fabrication_gate.py, the one restriction list for cage and generic
    rows. This branch does not carry it. Whichever lands second must register the token under
    "missing_or_unsupported_geometry"; until then this test is skipped."""
    gate = pytest.importorskip("src.fabrication_gate")
    assert LENGTH_REFERENT_TOKEN in gate.RESTRICTION_TOKENS


# ── the same release with the pier's dims filed differently (2026-11-14) ─────
# GPT-5.1 r3 read G07 as length 5-3 (the height), width 2-6, thickness 2-6 (the second plan
# side). The rule took "thickness" for the height: 2-6 less clearance = the 2-0 run, so the
# 12 #6 verticals were released at 2'-0" whenever this read reached the generic calculator
# (e.g. its cage schema read failed). Recorded replay of that read, branch before this fix.

def test_a_vertical_cut_from_a_plan_side_is_open_when_the_height_is_filed_as_length():
    gpt_r3 = {"length": "5-3", "width": "2-6", "thickness": "2-6", "footing_extension": None}
    (bar,) = _bars(_callout(), gpt_r3)
    assert bar["length"] == "" and LENGTH_REFERENT_TOKEN in bar["evidence_review_tokens"]   # before: "2-0"
    prov = bar["field_provenance"]["length"]
    assert prov["unused_calculation"] == "2-0" and prov["calculated_from"] == "width"
    assert prov["runs_along"] == "length" and prov["runs_along_value"] == "5-3"


def test_a_vertical_in_a_block_as_tall_as_it_is_wide_keeps_its_length():
    (bar,) = _bars(_callout(), {"length": "2-6", "width": "2-6", "thickness": "2-6"})
    assert bar["length"] == "2-0" and not bar.get("evidence_review_tokens")
