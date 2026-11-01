"""The security access log: enough to answer an incident, nothing sensitive.

Every /api/v1 request (except health) leaves one "pro_access" record on the
"cnstruct.audit" logger carrying the status, method, matched route template,
job id, caller kind, verified user id, how access was granted and the client
IP -- and never a token, the service key, a link signature, a query string, a
filename or any drawing content.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")

from tests.pro_auth_support import (LINK_SECRET, bearer, make_job,  # noqa: E402
                                    secured_client, token)

SERVICE_KEY = "test-service-key"
LEGACY_KEY = "legacy-shared-key"
A = bearer("user_a")
ADMIN = bearer("admin_d")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_SERVICE_KEY=SERVICE_KEY) as c:
        make_job(c, "CN_A_job", "user_a")
        make_job(c, "CN_B_job", "user_b")
        make_job(c, "CN_LEGACY_job", None)
        yield c


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


@pytest.fixture()
def audit():
    """Records from the audit logger alone."""
    handler = _Capture()
    logger = logging.getLogger("cnstruct.audit")
    level, propagate = logger.level, logger.propagate
    disabled_at = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield handler.messages
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.propagate = propagate
        logging.disable(disabled_at)


def _fields(line: str) -> dict:
    return dict(part.split("=", 1) for part in line.split() if "=" in part)


def test_owner_access_is_recorded(client, audit):
    assert client.get("/api/v1/jobs/CN_A_job", headers=A).status_code == 200
    assert len(audit) == 1
    f = _fields(audit[0])
    assert f["status"] == "200" and f["method"] == "GET"
    assert f["route"] == "/api/v1/jobs/{job_id}"
    assert f["job"] == "CN_A_job"
    assert f["actor"] == "user" and f["user"] == "user_a" and f["grant"] == "owner"


def test_cross_account_attempt_is_recorded_as_refused(client, audit):
    assert client.get("/api/v1/jobs/CN_B_job", headers=A).status_code == 404
    assert client.delete("/api/v1/jobs/CN_B_job", headers=A).status_code == 404
    grants = [_fields(m)["grant"] for m in audit]
    assert grants == ["refused", "refused"]
    assert [_fields(m)["status"] for m in audit] == ["404", "404"]
    assert [_fields(m)["user"] for m in audit] == ["user_a", "user_a"]
    assert _fields(audit[1])["method"] == "DELETE"


def test_admin_reach_into_an_unclaimed_job_is_distinguishable(client, audit):
    assert client.get("/api/v1/jobs/CN_LEGACY_job", headers=ADMIN).status_code == 200
    assert client.get("/api/v1/jobs/CN_B_job", headers=ADMIN).status_code == 200
    assert [_fields(m)["grant"] for m in audit] == ["admin-unclaimed", "admin-other"]
    assert all(_fields(m)["user"] == "admin_d" for m in audit)


def test_unauthenticated_and_legacy_key_attempts_are_recorded(client, audit):
    assert client.get("/api/v1/jobs").status_code == 401
    assert client.get("/api/v1/jobs", headers={"X-API-Key": LEGACY_KEY}).status_code == 401
    assert client.get("/api/v1/jobs",
                      headers={"Authorization": f"Bearer {token('user_a', exp_in=-120)}"}
                      ).status_code == 401
    assert len(audit) == 3
    for line in audit:
        f = _fields(line)
        assert f["status"] == "401" and f["actor"] == "anonymous" and f["user"] == "-"


def test_signed_link_use_is_recorded_as_a_link(client, audit):
    links = client.get("/api/v1/jobs/CN_A_job/link-token", headers=A).json()["links"]
    audit.clear()
    r = client.get(f"/api/v1/jobs/CN_A_job/pages/1?{links['pages/1']}")
    assert r.status_code == 200
    f = _fields(audit[-1])
    assert f["actor"] == "signed" and f["grant"] == "signed-owner"
    assert f["route"] == "/api/v1/jobs/{job_id}/pages/{page}"


def test_health_is_not_logged(client, audit):
    assert client.get("/api/v1/health").status_code == 200
    assert audit == []


def test_the_access_log_carries_no_secret_or_customer_content(client, audit):
    tok = token("user_a")
    links = client.get("/api/v1/jobs/CN_A_job/link-token",
                       headers={"Authorization": f"Bearer {tok}"}).json()["links"]
    signature = links["pages/1"]
    client.get(f"/api/v1/jobs/CN_A_job/pages/1?{signature}")
    client.get("/api/v1/jobs/CN_B_job", headers=A)
    client.get("/api/v1/jobs", headers={"X-Service-Key": SERVICE_KEY})
    client.get("/api/v1/jobs", headers={"X-API-Key": LEGACY_KEY})
    written = "\n".join(audit)
    assert written
    for forbidden in (tok, signature, LINK_SECRET, SERVICE_KEY, LEGACY_KEY,
                      "sig=", "Bearer", "plans.pdf", "barlist"):
        assert forbidden not in written, forbidden


def test_lockdown_is_recorded(client, audit, monkeypatch):
    monkeypatch.setenv("CNSTRUCT_PRO_LOCKDOWN", "1")
    assert client.get("/api/v1/jobs/CN_A_job", headers=A).status_code == 503
    f = _fields(audit[-1])
    assert f["status"] == "503" and f["actor"] == "anonymous"
