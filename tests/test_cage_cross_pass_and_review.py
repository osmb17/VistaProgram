"""Withheld cages stay withheld across extraction passes, and the reason reaches the PRO API.

Uses the recorded live G06 responses: the cropped Sonnet 4.5 read (blocked) and the Opus 5.5
read (valid). The pipeline can read one page in several passes (region crops, whole-page
recovery, detail second pass) and keep the better-scoring one; these tests reproduce two
passes disagreeing about the same cage.
"""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest
from PIL import Image

from src.bar_takeoff import extract_bar_takeoff
from src.engine_review import reconcile_withheld_cages, same_structure
from src.export import export_all
from src.schema import BarRecord

FIX = Path(__file__).parent / "fixtures"


class _Recorded:
    _FILES = (("page_map", "page_map_response.json"), ("bar_takeoff", "bar_takeoff_response.json"),
              ("legend_rows", "legend_rows_response.json"))

    def __init__(self, name, extra_structures=()):
        self.d, self._last_stop_reason, self.extra = FIX / name, "end_turn", list(extra_structures)

    def _call(self, prompt, image, max_tokens, context=""):
        for prefix, f in self._FILES:
            if context.startswith(prefix):
                data = json.loads((self.d / f).read_text())
                if prefix == "bar_takeoff" and self.extra:
                    data["structures"] += copy.deepcopy(self.extra)
                return data
        raise AssertionError(context)

    def _write_debug_file(self, *_a, **_k):
        pass


WALL = {"structure_ref": "W1", "structure_label": "Retaining wall stem", "element_type": "wall",
        "dimensions": {"length": "10-0", "height": "4-0", "thickness": "8"},
        "rebar_callouts": [{"bar_size": "#5", "quantity": 6, "bar_type": "fixed_qty", "bar_marks": ["W1"],
                            "location": "horizontal each face", "shape_type": "straight", "dim_b": "9-8",
                            "evidence_text": "(6) #5 HORIZ EF"}]}


def _pass(name, tmp_path, review, extra=()):
    img = tmp_path / f"{name}.png"
    Image.new("RGB", (1240, 1754), "white").save(img)
    bars, _ = extract_bar_takeoff([], 1, [], 1240, 1754, img, "T", extractor=_Recorded(name, extra),
                                  engine_review=review)
    return bars


@pytest.mark.parametrize("order", ["blocked_then_valid", "valid_then_blocked"])
def test_cross_pass_conflict_cannot_reintroduce_fabrication_rows(order, tmp_path):
    review = []
    blocked = _pass("g06_sonnet45_crop", tmp_path, review)            # INPUT_BLOCKED, 0 bars
    valid = _pass("g06_opus55_r2", tmp_path, review, extra=[WALL])     # 3 cage bars + wall bars
    assert blocked == [] and {b.bar_mark for b in valid} >= {"S400", "400", "401"}
    # pipeline keeps the better-scoring pass: the valid one wins either way
    all_bars = (blocked + valid) if order == "blocked_then_valid" else (valid + blocked)
    kept, items = reconcile_withheld_cages(all_bars, review)
    assert not any(b.structure_ref == "DRILLED PIER FOOTING-RBP" for b in kept)
    assert kept and all(b.structure_ref == "W1" for b in kept)          # unrelated structure untouched
    (item,) = items
    assert item["status"] == "INPUT_BLOCKED" and item["cross_pass_conflict"] is True
    assert item["fabrication_rows"] == 0 and item["approval_ready"] is False
    other = {r["bar_mark"]: r for r in item["cross_pass_rows"]}
    assert set(other) == {"S400", "400", "401"}
    # both observations preserved: the blocked read and the other pass's engine inputs
    assert item["cage_params"]["cage_depth"]["verbatim"] == "12-0"
    assert other["S400"]["engine"] == "classic" and other["S400"]["engine_inputs"]["cage_depth_ft"] == 10.0
    assert other["S400"]["dimension_authority"]["approval_ready"] is False


def test_cross_pass_evidence_is_exported(tmp_path):
    review = []
    bars = _pass("g06_sonnet45_crop", tmp_path, review) + _pass("g06_opus55_r2", tmp_path, review)
    kept, items = reconcile_withheld_cages(bars, review)
    out = tmp_path / "out"
    export_all([], out, bar_records=kept, engine_review=items)
    assert not (out / "barlist.csv").exists() and not (out / "classic_barlist.json").exists()
    (row,) = list(csv.DictReader(open(out / "engine_review.csv")))
    assert row["Status"] == "INPUT_BLOCKED" and row["CrossPassConflict"] == "True"
    assert row["WithheldCrossPassRows"] == "3" and row["ApprovalReady"] == "False"
    assert "cage_depth=12-0 [DESIGN] @ Section view left side dimension" in row["ExtractedValues"]
    full = json.loads((out / "engine_review.json").read_text())[0]
    assert len(full["cross_pass_rows"]) == 3 and full["withheld_callouts"]


def _rec(page, ref, label, mark="A1"):
    return BarRecord(job_id="T", page_number=page, structure_key=f"page_{page}", structure_ref=ref,
                     structure_label=label, bar_mark=mark, bar_size="#4", quantity="1",
                     evidence_text="(1) #4")


def test_identity_is_structure_not_page():
    item = {"page_number": 1, "structure_ref": "DRILLED PIER FOOTING-RBP",
            "structure_label": "Drilled Pier Footing - RBP (Non-Constrained Cables)"}
    assert same_structure(item, 1, "DRILLED PIER FOOTING-RBP", "Drilled Pier Footing-RBP - Arrellanes ES")
    assert same_structure(item, 1, None, "DRILLED PIER FOOTING-RBP")          # label-only pass
    assert not same_structure(item, 1, "W1", "Retaining wall stem")            # same page, other structure
    assert not same_structure(item, 2, "DRILLED PIER FOOTING-RBP", "Other sheet pier")  # other page, weak match
    assert same_structure(item, 4, "DRILLED PIER FOOTING-RBP",
                          "Drilled Pier Footing - RBP (Non-Constrained Cables)")  # exact identity, any page
    kept, _ = reconcile_withheld_cages([_rec(1, "W1", "Retaining wall stem"), _rec(1, None, None)], [dict(item)])
    assert len(kept) == 2


# ── PRO API visibility ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def api(tmp_path):
    from fastapi.testclient import TestClient
    from src.cnstruct_api import create_app
    from src.cnstruct_store import JobStore
    db = tmp_path / "t.db"
    app = create_app(out_root=tmp_path / "jobs", db_path=db, redis_url="local://inproc", queue_name="t")
    jobs = JobStore(db)

    def make(job_id, with_bars):
        review = []
        bars = _pass("g06_sonnet45", tmp_path, review, extra=[WALL] if with_bars else [])
        out = tmp_path / job_id
        export_all([], out, bar_records=bars, engine_review=review)
        jobs.create_job(job_id, "g06.pdf", str(tmp_path / "g06.pdf"), str(out), "m", False)
        jobs.update_job_status(job_id, "completed", message="Ready for review")
        return out

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c, make


def test_fully_withheld_job_shows_its_reason_not_not_yet_generated(api):
    c, make = api
    make("J_WITHHELD", with_bars=False)
    r = c.get("/api/v1/jobs/J_WITHHELD/rows")
    assert r.status_code == 409
    d = r.json()["detail"]
    assert "Barlist not yet generated" not in d
    for text in ("No fabrication rows were produced", "Drilled Pier Footing - RBP", "INPUT_BLOCKED",
                 "'#8#4' is not a bar size", "cage_depth \"1'-12\"\" (DESIGN, Section view, left side dimension)",
                 "Withheld rows: 3", "not approval-ready"):
        assert text in d, text
    for path in ("/api/v1/jobs/J_WITHHELD/export/xlsx", "/api/v1/jobs/J_WITHHELD/export/pdf"):
        assert c.get(path).status_code == 409                                   # no fabrication export
    assert c.post("/api/v1/jobs/J_WITHHELD/accept").status_code == 409          # nothing to bulk-accept
    arts = {a["name"]: a["exists"] for a in c.get("/api/v1/jobs/J_WITHHELD/artifacts").json()["artifacts"]}
    assert arts["engine_review.csv"] and arts["engine_review.json"] and not arts["barlist.csv"]
    dl = c.get("/api/v1/jobs/J_WITHHELD/download/engine_review.csv")
    assert dl.status_code == 200 and "INPUT_BLOCKED" in dl.text


def test_mixed_job_serves_valid_rows_plus_the_review_item(api):
    c, make = api
    make("J_MIXED", with_bars=True)
    body = c.get("/api/v1/jobs/J_MIXED/rows").json()
    assert body["total"] > 0 and all(r["StructureRef"] == "W1" for r in body["rows"])
    (er,) = body["engine_review"]
    assert er["status"] == "INPUT_BLOCKED" and er["approval_ready"] is False and er["fabrication_rows"] == 0
    assert any(v["field"] == "cage_depth" and v["verbatim"] == "1'-12\"" and v["authority"] == "DESIGN"
               for v in er["extracted_values"])
    assert er["withheld_rows"] == 3


def test_engine_review_endpoint_serves_structured_items_for_withheld_and_mixed_jobs(api):
    c, make = api
    make("J_WITHHELD", with_bars=False)
    make("J_MIXED", with_bars=True)
    for job in ("J_WITHHELD", "J_MIXED"):
        r = c.get(f"/api/v1/jobs/{job}/engine-review")
        assert r.status_code == 200
        (er,) = r.json()["engine_review"]
        assert er["status"] == "INPUT_BLOCKED" and er["approval_ready"] is False
        assert er["fabrication_rows"] == 0 and er["withheld_rows"] == 3
        assert any("'#8#4' is not a bar size" in p for p in er["problems"])
    assert c.get("/api/v1/jobs/NOPE/engine-review").status_code == 404


def test_job_without_review_items_keeps_the_original_message(api, tmp_path):
    from src.cnstruct_store import JobStore
    c, _ = api
    out = tmp_path / "J_EMPTY"
    out.mkdir()
    JobStore(tmp_path / "t.db").create_job("J_EMPTY", "x.pdf", str(tmp_path / "x.pdf"), str(out), "m", False)
    r = c.get("/api/v1/jobs/J_EMPTY/rows")
    assert r.status_code == 404 and r.json()["detail"] == "Barlist not yet generated"
