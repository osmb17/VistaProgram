"""Engine review flags must reach every place a barlist row is read.

Before: _bar_row_to_callout() put engine flags only in `notes`, which no later
stage reads, so a DRAFT template, a Dane-pending formula or a shape the
calculator cannot represent exported as NeedsReview=False -- fabrication-ready.
The XLSX shop sheet ("Vista Steel") had no NeedsReview column at all.

These run the real chain -- vistadetail engine -> adapter -> calculator ->
BarRecord -> export_all -> barlist.csv -> authenticated API -- with the
templates' own default inputs. No model calls.
"""
from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

import pytest

from tests.pro_auth_support import bearer, make_job, secured_client

A = bearer("user_a")


def _engine_barlist(out_dir: Path) -> Path:
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates.catch_basin import CatchBasinTemplate
    from vistadetail.engine.templates.pipe_encasement import PipeEncasementTemplate
    from vistadetail.engine.templates.wingwall import WingwallTemplate

    from src.bar_takeoff import convert_barlist_to_records
    from src.export import export_all
    from src.rebar_calculator import generate_full_barlist
    from src.vista_engine_adapter import _SilentReasoningLog, _bar_row_to_callout

    logging.disable(logging.WARNING)
    try:
        structures = []
        for cls, code, label in [(CatchBasinTemplate, "VISTA_RECT_VAULT", "catch basin"),
                                 (WingwallTemplate, "VISTA_WINGWALL", "wingwall"),
                                 (PipeEncasementTemplate, "VISTA_PIPE_ENCASEMENT", "pipe encasement")]:
            t = cls()
            raw = {f.name: f.default for f in t.inputs if f.default is not None}
            rows = generate_barlist(t, raw, _SilentReasoningLog(), call_ai=False)
            callouts = [dict(_bar_row_to_callout(r, code), parametric_plan=code) for r in rows]
            structures.append({"structure_label": label, "structure_ref": label, "page_number": 1,
                               "dimensions": {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""},
                               "rebar_callouts": callouts})
        entries = generate_full_barlist({"job_id": "t", "structures": structures})
        export_all([], out_dir, bar_records=convert_barlist_to_records(entries, "t", 1))
    finally:
        logging.disable(logging.NOTSET)
    return out_dir / "barlist.csv"


@pytest.fixture(scope="module")
def barlist_csv(tmp_path_factory) -> Path:
    return _engine_barlist(tmp_path_factory.mktemp("engine_review"))


def _by_mark(rows):
    return {r["BarMark"]: r for r in rows if r.get("BarMark") not in ("", "auto")}


def _flag(v) -> bool:
    return str(v).strip().lower() in {"true", "1", "yes"}


# Rows the ENGINE flagged, and a word its reason must carry.
FLAGGED = {"801": "DRAFT catch basin", "802": "DRAFT catch basin", "803": "DRAFT catch basin",
           "601": "Dane", "501": "not representable", "401": "not representable"}
CLEAN = ("402", "403", "404")   # wingwall spreaders: the engine raised nothing


def test_engine_flags_reach_barlist_csv(barlist_csv):
    rows = _by_mark(csv.DictReader(open(barlist_csv, encoding="utf-8")))
    for mark, word in FLAGGED.items():
        assert _flag(rows[mark]["NeedsReview"]), mark
        assert word in rows[mark]["NeedsReviewReason"], (mark, rows[mark]["NeedsReviewReason"])


def test_wingwall_standee_is_exported_not_dropped(barlist_csv):
    """401 is the wingwall's Dane-gold-confirmed standee grid (shop rule, not a
    drawn quantity). It was silently deleted by the slab-standee height rule.
    It must export, at the engine's 4'-9" stock length, flagged with its legs."""
    rows = _by_mark(csv.DictReader(open(barlist_csv, encoding="utf-8")))
    st = rows["401"]
    assert st["Quantity"] == "12" and st["BarSize"] == "#4"
    assert st["EstimatedCutLength"] == "4-9"
    assert _flag(st["NeedsReview"]) and "legs B=1-6 C=0-8 D=0-5" in st["NeedsReviewReason"]


def test_unflagged_engine_rows_are_not_flagged(barlist_csv):
    """Propagating flags must not invent them."""
    rows = _by_mark(csv.DictReader(open(barlist_csv, encoding="utf-8")))
    for mark in CLEAN:
        assert not _flag(rows[mark]["NeedsReview"]), mark


def test_api_rows_serve_engine_flags_unreviewed(monkeypatch, tmp_path, barlist_csv):
    with secured_client(monkeypatch, tmp_path) as c:
        out = make_job(c, "CN_REVIEW_job", "user_a", status="completed")
        (out / "barlist.csv").write_bytes(barlist_csv.read_bytes())
        r = c.get("/api/v1/jobs/CN_REVIEW_job/rows", headers=A)
        assert r.status_code == 200, r.text
        body = r.json()
        rows = body["rows"] if isinstance(body, dict) else body
        served = _by_mark([{k: str(v) for k, v in row.items()} | {"_raw": row} for row in rows])
        for mark, word in FLAGGED.items():
            assert _flag(served[mark]["NeedsReview"]) and word in served[mark]["NeedsReviewReason"]
            assert served[mark]["_review_status"] == "unreviewed"   # never pre-approved


def test_xlsx_shop_sheet_carries_review_columns(monkeypatch, tmp_path, barlist_csv):
    openpyxl = pytest.importorskip("openpyxl")
    with secured_client(monkeypatch, tmp_path) as c:
        out = make_job(c, "CN_REVIEW_job", "user_a", status="completed")
        (out / "barlist.csv").write_bytes(barlist_csv.read_bytes())
        link = c.get("/api/v1/jobs/CN_REVIEW_job/link-token", headers=A).json()["links"]["export/xlsx"]
        r = c.get(f"/api/v1/jobs/CN_REVIEW_job/export/xlsx?{link}")
        assert r.status_code == 200, r.text[:300]
        ws = openpyxl.load_workbook(io.BytesIO(r.content))["Vista Steel"]
        head = [cell.value for cell in ws[1]]
        # appended, never reordered: the original shop columns keep their positions
        assert head[:12] == ["BarMark", "Quantity", "BarSize", "BendType", "DimA", "DimB", "DimG",
                             "EstCutLength", "FabCutLength", "Spacing", "Location", "StructureLabel"]
        assert head[12:14] == ["NeedsReview", "NeedsReviewReason"]
        sheet = {str(row[0]): row for row in ws.iter_rows(min_row=2, values_only=True)}
        for mark, word in FLAGGED.items():
            assert _flag(sheet[mark][12]) and word in str(sheet[mark][13]), mark
        for mark in CLEAN:
            assert not _flag(sheet[mark][12]), mark
