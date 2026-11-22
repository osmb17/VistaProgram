"""
Shared pytest fixtures for Cnstruct API integration tests.

Design choices:
- Uses an in-process FastAPI app (no network) via httpx.AsyncClient.
- Creates a fresh SQLite DB per test via a tmp_path fixture.
- Never calls the real Anthropic API — LLM calls are mocked.
- A minimal valid 1-page PDF is generated in memory for upload tests.
"""
from __future__ import annotations

import io
import os
import struct
import textwrap
import zlib
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Minimal in-memory PDF factory
# (Produces a valid single-page PDF with zero images — just enough for fitz to open.)
# ---------------------------------------------------------------------------
def _minimal_pdf() -> bytes:
    """Return bytes of a minimal valid 1-page PDF."""
    content = textwrap.dedent("""\
        %PDF-1.4
        1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
        2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
        3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Resources<<>>>>endobj
        xref
        0 4
        0000000000 65535 f \n\
        0000000009 00000 n \n\
        0000000058 00000 n \n\
        0000000115 00000 n \n\
        trailer<</Root 1 0 R/Size 4>>
        startxref
        190
        %%EOF
    """).encode()
    # Return a raw bytes object that starts with %PDF
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n3 0 obj\n<< /Type /Page /MediaBox [0 0 612 792] /Parent 2 0 R /Resources << >> >>\nendobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000062 00000 n \n0000000119 00000 n \ntrailer\n<< /Root 1 0 R /Size 4 >>\nstartxref\n196\n%%EOF\n"


# ---------------------------------------------------------------------------
# App / client fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="function")
def tmp_out(tmp_path: Path) -> Path:
    out = tmp_path / "jobs"
    out.mkdir()
    return out


@pytest.fixture(autouse=True)
def _pro_auth_local_dev(monkeypatch):
    """PRO auth fails closed unless Clerk is configured or open local
    development is explicitly requested. API tests that build an app run in
    that explicit local-dev mode; the auth tests (tests/pro_auth_support.py)
    override it and configure Clerk themselves."""
    monkeypatch.delenv("CLERK_DOMAIN", raising=False)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    monkeypatch.setenv("CNSTRUCT_DEV_OPEN", "1")


@pytest.fixture(scope="function")
def tmp_db(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture(scope="function")
def app(tmp_out: Path, tmp_db: Path, monkeypatch):
    """Create a fresh FastAPI app instance per test with isolated storage."""
    # Ensure no API key is set so tests don't need auth headers by default.
    os.environ.pop("CNSTRUCT_API_KEY", None)
    # PRO auth fails closed without Clerk; these API tests run in the explicit
    # open local-development mode (tests/test_api_security.py covers auth).
    monkeypatch.delenv("CLERK_DOMAIN", raising=False)
    monkeypatch.setenv("CNSTRUCT_DEV_OPEN", "1")
    from src.cnstruct_api import create_app
    return create_app(
        out_root=tmp_out,
        db_path=tmp_db,
        redis_url="local://inproc",
        queue_name="test",
    )


@pytest.fixture(scope="function")
def client(app):
    """Synchronous test client (uses requests-like interface)."""
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="function")
def minimal_pdf() -> bytes:
    return _minimal_pdf()


# ---------------------------------------------------------------------------
# Spirals before the shop's finishing-turns convention was recorded (2026-11-19)
# ---------------------------------------------------------------------------
@pytest.fixture
def no_spiral_turns_convention(monkeypatch):
    """Run with no company finishing-turns convention, as before 2026-11-19.

    Tests written earlier pin a spiral with printed finishing turns and no hook as cut-ready.
    With the convention recorded, a printed count that differs from it waits for a reviewer
    (tests/test_spiral_finish_geometry.py). These tests are about other things (hooks, laps).
    """
    import src.spiral_finish as spiral_finish
    monkeypatch.setattr(spiral_finish, "VERIFIED_SPIRAL_TURNS_RULES", ())


# ---------------------------------------------------------------------------
# #3 pole-base rings before the shop confirmed the lap and the bottom ring (2026-11-18)
# ---------------------------------------------------------------------------
@pytest.fixture
def unconfirmed_pole_base_ring_rules(monkeypatch):
    """Run with no verified ring-lap or bottom-ring rule, as the engine behaved before 2026-11-18.

    Tests written before the estimator's answers pin a #3 pole-base ring as
    "7 rings, lap unconfirmed". They still describe that mechanism;
    tests/test_cage_pole_base_ring_rules.py covers the rules themselves.
    """
    import src.ring_lap as ring_lap
    monkeypatch.setattr(ring_lap, "VERIFIED_SHOP_LAP_RULES", ())
    monkeypatch.setattr(ring_lap, "VERIFIED_BOTTOM_RING_RULES", ())



# ---------------------------------------------------------------------------
# Spirals before the hook tails and the finishing-turns convention were applied (2026-11-22)
# ---------------------------------------------------------------------------
@pytest.fixture
def no_spiral_shop_rules(monkeypatch):
    """Run with no spiral hook rule and no finishing-turns convention, as before 2026-11-22.

    Tests written earlier exercise the mechanisms that still apply without a covering rule: a
    printed hook the engine does not model withholds the cut; a default turn count withholds it.
    The rules themselves are covered in tests/test_spiral_finish_geometry.py.
    """
    import src.spiral_finish as spiral_finish
    monkeypatch.setattr(spiral_finish, "VERIFIED_SPIRAL_HOOK_RULES", ())
    monkeypatch.setattr(spiral_finish, "VERIFIED_SPIRAL_TURNS_RULES", ())
