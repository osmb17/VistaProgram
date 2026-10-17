"""Shared helpers for PRO auth tests: a local RSA key stands in for Clerk's
JWKS, and CNSTRUCT Classic's /api/me is replaced by a table. No network, no
model calls."""
from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

CLERK_DOMAIN = "clerk.cnstruct.test"
ISSUER = f"https://{CLERK_DOMAIN}"
LINK_SECRET = "test-link-secret"

_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)

# Classic /api/me answers by user id.
ACCOUNTS = {
    "user_a": {"plan": "pro", "is_admin": False},
    "user_b": {"plan": "pro", "is_admin": False},
    "free_c": {"plan": "free", "is_admin": False},
    "admin_d": {"plan": "pro", "is_admin": True},
}


def token(sub: str, *, key=None, iss: str = ISSUER, exp_in: int = 300, **claims) -> str:
    now = int(time.time())
    payload = {"sub": sub, "iss": iss, "iat": now, "nbf": now, "exp": now + exp_in,
               "azp": "https://app.cnstruct.io", **claims}
    return jwt.encode(payload, key or _PRIVATE, algorithm="RS256")


def bearer(sub: str, **kw) -> dict:
    return {"Authorization": f"Bearer {token(sub, **kw)}"}


class _NoModel:
    def __init__(self, *a, **k):
        raise AssertionError("a real model client was constructed during a test")


@contextmanager
def secured_client(monkeypatch, tmp_path: Path, **env):
    from src import cnstruct_api, pro_auth

    base = {"CLERK_DOMAIN": CLERK_DOMAIN, "CNSTRUCT_PRO_SIGNING_SECRET": LINK_SECRET,
            "CNSTRUCT_CLASSIC_API_BASE": "https://classic.cnstruct.test",
            "ANTHROPIC_API_KEY": "", "CNSTRUCT_API_KEY": "legacy-shared-key",
            "CNSTRUCT_PRO_PAID_DISABLED": "", "CNSTRUCT_SERVICE_KEY": "",
            "CNSTRUCT_ADMIN_IDS": "admin_d", "CNSTRUCT_PRO_LOCKDOWN": "",
            "CNSTRUCT_DEV_OPEN": ""}
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    for k in ("FLY_APP_NAME", "CNSTRUCT_ENV", "CNSTRUCT_ADMIN_EMAILS",
              "CLERK_AUTHORIZED_PARTIES", "CNSTRUCT_PRO_LINK_SECRET"):
        if k not in env:
            monkeypatch.delenv(k, raising=False)

    monkeypatch.setattr(pro_auth, "signing_key_for", lambda tok, cfg: _PRIVATE.public_key())
    calls = []

    def fake_me(tok, cfg):
        sub = jwt.decode(tok, options={"verify_signature": False})["sub"]
        calls.append(sub)
        acct = ACCOUNTS.get(sub, {"plan": "free", "is_admin": False})
        return {"user_id": sub, **acct}

    monkeypatch.setattr(pro_auth, "fetch_classic_me", fake_me)
    pro_auth._me_cache.clear()
    pro_auth.reset_paid_counters()
    cnstruct_api._upload_windows.clear()

    enqueued = []

    def fake_enqueue(**kw):
        enqueued.append(kw)
        return f"rq-test-{len(enqueued)}"

    monkeypatch.setattr(cnstruct_api, "enqueue_pipeline_job", fake_enqueue)
    monkeypatch.setattr(cnstruct_api, "ClaudeExtractor", _NoModel)

    app = cnstruct_api.create_app(out_root=tmp_path / "jobs", db_path=tmp_path / "test.db",
                                  redis_url="local://inproc", queue_name="test")
    from src.cnstruct_store import JobStore
    with TestClient(app, raise_server_exceptions=False) as c:
        c.store = JobStore(tmp_path / "test.db")
        c.tmp = tmp_path
        c.enqueued = enqueued
        c.me_calls = calls
        yield c


def make_job(client, job_id: str, owner: str | None, status: str = "rendered") -> Path:
    """A job on disk with one rendered page and a barlist, owned by `owner`."""
    out_dir = client.tmp / "jobs" / job_id
    (out_dir / "pages").mkdir(parents=True, exist_ok=True)
    (out_dir / "pages" / "page_001.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (out_dir / "barlist.csv").write_text("mark,size,qty\nA1,#4,2\n")
    pdf = out_dir / "plans.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    client.store.create_job(job_id=job_id, filename="plans.pdf", pdf_path=str(pdf),
                            out_dir=str(out_dir), model="claude-opus-5-5", ocr=False,
                            owner_id=owner, owner_source="test" if owner else None)
    client.store.update_job_status(job_id, status, message="test")
    return out_dir
