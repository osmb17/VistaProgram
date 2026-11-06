"""Downstream consumers of a partial-refusal circular cage (withheld ring row,
quantity None). An open count is never shown, totalled or accepted as 0 bars,
no weight is invented for it, and the cage is listed as not approval-ready.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
import tempfile
from pathlib import Path

import pytest

import src.cage_engine as cage_engine
from src.cage_engine import TRANSVERSE_UNRESOLVED_TOKEN

# getattr keeps a failing-before run (PR head 60984b4) about behaviour, not a missing name.
TRANSVERSE_WITHHELD = getattr(cage_engine, "TRANSVERSE_WITHHELD", "TRANSVERSE_WITHHELD")

P = {"cage_depth": "10'-0\"", "hole_diameter": "2'-0\"", "cover_notes": ['3" CLR'],
     "vertical_bars": [{"bar_size": "#5", "verbatim": "(8) #5 VERT. REINF."}],
     "rings": [{"bar_size": "#3", "verbatim": "#3 TIES PER DETAIL"}]}


def _pipeline(tmp_path: Path):
    """dispatcher → calculator → records → review items → export_all, as the pipeline does."""
    from src.bar_takeoff import convert_barlist_to_records
    from src.engine_review import reconcile_withheld_cages
    from src.export import export_all
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Light pole pier cage", "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(P), "problems": [], "conflicts": [], "needs_review": False}
    ex = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    # same collection as src/bar_takeoff.extract_bar_takeoff
    review = [{"job_id": "T", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(ex)), "T", 1)
    bars, review = reconcile_withheld_cages(recs, review)
    export_all([], tmp_path, bar_records=bars, engine_review=review)
    return bars, review


def _ring(rows, key="BarSize"):
    return next(r for r in rows if r[key] == "#3")


# ── review item: visible, not approval-ready, keeps the other rows ────────

def test_cage_is_listed_not_approval_ready_and_keeps_its_rows(tmp_path):
    bars, review = _pipeline(tmp_path)
    assert len(bars) == 3                                     # reconcile did not strip the cage
    assert [it["status"] for it in review] == [TRANSVERSE_WITHHELD]
    assert review[0]["approval_ready"] is False and review[0]["withholds_bars"] is False
    items = json.loads((tmp_path / "engine_review.json").read_text())
    assert items[0]["status"] == TRANSVERSE_WITHHELD and '"#3 TIES PER DETAIL"' in " ".join(map(str, items[0]["problems"]))
    er = list(csv.DictReader(open(tmp_path / "engine_review.csv")))
    assert er[0]["Status"] == TRANSVERSE_WITHHELD and er[0]["ApprovalReady"] == "False"


# ── files: never a zero, never an invented weight ─────────────────────────

def test_csv_json_and_dashboard_keep_the_count_open(tmp_path):
    _pipeline(tmp_path)
    ring = _ring(list(csv.DictReader(open(tmp_path / "barlist.csv"))))
    assert ring["Quantity"] == "" and ring["CutLengthFinal"] == "" and ring["NeedsReview"] == "True"
    assert TRANSVERSE_UNRESOLVED_TOKEN in ring["NeedsReviewReason"]
    dash = _ring(list(csv.DictReader(open(tmp_path / "review_dashboard.csv"))))
    assert dash["Quantity"] == "" and dash["ReadyForUse"] == "False"
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    ring_bar = next(b for b in s["bars"] if b["row"]["source_rule"] == "rule_cage_hoops_standard")
    assert ring_bar["row"]["qty"] is None and ring_bar["weight_lb"] is None
    assert ring_bar["fabrication_withheld"]["token"] == TRANSVERSE_UNRESOLVED_TOKEN
    # the ring contributes nothing to any weight; totals stay consistent
    others = [b["weight_lb"] for b in s["bars"] if b is not ring_bar]
    assert s["total_weight_lb"] == pytest.approx(sum(others))
    assert s["total_weight_lb"] == pytest.approx(s["fabrication_ready_weight_lb"] + s["withheld_weight_lb"])
    assert (s.get("dimension_authority") or {}).get("approval_ready") is False


def test_html_barlist_shows_an_open_count_not_zero(tmp_path):
    _pipeline(tmp_path)
    html = (tmp_path / "barlist_interactive.html").read_text()
    m = re.search(r'"qty":\s*([^,]+),\s*"size":\s*"#3"', html)
    assert m and m.group(1).strip() in ('"—"', '"\\u2014"')   # "—", never 0
    assert re.search(r'stat-val">10 \+ 1 open</div><div class="stat-lbl">Total Pcs', html)


def test_html_barlist_total_is_unchanged_without_open_counts(tmp_path):
    from types import SimpleNamespace

    from src.export_html_barlist import export_html_barlist
    bar = SimpleNamespace(page_number=1, structure_key="page_1", structure_ref="P", structure_label="Pad",
                          structure_dimensions="", bar_mark="401", bar_size="#4", quantity="12",
                          bar_shape="straight", bend_type=None, bend_chart_type="0", shape_type=None, hoop_od_in=None,
                          dim_a=None, dim_b="9-6", dim_g=None, spacing=None, location="mat", description="mat",
                          estimated_cut_length="9-6", cut_length_raw="9-6", fabricator_cut_length="9-6",
                          cut_length_final="9-6", cut_length="9-6", jip_deduction=None, needs_review=False,
                          needs_review_reason=None, confidence=0.9, evidence_text="", bbox_xywh=None)
    html = export_html_barlist([bar], tmp_path).read_text()  # type: ignore[union-attr]
    assert re.search(r'stat-val">12</div><div class="stat-lbl">Total Pcs', html)
    assert re.search(r'"qty":\s*12,', html)


# ── API: rows, review panel, PDF, XLSX, accept ────────────────────────────

@pytest.fixture()
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from src.cnstruct_api import create_app
    from src.cnstruct_store import JobStore
    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    job = tmp_path / "job"
    _pipeline(job)
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "t.db"
        JobStore(db).create_job("J", "t.pdf", str(Path(d) / "p.pdf"), str(job), "m", False)
        app = create_app(out_root=Path(d) / "jobs", db_path=db, redis_url="local://inproc", queue_name="t")
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


def _rows(c):
    r = c.get("/api/v1/jobs/J/rows")
    assert r.status_code == 200, r.text
    return r.json()


def test_api_rows_keep_whole_counts_whole_and_the_open_count_blank(api):
    body = _rows(api)
    assert [r["Quantity"] for r in body["rows"]] == ["", 2, 8]           # not "", 2.0, 8.0
    assert [(it["status"], it["approval_ready"]) for it in body["engine_review"]] == [(TRANSVERSE_WITHHELD, False)]
    er = api.get("/api/v1/jobs/J/engine-review").json()["engine_review"]
    assert er[0]["status"] == TRANSVERSE_WITHHELD and er[0]["approval_ready"] is False


def test_bulk_accept_never_accepts_an_open_count(api):
    r = api.post("/api/v1/jobs/J/accept")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "accepted": 2, "skipped_open_quantity": [0]}
    ring = _rows(api)["rows"][0]
    assert ring["Quantity"] == "" and str(ring["NeedsReview"]).lower() == "true"
    # once a reviewer enters the count on that row, it can be accepted like any other
    assert api.patch("/api/v1/jobs/J/rows/0", json={"field": "Quantity", "new_value": "21"}).status_code == 200
    assert api.post("/api/v1/jobs/J/accept").json() == {"ok": True, "accepted": 3}


def test_xlsx_export_keeps_the_count_open(api):
    import openpyxl
    r = api.get("/api/v1/jobs/J/export/xlsx")
    assert r.status_code == 200, r.text[:300]
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert ws is not None
    hdr = [c.value for c in ws[1]]
    q = hdr.index("Quantity")
    assert [row[q] for row in ws.iter_rows(min_row=2, values_only=True)] == [None, 2, 8]


def test_pdf_export_prints_no_zero_and_no_float_counts(api):
    pytest.importorskip("fpdf")                              # fpdf2 (requirements.txt)
    import fitz
    r = api.get("/api/v1/jobs/J/export/pdf")
    assert r.status_code == 200, r.text[:300]
    text = " ".join(str(p.get_text()) for p in fitz.open(stream=r.content, filetype="pdf"))
    assert "8.0" not in text and "2.0" not in text
    assert TRANSVERSE_UNRESOLVED_TOKEN in text                # the reason is printed with the row
    # restricted rows are itemised "NOT FOR FABRICATION  Row 1 ..." (main's PR #9 PDF)
    ring_line = next(ln for ln in text.splitlines() if re.search(r"(^|\s)Row 1\b", ln))
    assert not re.search(r"\b0 #3\b", ring_line)              # no "0 #3" count


# ── integration with main's fabrication restriction (PRs #9, #11, #18) ──────────
# A transverse_unresolved ring row is withheld steel. On main the fabrication
# state is decided by derived_recalc.WITHHELD_CUT_LENGTH_TOKENS, so the token must
# be listed there, or the row reports itself "unrestricted" in /rows and XLSX.

def test_withheld_ring_is_fabrication_restricted_in_rows_and_xlsx(api):
    import io
    import openpyxl
    ring = _rows(api)["rows"][0]
    assert (ring.get("_fabrication") or {}).get("status") == "restricted", ring.get("_fabrication")
    wb = openpyxl.load_workbook(io.BytesIO(api.get("/api/v1/jobs/J/export/xlsx").content))
    bl = list(wb["Barlist"].iter_rows(values_only=True))
    h = list(bl[0])
    if "Fabrication" in h:
        assert "unrestricted" not in str(bl[1][h.index("Fabrication")]).lower()


def test_revise_on_the_withheld_ring_never_creates_a_cut_length(api):
    r = api.post("/api/v1/jobs/J/rows/0/review",
                 json={"action": "revise", "fields": {"Length": "6-0"}, "note": "customer", "corrector": "dane"})
    ring = _rows(api)["rows"][0]
    for f in ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength"):
        assert not ring.get(f), (r.status_code, f, ring.get(f))
    assert (ring.get("_fabrication") or {}).get("status") == "restricted"


def test_withheld_ring_estimate_is_not_called_a_shop_default():
    from src.rebar_calculator import _withheld_estimate_basis
    basis = _withheld_estimate_basis({"token": "transverse_unresolved", "field": "ring_schedule"}, "Rng")
    assert "shop default" not in basis and "tie note" in basis
