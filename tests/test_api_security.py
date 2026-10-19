"""PRO authorization: identity, ownership, admin routes, signed links, paid calls.

Everything is local: Clerk is a local RSA key, Classic's /api/me is a table,
the job queue is a stub and constructing a model client fails the test.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest

from tests.pro_auth_support import (LINK_SECRET, bearer, make_job, secured_client, token,
                                    _OTHER)

A, B, FREE, ADMIN = bearer("user_a"), bearer("user_b"), bearer("free_c"), bearer("admin_d")


@pytest.fixture
def c(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_A_job", "user_a")
        make_job(client, "CN_B_job", "user_b")
        make_job(client, "CN_FREE_job", "free_c")
        make_job(client, "CN_LEGACY_job", None)      # unclaimed: pre-ownership job
        yield client


def _fingerprint(client, job_id):
    row = client.store.get_job(job_id)
    files = sorted(Path(row["out_dir"]).rglob("*"))
    digest = hashlib.sha256()
    for f in files:
        if f.is_file():
            digest.update(f.name.encode() + f.read_bytes())
    return ({k: row[k] for k in ("job_id", "status", "filename", "owner_id", "out_dir")},
            digest.hexdigest())


# ── Authentication ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v1/jobs"), ("GET", "/api/v1/jobs/CN_A_job"),
    ("GET", "/api/v1/jobs/CN_A_job/download/barlist.csv"), ("GET", "/api/v1/jobs/CN_A_job/pages/1"),
    ("POST", "/api/v1/jobs/CN_A_job/extract"), ("POST", "/api/v1/chat"),
    ("GET", "/api/v1/admin/metrics"), ("GET", "/api/v1/feedback/corrections"),
])
def test_unauthenticated_requests_fail(c, method, path):
    assert c.request(method, path).status_code == 401


def test_shared_api_key_is_no_longer_a_credential(c):
    assert c.get("/api/v1/jobs", headers={"X-API-Key": "legacy-shared-key"}).status_code == 401
    assert c.get("/api/v1/jobs/CN_A_job/download/barlist.csv?api_key=legacy-shared-key").status_code == 401


@pytest.mark.parametrize("bad", [
    token("user_a", key=_OTHER),                       # wrong signing key
    token("user_a", iss="https://evil.example"),       # wrong issuer
    token("user_a", exp_in=-120),                      # expired
    "not-a-jwt",
])
def test_invalid_tokens_fail(c, bad):
    assert c.get("/api/v1/jobs", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


@pytest.mark.parametrize("case, expected", [
    ("malformed", 401),           # not a JWT at all: fails while reading the header
    ("unknown_kid", 401),         # well-formed, but signed with a key Clerk never published
    ("bad_signature", 401),       # published kid, wrong signature
    ("jwks_outage", 503),         # Clerk's JWKS cannot be fetched: a real outage
])
def test_bearer_failures_use_the_real_jwks_path(monkeypatch, case, expected):
    """Regression: the real JWKS lookup (not the test stub) must answer 401 for
    bad tokens and keep 503 only for a genuine JWKS/network failure."""
    import jwt as pyjwt
    from fastapi import HTTPException
    from src import pro_auth
    from tests.pro_auth_support import _OTHER, _PRIVATE

    for k, v in {"CLERK_DOMAIN": "clerk.cnstruct.test", "CNSTRUCT_DEV_OPEN": ""}.items():
        monkeypatch.setenv(k, v)
    for k in ("FLY_APP_NAME", "CNSTRUCT_ENV", "CLERK_AUTHORIZED_PARTIES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(pro_auth, "_jwks_clients", {})
    cfg = pro_auth.AuthConfig.from_env()
    jwk = pyjwt.algorithms.RSAAlgorithm.to_jwk(_PRIVATE.public_key(), as_dict=True)
    jwk.update(kid="published", use="sig", alg="RS256")

    def fetch(self):
        if case == "jwks_outage":
            raise pyjwt.PyJWKClientError("Fail to fetch data from the url, err: simulated")
        return {"keys": [jwk]}

    monkeypatch.setattr(pyjwt.PyJWKClient, "fetch_data", fetch)
    now = int(time.time())
    claims = {"sub": "user_a", "iss": "https://clerk.cnstruct.test", "iat": now, "exp": now + 300}
    tok = {
        "malformed": "not-a-jwt",
        "unknown_kid": pyjwt.encode(claims, _OTHER, algorithm="RS256", headers={"kid": "unpublished"}),
        "bad_signature": pyjwt.encode(claims, _OTHER, algorithm="RS256", headers={"kid": "published"}),
        "jwks_outage": pyjwt.encode(claims, _PRIVATE, algorithm="RS256", headers={"kid": "published"}),
    }[case]
    with pytest.raises(HTTPException) as err:
        pro_auth.verify_clerk_token(tok, cfg)
    assert err.value.status_code == expected
    # sanity: the published key really verifies, so the 401s above are not a harness artefact
    good = pyjwt.encode(claims, _PRIVATE, algorithm="RS256", headers={"kid": "published"})
    if case != "jwks_outage":
        assert pro_auth.verify_clerk_token(good, cfg).user_id == "user_a"


def test_health_and_preflight_stay_open(c):
    assert c.get("/api/v1/health").status_code == 200
    r = c.options("/api/v1/jobs/upload", headers={
        "Origin": "https://app.cnstruct.io", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization"})
    assert r.status_code != 401


def test_server_without_clerk_refuses_to_start(monkeypatch, tmp_path):
    from src import cnstruct_api
    monkeypatch.delenv("CLERK_DOMAIN", raising=False)
    monkeypatch.setenv("FLY_APP_NAME", "cnstruct-pro-api")
    with pytest.raises(RuntimeError, match="CLERK_DOMAIN"):
        cnstruct_api.create_app(out_root=tmp_path / "j", db_path=tmp_path / "d.db")


# ── Ownership: read, modify, download ────────────────────────────────────────

def test_owner_reads_own_job_and_lists_only_own_jobs(c):
    assert c.get("/api/v1/jobs/CN_A_job", headers=A).status_code == 200
    ids = {j["job_id"] for j in c.get("/api/v1/jobs", headers=A).json()}
    assert ids == {"CN_A_job"}


@pytest.mark.parametrize("path", [
    "/api/v1/jobs/CN_B_job", "/api/v1/jobs/CN_B_job/rows", "/api/v1/jobs/CN_B_job/artifacts",
    "/api/v1/jobs/CN_B_job/sheets", "/api/v1/jobs/CN_B_job/markups",
    "/api/v1/jobs/CN_B_job/calibration", "/api/v1/jobs/CN_B_job/feedback",
    "/api/v1/jobs/CN_B_job/engine-review", "/api/v1/jobs/CN_B_job/progress",
    "/api/v1/jobs/CN_B_job/link-token",
])
def test_user_a_cannot_read_user_b_job(c, path):
    assert c.get(path, headers=A).status_code == 404


@pytest.mark.parametrize("method,path", [
    ("PATCH", "/api/v1/jobs/CN_B_job/rows/0"),
    ("POST", "/api/v1/jobs/CN_B_job/rows/0/review"),
    ("DELETE", "/api/v1/jobs/CN_B_job/rows/0/review"),
    ("POST", "/api/v1/jobs/CN_B_job/accept"),
    ("PUT", "/api/v1/jobs/CN_B_job/markups/m1"),
    ("DELETE", "/api/v1/jobs/CN_B_job/markups?page=1"),
    ("PUT", "/api/v1/jobs/CN_B_job/calibration/1"),
    ("DELETE", "/api/v1/jobs/CN_B_job/calibration/1"),
    ("PUT", "/api/v1/jobs/CN_B_job/feedback"),
    ("DELETE", "/api/v1/jobs/CN_B_job"),
    ("POST", "/api/v1/jobs/CN_B_job/extract"),
    ("POST", "/api/v1/jobs/CN_B_job/reprocess"),
])
def test_user_a_cannot_modify_user_b_job(c, method, path):
    before = _fingerprint(c, "CN_B_job")
    assert c.request(method, path, headers=A, json={}).status_code == 404
    assert _fingerprint(c, "CN_B_job") == before
    assert c.enqueued == []


@pytest.mark.parametrize("path", [
    "/api/v1/jobs/CN_B_job/download/barlist.csv", "/api/v1/jobs/CN_B_job/pages/1",
    "/api/v1/jobs/CN_B_job/export/xlsx", "/api/v1/jobs/CN_B_job/export/pdf",
])
def test_user_a_cannot_download_user_b_files(c, path):
    assert c.get(path, headers=A).status_code == 404


def test_owner_can_download_own_files(c):
    assert c.get("/api/v1/jobs/CN_B_job/download/barlist.csv", headers=B).status_code == 200
    assert c.get("/api/v1/jobs/CN_B_job/pages/1", headers=B).status_code == 200


def test_body_job_ids_are_owner_checked(c):
    r = c.post("/api/v1/chat", headers=A, json={"job_id": "CN_B_job", "question": "hi"})
    assert r.status_code == 404
    r = c.post("/api/v1/addendum/diff", headers=A,
               json={"old_job_id": "CN_A_job", "new_job_id": "CN_B_job"})
    assert r.status_code == 404


# ── Unclaimed (pre-ownership) jobs ───────────────────────────────────────────

def test_unclaimed_jobs_are_admin_only_and_untouched(c):
    before = _fingerprint(c, "CN_LEGACY_job")
    for hdr in (A, B, FREE):
        assert c.get("/api/v1/jobs/CN_LEGACY_job", headers=hdr).status_code == 404
        assert c.get("/api/v1/jobs/CN_LEGACY_job/download/barlist.csv", headers=hdr).status_code == 404
        assert c.delete("/api/v1/jobs/CN_LEGACY_job", headers=hdr).status_code == 404
        assert "CN_LEGACY_job" not in {j["job_id"] for j in c.get("/api/v1/jobs", headers=hdr).json()}
    assert c.get("/api/v1/jobs/CN_LEGACY_job", headers=ADMIN).status_code == 200
    assert c.get("/api/v1/jobs/CN_LEGACY_job/download/barlist.csv", headers=ADMIN).status_code == 200
    assert "CN_LEGACY_job" in {j["job_id"] for j in c.get("/api/v1/jobs", headers=ADMIN).json()}
    assert _fingerprint(c, "CN_LEGACY_job") == before
    assert c.store.get_job("CN_LEGACY_job")["owner_id"] is None   # never auto-assigned


def test_existing_database_gains_owner_column_without_data_change(tmp_path):
    """A pre-ownership database opens, keeps every row and file, and reads unclaimed."""
    import sqlite3
    from src.cnstruct_store import JobStore
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL, message TEXT,
        error TEXT, filename TEXT NOT NULL, pdf_path TEXT NOT NULL, out_dir TEXT NOT NULL,
        model TEXT NOT NULL, ocr INTEGER NOT NULL DEFAULT 0, pages_json TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now')))""")
    conn.execute("INSERT INTO jobs (job_id, status, filename, pdf_path, out_dir, model) "
                 "VALUES ('CN_old', 'completed', 'old.pdf', '/x/old.pdf', '/x', 'm')")
    conn.commit(); conn.close()
    store = JobStore(db)
    job = store.get_job("CN_old")
    assert job["status"] == "completed" and job["filename"] == "old.pdf"
    assert job["owner_id"] is None and job["owner_source"] is None
    assert [j["job_id"] for j in store.list_jobs()] == ["CN_old"]
    assert store.list_jobs(owner_id="anyone") == []


# ── Admin routes ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v1/feedback/corrections"), ("POST", "/api/v1/feedback/corrections/triage"),
    ("POST", "/api/v1/feedback/corpus/rebuild"), ("GET", "/api/v1/bugs"),
    ("POST", "/api/v1/bugs/status"), ("GET", "/api/v1/admin/metrics"),
])
def test_admin_routes_reject_normal_users(c, method, path):
    for hdr in (A, FREE):
        assert c.request(method, path, headers=hdr, json={}).status_code == 403


def test_admin_routes_allow_admins(c):
    assert c.get("/api/v1/admin/metrics", headers=ADMIN).status_code == 200
    assert c.get("/api/v1/bugs", headers=ADMIN).status_code == 200


def test_admin_comes_only_from_the_server_allowlist(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_ADMIN_IDS="ops_e",
                        CNSTRUCT_ADMIN_EMAILS="boss@vista.test") as client:
        make_job(client, "CN_LEGACY_job", None)
        assert client.get("/api/v1/admin/metrics", headers=bearer("ops_e")).status_code == 200
        escalations = [
            bearer("x_f", public_metadata={"role": "admin"}),
            bearer("x_f", unsafe_metadata={"role": "admin"}),    # user-writable in Clerk
            bearer("x_f", metadata={"admin": True}),
            bearer("x_f", role="owner"),
            bearer("x_f", admin=True),
            bearer("x_f", email="boss@vista.test"),              # email is not identity
            bearer("admin_d"),                                    # allowlist here is ops_e only
        ]
        for hdr in escalations:
            assert client.get("/api/v1/admin/metrics", headers=hdr).status_code == 403
            assert client.get("/api/v1/jobs/CN_LEGACY_job", headers=hdr).status_code == 404


def test_classic_is_admin_never_grants_admin(monkeypatch, tmp_path):
    """A (mismatched or spoofed) Classic /api/me answer cannot make anyone admin."""
    from src import pro_auth
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_LEGACY_job", None)
        monkeypatch.setattr(pro_auth, "fetch_classic_me",
                            lambda tok, cfg: {"user_id": "user_a", "plan": "pro", "is_admin": True})
        assert client.get("/api/v1/admin/metrics", headers=A).status_code == 403
        assert client.get("/api/v1/jobs/CN_LEGACY_job", headers=A).status_code == 404
        # A wrong-user answer is refused outright, even for the plan.
        monkeypatch.setattr(pro_auth, "fetch_classic_me",
                            lambda tok, cfg: {"user_id": "admin_d", "plan": "pro", "is_admin": True})
        pro_auth._me_cache.clear()
        make_job(client, "CN_A_job", "user_a")
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 503


def test_unrecognised_plan_values_are_treated_as_free(monkeypatch, tmp_path):
    from src import pro_auth
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_A_job", "user_a")
        monkeypatch.setattr(pro_auth, "fetch_classic_me",
                            lambda tok, cfg: {"user_id": "user_a", "plan": "PRO ", "is_admin": False})
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 402


# ── Signed links ─────────────────────────────────────────────────────────────

def _links(c, job_id, hdr=A, **params):
    r = c.get(f"/api/v1/jobs/{job_id}/link-token", headers=hdr, params=params)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    return r.json()["links"]


def _link(c, job_id, resource="download/barlist.csv", hdr=A):
    return _links(c, job_id, hdr)[resource]


def test_signed_link_allows_owner_read_downloads(c):
    links = _links(c, "CN_A_job")
    assert set(links) >= {"pages/1", "download/barlist.csv", "export/xlsx", "export/pdf"}
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{links['download/barlist.csv']}").status_code == 200
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/1?{links['pages/1']}").status_code == 200
    assert c.head(f"/api/v1/jobs/CN_A_job/pages/1?{links['pages/1']}").status_code in (200, 405)


def test_signed_link_is_bound_to_one_resource(c):
    links = _links(c, "CN_A_job")
    page = links["pages/1"]
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{page}").status_code == 401
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/2?{page}").status_code == 401
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/01?{page}").status_code == 401
    assert c.get(f"/api/v1/jobs/CN_A_job/export/xlsx?{page}").status_code == 401
    dl = links["download/barlist.csv"]
    assert c.get(f"/api/v1/jobs/CN_A_job/download/audit.json?{dl}").status_code == 401


@pytest.mark.parametrize("suffix", [
    "/download/..%2Fpages%2F1", "/download/%2e%2e/barlist.csv", "/download/barlist.csv/",
    "/download/barlist.csv%00", "/download/BARLIST.CSV", "/pages/1/../../CN_B_job/pages/1",
    "/pages/%31", "/export/xlsx%2F..",
])
def test_signed_link_rejects_traversal_and_alternate_encodings(c, suffix):
    q = _link(c, "CN_A_job")
    r = c.get(f"/api/v1/jobs/CN_A_job{suffix}?{q}", follow_redirects=False)
    # 307 is Starlette's trailing-slash redirect to the SAME canonical resource.
    assert r.status_code in (307, 400, 401, 404), (suffix, r.status_code)
    if r.status_code == 307:
        assert r.headers["location"].split("?")[0].endswith("/api/v1/jobs/CN_A_job/download/barlist.csv")


def test_signed_link_query_tampering_fails(c):
    q = _link(c, "CN_A_job")
    base = "/api/v1/jobs/CN_A_job/download/barlist.csv"
    params = dict(p.split("=", 1) for p in q.split("&"))
    for key, val in [("exp", str(int(params["exp"]) + 60)), ("u", "user_b"), ("a", "1"),
                     ("sig", params["sig"][:-1] + ("0" if params["sig"][-1] != "0" else "1")),
                     ("a", "2"), ("exp", "-1"), ("exp", "9" * 30)]:
        bad = {**params, key: val}
        assert c.get(base, params=bad).status_code == 401, key
    for missing in ("exp", "u", "a", "sig"):
        bad = {k: v for k, v in params.items() if k != missing}
        assert c.get(base, params=bad).status_code == 401, missing
    # Extra parameters do not widen anything and still need a valid signature.
    assert c.get(f"{base}?{q}&path=/api/v1/jobs/CN_B_job/download/barlist.csv").status_code == 200


def test_link_minting_is_resource_allowlisted(c):
    for res in ("pages/0", "pages/abc", "pages/01", "download/evil.txt", "download/../x",
                "rows", "export/csv", "../CN_B_job/pages/1"):
        assert c.get("/api/v1/jobs/CN_A_job/link-token", headers=A,
                     params={"resource": res}).status_code == 400, res
    single = _links(c, "CN_A_job", resource="pages/7")
    assert list(single) == ["pages/7"]


def test_admin_link_dies_when_admin_is_removed(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_LEGACY_job", None)
        links = _links(client, "CN_LEGACY_job", hdr=ADMIN)
        url = f"/api/v1/jobs/CN_LEGACY_job/pages/1?{links['pages/1']}"
        assert client.get(url).status_code == 200
        monkeypatch.setenv("CNSTRUCT_ADMIN_IDS", "someone_else")
    with secured_client(monkeypatch, tmp_path / "2") as fresh:   # same secret, new allowlist
        make_job(fresh, "CN_LEGACY_job", None)
        monkeypatch.setenv("CNSTRUCT_ADMIN_IDS", "someone_else")
    from src import pro_auth
    cfg = pro_auth.AuthConfig.from_env()
    params = dict(p.split("=", 1) for p in links["pages/1"].split("&"))
    assert pro_auth.verify_link("GET", "/api/v1/jobs/CN_LEGACY_job/pages/1", params, cfg) is None


def test_long_lived_links_are_refused(c):
    from src import pro_auth
    link = pro_auth.mint_link("/api/v1/jobs/CN_A_job/pages/1", "user_a", False, LINK_SECRET, ttl=86400)
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/1?{link['query']}").status_code == 401


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/jobs/CN_A_job/extract"), ("POST", "/api/v1/jobs/CN_A_job/reprocess"),
    ("PATCH", "/api/v1/jobs/CN_A_job/rows/0"), ("POST", "/api/v1/jobs/CN_A_job/accept"),
    ("PUT", "/api/v1/jobs/CN_A_job/markups/m1"), ("DELETE", "/api/v1/jobs/CN_A_job"),
    ("DELETE", "/api/v1/jobs/CN_A_job/markups?page=1"), ("GET", "/api/v1/jobs/CN_A_job"),
    ("GET", "/api/v1/jobs/CN_A_job/rows"), ("GET", "/api/v1/jobs"),
    ("GET", "/api/v1/jobs/CN_A_job/link-token"),
])
def test_signed_link_cannot_authorize_writes_or_other_routes(c, method, path):
    q = _link(c, "CN_A_job")
    sep = "&" if "?" in path else "?"
    before = _fingerprint(c, "CN_A_job")
    assert c.request(method, f"{path}{sep}{q}", json={}).status_code == 401
    assert _fingerprint(c, "CN_A_job") == before
    assert c.enqueued == []


def test_signed_link_is_bound_to_one_job_and_cannot_be_forged(c):
    q = _link(c, "CN_A_job")
    assert c.get(f"/api/v1/jobs/CN_B_job/download/barlist.csv?{q}").status_code == 401
    assert c.get(f"/api/v1/jobs/CN_LEGACY_job/download/barlist.csv?{q}").status_code == 401
    tampered = q.replace("u=user_a", "u=user_b")
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{tampered}").status_code == 401
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{q.replace('a=0', 'a=1')}").status_code == 401


def test_classic_style_and_expired_signatures_are_rejected(c):
    import hashlib as h, hmac
    exp = int(time.time()) + 600
    v1 = hmac.new(LINK_SECRET.encode(), f"CN_A_job\n{exp}".encode(), h.sha256).hexdigest()
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/1?exp={exp}&sig={v1}").status_code == 401
    from src import pro_auth
    old = pro_auth.mint_link("/api/v1/jobs/CN_A_job/pages/1", "user_a", False, LINK_SECRET, ttl=-1)
    assert c.get(f"/api/v1/jobs/CN_A_job/pages/1?{old['query']}").status_code == 401


def test_signed_link_stops_working_when_job_is_not_the_signers(c):
    """A link is re-checked against the job's current owner on every use."""
    q = _link(c, "CN_A_job")
    with c.store._connect() as conn:
        conn.execute("UPDATE jobs SET owner_id='user_b' WHERE job_id='CN_A_job'")
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{q}").status_code == 404


# ── Paid operations ──────────────────────────────────────────────────────────

def test_free_users_cannot_invoke_paid_operations(c):
    assert c.post("/api/v1/jobs/CN_FREE_job/extract", headers=FREE).status_code == 402
    assert c.post("/api/v1/jobs/CN_FREE_job/reprocess", headers=FREE, json={}).status_code == 402
    r = c.post("/api/v1/chat", headers=FREE, json={"job_id": "CN_FREE_job", "question": "hi"})
    assert r.status_code == 402
    r = c.post("/api/v1/jobs/upload", headers=FREE,
               files={"file": ("p.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
               data={"extract": "true"})
    assert r.status_code == 402
    assert c.enqueued == []


def test_pro_owner_can_extract_without_a_real_model_call(c):
    r = c.post("/api/v1/jobs/CN_A_job/extract", headers=A)
    assert r.status_code == 200, r.text
    assert len(c.enqueued) == 1 and c.enqueued[0]["render_only"] is False


def test_paid_kill_switch_and_limits(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_PRO_PAID_DISABLED="1") as client:
        make_job(client, "CN_A_job", "user_a")
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 503
        assert client.enqueued == []
    with secured_client(monkeypatch, tmp_path / "2",
                        CNSTRUCT_PRO_PAID_PER_USER_PER_HOUR="1") as client:
        make_job(client, "CN_A1", "user_a")
        make_job(client, "CN_A2", "user_a")
        make_job(client, "CN_B1", "user_b")
        assert client.post("/api/v1/jobs/CN_A1/extract", headers=A).status_code == 200
        assert client.post("/api/v1/jobs/CN_A2/extract", headers=A).status_code == 429
        assert client.post("/api/v1/jobs/CN_B1/extract", headers=B).status_code == 200
    with secured_client(monkeypatch, tmp_path / "3", CNSTRUCT_PRO_PAID_MAX_PER_HOUR="1") as client:
        make_job(client, "CN_A1", "user_a")
        make_job(client, "CN_B1", "user_b")
        assert client.post("/api/v1/jobs/CN_A1/extract", headers=A).status_code == 200
        assert client.post("/api/v1/jobs/CN_B1/extract", headers=B).status_code == 429


def test_plan_lookup_failure_fails_closed(monkeypatch, tmp_path):
    from src import pro_auth
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_A_job", "user_a")

        def down(tok, cfg):
            raise OSError("classic unreachable")
        monkeypatch.setattr(pro_auth, "fetch_classic_me", down)
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 503
        assert client.enqueued == []
        # Reading your own job needs no plan lookup and keeps working.
        assert client.get("/api/v1/jobs/CN_A_job", headers=A).status_code == 200


def test_plan_answer_for_a_different_user_is_rejected(monkeypatch, tmp_path):
    from src import pro_auth
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_A_job", "user_a")
        monkeypatch.setattr(pro_auth, "fetch_classic_me",
                            lambda tok, cfg: {"user_id": "someone_else", "plan": "pro", "is_admin": True})
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 503


# ── Normal PRO workflow for an authorized user ───────────────────────────────

def test_pro_user_workflow_upload_review_download(c, minimal_pdf):
    r = c.post("/api/v1/jobs/upload", headers=A,
               files={"file": ("plans.pdf", minimal_pdf, "application/pdf")},
               data={"extract": "false"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    stored = c.store.get_job(job_id)
    assert stored["owner_id"] == "user_a" and stored["owner_source"] == "upload"
    assert c.enqueued[-1]["render_only"] is True
    assert c.get(f"/api/v1/jobs/{job_id}", headers=A).status_code == 200
    assert c.get(f"/api/v1/jobs/{job_id}", headers=B).status_code == 404
    # Existing job: rows, markups, calibration, feedback, link-token downloads.
    assert c.get("/api/v1/jobs/CN_A_job/rows", headers=A).status_code == 200
    assert c.get("/api/v1/jobs/CN_A_job/markups", headers=A).status_code == 200
    assert c.get("/api/v1/jobs/CN_A_job/calibration", headers=A).status_code == 200
    assert c.get("/api/v1/jobs/CN_A_job/feedback", headers=A).status_code == 200
    q = _link(c, "CN_A_job")
    assert c.get(f"/api/v1/jobs/CN_A_job/download/barlist.csv?{q}").status_code == 200


def test_reprocess_keeps_the_original_owner(c):
    c.store.update_job_status("CN_A_job", "completed", message="done")
    r = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={})
    assert r.status_code == 200, r.text
    new = c.store.get_job(r.json()["job_id"])
    assert new["owner_id"] == "user_a" and new["owner_source"] == "reprocess"


def test_service_key_is_separate_from_the_browser_key(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_SERVICE_KEY="svc-only") as client:
        make_job(client, "CN_LEGACY_job", None)
        assert client.get("/api/v1/admin/metrics", headers={"X-Service-Key": "svc-only"}).status_code == 200
        assert client.get("/api/v1/admin/metrics", headers={"X-Service-Key": "legacy-shared-key"}).status_code == 401
    with secured_client(monkeypatch, tmp_path / "2") as client:   # no service key configured
        assert client.get("/api/v1/admin/metrics", headers={"X-Service-Key": ""}).status_code == 401


# ── Double decoding / ownership lookup must match the handler's job id ───────

def test_authorization_uses_the_router_resolved_job_id(c):
    """Authorization reads the job id FastAPI resolved for the matched route,
    never the raw path. Under uvicorn '%2542' reaches the router as '%42'; a
    second decode would check CN_AB (A's) while the handler served CN_A%42
    (B's). The resolved id is checked as-is and refused as malformed.

    Starlette's TestClient decodes twice, so this drives the dependency with
    the single-decoded values a real server produces."""
    from fastapi import HTTPException
    from starlette.requests import Request
    from src import pro_auth
    make_job(c, "CN_AB", "user_a")
    make_job(c, "CN_A%42", "user_b")
    authorize = pro_auth.make_authorizer(pro_auth.AuthConfig.from_env(), c.store)
    principal = pro_auth.Principal(kind="user", user_id="user_a", token="t")

    class _Route:
        path = "/api/v1/jobs/{job_id}/rows"

    def request(job_id):
        req = Request({"type": "http", "method": "GET", "path": f"/api/v1/jobs/{job_id}/rows",
                       "headers": [], "query_string": b"", "route": _Route(),
                       "path_params": {"job_id": job_id}})
        req.state.principal = principal
        return req

    for bad in ("CN_A%42", "CN_B_job\n", "CN_B_job\n\n", "CN_B_job\r"):
        with pytest.raises(HTTPException) as exc:
            authorize(request(bad))
        assert exc.value.status_code == 400, bad
    with pytest.raises(HTTPException) as exc:
        authorize(request("CN_B_job"))
    assert exc.value.status_code == 404
    authorize(request("CN_AB"))   # A's own job: allowed


# ── Emergency lockdown ───────────────────────────────────────────────────────

def test_lockdown_closes_everything_but_health(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_PRO_LOCKDOWN="1") as client:
        make_job(client, "CN_A_job", "user_a")
        assert client.get("/api/v1/health").status_code == 200
        for hdr in (A, ADMIN, {"X-Service-Key": "x"}):
            assert client.get("/api/v1/jobs/CN_A_job", headers=hdr).status_code == 503
        assert client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code == 503
        assert client.enqueued == []


# ── Concurrency of paid limits ───────────────────────────────────────────────

def test_concurrent_paid_requests_cannot_exceed_caps(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_PRO_PAID_PER_USER_PER_HOUR="3") as client:
        for i in range(12):
            make_job(client, f"CN_A{i}", "user_a")
        with ThreadPoolExecutor(max_workers=12) as pool:
            codes = list(pool.map(lambda i: client.post(f"/api/v1/jobs/CN_A{i}/extract", headers=A).status_code,
                                  range(12)))
        assert codes.count(200) == 3 and codes.count(429) == 9, codes
        assert len(client.enqueued) == 3


def test_concurrent_extract_of_one_job_enqueues_once(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with secured_client(monkeypatch, tmp_path) as client:
        make_job(client, "CN_A_job", "user_a")
        with ThreadPoolExecutor(max_workers=8) as pool:
            codes = list(pool.map(lambda _: client.post("/api/v1/jobs/CN_A_job/extract", headers=A).status_code,
                                  range(8)))
        assert all(code == 200 for code in codes), codes
        assert len(client.enqueued) == 1


# ── Startup migration ────────────────────────────────────────────────────────

def test_migration_is_idempotent_and_safe_under_concurrent_startup(tmp_path):
    import threading
    from src.cnstruct_store import JobStore
    db = tmp_path / "x.db"
    JobStore(db).create_job(job_id="CN_keep", filename="k.pdf", pdf_path="/k", out_dir="/k",
                            model="m", ocr=False)
    errors = []

    def boot():
        try:
            JobStore(db)
        except Exception as exc:   # pragma: no cover - reported below
            errors.append(exc)
    threads = [threading.Thread(target=boot) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    store = JobStore(db)
    assert store.get_job("CN_keep")["owner_id"] is None
    assert [j["job_id"] for j in store.list_jobs()] == ["CN_keep"]


def test_migration_fails_loudly_when_columns_cannot_be_added(tmp_path):
    """A read-only database must stop startup, not run with ownership missing."""
    import os
    import sqlite3
    from src.cnstruct_store import JobStore
    db = tmp_path / "ro.db"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL, message TEXT,
        error TEXT, filename TEXT NOT NULL, pdf_path TEXT NOT NULL, out_dir TEXT NOT NULL,
        model TEXT NOT NULL, ocr INTEGER NOT NULL DEFAULT 0, pages_json TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now')))""")
    conn.commit(); conn.close()
    store = JobStore.__new__(JobStore)
    store.db_path = db
    ro = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    with pytest.raises((RuntimeError, sqlite3.OperationalError)):
        JobStore._ensure_columns(ro, "jobs", {"owner_id": "TEXT"})
    ro.close()


# ── C1: the job id used for authorization must be the job id the route uses ──
# Every variant below targets USER B's job while authenticated as USER A. The
# router (FastAPI) and the authorization layer must agree on which job that
# is; any 2xx means A reached B's data.

_EVASIONS = ["%0A", "%0A%0A", "%0D", "%0D%0A", "%0D%0A%0D%0A", "%0A%0D", "%09", "%20",
             "%00", "%2525", "%252F", "%2F", "%5C", ";x", "%3B", "%23"]
_TARGETS = [
    ("GET", "/api/v1/jobs/CN_B_job"), ("GET", "/api/v1/jobs/CN_B_job/rows"),
    ("GET", "/api/v1/jobs/CN_B_job/pages/1"), ("GET", "/api/v1/jobs/CN_B_job/pages/1/info"),
    ("GET", "/api/v1/jobs/CN_B_job/download/barlist.csv"), ("GET", "/api/v1/jobs/CN_B_job/export/xlsx"),
    ("GET", "/api/v1/jobs/CN_B_job/markups"), ("GET", "/api/v1/jobs/CN_B_job/calibration"),
    ("GET", "/api/v1/jobs/CN_B_job/feedback"), ("GET", "/api/v1/jobs/CN_B_job/progress"),
    ("GET", "/api/v1/jobs/CN_B_job/link-token"),
    ("PATCH", "/api/v1/jobs/CN_B_job/rows/0"), ("POST", "/api/v1/jobs/CN_B_job/rows/0/review"),
    ("DELETE", "/api/v1/jobs/CN_B_job/rows/0/review"), ("PUT", "/api/v1/jobs/CN_B_job/calibration/1"),
    ("DELETE", "/api/v1/jobs/CN_B_job/calibration/1"), ("PUT", "/api/v1/jobs/CN_B_job/markups/m1"),
    ("DELETE", "/api/v1/jobs/CN_B_job/markups/m1"), ("POST", "/api/v1/jobs/CN_B_job/extract"),
    ("POST", "/api/v1/jobs/CN_B_job/reprocess"), ("DELETE", "/api/v1/jobs/CN_B_job"),
]


@pytest.mark.parametrize("method,path", _TARGETS)
def test_encoded_control_characters_cannot_reach_another_users_job(c, method, path):
    before = _fingerprint(c, "CN_B_job")
    for evasion in _EVASIONS:
        for variant in (path + evasion, path.replace("CN_B_job", "CN_B_job" + evasion, 1)):
            r = c.request(method, variant, headers=A, json={})
            assert not (200 <= r.status_code < 300), (method, variant, r.status_code, r.text[:80])
    assert _fingerprint(c, "CN_B_job") == before
    assert c.enqueued == []


@pytest.mark.parametrize("bad", ["CN_B_job%0A", "CN_B_job%0D", "%0ACN_B_job", "CN_B_job%00",
                                 "CN_B%20job", "..", "CN_B_job%2F..", "a" * 129])
def test_malformed_job_ids_are_rejected_consistently(c, bad):
    for hdr in (A, B, ADMIN):
        r = c.get(f"/api/v1/jobs/{bad}/rows", headers=hdr)
        assert r.status_code in (400, 404), (bad, r.status_code)


def test_body_job_ids_with_control_characters_are_rejected(c):
    for bad in ("CN_B_job\n", "CN_B_job\r\n", "\nCN_B_job", "CN_A_job\nCN_B_job"):
        r = c.post("/api/v1/chat", headers=A, json={"job_id": bad, "question": "hi"})
        assert r.status_code in (400, 404), (repr(bad), r.status_code)
        r = c.post("/api/v1/addendum/diff", headers=A, json={"old_job_id": "CN_A_job", "new_job_id": bad})
        assert r.status_code in (400, 404), (repr(bad), r.status_code)


def test_signed_link_cannot_be_stretched_with_control_characters(c):
    links = _links(c, "CN_A_job")
    q = links["pages/1"]
    for suffix in ("%0A", "%0A%0A", "%0D%0A", "%20", "%09"):
        assert c.get(f"/api/v1/jobs/CN_A_job/pages/1{suffix}?{q}").status_code in (400, 401, 404)
        assert c.get(f"/api/v1/jobs/CN_B_job/pages/1{suffix}?{q}").status_code in (400, 401, 404)
    # A's link on B's job via an encoded job segment.
    assert c.get(f"/api/v1/jobs/CN_B_job%0A/pages/1?{q}").status_code in (400, 401, 404)


# ── Final hardening: bounded bodies, job id generation, health ───────────────

def test_oversized_bodies_are_refused_before_parsing(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_MAX_UPLOAD_MB="1",
                        CNSTRUCT_MAX_BODY_KB="4") as client:
        make_job(client, "CN_A_job", "user_a")
        big = b"%PDF-1.4\n" + b"0" * (3 * 1024 * 1024)
        r = client.post("/api/v1/jobs/upload", headers=A,
                        files={"file": ("p.pdf", big, "application/pdf")}, data={"extract": "false"})
        assert r.status_code == 413
        r = client.put("/api/v1/jobs/CN_A_job/markups/m1", headers=A,
                       json={"page": 1, "type": "note", "geometry": {"x": 0}, "pad": "x" * 10000})
        assert r.status_code == 413
        # Chunked body (no Content-Length) is counted as it streams.
        def chunks():
            for _ in range(8):
                yield b"x" * 1024
        r = client.post("/api/v1/chat", headers={**A, "content-type": "application/json"},
                        content=chunks())
        assert r.status_code == 413
        assert client.enqueued == []


def test_anonymous_upload_is_refused_without_reading_the_body(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as client:
        r = client.post("/api/v1/jobs/upload",
                        files={"file": ("p.pdf", b"%PDF-1.4\n" + b"0" * 1024, "application/pdf")})
        assert r.status_code == 401


def test_generated_job_ids_always_pass_authorization(c, minimal_pdf):
    from src import cnstruct_api, pro_auth
    for stem in ("Plán général", "Ölçüm (1)", "a.b.c", "日本語", "x" * 200, "--", "   "):
        jid = cnstruct_api._make_job_id("20261016_120000", stem)
        assert pro_auth.JOB_ID_RE.fullmatch(jid), jid
        assert cnstruct_api._make_job_id("20261016_120000", stem, "reprocess").endswith("_reprocess")
    r = c.post("/api/v1/jobs/upload", headers=A,
               files={"file": ("Plán (rev 2).pdf", minimal_pdf, "application/pdf")},
               data={"extract": "false"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    assert pro_auth.JOB_ID_RE.fullmatch(job_id)
    assert c.get(f"/api/v1/jobs/{job_id}", headers=A).status_code == 200


def test_reprocessed_job_ids_pass_authorization(c):
    from src import pro_auth
    c.store.update_job_status("CN_A_job", "completed", message="done")
    with c.store._connect() as conn:
        conn.execute("UPDATE jobs SET filename='Rev (2).final.pdf' WHERE job_id='CN_A_job'")
    r = c.post("/api/v1/jobs/CN_A_job/reprocess", headers=A, json={})
    assert r.status_code == 200, r.text
    new_id = r.json()["job_id"]
    assert pro_auth.JOB_ID_RE.fullmatch(new_id)
    assert c.get(f"/api/v1/jobs/{new_id}", headers=A).status_code == 200


def test_public_health_hides_operational_detail(c):
    data = c.get("/api/v1/health").json()
    assert set(data) == {"ok", "name", "mode", "worker_ok"}


# ── Legacy dashboard is local-development only ───────────────────────────────

def test_production_root_is_a_static_notice(c):
    r = c.get("/")
    assert r.status_code == 200
    body = r.text
    assert "CNSTRUCT PRO API" in body
    for marker in ("<script", "EventSource", "fetch(", "/api/v1"):
        assert marker not in body
    # Dashboard operations remain behind authentication.
    assert c.get("/api/v1/jobs").status_code == 401
    assert c.get("/api/v1/jobs/CN_A_job/stream").status_code == 401


def test_server_mode_never_serves_the_legacy_dashboard(monkeypatch, tmp_path):
    from src import cnstruct_api, pro_auth
    monkeypatch.setenv("FLY_APP_NAME", "cnstruct-pro-api")
    monkeypatch.setenv("CLERK_DOMAIN", "clerk.cnstruct.test")
    monkeypatch.setenv("CNSTRUCT_DEV_OPEN", "")
    app = cnstruct_api.create_app(out_root=tmp_path / "j", db_path=tmp_path / "d.db")
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200 and "<script" not in r.text


def test_local_development_keeps_the_legacy_dashboard(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path, CLERK_DOMAIN="", CNSTRUCT_DEV_OPEN="1") as client:
        r = client.get("/")
        assert r.status_code == 200 and "<script" in r.text and "/api/v1" in r.text
