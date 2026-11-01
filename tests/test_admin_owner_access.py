"""The allowlisted administrator keeps working, plan lookup or not.

PRO now requires an active Classic Pro plan for paid model calls. The operator
on CNSTRUCT_ADMIN_IDS must not depend on that lookup: an admin is decided
server-side, before any call to Classic, so a Classic outage, a plan
misconfiguration or an unreachable base URL can never lock the operator out of
his own instance -- including the pre-ownership jobs, which are admin-only.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")

from tests.pro_auth_support import bearer, make_job, secured_client  # noqa: E402

ADMIN = bearer("admin_d")
USER = bearer("user_a")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """Classic is unreachable: every plan lookup raises."""
    from src import pro_auth

    def no_classic(token, cfg):
        raise AssertionError("the admin path must not call Classic for a plan")

    with secured_client(monkeypatch, tmp_path) as c:
        monkeypatch.setattr(pro_auth, "fetch_classic_me", no_classic)
        pro_auth._me_cache.clear()
        make_job(c, "CN_LEGACY_job", None)
        make_job(c, "CN_A_job", "user_a")
        yield c


def test_admin_reads_lists_and_downloads_without_a_plan_lookup(client):
    assert client.get("/api/v1/jobs/CN_LEGACY_job", headers=ADMIN).status_code == 200
    listed = {j["job_id"] for j in client.get("/api/v1/jobs", headers=ADMIN).json()}
    assert {"CN_LEGACY_job", "CN_A_job"} <= listed
    assert client.get("/api/v1/jobs/CN_LEGACY_job/download/barlist.csv",
                      headers=ADMIN).status_code == 200
    assert client.get("/api/v1/jobs/CN_LEGACY_job/pages/1", headers=ADMIN).status_code == 200
    assert client.get("/api/v1/admin/metrics", headers=ADMIN).status_code == 200


def test_admin_can_start_a_paid_extraction_without_a_plan_lookup(client):
    r = client.post("/api/v1/jobs/CN_LEGACY_job/extract", headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    assert client.enqueued, "the extraction was not enqueued"


def test_admin_can_mint_links_for_an_unclaimed_job(client):
    body = client.get("/api/v1/jobs/CN_LEGACY_job/link-token", headers=ADMIN).json()
    assert body["enabled"] is True
    query = body["links"]["download/barlist.csv"]
    assert client.get(f"/api/v1/jobs/CN_LEGACY_job/download/barlist.csv?{query}"
                      ).status_code == 200


def test_a_normal_user_still_depends_on_the_plan_and_is_refused_cleanly(client):
    # Classic unreachable -> 503, never an accidental allow.
    r = client.post("/api/v1/jobs/CN_A_job/extract", headers=USER, json={})
    assert r.status_code == 503
    assert client.enqueued == []
    # ...and a plain read of his own job needs no plan at all.
    assert client.get("/api/v1/jobs/CN_A_job", headers=USER).status_code == 200
