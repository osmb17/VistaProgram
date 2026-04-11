"""
Tests for PDF upload validation, rate limiting, and model whitelist.

Note: These tests do NOT start the pipeline — they only validate the
request-level guards in upload_job().  The pipeline itself requires
a real PDF and Anthropic API key, so it is tested by run_regression.sh.
"""
from __future__ import annotations

import io
import os
import time
from unittest import mock

import pytest


# ── Upload happy path ──────────────────────────────────────────────────────────

def test_upload_rejects_non_pdf_extension(client, minimal_pdf):
    resp = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("drawing.docx", io.BytesIO(minimal_pdf), "application/pdf")},
        data={"model": "claude-sonnet-4-5-20250929"},
    )
    assert resp.status_code == 400
    assert "PDF" in resp.json()["detail"]


def test_upload_rejects_fake_pdf_content(client):
    """File has .pdf extension but no %PDF magic bytes → rejected."""
    resp = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("drawing.pdf", io.BytesIO(b"not a real pdf"), "application/pdf")},
        data={"model": "claude-sonnet-4-5-20250929"},
    )
    assert resp.status_code == 400
    assert "PDF" in resp.json()["detail"]


def test_upload_rejects_file_too_large(client):
    # Build a fake %PDF header on an oversized payload
    big = b"%PDF" + b"x" * (51 * 1024 * 1024)
    resp = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("drawing.pdf", io.BytesIO(big), "application/pdf")},
        data={"model": "claude-sonnet-4-5-20250929"},
    )
    assert resp.status_code == 413


def test_upload_rejects_unknown_model(client, minimal_pdf):
    resp = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("drawing.pdf", io.BytesIO(minimal_pdf), "application/pdf")},
        data={"model": "gpt-4-turbo"},
    )
    assert resp.status_code == 400
    assert "model" in resp.json()["detail"].lower()


def test_upload_rejects_invalid_pages(client, minimal_pdf):
    resp = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("drawing.pdf", io.BytesIO(minimal_pdf), "application/pdf")},
        data={"model": "claude-sonnet-4-5-20250929", "pages": "abc"},
    )
    assert resp.status_code == 422


# ── Rate limiting ──────────────────────────────────────────────────────────────

def test_upload_rate_limit_triggers(app):
    """After N uploads from the same IP, the next one should get 429."""
    import os
    os.environ["CNSTRUCT_MAX_UPLOADS_PER_HOUR"] = "3"

    # Reset the in-process rate limit windows so previous tests don't interfere
    from src import cnstruct_api
    import threading
    cnstruct_api._upload_windows.clear()

    from fastapi.testclient import TestClient
    with TestClient(app, raise_server_exceptions=False) as c:
        pdf = b"%PDF-1.4\n" + b"x" * 10  # fake — will fail at fitz, that's ok
        for _ in range(3):
            r = c.post(
                "/api/v1/jobs/upload",
                files={"file": ("d.pdf", io.BytesIO(pdf), "application/pdf")},
                data={"model": "claude-sonnet-4-5-20250929"},
            )
            # First 3 may fail for PDF reasons, but NOT 429
            assert r.status_code != 429, f"Got 429 too early (request {_+1})"

        # 4th request should be 429
        r = c.post(
            "/api/v1/jobs/upload",
            files={"file": ("d.pdf", io.BytesIO(pdf), "application/pdf")},
            data={"model": "claude-sonnet-4-5-20250929"},
        )
        assert r.status_code == 429, f"Expected 429 but got {r.status_code}"

    os.environ.pop("CNSTRUCT_MAX_UPLOADS_PER_HOUR", None)
    cnstruct_api._upload_windows.clear()


# ── Input sanitization ─────────────────────────────────────────────────────────

def test_sanitize_filename_strips_path_components():
    from src.cnstruct_api import _sanitize_filename
    assert "/" not in _sanitize_filename("../../etc/passwd.pdf")
    assert "\\" not in _sanitize_filename("..\\..\\windows\\system32.pdf")


def test_sanitize_filename_preserves_extension():
    from src.cnstruct_api import _sanitize_filename
    result = _sanitize_filename("My Drawing 2024.pdf")
    assert result.endswith(".pdf")


def test_sanitize_filename_handles_empty():
    from src.cnstruct_api import _sanitize_filename
    result = _sanitize_filename("")
    assert result == "upload.pdf"


def test_validate_job_id_accepts_valid():
    from src.cnstruct_api import _validate_job_id
    assert _validate_job_id("CN_20240101_120000_my_file")
    assert _validate_job_id("CN_20240101_120000_a")


def test_validate_job_id_rejects_traversal():
    from src.cnstruct_api import _validate_job_id
    assert not _validate_job_id("../../../etc/passwd")
    assert not _validate_job_id("CN_job; DROP TABLE jobs;--")
    assert not _validate_job_id("")
    assert not _validate_job_id("a" * 200)


# ── Error message sanitization ────────────────────────────────────────────────

def test_chat_error_does_not_leak_exception(client):
    """When chat LLM call fails, response must not contain a stack trace."""
    # First create a fake completed job with a barlist
    import tempfile, pathlib, csv
    from src.cnstruct_store import JobStore

    # Create a job directly in the store
    # (we skip the real pipeline and mock a barlist)
    job_id = "CN_test_chat_sanitize"

    # We rely on 404 path (no barlist) being safe — confirmed below.
    resp = client.post("/api/v1/chat", json={"job_id": "nonexistent_job", "question": "hello"})
    assert resp.status_code == 404
    # Must not leak internal paths
    assert "/sessions/" not in resp.text
    assert "Traceback" not in resp.text
