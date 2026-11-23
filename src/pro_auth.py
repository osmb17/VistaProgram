"""PRO authentication and authorization.

Identity comes from the same Clerk session the CNSTRUCT web app already holds:
the browser sends ``Authorization: Bearer <Clerk session token>`` and this
module verifies it (RS256 signature against the Clerk JWKS, issuer, expiry,
optional authorized party). The shared ``CNSTRUCT_API_KEY`` is no longer a
credential: it shipped in the browser bundle, so it never identified anyone.

What each request may do:

* CNSTRUCT_PRO_LOCKDOWN=1 answers 503 on every /api/v1 route except health:
  the emergency stop that never reopens access;
* every /api/v1 route except health needs a principal:
    - a verified Clerk user,
    - an internal service (``X-Service-Key`` = CNSTRUCT_SERVICE_KEY, server-only), or
    - a PRO-minted signed link, bound to ONE exact resource path of one job,
      accepted ONLY for GET/HEAD of browser-loaded read resources (sheet
      images, artifact downloads, exports), expiring in minutes, and
      re-checked against the job owner (or the admin allowlist) on every use;
* job routes require the job's owner (or an admin). Jobs with no recorded owner
  (everything created before ownership existed) are admin-only. A job the
  caller may not see answers 404, exactly like a job that does not exist;
* cross-tenant routes (corrections, corpus, bugs, metrics) are admin-only.
  Admin is a SERVER-SIDE allowlist of verified Clerk user ids
  (CNSTRUCT_ADMIN_IDS) only. Token role claims, email addresses and Classic's
  is_admin flag never grant admin here: Clerk unsafe_metadata is writable by
  the user, custom claims depend on the session-token template, and email
  claims are not proof of a verified mailbox;
* paid model calls require an active Pro plan (read from CNSTRUCT Classic's
  /api/me with the caller's own token — Classic's database is the plan's
  source of truth), and pass a kill switch, a per-user and a global hourly cap.

Local development (no CLERK_DOMAIN, not on a server) keeps the old open
behaviour with an implicit local admin, so tooling and tests run unchanged.
On a server a missing CLERK_DOMAIN refuses to start rather than run open.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

log = logging.getLogger("cnstruct.auth")

# ── Route policy ─────────────────────────────────────────────────────────────
# Authorization is decided AFTER routing, from the route FastAPI matched (its
# path template) and the path parameters it resolved — the exact values the
# handler receives. Nothing here re-parses or re-decodes the raw request path:
# an independent parser can disagree with the router (e.g. Python's "$" also
# matches before a trailing newline, "." does not match one), and any
# disagreement is a way to authorize one job and operate on another.

# Canonical identifiers. fullmatch() only: "$" would accept a trailing "\n".
JOB_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,128}")
# Every path parameter of every route (job ids, page numbers, row indexes,
# markup ids, artifact names). No whitespace, control characters, separators
# or encodings: a parameter that is not plainly one of these is refused.
PATH_PARAM_RE = re.compile(r"[A-Za-z0-9_.\-]{1,128}")
# Strict 1-based page number for signed links: one spelling per page.
PAGE_RE = re.compile(r"[1-9][0-9]{0,2}")

EXEMPT_TEMPLATES = {"/api/v1/health"}
ADMIN_TEMPLATE_PREFIXES = ("/api/v1/feedback", "/api/v1/bugs", "/api/v1/admin")
# Non-job routes any signed-in user may call (each handler scopes its data).
# Any OTHER /api/v1 route without {job_id} is admin-only: new routes fail closed.
USER_TEMPLATES = {"/api/v1/jobs", "/api/v1/jobs/upload", "/api/v1/chat",
                  "/api/v1/addendum/diff"}
# Browser-loaded read resources a signed link may open (GET/HEAD only).
READ_TEMPLATES = {
    "/api/v1/jobs/{job_id}/pages/{page}",
    "/api/v1/jobs/{job_id}/download/{name}",
    "/api/v1/jobs/{job_id}/export/xlsx",
    "/api/v1/jobs/{job_id}/export/pdf",
}
PAID_TEMPLATES = {
    ("POST", "/api/v1/jobs/{job_id}/extract"),
    ("POST", "/api/v1/jobs/{job_id}/reprocess"),
    # /api/v1/chat and upload-with-extract are paid too; their handlers call
    # check_paid after the body-level job check, so a refused call costs nothing.
}
# Used only to validate what is MINTED (never to interpret a request path).
READ_PATH_RE = re.compile(
    r"/api/v1/jobs/[A-Za-z0-9_\-]{1,128}/(?:pages/[1-9][0-9]{0,2}"
    r"|download/[A-Za-z0-9_.\-]{1,128}|export/(?:xlsx|pdf))")

LINK_TTL_SECONDS = 15 * 60
_LINK_DOMAIN = "cnstruct-pro-link-v2"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _truthy(v: str) -> bool:
    return v.strip().lower() in {"1", "true", "yes", "on"}


def is_server() -> bool:
    return bool(os.getenv("FLY_APP_NAME") or _env("CNSTRUCT_ENV") == "server")


def _csv(name: str, lower: bool = False) -> set:
    vals = {v.strip() for v in os.getenv(name, "").split(",") if v.strip()}
    return {v.lower() for v in vals} if lower else vals


# ── Configuration ────────────────────────────────────────────────────────────

@dataclass
class AuthConfig:
    clerk_domain: str
    authorized_parties: set
    admin_ids: set
    admin_emails: set
    service_key: str
    link_secret: str
    classic_base: str

    @property
    def issuer(self) -> str:
        return f"https://{self.clerk_domain}" if self.clerk_domain else ""

    @property
    def jwks_url(self) -> str:
        return f"https://{self.clerk_domain}/.well-known/jwks.json" if self.clerk_domain else ""

    @property
    def dev_open(self) -> bool:
        """Open local development: needs an explicit CNSTRUCT_DEV_OPEN=1, no
        CLERK_DOMAIN, and never a server. Anything else fails closed (401)."""
        return (not self.clerk_domain and not is_server()
                and _truthy(os.getenv("CNSTRUCT_DEV_OPEN", "")))

    @classmethod
    def from_env(cls) -> "AuthConfig":
        cfg = cls(
            clerk_domain=_env("CLERK_DOMAIN"),
            authorized_parties=_csv("CLERK_AUTHORIZED_PARTIES"),
            admin_ids=_csv("CNSTRUCT_ADMIN_IDS"),
            admin_emails=_csv("CNSTRUCT_ADMIN_EMAILS", lower=True),   # ignored; see is_admin
            service_key=_env("CNSTRUCT_SERVICE_KEY"),
            link_secret=_env("CNSTRUCT_PRO_LINK_SECRET") or _env("CNSTRUCT_PRO_SIGNING_SECRET"),
            classic_base=_env("CNSTRUCT_CLASSIC_API_BASE").rstrip("/"),
        )
        if is_server() and not cfg.clerk_domain:
            raise RuntimeError(
                "CLERK_DOMAIN is required on a server (refusing to start an open PRO API).")
        if is_server() and _truthy(os.getenv("CNSTRUCT_DEV_OPEN", "")):
            raise RuntimeError("CNSTRUCT_DEV_OPEN must never be set on a server.")
        if not cfg.clerk_domain and not cfg.dev_open:
            log.warning("PRO auth: no CLERK_DOMAIN and no CNSTRUCT_DEV_OPEN=1 — every "
                        "API request will be refused (fail closed).")
        if cfg.admin_emails:
            log.warning("CNSTRUCT_ADMIN_EMAILS is ignored by PRO: admins are listed by "
                        "Clerk user id in CNSTRUCT_ADMIN_IDS.")
        return cfg


@dataclass(frozen=True)
class Principal:
    kind: str                       # "user" | "service" | "dev" | "signed"
    user_id: Optional[str] = None
    email: Optional[str] = None
    claims_admin: bool = False      # verified user id is on CNSTRUCT_ADMIN_IDS
    token: Optional[str] = None     # the caller's bearer; forwarded to Classic /api/me
    link_admin: bool = False        # signed link minted for (and re-checked as) an admin

    @property
    def privileged(self) -> bool:
        """Admin: service key, local dev, or a server-allowlisted user id."""
        return self.kind in {"service", "dev"} or self.claims_admin or self.link_admin


def current_principal(request: Request) -> Principal:
    p = getattr(request.state, "principal", None)
    if p is None:  # middleware not installed: never silently open
        raise HTTPException(status_code=401, detail="Authentication required")
    return p


# ── Clerk token verification ─────────────────────────────────────────────────

_jwks_lock = threading.Lock()
_jwks_clients: Dict[str, Any] = {}


def signing_key_for(token: str, cfg: AuthConfig) -> Any:
    """Public key for this token from the Clerk JWKS (cached). Tests patch this."""
    import jwt
    with _jwks_lock:
        client = _jwks_clients.get(cfg.jwks_url)
        if client is None:
            client = jwt.PyJWKClient(cfg.jwks_url, cache_keys=True, lifespan=3600)
            _jwks_clients[cfg.jwks_url] = client
    return client.get_signing_key_from_jwt(token).key


def _extract_email(claims: dict) -> Optional[str]:
    for key in ("email", "email_address", "primary_email", "primary_email_address"):
        val = claims.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().lower()
    return None


def verify_clerk_token(token: str, cfg: AuthConfig) -> Principal:
    """Verified Clerk user principal, or HTTPException(401/503)."""
    import jwt
    try:
        key = signing_key_for(token, cfg)
    except Exception as exc:  # malformed token, unknown kid, or JWKS unreachable
        # A token that cannot even be parsed (DecodeError and other
        # InvalidTokenError) is the caller's fault, not an outage: 401.
        if isinstance(exc, jwt.InvalidTokenError):
            raise HTTPException(status_code=401, detail="Invalid session")
        if isinstance(exc, jwt.PyJWKClientError) and "Unable to find" in str(exc):
            raise HTTPException(status_code=401, detail="Invalid session")
        log.warning("JWKS lookup failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Sign-in verification is unavailable")
    try:
        claims = jwt.decode(
            token, key,
            algorithms=["RS256"],          # pinned: rejects alg=none / HS256 confusion
            issuer=cfg.issuer,
            leeway=10,
            options={"require": ["exp", "iat", "iss", "sub"],
                     # Clerk session tokens carry no aud; the authorized-party
                     # (azp) check below is Clerk's equivalent.
                     "verify_aud": False},
        )
    except Exception as exc:
        log.info("Token rejected: %s", type(exc).__name__)
        raise HTTPException(status_code=401, detail="Invalid session")
    if cfg.authorized_parties and claims.get("azp") not in cfg.authorized_parties:
        raise HTTPException(status_code=401, detail="Invalid session")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise HTTPException(status_code=401, detail="Invalid session")
    email = _extract_email(claims)
    # Admin ONLY from the server-side allowlist of verified Clerk user ids.
    # Role claims / emails in the token are deliberately ignored (see module doc).
    return Principal(kind="user", user_id=sub, email=email,
                     claims_admin=sub in cfg.admin_ids, token=token)


# ── Plan / admin lookup (CNSTRUCT Classic is the source of truth) ────────────

_ME_TTL = 60.0
_me_cache: Dict[str, Tuple[float, dict]] = {}
_me_lock = threading.Lock()


def fetch_classic_me(token: str, cfg: AuthConfig) -> dict:
    """GET {classic}/api/me with the caller's own token. Tests patch this."""
    req = urllib.request.Request(f"{cfg.classic_base}/api/me",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 (fixed https base)
        return json.loads(resp.read().decode("utf-8"))


def account(principal: Principal, cfg: AuthConfig) -> dict:
    """{"plan"} for the caller, from Classic. Raises 503 when it cannot be known.

    Classic's is_admin is deliberately NOT used: PRO admin comes only from its
    own allowlist (is_admin below)."""
    if principal.kind in {"dev", "service"}:
        return {"plan": "pro"}
    if principal.kind != "user" or not principal.user_id or not principal.token:
        return {"plan": "free"}
    now = time.monotonic()
    with _me_lock:
        hit = _me_cache.get(principal.user_id)
        if hit and now - hit[0] < _ME_TTL:
            return hit[1]
    if not cfg.classic_base:
        raise HTTPException(status_code=503, detail="Plan verification is not configured")
    try:
        me = fetch_classic_me(principal.token, cfg)
    except Exception as exc:
        log.warning("Plan lookup failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Plan verification is unavailable")
    if not isinstance(me, dict) or me.get("user_id") != principal.user_id:
        raise HTTPException(status_code=503, detail="Plan verification is unavailable")
    plan = me.get("plan")
    result = {"plan": plan if plan in {"pro", "free"} else "free"}
    with _me_lock:
        _me_cache[principal.user_id] = (now, result)
    return result


def is_admin(principal: Principal, cfg: AuthConfig) -> bool:
    """Server-side decision only: service key, local dev, or allowlisted id."""
    return principal.privileged


def clearance_reviewer(principal: Principal, cfg: AuthConfig) -> Optional[Dict[str, Any]]:
    """The identity to record for an engineering clearance decision, or None when this
    caller may not make one.

    Only a PERSON may approve: a verified Clerk user who is an admin
    (CNSTRUCT_ADMIN_IDS) or is listed in CNSTRUCT_CLEARANCE_REVIEWER_IDS. Both are
    server-side allowlists of verified user ids; nothing in the request body, a token
    role claim or an email address grants this. The internal service key and signed
    download links never do. Open local development records the fixed id "local-dev".
    """
    if principal.kind == "user" and principal.user_id and (
            principal.claims_admin or principal.user_id in _csv("CNSTRUCT_CLEARANCE_REVIEWER_IDS")):
        return {"id": principal.user_id, "kind": "user", "email": principal.email}
    if principal.kind == "dev" and cfg.dev_open:
        return {"id": "local-dev", "kind": "dev", "email": None}
    return None


def can_access_job(principal: Principal, job: dict, cfg: AuthConfig) -> bool:
    owner = job.get("owner_id")
    if principal.kind in {"user", "signed"} and owner and owner == principal.user_id:
        return True
    return is_admin(principal, cfg)  # unclaimed jobs (owner NULL) land here


# ── Signed read-only links (minted by PRO for the owner, never by Classic) ───
# A link is bound to ONE exact request path (one job, one resource), the
# signer's user id, whether it was minted under the admin allowlist, and an
# expiry. Changing any of them, or presenting it on another path, method or
# job, fails verification. Redemption re-checks ownership (can_access_job) and,
# for admin links, that the signer is STILL on the allowlist.

def _link_payload(path: str, user_id: str, admin: bool, exp: int) -> bytes:
    return f"{_LINK_DOMAIN}\n{path}\n{user_id}\n{1 if admin else 0}\n{exp}".encode()


def read_resources_path(job_id: str, resource: str) -> str:
    return f"/api/v1/jobs/{job_id}/{resource}"


def mint_link(path: str, user_id: str, admin: bool, secret: str,
              ttl: int = LINK_TTL_SECONDS, now: Optional[float] = None) -> dict:
    if not READ_PATH_RE.fullmatch(path):
        raise ValueError("links are only minted for approved read resources")
    exp = int((now if now is not None else time.time()) + ttl)
    sig = hmac.new(secret.encode(), _link_payload(path, user_id, admin, exp),
                   hashlib.sha256).hexdigest()
    query = f"exp={exp}&u={quote(user_id, safe='')}&a={1 if admin else 0}&sig={sig}"
    return {"exp": exp, "sig": sig, "query": query}


def verify_link(method: str, path: str, params: Any, cfg: "AuthConfig") -> Optional[Principal]:
    """Signed-link principal for GET/HEAD of the exact signed path, else None.

    `path` is the canonical path rebuilt from the MATCHED route template and
    its validated parameters (see canonical_read_path), never the raw URL.
    """
    secret = cfg.link_secret
    if not secret or method not in {"GET", "HEAD"} or not READ_PATH_RE.fullmatch(path):
        return None
    sig, exp, user_id = params.get("sig", ""), params.get("exp", ""), params.get("u", "")
    flag = params.get("a", "")
    if not sig or not exp or not user_id or flag not in {"0", "1"}:
        return None
    if not exp.isdigit() or len(exp) > 12:
        return None
    exp_i = int(exp)
    admin = flag == "1"
    expected = hmac.new(secret.encode(), _link_payload(path, user_id, admin, exp_i),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig) or time.time() >= exp_i:
        return None
    if exp_i - time.time() > LINK_TTL_SECONDS + 5:   # never honour long-lived links
        return None
    if admin and not _still_admin(user_id, cfg):
        return None
    return Principal(kind="signed", user_id=user_id, link_admin=admin)


def _still_admin(user_id: str, cfg: "AuthConfig") -> bool:
    if user_id in cfg.admin_ids:
        return True
    if user_id == "service":
        return bool(cfg.service_key)
    if user_id == "dev":
        return cfg.dev_open
    return False


# ── Paid-operation controls ──────────────────────────────────────────────────

_paid_lock = threading.Lock()
_paid_global: collections.deque = collections.deque()
_paid_user: Dict[str, collections.deque] = {}


def reset_paid_counters() -> None:
    with _paid_lock:
        _paid_global.clear()
        _paid_user.clear()


def _int_env(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def check_paid(principal: Principal, cfg: AuthConfig) -> None:
    """Raise unless this caller may start one paid model call now. Counts it."""
    if _truthy(os.getenv("CNSTRUCT_PRO_PAID_DISABLED", "")):
        raise HTTPException(status_code=503, detail="Paid PRO operations are temporarily disabled.")
    if principal.kind == "signed":
        raise HTTPException(status_code=403, detail="Not allowed with a download link.")
    if not is_admin(principal, cfg) and account(principal, cfg)["plan"] != "pro":
        raise HTTPException(status_code=402, detail="This feature requires the Pro plan.")
    if principal.kind == "dev":
        return
    per_user = _int_env("CNSTRUCT_PRO_PAID_PER_USER_PER_HOUR", 10)
    global_cap = _int_env("CNSTRUCT_PRO_PAID_MAX_PER_HOUR", 60)
    now = time.monotonic()
    key = principal.user_id or principal.kind
    with _paid_lock:
        for dq in (_paid_global, _paid_user.setdefault(key, collections.deque())):
            while dq and dq[0] < now - 3600.0:
                dq.popleft()
        if global_cap > 0 and len(_paid_global) >= global_cap:
            raise HTTPException(status_code=429, detail="PRO is at its hourly limit. Try again later.")
        if per_user > 0 and principal.kind == "user" and len(_paid_user[key]) >= per_user:
            raise HTTPException(status_code=429, detail="Hourly limit reached for your account.")
        _paid_global.append(now)
        _paid_user[key].append(now)


# ── Middleware ───────────────────────────────────────────────────────────────

def client_ip(request: Request) -> str:
    if os.getenv("FLY_APP_NAME"):
        fly_ip = request.headers.get("fly-client-ip", "").strip()
        if fly_ip:
            return fly_ip
    return request.client.host if request.client else "unknown"


class _BodyTooLarge(HTTPException):
    """An HTTPException so FastAPI's body parser re-raises it as-is (413)
    instead of folding it into a generic 400 "error parsing the body"."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="Request body too large")


# Front Desk marked-copy save (a whole marked-up PDF as the raw body). Only this
# path gets the upload cap, and only while CNSTRUCT_FRONTDESK_ENABLED and
# CNSTRUCT_FRONTDESK_MARKUP_ENABLED are both on. The switches are read here,
# inline: pro_auth never imports src.frontdesk. [0-9], not \d: ASCII digits only.
MARKED_COPY_SAVE_RE = re.compile(
    r"^/api/v1/admin/frontdesk/orders/[A-Za-z0-9_.-]{1,128}/attachments/[0-9]+/marked-copies/[0-9]+/versions$")


class BodySizeLimitMiddleware:
    """Pure-ASGI cap on request bodies for /api/v1.

    Checks Content-Length up front and counts the bytes actually streamed (a
    chunked body has no Content-Length), so neither multipart parsing nor JSON
    decoding can be fed an unbounded body. Uploads get CNSTRUCT_MAX_UPLOAD_MB
    (the handler's own limit) plus 1 MiB of multipart framing, and so does a
    Front Desk marked-copy save while Front Desk and Markup are both on; every other
    request gets CNSTRUCT_MAX_BODY_KB (default 2048 KiB).
    """

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _limit(path: str) -> int:
        upload = (_int_env("CNSTRUCT_MAX_UPLOAD_MB", 50) + 1) * 1024 * 1024
        if path == "/api/v1/jobs/upload":
            return upload
        # fullmatch(): "$" alone would also accept a trailing "\n".
        if (_truthy(os.getenv("CNSTRUCT_FRONTDESK_ENABLED", ""))
                and _truthy(os.getenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", ""))
                and MARKED_COPY_SAVE_RE.fullmatch(path)):
            return upload
        return _int_env("CNSTRUCT_MAX_BODY_KB", 2048) * 1024

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not scope.get("path", "").startswith("/api/v1/"):
            return await self.app(scope, receive, send)
        limit = self._limit(scope.get("path", ""))
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    if int(value) > limit:
                        return await self._reject(send)
                except ValueError:
                    return await self._reject(send, 400, b'{"detail":"Invalid Content-Length"}')
        seen = 0
        started = False

        async def limited_receive():
            nonlocal seen
            message = await receive()
            if message.get("type") == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await self._reject(send)

    @staticmethod
    async def _reject(send, status: int = 413, body: bytes = b'{"detail":"Request body too large"}'):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def _authenticate_credentials(request: Request, cfg: AuthConfig) -> Optional[Principal]:
    """Path-independent credentials: service key, Clerk session, local dev."""
    svc = request.headers.get("X-Service-Key", "")
    if svc and cfg.service_key and hmac.compare_digest(svc, cfg.service_key):
        return Principal(kind="service", user_id="service")
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer ") and cfg.clerk_domain:
        return verify_clerk_token(auth[7:].strip(), cfg)
    if cfg.dev_open:
        return Principal(kind="dev", user_id=None)
    return None


# ── Security access log ──────────────────────────────────────────────────────
# One record per /api/v1 request, on the "cnstruct.audit" logger, so an
# incident can be answered later: who touched which job, and was it allowed.
#
# Deliberately NOT recorded: the Authorization header, any token, the service
# key, the link signature, the query string (it carries `sig`), request or
# response bodies, filenames, and anything read out of a customer's drawing.
# Only the matched route template, the job id, the kind of caller, the verified
# user id, how access was granted and the status code.

audit = logging.getLogger("cnstruct.audit")

# uvicorn's own access log prints the full request target, query string
# included, so a signed read link would land in the logs verbatim. The
# signature is short-lived and bound to one path and user, but it is still a
# credential and must not be written down. This filter redacts the value of
# every sensitive query parameter in any log record, whoever emitted it.
_REDACT_PARAMS = ("sig", "api_key", "apikey", "key", "token", "access_token",
                  "signature", "password", "secret")
_REDACT_RE = re.compile(
    r"(?i)\b(" + "|".join(_REDACT_PARAMS) + r")=([^&\s\"']+)")


_PLACEHOLDER_RE = re.compile(r"%(?:\([^)]*\))?[-+ #0-9.]*[hlL]?[diouxXeEfFgGcrsa%]")
# Placeholders and sensitive `param=` markers, in one left-to-right pass.
_TOKEN_RE = re.compile(
    r"%(?:\([^)]*\))?[-+ #0-9.]*[hlL]?[diouxXeEfFgGcrsa%]"
    r"|\b(?:" + "|".join(_REDACT_PARAMS) + r")=", re.IGNORECASE)


def redact_query_secrets(text: str) -> str:
    """Redact `param=value` for sensitive params, leaving %-placeholders alone.

    A logging template ("...api_key=%s") must keep its placeholder or the
    record can no longer be formatted; the argument that fills it is redacted
    separately by `_redact_record_args`.
    """
    def repl(m: "re.Match[str]") -> str:
        if m.group(2).startswith("%"):
            return m.group(0)
        return f"{m.group(1)}=<redacted>"
    return _REDACT_RE.sub(repl, text)


def _sensitive_arg_indexes(template: str) -> set:
    """Positional args that fill a placeholder right after a sensitive param."""
    indexes, seen = set(), 0
    for token in _TOKEN_RE.finditer(template):
        text = token.group(0)
        if text.endswith("="):
            next_ph = _PLACEHOLDER_RE.search(template, token.end())
            if next_ph and next_ph.start() == token.end():
                indexes.add(seen)
        elif text != "%%":
            seen += 1
    return indexes


class RedactSecretsFilter(logging.Filter):
    """Redact sensitive query-parameter values in a record's message and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        template = record.msg if isinstance(record.msg, str) else ""
        if "=" in template:
            record.msg = redact_query_secrets(template)
        if record.args:
            if isinstance(record.args, tuple):
                hide = _sensitive_arg_indexes(template)
                record.args = tuple(
                    "<redacted>" if i in hide
                    else (redact_query_secrets(a) if isinstance(a, str) and "=" in a else a)
                    for i, a in enumerate(record.args))
            elif isinstance(record.args, dict):
                record.args = {
                    k: ("<redacted>" if k.lower() in _REDACT_PARAMS
                        else (redact_query_secrets(v) if isinstance(v, str) and "=" in v else v))
                    for k, v in record.args.items()}
        return True


def install_log_redaction() -> None:
    """Attach the redaction filter to the loggers that print request targets."""
    filt = RedactSecretsFilter()
    for name in ("uvicorn.access", "uvicorn.error", "uvicorn", "gunicorn.access",
                 "hypercorn.access", "cnstruct", "cnstruct.audit", ""):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactSecretsFilter) for f in logger.filters):
            logger.addFilter(filt)
    # A filter on a logger does not see records that propagated up from a
    # child, so also filter at the handlers that actually write them out.
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactSecretsFilter) for f in handler.filters):
            handler.addFilter(filt)


def _access_grant(principal: Optional[Principal], job: Optional[dict]) -> str:
    """How this caller reached the resource, for the audit record."""
    if principal is None:
        return "none"
    if job is not None:
        owner = job.get("owner_id")
        if principal.user_id and owner and owner == principal.user_id:
            return "owner" if principal.kind != "signed" else "signed-owner"
        if not owner:
            return "admin-unclaimed"
        return "admin-other" if principal.privileged else "denied"
    return "admin" if principal.privileged else principal.kind


def audit_access(request: Request, status: int) -> None:
    route = request.scope.get("route")
    principal = getattr(request.state, "principal", None)
    audit.info(
        "pro_access status=%s method=%s route=%s job=%s actor=%s user=%s grant=%s ip=%s",
        status,
        request.method.upper(),
        (getattr(route, "path", "") or "unmatched"),
        request.path_params.get("job_id") or "-",
        (principal.kind if principal else "anonymous"),
        (principal.user_id if principal and principal.user_id else "-"),
        getattr(request.state, "access_grant", "-"),
        client_ip(request),
    )


class ProAuthMiddleware(BaseHTTPMiddleware):
    """Before routing: lockdown, and reject requests that carry no credential
    at all (so an anonymous caller cannot make the server read a large body).

    It authenticates only what does not depend on the URL (service key, Clerk
    session). It never decides WHICH job a request is for: that is done after
    routing by `authorize`, from the parameters the router resolved.
    """

    def __init__(self, app, cfg: AuthConfig, store: Any = None):
        super().__init__(app)
        self.cfg = cfg

    async def dispatch(self, request: Request, call_next):
        path = request.scope.get("path", "")
        if request.method.upper() == "OPTIONS" or not path.startswith("/api/v1/"):
            return await call_next(request)
        if _truthy(os.getenv("CNSTRUCT_PRO_LOCKDOWN", "")) and path != "/api/v1/health":
            audit_access(request, 503)
            return JSONResponse({"detail": "PRO is temporarily unavailable."}, status_code=503)
        if path == "/api/v1/health":
            return await call_next(request)
        try:
            principal = await asyncio.to_thread(_authenticate_credentials, request, self.cfg)
            if principal is None and "sig" not in request.query_params:
                raise HTTPException(status_code=401, detail="Authentication required")
            # A signed link is verified after routing, against the matched route.
            request.state.principal = principal
        except HTTPException as exc:
            if exc.status_code in (401, 403):
                log.warning("auth_denied status=%s method=%s ip=%s",
                            exc.status_code, request.method, client_ip(request))
            audit_access(request, exc.status_code)
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        response = await call_next(request)
        audit_access(request, response.status_code)
        return response


def canonical_read_path(template: str, params: Dict[str, str]) -> Optional[str]:
    """The one canonical path for a read route, built from validated params."""
    if template not in READ_TEMPLATES:
        return None
    if "page" in params and not PAGE_RE.fullmatch(params["page"]):
        return None
    try:
        path = template.format(**params)
    except (KeyError, IndexError):
        return None
    return path if READ_PATH_RE.fullmatch(path) else None


def make_authorizer(cfg: AuthConfig, store: Any):
    """FastAPI dependency (installed app-wide): authorize AFTER routing."""

    def authorize(request: Request) -> None:
        route = request.scope.get("route")
        template = getattr(route, "path", "") or ""
        if not template.startswith("/api/v1/") or template in EXEMPT_TEMPLATES:
            return
        method = request.method.upper()
        params = {k: v for k, v in request.path_params.items()}
        try:
            for value in params.values():
                if not isinstance(value, str) or not PATH_PARAM_RE.fullmatch(value):
                    raise HTTPException(status_code=400, detail="Invalid request path")
            job_id = params.get("job_id")
            if job_id is not None and not JOB_ID_RE.fullmatch(job_id):
                raise HTTPException(status_code=400, detail="Invalid job ID format")

            principal = getattr(request.state, "principal", None)
            if principal is None:
                link_path = (canonical_read_path(template, params)
                             if method in {"GET", "HEAD"} else None)
                principal = (verify_link(method, link_path, request.query_params, cfg)
                             if link_path else None)
                if principal is None:
                    raise HTTPException(status_code=401, detail="Authentication required")
                request.state.principal = principal

            if template.startswith(ADMIN_TEMPLATE_PREFIXES):
                if not is_admin(principal, cfg):
                    request.state.access_grant = "refused"
                    raise HTTPException(status_code=403, detail="Administrators only.")
                request.state.access_grant = "admin"
                return
            if job_id is not None:
                job = store.get_job(job_id)          # the SAME id the handler uses
                if job is None or not can_access_job(principal, job, cfg):
                    request.state.access_grant = "refused"
                    raise HTTPException(status_code=404, detail="Job not found")
                request.state.access_grant = _access_grant(principal, job)
            elif template not in USER_TEMPLATES and not is_admin(principal, cfg):
                request.state.access_grant = "refused"
                raise HTTPException(status_code=403, detail="Administrators only.")
            elif job_id is None:
                request.state.access_grant = _access_grant(principal, None)
            if (method, template) in PAID_TEMPLATES:
                check_paid(principal, cfg)
        except HTTPException as exc:
            if exc.status_code in (401, 403):
                log.warning("auth_denied status=%s method=%s route=%s ip=%s",
                            exc.status_code, method, template, client_ip(request))
            raise

    return authorize


# ── Helpers for handlers that take job ids in the body ───────────────────────

def require_job_access(request: Request, store: Any, cfg: AuthConfig, job_id: str) -> dict:
    p = current_principal(request)
    if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    job = store.get_job(job_id)
    if not job or not can_access_job(p, job, cfg):
        request.state.access_grant = "refused"
        raise HTTPException(status_code=404, detail="Job not found")
    request.state.access_grant = _access_grant(p, job)
    return job


def require_user_principal(request: Request) -> Principal:
    p = current_principal(request)
    if p.kind == "signed":
        raise HTTPException(status_code=403, detail="Not allowed with a download link.")
    return p
