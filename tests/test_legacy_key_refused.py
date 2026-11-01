"""The retired shared key authorizes nothing, on every sensitive endpoint.

`CNSTRUCT_API_KEY` shipped inside the web bundle, so it never identified
anyone. This sweep presents it -- as the `X-API-Key` header, as an `api_key=`
query parameter, as a bearer token, and in both places at once -- as the ONLY
credential on every route that reads, lists, downloads, exports, changes or
deletes customer work, and on the admin routes. Each must answer 401, and
nothing may change.

The value used here is a test fixture from tests/pro_auth_support.py. The real
key is treated as compromised and never appears in this repository.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")

from tests.pro_auth_support import bearer, make_job, secured_client  # noqa: E402

LEGACY_KEY = "legacy-shared-key"
OWNER = bearer("user_a")

SENSITIVE = [
    ("GET", "/api/v1/jobs"),
    ("GET", "/api/v1/jobs/CN_A_job"),
    ("GET", "/api/v1/jobs/CN_A_job/pages/1"),
    ("GET", "/api/v1/jobs/CN_A_job/download/barlist.csv"),
    ("GET", "/api/v1/jobs/CN_A_job/export/xlsx"),
    ("GET", "/api/v1/jobs/CN_A_job/export/pdf"),
    ("GET", "/api/v1/jobs/CN_A_job/link-token"),
    ("POST", "/api/v1/jobs/CN_A_job/extract"),
    ("POST", "/api/v1/jobs/CN_A_job/reprocess"),
    ("POST", "/api/v1/jobs/CN_A_job/accept"),
    ("PATCH", "/api/v1/jobs/CN_A_job/rows/0"),
    ("PUT", "/api/v1/jobs/CN_A_job/feedback"),
    ("DELETE", "/api/v1/jobs/CN_A_job"),
    ("POST", "/api/v1/chat"),
    ("POST", "/api/v1/addendum/diff"),
    ("GET", "/api/v1/admin/metrics"),
    ("GET", "/api/v1/feedback/corrections"),
    ("GET", "/api/v1/bugs"),
]

WAYS = {
    "header": ({"X-API-Key": LEGACY_KEY}, ""),
    "query": ({}, f"?api_key={LEGACY_KEY}"),
    "bearer": ({"Authorization": f"Bearer {LEGACY_KEY}"}, ""),
    "header_and_query": ({"X-API-Key": LEGACY_KEY}, f"?api_key={LEGACY_KEY}"),
    "every_spelling": ({"X-API-Key": LEGACY_KEY, "Api-Key": LEGACY_KEY,
                        "Authorization": f"Bearer {LEGACY_KEY}"},
                       f"?api_key={LEGACY_KEY}&key={LEGACY_KEY}&sig={LEGACY_KEY}"),
}


@pytest.fixture()
def client(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        make_job(c, "CN_A_job", "user_a")
        make_job(c, "CN_LEGACY_job", None)
        yield c


def _state(client):
    jobs = sorted(r["job_id"] for r in client.store.list_jobs(limit=500))
    return jobs, client.enqueued[:]


@pytest.mark.parametrize("way", sorted(WAYS))
@pytest.mark.parametrize("method,path", SENSITIVE, ids=lambda v: str(v).strip("/").replace("/", "_"))
def test_legacy_key_alone_authorizes_nothing(client, way, method, path):
    headers, query = WAYS[way]
    before = _state(client)
    r = client.request(method, f"{path}{query}", headers=headers, json={})
    assert r.status_code == 401, f"{method} {path} via {way} answered {r.status_code}"
    assert _state(client) == before


@pytest.mark.parametrize("way", sorted(WAYS))
def test_legacy_key_does_not_reach_an_unclaimed_job(client, way):
    headers, query = WAYS[way]
    assert client.get(f"/api/v1/jobs/CN_LEGACY_job{query}", headers=headers).status_code == 401
    assert client.delete(f"/api/v1/jobs/CN_LEGACY_job{query}", headers=headers).status_code == 401


def test_the_legacy_key_does_not_weaken_a_real_session(client):
    """A valid session still works, and adding the dead key changes nothing."""
    assert client.get("/api/v1/jobs/CN_A_job", headers=OWNER).status_code == 200
    with_key = {**OWNER, "X-API-Key": LEGACY_KEY}
    assert client.get("/api/v1/jobs/CN_A_job", headers=with_key).status_code == 200
    # ...and it still cannot reach what the session itself may not see.
    assert client.get("/api/v1/jobs/CN_LEGACY_job", headers=with_key).status_code == 404
