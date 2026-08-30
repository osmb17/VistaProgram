"""
Tests for API key authentication middleware.
"""
import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _make_secured_client(key: str) -> TestClient:
    """Helper: create a client pointing at an app configured with api_key."""
    os.environ["CNSTRUCT_API_KEY"] = key
    try:
        from src.cnstruct_api import create_app
        with tempfile.TemporaryDirectory() as d:
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            return TestClient(app, raise_server_exceptions=False)
    finally:
        os.environ.pop("CNSTRUCT_API_KEY", None)


def test_auth_rejects_missing_key():
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "test-secret-key"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                resp = c.get("/api/v1/jobs")
                assert resp.status_code == 401
                assert "API key" in resp.json().get("detail", "")
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)


def test_auth_rejects_wrong_key():
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "correct-key"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                resp = c.get("/api/v1/jobs", headers={"X-API-Key": "wrong-key"})
                assert resp.status_code == 401
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)


def test_auth_accepts_correct_key():
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "my-secret"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                resp = c.get("/api/v1/jobs", headers={"X-API-Key": "my-secret"})
                assert resp.status_code == 200
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)


def test_health_bypasses_auth():
    """Health must respond 200 even with wrong/missing key."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "some-key"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                assert c.get("/api/v1/health").status_code == 200
                assert c.get("/api/v1/health", headers={"X-API-Key": "bad"}).status_code == 200
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)


def test_auth_accepts_query_param_key():
    """Browser-native GETs (<a href> downloads, <img src> page renders) cannot
    attach headers, so ?api_key= must work as an alternative to X-API-Key."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "qp-secret"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                assert c.get("/api/v1/jobs?api_key=qp-secret").status_code == 200
                assert c.get("/api/v1/jobs?api_key=wrong").status_code == 401
                # Header still wins the day-to-day path.
                assert c.get("/api/v1/jobs", headers={"X-API-Key": "qp-secret"}).status_code == 200
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)


def test_cors_preflight_is_never_gated_by_the_api_key():
    """OPTIONS must pass through even with no key.

    Browsers send CORS preflight without credentials by design. Gating it
    returns 401, the browser cancels the real request, and every call from
    the web app silently does nothing (observed in production: the Extract
    button did nothing and zero jobs reached the server).
    """
    with tempfile.TemporaryDirectory() as d:
        os.environ["CNSTRUCT_API_KEY"] = "preflight-key"
        try:
            from src.cnstruct_api import create_app
            app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(app, raise_server_exceptions=False) as c:
                for path in ("/api/v1/jobs/upload", "/api/v1/jobs", "/api/v1/bugs"):
                    r = c.options(path, headers={
                        "Origin": "https://app.cnstruct.io",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "x-api-key",
                    })
                    assert r.status_code != 401, f"preflight gated on {path}"
                # The real request is still authenticated.
                assert c.get("/api/v1/jobs").status_code == 401
        finally:
            os.environ.pop("CNSTRUCT_API_KEY", None)
