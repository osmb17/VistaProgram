"""
Tests for the plan-workspace markup + calibration API (Track B2).

Markup geometry is canonical PAGE SPACE and the source PDF is never touched,
so these only exercise storage/lifecycle semantics: creation, edit, page
isolation, deletion, clearing, calibration round-trip, and — importantly —
that one corrupt stored row cannot take down a whole page of markup.
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client_and_db():
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "test.db"
        from src.cnstruct_api import create_app
        app = create_app(
            out_root=Path(d) / "jobs",
            db_path=db,
            redis_url="local://inproc",
            queue_name="test",
        )
        with TestClient(app, raise_server_exceptions=False) as c:
            # Seed a job directly through the store the app is using.
            from src.cnstruct_store import JobStore
            JobStore(db).create_job("J1", "plans.pdf", str(Path(d) / "p.pdf"),
                                    str(Path(d) / "out"), "m", False)
            yield c, db


RECT = {"page": 1, "type": "rectangle",
        "geometry": {"x": 100, "y": 200, "w": 300, "h": 120}}


def test_create_read_and_page_isolation(client_and_db):
    c, _ = client_and_db
    assert c.put("/api/v1/jobs/J1/markups/m1", json=RECT).status_code == 200
    c.put("/api/v1/jobs/J1/markups/m2",
          json={**RECT, "page": 2, "type": "point", "geometry": {"x": 5, "y": 6}})

    all_m = c.get("/api/v1/jobs/J1/markups").json()["markups"]
    assert len(all_m) == 2

    p1 = c.get("/api/v1/jobs/J1/markups", params={"page": 1}).json()["markups"]
    assert [m["id"] for m in p1] == ["m1"]
    # Geometry survives the round trip in page space, unchanged.
    assert p1[0]["geometry"] == {"x": 100, "y": 200, "w": 300, "h": 120}
    assert p1[0]["source"] == "user"

    p2 = c.get("/api/v1/jobs/J1/markups", params={"page": 2}).json()["markups"]
    assert [m["id"] for m in p2] == ["m2"]
    assert c.get("/api/v1/jobs/J1/markups", params={"page": 3}).json()["markups"] == []


def test_put_is_upsert_so_edits_do_not_duplicate(client_and_db):
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/markups/m1", json=RECT)
    moved = {**RECT, "geometry": {"x": 111, "y": 222, "w": 300, "h": 120}}
    r = c.put("/api/v1/jobs/J1/markups/m1", json=moved)
    assert r.status_code == 200
    rows = c.get("/api/v1/jobs/J1/markups").json()["markups"]
    assert len(rows) == 1
    assert rows[0]["geometry"]["x"] == 111


def test_note_and_measurement_persist_with_metadata(client_and_db):
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/markups/n1", json={
        "page": 1, "type": "note", "geometry": {"x": 10, "y": 20},
        "metadata": {"text": "verify bar size against S-3"},
    })
    c.put("/api/v1/jobs/J1/markups/d1", json={
        "page": 1, "type": "measurement",
        "geometry": {"a": {"x": 0, "y": 0}, "b": {"x": 600, "y": 0}},
        "metadata": {"inches": 62.0, "label": "5'-2\""},
    })
    rows = {m["id"]: m for m in c.get("/api/v1/jobs/J1/markups", params={"page": 1}).json()["markups"]}
    assert rows["n1"]["metadata"]["text"] == "verify bar size against S-3"
    # A stored measurement keeps its own computed length, so it still reads
    # correctly even if the page's calibration is later cleared.
    assert rows["d1"]["metadata"]["inches"] == 62.0
    assert rows["d1"]["geometry"]["b"] == {"x": 600, "y": 0}


def test_delete_one_and_clear_page(client_and_db):
    c, _ = client_and_db
    for i in (1, 2, 3):
        c.put(f"/api/v1/jobs/J1/markups/m{i}", json=RECT)
    c.put("/api/v1/jobs/J1/markups/other", json={**RECT, "page": 2})

    assert c.delete("/api/v1/jobs/J1/markups/m2").json()["ok"] is True
    assert len(c.get("/api/v1/jobs/J1/markups").json()["markups"]) == 3

    cleared = c.delete("/api/v1/jobs/J1/markups", params={"page": 1}).json()
    assert cleared["deleted"] == 2
    left = c.get("/api/v1/jobs/J1/markups").json()["markups"]
    assert [m["id"] for m in left] == ["other"]          # page 2 untouched


def test_rejects_bad_input(client_and_db):
    c, _ = client_and_db
    assert c.put("/api/v1/jobs/J1/markups/x", json={**RECT, "source": "hacker"}).status_code == 400
    assert c.put("/api/v1/jobs/J1/markups/x", json={**RECT, "page": 0}).status_code == 400
    assert c.put("/api/v1/jobs/J1/markups/x", json={**RECT, "type": "  "}).status_code == 400
    assert c.put("/api/v1/jobs/NOPE/markups/x", json=RECT).status_code == 404


def test_future_ai_sources_are_already_accepted(client_and_db):
    """The model must not need a migration when AI overlays arrive."""
    c, _ = client_and_db
    r = c.put("/api/v1/jobs/J1/markups/ai1", json={
        "page": 1, "type": "ai_evidence", "source": "ai",
        "geometry": {"x": 1, "y": 2, "w": 3, "h": 4},
        "metadata": {"row_idx": 7, "confidence": 0.82},
    })
    assert r.status_code == 200
    assert r.json()["source"] == "ai"


def test_malformed_stored_markup_does_not_break_the_page(client_and_db):
    """A corrupt row is skipped, not fatal — the rest of the page still loads."""
    c, db = client_and_db
    c.put("/api/v1/jobs/J1/markups/good", json=RECT)
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO job_markups (id,job_id,page,type,geometry) "
                     "VALUES ('bad','J1',1,'rectangle','{not json')")
        conn.execute("INSERT INTO job_markups (id,job_id,page,type,geometry) "
                     "VALUES ('bad2','J1',1,'rectangle','[1,2,3]')")
    r = c.get("/api/v1/jobs/J1/markups", params={"page": 1})
    assert r.status_code == 200
    assert [m["id"] for m in r.json()["markups"]] == ["good"]


def test_calibration_round_trip_and_page_scope(client_and_db):
    c, _ = client_and_db
    body = {"inches_per_page_px": 62 / 600, "ref_page_px": 600, "ref_inches": 62}
    assert c.put("/api/v1/jobs/J1/calibration/1", json=body).status_code == 200

    pages = c.get("/api/v1/jobs/J1/calibration").json()["pages"]
    assert set(pages) == {"1"} or set(pages) == {1}      # JSON keys stringify
    got = pages["1"] if "1" in pages else pages[1]
    assert got["ref_inches"] == 62
    assert got["inches_per_page_px"] == pytest.approx(62 / 600)

    # A second page keeps its own scale.
    c.put("/api/v1/jobs/J1/calibration/3",
          json={"inches_per_page_px": 62 / 300, "ref_page_px": 300, "ref_inches": 62})
    pages = c.get("/api/v1/jobs/J1/calibration").json()["pages"]
    assert len(pages) == 2

    assert c.delete("/api/v1/jobs/J1/calibration/1").json()["ok"] is True
    assert len(c.get("/api/v1/jobs/J1/calibration").json()["pages"]) == 1


def test_calibration_rejects_nonpositive(client_and_db):
    c, _ = client_and_db
    bad = {"inches_per_page_px": 0, "ref_page_px": 600, "ref_inches": 62}
    assert c.put("/api/v1/jobs/J1/calibration/1", json=bad).status_code == 400


def test_cors_allows_put_for_upserts(client_and_db):
    """Markups, calibration and job feedback are all PUT upserts. If PUT is
    missing from allow_methods the browser rejects them with an opaque
    'Failed to fetch' while curl still works — so pin it."""
    c, _ = client_and_db
    r = c.options("/api/v1/jobs/J1/markups/m1", headers={
        "Origin": "http://localhost:5180",
        "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type",
    })
    assert r.status_code == 200
    assert "PUT" in r.headers.get("access-control-allow-methods", "")


# ── Track B4: scale source + trust ───────────────────────────────────────────

def test_scale_records_source_status_and_label(client_and_db):
    c, _ = client_and_db
    r = c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 48 / 300, "ref_page_px": 600, "ref_inches": 96,
        "source": "manual_scale_entry", "label": "1/4\" = 1'-0\"", "scale_factor": 48,
    })
    assert r.json()["ok"] is True
    got = c.get("/api/v1/jobs/J1/calibration").json()["pages"]["1"]
    assert got["source"] == "manual_scale_entry"
    assert got["status"] == "confirmed"        # derived server-side
    assert got["scale_factor"] == 48
    assert got["label"].startswith("1/4")


def test_machine_scale_is_marked_suggested_not_confirmed(client_and_db):
    """A client cannot pass itself off as confirmed: status is derived."""
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 0.16, "ref_page_px": 600, "ref_inches": 96,
        "source": "ai_detected", "confidence": 0.83,
    })
    got = c.get("/api/v1/jobs/J1/calibration").json()["pages"]["1"]
    assert got["source"] == "ai_detected"
    assert got["status"] == "suggested"
    assert got["confidence"] == 0.83


def test_suggested_scale_never_overwrites_a_confirmed_one(client_and_db):
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 0.16, "ref_page_px": 600, "ref_inches": 96,
        "source": "manual_calibration",
    })
    r = c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 999.0, "ref_page_px": 1, "ref_inches": 999,
        "source": "ai_detected", "confidence": 0.99,
    })
    # Politely declined, not an error — and the human's number is untouched.
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert "confirmed" in r.json()["skipped_reason"]
    got = c.get("/api/v1/jobs/J1/calibration").json()["pages"]["1"]
    assert got["source"] == "manual_calibration"
    assert got["inches_per_page_px"] == 0.16


def test_human_may_override_a_machine_scale(client_and_db):
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 0.5, "ref_page_px": 600, "ref_inches": 300,
        "source": "pdf_metadata",
    })
    r = c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 0.16, "ref_page_px": 600, "ref_inches": 96,
        "source": "manual_scale_entry", "label": "1/4\" = 1'-0\"", "scale_factor": 48,
    })
    assert r.json()["ok"] is True
    got = c.get("/api/v1/jobs/J1/calibration").json()["pages"]["1"]
    assert got["status"] == "confirmed"
    assert got["inches_per_page_px"] == 0.16


def test_scale_source_is_validated(client_and_db):
    c, _ = client_and_db
    bad = {"inches_per_page_px": 0.16, "ref_page_px": 600, "ref_inches": 96,
           "source": "vibes"}
    assert c.put("/api/v1/jobs/J1/calibration/1", json=bad).status_code == 400
    neg = {"inches_per_page_px": 0.16, "ref_page_px": 600, "ref_inches": 96,
           "scale_factor": -48}
    assert c.put("/api/v1/jobs/J1/calibration/1", json=neg).status_code == 400


def test_pages_keep_independent_scales_and_sources(client_and_db):
    c, _ = client_and_db
    c.put("/api/v1/jobs/J1/calibration/1", json={
        "inches_per_page_px": 48 / 300, "ref_page_px": 600, "ref_inches": 96,
        "source": "manual_scale_entry", "scale_factor": 48, "label": "1/4\" = 1'-0\""})
    c.put("/api/v1/jobs/J1/calibration/2", json={
        "inches_per_page_px": 240 / 300, "ref_page_px": 600, "ref_inches": 480,
        "source": "ai_detected", "scale_factor": 240, "confidence": 0.6})
    pages = c.get("/api/v1/jobs/J1/calibration").json()["pages"]
    assert pages["1"]["status"] == "confirmed" and pages["1"]["scale_factor"] == 48
    assert pages["2"]["status"] == "suggested" and pages["2"]["scale_factor"] == 240
    # Clearing one page leaves the other alone.
    c.delete("/api/v1/jobs/J1/calibration/1")
    assert set(c.get("/api/v1/jobs/J1/calibration").json()["pages"]) == {"2"}


def test_legacy_rows_default_to_manual_confirmed(client_and_db):
    """Scales written before B4 must keep working and read as human-set."""
    c, db = client_and_db
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO job_page_calibration (job_id,page,inches_per_page_px,"
            "ref_page_px,ref_inches) VALUES ('J1',5,0.16,600,96)")
    got = c.get("/api/v1/jobs/J1/calibration").json()["pages"]["5"]
    assert got["source"] == "manual_calibration"
    assert got["status"] == "confirmed"
