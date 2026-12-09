"""Open job: which Caltrans Structures job an order belongs to.

Owner decision 2026-12-09: one job, one record. An order opens a job once; a
second request for the same job attaches to it; a near match waits for a
person. Every name here is synthetic.
"""
from __future__ import annotations

from datetime import date

import pytest

from src.frontdesk.job_link import job_key, key_part, near
from src.frontdesk.workflow import (ROLE_EDITOR, Actor, Conflict, Forbidden, FrontDeskStore,
                                    NearMatch, NotFound, ValidationFailed)

EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
SERVICE = Actor("service", frozenset({ROLE_EDITOR}), is_human=False)
TODAY = date(2026, 12, 9)
JOB = dict(customer="Sample Builders Inc.", project="Sample Rd Storm Drain", job_number="T-1001")


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "fd.db")


def _order(store, text="Please quote 2 rebar cages for Sample Rd. Thanks, Sam"):
    return store.intake(EDITOR, "message", text=text, today=TODAY)["order_id"]


def _open(store, order_id, **over):
    return store.claim_job(EDITOR, order_id, **{**JOB, **over})


# ── the key ──────────────────────────────────────────────────────────────────
# Shared cases: desktop/src/frontdesk/jobKey.test.ts (cnstruct_v1) pins the same.
KEY_CASES = [
    ("T-1001", "t-1001"),
    ("  Sample   Rd  ", "sample rd"),
    ("Sample Builders Inc.", "sample builders inc"),
    ("#T-1001.", "t-1001"),
    ("T 1001", "t 1001"),          # inner spacing and punctuation stay: not the same as T-1001
    ("", ""),
    (None, ""),
]


@pytest.mark.parametrize("raw, key", KEY_CASES)
def test_key_forgives_only_case_spacing_and_edge_punctuation(raw, key):
    assert key_part(raw) == key


def test_a_different_job_number_under_the_same_customer_and_project_is_near():
    a = job_key("Sample Builders", "Sample Rd", "T-1001")
    assert near(a, job_key("Sample Builders", "Sample Rd", "T-1002"))
    assert near(a, job_key("Other Co", "Elsewhere", "T-1001"))
    assert not near(a, job_key("sample builders", "SAMPLE RD", "t-1001"))   # same job
    assert not near(a, job_key("Other Co", "Elsewhere", "T-2000"))


# ── opening a job ────────────────────────────────────────────────────────────

def test_opening_a_job_claims_then_links_with_an_audit_trail(store):
    oid = _order(store)
    res = _open(store, oid)
    assert res["existing"] is False and res["job_existed"] is False
    assert res["link"]["status"] == "pending"
    done = store.finish_job(EDITOR, oid, ok=True)
    assert done["status"] == "linked"
    actions = [e["action"] for e in store.audit(oid)]
    assert actions[-2:] == ["job_link_requested", "job_linked"]
    assert "Sample" not in str([e["details"] for e in store.audit(oid)])   # no customer text in audit


def test_opening_the_same_order_twice_makes_one_link(store):
    oid = _order(store)
    first = _open(store, oid)["link"]
    again = _open(store, oid, job_number="T-9999")          # a repeat never moves the order
    assert again["existing"] is True and again["link"]["link_id"] == first["link_id"]
    store.finish_job(EDITOR, oid, ok=True)
    assert store.finish_job(EDITOR, oid, ok=True)["status"] == "linked"   # repeat confirm is harmless


def test_a_second_request_for_the_same_job_attaches_to_it(store):
    a, b = _order(store), _order(store, "Re: Sample Rd cages, add 1 more")
    _open(store, a)
    store.finish_job(EDITOR, a, ok=True)
    res = _open(store, b, customer="sample builders inc", project="SAMPLE RD STORM DRAIN")
    assert res["job_existed"] is True
    store.finish_job(EDITOR, b, ok=True)
    linked = store.orders_for_job("Sample Builders Inc.", "Sample Rd Storm Drain", "T-1001")
    assert [x["order_id"] for x in linked] == [a, b]


def test_a_near_match_waits_for_a_person(store):
    a, b = _order(store), _order(store)
    _open(store, a)
    store.finish_job(EDITOR, a, ok=True)
    with pytest.raises(NearMatch) as exc:
        _open(store, b, job_number="T-1002")
    assert exc.value.matches == [{"customer": JOB["customer"], "project": JOB["project"],
                                  "job_number": "T-1001"}]
    assert store.job_link(b) is None                         # nothing written
    res = _open(store, b, job_number="T-1002", confirm_near_match=True)
    assert res["job_existed"] is False                       # confirming never merges


@pytest.mark.parametrize("over", [{"project": ""}, {"job_number": "  "}])
def test_project_and_job_number_are_required(store, over):
    oid = _order(store)
    with pytest.raises(ValidationFailed):
        _open(store, oid, **over)
    assert store.job_link(oid) is None


def test_a_service_caller_cannot_open_a_job(store):
    oid = _order(store)
    with pytest.raises(Forbidden):
        store.claim_job(SERVICE, oid, **JOB)
    with pytest.raises(Forbidden):
        store.claim_job(Actor("nobody"), oid, **JOB)


def test_a_failed_open_is_kept_and_can_be_retried(store):
    oid = _order(store)
    _open(store, oid)
    failed = store.finish_job(EDITOR, oid, ok=False, failure="Caltrans Structures did not answer")
    assert failed["status"] == "failed" and "did not answer" in failed["failure"]
    assert store.job_link(oid) is None
    again = _open(store, oid)
    assert again["existing"] is False and again["link"]["link_id"] != failed["link_id"]


def test_finish_without_a_claim_is_refused(store):
    with pytest.raises(NotFound):
        store.finish_job(EDITOR, _order(store), ok=True)


def test_links_are_permanent(store):
    import sqlite3
    oid = _order(store)
    _open(store, oid)
    store.finish_job(EDITOR, oid, ok=True)
    with store._conn(write=True) as c, pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM fd_job_links")


def test_a_rejected_order_cannot_open_a_job(store, monkeypatch):
    oid = _order(store)
    with store._conn(write=True) as c:
        c.execute("UPDATE fd_orders SET status='rejected' WHERE order_id=?", (oid,))
    with pytest.raises(Conflict):
        _open(store, oid)


# ── routes ───────────────────────────────────────────────────────────────────

@pytest.fixture
def client(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.frontdesk import api as fd_api
    from src.frontdesk.api import PREFIX, build_router
    monkeypatch.setattr(fd_api, "actor_for", lambda request: EDITOR)
    app = FastAPI()
    app.include_router(build_router(store, None))
    return TestClient(app), PREFIX


def test_routes_open_confirm_and_read_back(store, client):
    c, prefix = client
    oid = _order(store)
    assert c.get(f"{prefix}/orders/{oid}/job").status_code == 404
    r = c.post(f"{prefix}/orders/{oid}/job", json=JOB)
    assert r.status_code == 200, r.text
    assert r.json()["link"]["status"] == "pending"
    r = c.post(f"{prefix}/orders/{oid}/job/done", json={"ok": True})
    assert r.json()["link"]["status"] == "linked"
    assert c.get(f"{prefix}/orders/{oid}/job").json()["link"]["requested_by_label"]
    r = c.get(f"{prefix}/jobs/orders", params={k: JOB[k] for k in ("customer", "project", "job_number")})
    assert [x["order_id"] for x in r.json()["orders"]] == [oid]


def test_route_near_match_is_a_409_with_the_matches(store, client):
    c, prefix = client
    a, b = _order(store), _order(store)
    c.post(f"{prefix}/orders/{a}/job", json=JOB)
    c.post(f"{prefix}/orders/{a}/job/done", json={"ok": True})
    r = c.post(f"{prefix}/orders/{b}/job", json={**JOB, "job_number": "T-1002"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "near_match"
    assert r.json()["detail"]["matches"][0]["job_number"] == "T-1001"


def test_route_missing_job_number_is_422(store, client):
    c, prefix = client
    r = c.post(f"{prefix}/orders/{_order(store)}/job", json={**JOB, "job_number": ""})
    assert r.status_code == 422
