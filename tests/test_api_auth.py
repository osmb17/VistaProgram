"""
PRO API authentication.

The shared CNSTRUCT_API_KEY used to be the only credential. It shipped in the
web bundle, so it never identified a person; it is no longer accepted. Callers
authenticate with their Clerk session (see src/pro_auth.py and
tests/test_api_security.py for ownership, admin, signed-link and paid rules).
"""
from tests.pro_auth_support import bearer, secured_client


def test_auth_rejects_missing_credentials(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        resp = c.get("/api/v1/jobs")
        assert resp.status_code == 401
        assert "Authentication required" in resp.json().get("detail", "")


def test_auth_rejects_shared_key_header_and_query(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        assert c.get("/api/v1/jobs", headers={"X-API-Key": "legacy-shared-key"}).status_code == 401
        assert c.get("/api/v1/jobs?api_key=legacy-shared-key").status_code == 401


def test_auth_accepts_clerk_session(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        assert c.get("/api/v1/jobs", headers=bearer("user_a")).status_code == 200


def test_health_bypasses_auth(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        assert c.get("/api/v1/health").status_code == 200
        assert c.get("/api/v1/health", headers={"Authorization": "Bearer bad"}).status_code == 200


def test_cors_preflight_is_never_gated(monkeypatch, tmp_path):
    """OPTIONS must pass through without credentials.

    Browsers send CORS preflight without credentials by design. Gating it
    returns 401, the browser cancels the real request, and every call from
    the web app silently does nothing (observed in production: the Extract
    button did nothing and zero jobs reached the server).
    """
    with secured_client(monkeypatch, tmp_path) as c:
        for path in ("/api/v1/jobs/upload", "/api/v1/jobs", "/api/v1/bugs"):
            r = c.options(path, headers={
                "Origin": "https://app.cnstruct.io",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization",
            })
            assert r.status_code != 401, f"preflight gated on {path}"
        assert c.get("/api/v1/jobs").status_code == 401


def test_local_development_is_open_only_on_explicit_opt_in(monkeypatch, tmp_path):
    """No CLERK_DOMAIN and not on a server: open only with CNSTRUCT_DEV_OPEN=1."""
    with secured_client(monkeypatch, tmp_path, CLERK_DOMAIN="", CNSTRUCT_DEV_OPEN="1") as c:
        assert c.get("/api/v1/jobs").status_code == 200


def test_missing_clerk_configuration_fails_closed(monkeypatch, tmp_path):
    """No CLERK_DOMAIN and no explicit dev opt-in: nothing is served."""
    with secured_client(monkeypatch, tmp_path / "x", CLERK_DOMAIN="", CNSTRUCT_DEV_OPEN="") as c:
        assert c.get("/api/v1/jobs").status_code == 401
        assert c.get("/api/v1/jobs", headers={"X-API-Key": "legacy-shared-key"}).status_code == 401
        assert c.get("/api/v1/health").status_code == 200


def test_dev_open_is_refused_on_a_server(monkeypatch, tmp_path):
    import pytest
    from src import cnstruct_api
    monkeypatch.setenv("FLY_APP_NAME", "cnstruct-pro-api")
    monkeypatch.setenv("CLERK_DOMAIN", "clerk.cnstruct.test")
    monkeypatch.setenv("CNSTRUCT_DEV_OPEN", "1")
    with pytest.raises(RuntimeError, match="CNSTRUCT_DEV_OPEN"):
        cnstruct_api.create_app(out_root=tmp_path / "j", db_path=tmp_path / "d.db")
