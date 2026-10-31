"""Secrets must not leak, and a link may only be minted for a job you may see.

Covers two gaps left by test_api_security.py:

* the link-token *mint* route is owner-checked (the redemption path is already
  covered there), including for a job that does not exist and an unclaimed one;
* no configured secret -- the link-signing secret, the service key or the
  retired shared API key -- appears in any API response body, response header
  or log record, on success or on failure.

The secret values here are test fixtures from tests/pro_auth_support.py; no
real credential is used, printed or stored.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")

from tests.pro_auth_support import (LINK_SECRET, bearer, make_job,  # noqa: E402
                                    secured_client)

SERVICE_KEY = "test-service-key"
LEGACY_KEY = "legacy-shared-key"
SECRETS = (LINK_SECRET, SERVICE_KEY, LEGACY_KEY)


@pytest.fixture()
def client(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_SERVICE_KEY=SERVICE_KEY) as c:
        make_job(c, "CN_A_job", "user_a")
        make_job(c, "CN_B_job", "user_b")
        make_job(c, "CN_LEGACY_job", None)
        yield c


A = bearer("user_a")
ADMIN = bearer("admin_d")


# ── Minting a signed link is itself owner-checked ────────────────────────────

def test_link_token_is_minted_only_for_your_own_job(client):
    mine = client.get("/api/v1/jobs/CN_A_job/link-token", headers=A)
    assert mine.status_code == 200 and mine.json()["enabled"] is True

    for path in ("/api/v1/jobs/CN_B_job/link-token",          # another account's job
                 "/api/v1/jobs/CN_LEGACY_job/link-token",     # unclaimed: admin only
                 "/api/v1/jobs/CN_does_not_exist/link-token"):
        assert client.get(path, headers=A).status_code == 404

    # Unauthenticated, and with the retired shared key, mint nothing.
    assert client.get("/api/v1/jobs/CN_A_job/link-token").status_code == 401
    assert client.get("/api/v1/jobs/CN_A_job/link-token",
                      headers={"X-API-Key": LEGACY_KEY}).status_code == 401

    # An admin may mint for an unclaimed job; that link still carries no secret.
    legacy = client.get("/api/v1/jobs/CN_LEGACY_job/link-token", headers=ADMIN)
    assert legacy.status_code == 200
    assert LINK_SECRET not in legacy.text


def test_a_minted_link_does_not_open_another_job(client):
    links = client.get("/api/v1/jobs/CN_A_job/link-token", headers=A).json()["links"]
    query = links["download/barlist.csv"]
    assert client.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{query}").status_code == 200
    assert client.get(f"/api/v1/jobs/CN_B_job/download/barlist.csv?{query}").status_code == 401


# ── No secret in any response or log line ────────────────────────────────────

_PROBES = [
    ("GET", "/api/v1/health", None),
    ("GET", "/api/v1/jobs", A),
    ("GET", "/api/v1/jobs/CN_A_job", A),
    ("GET", "/api/v1/jobs/CN_A_job/link-token", A),
    ("GET", "/api/v1/jobs/CN_B_job", A),                 # 404
    ("GET", "/api/v1/admin/metrics", A),                 # 403
    ("GET", "/api/v1/jobs", None),                       # 401
    ("GET", "/api/v1/jobs", {"X-API-Key": LEGACY_KEY}),  # 401
    ("POST", "/api/v1/jobs/CN_A_job/extract", {"Authorization": "Bearer not-a-jwt"}),
]


def test_no_secret_is_returned_in_a_response(client):
    for method, path, headers in _PROBES:
        r = client.request(method, path, headers=headers or {})
        blob = r.text + "".join(f"{k}:{v}" for k, v in r.headers.items())
        for secret in SECRETS:
            assert secret not in blob, f"{method} {path} leaked a configured secret"


def test_no_secret_is_written_to_the_logs(client):
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = _Capture(level=logging.DEBUG)
    # The app configures its own loggers with propagate=False, so attach to each
    # of them as well as to the root.
    targets = [logging.getLogger(name) for name in
               ("", "cnstruct", "cnstruct.auth", "src", "src.cnstruct_api", "src.pro_auth")]
    previous = [(lg, lg.level) for lg in targets]
    # Another test may have called logging.disable(); records are dropped before
    # any handler sees them while that is in force.
    disabled_at = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    for lg in targets:
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
    try:
        for method, path, headers in _PROBES:
            client.request(method, path, headers=headers or {})
        links = client.get("/api/v1/jobs/CN_A_job/link-token", headers=A).json()["links"]
        client.get(f"/api/v1/jobs/CN_A_job/pages/1?{links['pages/1']}")
    finally:
        for lg, level in previous:
            lg.removeHandler(handler)
            lg.setLevel(level)
        logging.disable(disabled_at)
    assert records, "no log records were captured at all"
    written = "\n".join(r.getMessage() for r in records)
    for secret in SECRETS:
        assert secret not in written


def test_health_is_public_but_says_nothing_about_configuration(client):
    body = client.get("/api/v1/health").json()
    text = str(body).lower()
    for word in ("secret", "key", "clerk_domain", "database", "admin_ids"):
        assert word not in text
