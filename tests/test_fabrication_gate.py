"""src/fabrication_gate.py: one fabrication-eligibility check for cage AND generic rows.

Recorded failures (multi-provider pilot 2026-11-11, UCSB pole base; the callouts
below are copied from the providers' recorded responses):

* Gemini 3.1 Pro: "(3) #3 REBAR TIES WITHIN TOP 5\\" OF CONCRETE, SEE NOTE 1.", shape
  unknown, on a 5'-0" structure -> released as a straight 9'-0" (fixed at the source
  by transverse_shape_not_drawn; the gate keeps it withheld on every path).
* Gemini 3.1 Pro and Claude Sonnet 4.6: "4-NO.6 BARS 66\\" LONG AT QUARTER POINTS"
  -> released at 5'-6" while the sheet's PDF comment says 48" and NOT 66"
  (pdf_comment_pending). The cage path withholds that disputed length; the generic
  path released it. The printed 66" stays the row's length (a comment never
  overrides a printed dimension) but is not cut-ready.

Then: every path that could make a cut length fabrication-ready honours the same
list (Revise, size correction, Accept, /rows, xlsx, pdf, CSV download), and valid
calculations are untouched.
"""
from __future__ import annotations

import copy
import csv
import io

from src import fabrication_gate as FG
from src.bar_takeoff import convert_barlist_to_records
from src.parametric_dispatcher import apply_parametric_solvers
from src.pdf_comments import flag_rows_named_by_comments
from src.rebar_calculator import generate_full_barlist

COMMENT = [{"page_number": 1, "text": 'Please make the Bars 48" long and NOT 66" long.', "author": "reviewer",
            "date": "D:20220816112907"}]
DIMS = {"length": "5-0", "width": None, "thickness": None, "footing_extension": None}
TIE = {"bar_size": "#3", "quantity": 3, "spacing": None, "spacing_direction": None, "location": "top ties",
       "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "unknown", "bend_chart_type": None, "dim_a": None,
       "dim_b": None, "dim_c": None, "dim_g": None, "hoop_od_in": None, "lap_length_in": None,
       "family_source": "section_callout", "notes": "Ties within top 5 inches",
       "evidence_text": "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1.", "evidence_source": "PRINTED"}
VERT = {"bar_size": "#6", "quantity": 4, "spacing": None, "spacing_direction": None,
        "location": "vertical at quarter points", "bar_type": "fixed_qty", "bar_marks": [], "shape_type": "straight",
        "bend_chart_type": None, "dim_a": None, "dim_b": "5-6", "dim_c": None, "dim_g": None, "hoop_od_in": None,
        "lap_length_in": None, "family_source": "section_callout", "notes": "66 inches long",
        "evidence_text": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS", "evidence_source": "PRINTED"}
SONNET_VERT = {**VERT, "bar_size": "#4", "quantity": None, "spacing_direction": "longitudinal",
               "location": "foundation reinforcement - quarter points", "bend_chart_type": "0",
               "evidence_text": "0.6 BARS 66\" LONG QUARTER POINTS"}


def _pipeline_tail(callouts, label="Pole Foundation", ref=None, comments=COMMENT):
    """The pipeline's own tail on these callouts: calculator -> records -> comment flags -> gate."""
    s = {"structure_label": label, "structure_ref": ref, "dimensions": DIMS, "rebar_callouts": callouts}
    ex = apply_parametric_solvers({"job_id": "T", "structures": [s]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "T", 1)
    flag_rows_named_by_comments(recs, comments)
    gated = FG.gate_records(recs)
    return recs, gated


def _cut(r):
    return [getattr(r, f) for f in FG.FABRICATION_ATTRS if getattr(r, f) not in (None, "")]


# ── the recorded pole-base failures ──────────────────────────────────────────

def test_recorded_disputed_66in_vertical_is_not_cut_ready_but_keeps_its_printed_length():
    for callout in (VERT, SONNET_VERT):
        recs, gated = _pipeline_tail([callout])
        (r,) = recs
        assert FG.restriction(r.needs_review_reason)["tokens"] == ["pdf_comment_pending"]
        assert _cut(r) == []                                     # nothing to cut from
        assert r.length == "5-6"                                 # the printed 66" is kept, 48" never applied
        assert r.estimated_cut_length                            # visible as the labelled estimate
        assert gated and gated[0]["withheld"]                    # and listed as a new withholding


def test_before_the_gate_the_generic_path_released_the_disputed_length():
    s = {"structure_label": "Pole Foundation", "dimensions": DIMS, "rebar_callouts": [VERT]}
    recs = convert_barlist_to_records(generate_full_barlist(apply_parametric_solvers(
        {"job_id": "T", "structures": [s]}, None)), "T", 1)
    flag_rows_named_by_comments(recs, COMMENT)
    assert _cut(recs[0])                                         # the leak the gate closes


def test_recorded_tie_with_no_drawn_shape_stays_withheld():
    (r,), _ = _pipeline_tail([TIE])
    assert FG.restriction(r.needs_review_reason) and _cut(r) == []
    assert r.bar_size == "#3" and str(r.quantity) == "3" and r.evidence_text   # partial row preserved


def test_a_valid_generic_calculation_is_untouched():
    # same sheet, no comment naming its length, a drawn straight bar: still cut-ready
    (r,), gated = _pipeline_tail([VERT], comments=[])
    assert FG.restriction(r.needs_review_reason) is None and _cut(r) and gated == []


# ── one list for every path ─────────────────────────────────────────────────

def test_every_withholding_token_in_the_codebase_is_in_the_gate():
    from src import cage_engine as CE, cage_investigator as CI, derived_recalc as DR, pdf_comments as PC
    from src import rebar_calculator as RC, rect_cage_engine as RE
    for t in (CE.SHOP_DEFAULT_TOKEN, CE.UNMODELLED_SHAPE_TOKEN, CE.FAMILY_NOT_MODELLED_TOKEN,
              CE.TRANSVERSE_UNRESOLVED_TOKEN, RE.UNVERIFIED_DIMENSION_TOKEN, CI.ENGINEERING_CONFLICT_TOKEN,
              RC.MARKUP_TOKEN, RC.TRANSVERSE_SHAPE_TOKEN, RC.RING_LAP_TOKEN, PC.REASON_TOKEN,
              DR.RING_LAP_UNCONFIRMED_TOKEN, DR.UNVERIFIED_DIMENSION_TOKEN, DR.ENGINEERING_CONFLICT_TOKEN):
        assert t in FG.RESTRICTION_TOKENS, t
    assert set(DR.WITHHELD_CUT_LENGTH_TOKENS) == FG.RESTRICTION_TOKENS


def test_cage_reason_text_with_colons_and_pipes_is_read():
    assert FG.restriction("engine: x | printed_bend_not_modelled: the drawing prints a hook")
    assert FG.restriction("placeholder_bar_mark geometry_basis_missing") is None


def _row(**kw):
    base = {"BarSize": "#6", "Quantity": "4", "BarShape": "straight", "BendChartType": "", "Length": "5-6",
            "DimB": "5-6", "EstimatedCutLength": "5-6", "CutLength": "5-6", "CutLengthRaw": "5-6",
            "CutLengthFinal": "5-6", "FabricatorCutLength": "5-6", "JipDeduction": "0-0",
            "NeedsReview": "True", "NeedsReviewReason": "placeholder_bar_mark pdf_comment_pending"}
    return {**base, **kw}


def test_revise_and_size_correction_cannot_release_a_restricted_row():
    from src.derived_recalc import derived_after_revision, fabrication_restricted, recompute_derived
    row = _row()
    assert fabrication_restricted(row)
    out = derived_after_revision({**row, "Length": "4-0"}, {"Length": {"old_value": "5-6", "new_value": "4-0"}})
    assert all(out.get(c, row[c]) == "" for c in FG.FABRICATION_COLUMNS if row.get(c))
    assert out["EstimatedCutLength"] == "4-0" and "customer_revision_cut_length_pending" in out["NeedsReviewReason"]
    assert recompute_derived({**row, "BarSize": "#5"}) == {}
    # generic shape tokens are restricted too now
    assert fabrication_restricted(_row(NeedsReviewReason="transverse_shape_not_drawn"))
    assert not fabrication_restricted(_row(NeedsReviewReason="placeholder_bar_mark"))


def test_csv_view_blanks_every_cut_column_on_restricted_rows_only():
    g = FG.gate_csv_row(_row())
    assert all(g[c] == "" for c in FG.FABRICATION_COLUMNS) and g["DimB"] == ""
    assert g["Length"] == "5-6" and g["EstimatedCutLength"] == "5-6" and g["Quantity"] == "4"
    ok = _row(NeedsReviewReason="placeholder_bar_mark")
    assert FG.gate_csv_row(ok) == ok


# ── API: rows, accept, exports, download ─────────────────────────────────────

def _seed(tmp_out, tmp_db, job_id, rows):
    from src.cnstruct_store import JobStore
    d = tmp_out / job_id
    d.mkdir(parents=True, exist_ok=True)
    with (d / "barlist.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    store = JobStore(tmp_db)
    store.create_job(job_id=job_id, filename="seed.pdf", pdf_path=str(d / "seed.pdf"), out_dir=str(d),
                     model="claude-opus-5-5", ocr=False)
    store.update_job_status(job_id, "completed", message="seeded")


def test_api_paths_never_serve_a_restricted_cut_length(client, tmp_out, tmp_db):
    """A barlist.csv written BEFORE the gate (cut length on a restricted row): every
    API path that serves or exports it blanks that cut length; the valid row keeps its."""
    jid = "CN_TEST_gate"
    _seed(tmp_out, tmp_db, jid, [_row(), _row(NeedsReviewReason="placeholder_bar_mark", BarSize="#4")])
    served = client.get(f"/api/v1/jobs/{jid}/rows").json()["rows"]
    assert all(served[0][k] == "" for k in FG.FABRICATION_COLUMNS)
    assert served[0]["_fabrication"]["status"] == "restricted" and served[0]["Length"] == "5-6"
    assert served[1]["CutLengthFinal"] == "5-6"
    assert client.post(f"/api/v1/jobs/{jid}/accept").status_code == 200
    served = client.get(f"/api/v1/jobs/{jid}/rows").json()["rows"]
    assert served[0]["NeedsReview"] in ("false", False)                   # accepted (acknowledged)...
    assert served[0]["CutLengthFinal"] == "" and served[0]["_fabrication"]["status"] == "restricted"  # ...not released
    dl = list(csv.DictReader(io.StringIO(client.get(f"/api/v1/jobs/{jid}/download/barlist.csv").text)))
    assert dl[0]["CutLengthFinal"] == "" and dl[0]["DimB"] == "" and dl[0]["Length"] == "5-6"
    assert dl[1]["CutLengthFinal"] == "5-6"


def test_xlsx_and_pdf_exports_blank_restricted_cut_lengths(client, tmp_out, tmp_db):
    import pytest
    openpyxl = pytest.importorskip("openpyxl")
    jid = "CN_TEST_gate_x"
    _seed(tmp_out, tmp_db, jid, [_row(), _row(NeedsReviewReason="placeholder_bar_mark", BarSize="#4")])
    r = client.get(f"/api/v1/jobs/{jid}/export/xlsx")
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content))["Barlist"]
    hdr = [c.value for c in ws[1]]
    vals = [[c.value for c in row] for row in ws.iter_rows(min_row=2, max_row=3)]
    for col in FG.FABRICATION_COLUMNS:
        if col in hdr:
            assert vals[0][hdr.index(col)] in ("", None), col
    assert vals[1][hdr.index("CutLengthFinal")] == "5-6"
    p = client.get(f"/api/v1/jobs/{jid}/export/pdf")
    if p.status_code == 200:
        import fitz
        text = "".join(pg.get_text() for pg in fitz.open(stream=p.content, filetype="pdf"))
        assert "EST 5-6" in text and text.count("5-6") == 3   # restricted: estimate only; valid row: DimB + cut


def test_xlsx_shop_sheet_prints_the_released_cut_and_only_a_held_rows_estimate(client, tmp_out, tmp_db):
    """The "Vista Steel" sheet named EstCutLength / FabCutLength, columns the barlist
    does not have, so it printed no length on any row. A released row prints its
    cut as FabCutLength; a held row prints no cut, only its estimate."""
    import pytest
    openpyxl = pytest.importorskip("openpyxl")
    jid = "CN_TEST_gate_shop"
    released = _row(NeedsReviewReason="placeholder_bar_mark", BarSize="#4", CutLength="7-2", CutLengthRaw="7-2",
                    CutLengthFinal="7-2", FabricatorCutLength="7-2", EstimatedCutLength="7-3")
    _seed(tmp_out, tmp_db, jid, [_row(), released])
    r = client.get(f"/api/v1/jobs/{jid}/export/xlsx")
    assert r.status_code == 200
    vs = list(openpyxl.load_workbook(io.BytesIO(r.content))["Vista Steel"].iter_rows(values_only=True))
    held, ok = (dict(zip(vs[0], v)) for v in vs[1:3])
    assert held["FabCutLength"] in ("", None) and held["EstCutLength"] == "5-6"
    assert ok["FabCutLength"] == "7-2" and ok["EstCutLength"] in ("", None)


# ── 2026-11-12 release blockers: cage payload, legacy HTML, #36's token ──────

def _cage_records():
    from src.cage_engine import solve_circular_cage
    dims = dict(cage_depth_ft=6.0, hole_diameter_ft=2.0, vert_bar_size="#6", vert_count=4, top_clear_in=3.0,
                bot_clear_in=3.0, cover_in=3.0, ring_bar_size="#3", ring_spacing_in=12.0, ring_lap_in=12.0,
                brace_count=0)
    dims["_provenance"] = {k: "OBSERVED" for k in dims}
    ex = {"job_id": "T", "structures": [{"structure_label": "Pier", "structure_ref": "A", "dimensions": {},
                                         "rebar_callouts": solve_circular_cage(dims)}]}
    return convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "T", 1)


def test_a_cage_row_the_gate_restricts_is_withheld_in_classic_barlist_json_too(tmp_path):
    """A 6'-0" cage with 3" clears computes a 5'-6" vertical; the sheet's comment disputes 66".
    The comment flag lands after the calculator, so only the gate can withhold it, and
    classic_barlist.json must agree with barlist.csv."""
    import json as _json
    from src.export import export_classic_barlist
    recs = _cage_records()
    vert = next(r for r in recs if r.bar_size == "#6")
    assert vert.cut_length_final == "5-6" and not vert.classic_engine_row.get("fabrication_withheld")
    flag_rows_named_by_comments(recs, COMMENT)
    FG.gate_records(recs)
    assert _cut(vert) == [] and vert.length in (None, "")          # the engine length is a cut on a cage row
    assert vert.estimated_cut_length == "5-6"                      # kept as the labelled estimate
    held = vert.classic_engine_row["fabrication_withheld"]
    assert held and held["token"] == "pdf_comment_pending"
    export_classic_barlist(recs, tmp_path)
    s = _json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    v = next(b for b in s["bars"] if b["row"]["size"] == "#6")
    assert v["fabrication_withheld"]["token"] == "pdf_comment_pending"
    assert s["withheld_weight_lb"] >= v["weight_lb"] > 0
    ring = next(r for r in recs if r.bar_size == "#3")             # untouched: not named by the comment
    assert ring.cut_length_final and not ring.classic_engine_row.get("fabrication_withheld")


def test_the_generic_length_referent_token_from_pr36_is_restricted():
    assert "length_referent_unsupported" in FG.RESTRICTION_TOKENS
    assert FG.restriction("placeholder_bar_mark length_referent_unsupported")


def test_legacy_html_with_a_restricted_cut_is_not_served(client, tmp_out, tmp_db):
    """A job written before the gate: its barlist.csv still holds a cut on a restricted row,
    and its interactive HTML shows that cut. The HTML is refused, not served."""
    jid = "CN_TEST_legacy_html"
    leaked = _row()                                       # restricted, cut columns still filled
    _seed(tmp_out, tmp_db, jid, [leaked])
    (tmp_out / jid / "barlist_interactive.html").write_text("<td>CUT 5-6</td>", encoding="utf-8")
    r = client.get(f"/api/v1/jobs/{jid}/download/barlist_interactive.html")
    assert r.status_code == 409 and "CUT 5-6" not in r.text
    # a gated job (no restricted cut in its barlist) serves its HTML as before
    jid2 = "CN_TEST_gated_html"
    _seed(tmp_out, tmp_db, jid2, [FG.gate_csv_row(_row())])
    (tmp_out / jid2 / "barlist_interactive.html").write_text("<td>est 5-6</td>", encoding="utf-8")
    assert client.get(f"/api/v1/jobs/{jid2}/download/barlist_interactive.html").status_code == 200
