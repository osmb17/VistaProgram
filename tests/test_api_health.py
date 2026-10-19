"""
Tests for /api/v1/health and basic API availability.
"""
import pytest


def test_health_returns_200(client):
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200


def test_health_has_required_fields(client):
    # Payload shape as served today: boolean `ok` + service identity + mode.
    # (The old {"status": "ok|degraded|error"} shape was replaced when the
    # queue/preview execution modes landed.)
    data = client.get("/api/v1/health").json()
    assert data.get("ok") is True
    assert data.get("name") == "Cnstruct"
    assert data.get("mode") in ("preview", "queue")


def test_health_exposes_no_operational_detail(client):
    data = client.get("/api/v1/health").json()
    assert set(data) == {"ok", "name", "mode", "worker_ok"}


def test_health_no_auth_required(app):
    """Health check must be exempt from API key auth even when key is set."""
    import os
    os.environ["CNSTRUCT_API_KEY"] = "secret-test-key"
    try:
        from fastapi.testclient import TestClient
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            from src.cnstruct_api import create_app
            secured_app = create_app(
                out_root=Path(d) / "jobs",
                db_path=Path(d) / "test.db",
                redis_url="local://inproc",
                queue_name="test",
            )
            with TestClient(secured_app) as c:
                resp = c.get("/api/v1/health")
                assert resp.status_code == 200, "Health check must be accessible without auth"
    finally:
        os.environ.pop("CNSTRUCT_API_KEY", None)


def test_list_jobs_empty(client):
    resp = client.get("/api/v1/jobs")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_nonexistent_job(client):
    resp = client.get("/api/v1/jobs/CN_nonexistent_job")
    assert resp.status_code == 404
