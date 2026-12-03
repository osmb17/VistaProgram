"""Read-only Gmail ingestion for Front Desk (one authorized test inbox).

Polls ONE Gmail inbox and turns each new message into a Front Desk draft
through the existing ``FrontDeskStore.intake_email`` (same parser, same
extractor, same validation, same review screen). Nothing new decides what an
order is.

What it can and cannot do, enforced in code:

* **Read-only.** The OAuth token must carry exactly the
  ``gmail.readonly`` scope; any wider scope (modify, send, full access) is
  refused before a single message is read. Even if it were not, this module
  only issues GET requests to ``/gmail/v1/users/me/...`` (plus the token
  refresh POST to Google's OAuth endpoint). It cannot reply, label, archive,
  mark read, or delete.
* **One inbox.** Every poll checks the token's mailbox address equals
  ``CNSTRUCT_FRONTDESK_GMAIL_ADDRESS``; on a mismatch nothing is ingested.
* **Originals kept.** The whole .eml is stored (``fd_inbound``) in the same
  transaction as the draft; attachments as at upload intake.
* **No duplicates.** One row per mailbox message; a message seen before
  (same Gmail id, same Message-ID or identical bytes) never makes a second
  draft, including after a restart or a crash mid-poll (the ledger row and
  the draft are written in one transaction; Gmail id and Message-ID are
  unique keys).
* **One place per RFQ/order.** A later message in the same Gmail thread is
  added to that order's Source & Communication History (verbatim, with its
  attachments) instead of becoming a second draft; the draft is not changed.
* **Human review.** Drafts land in ``needs_review``. The ingest actor has the
  editor role only and is not a person, so it can never approve
  (``Actor.require``). Nothing is sent to Pinnacle.
* **Google account notices skipped.** Security alerts, verification and
  welcome mail that Google itself sends to the inbox (From
  ``no-reply@accounts.google.com`` / ``no-reply@google.com`` AND a passing
  Google DKIM signature recorded by Gmail) never become drafts; only a
  minimal ledger row (no content) is kept so they are not fetched again.
  Nothing is matched on subject or body words.
* **No content in logs.** Logs are counts only.

Settings (server env; all required except the interval):
* ``CNSTRUCT_FRONTDESK_GMAIL_ENABLED`` = 1 (and Front Desk itself enabled)
* ``CNSTRUCT_FRONTDESK_GMAIL_ADDRESS``: the authorized inbox
* ``CNSTRUCT_FRONTDESK_GMAIL_CLIENT_ID`` / ``_CLIENT_SECRET`` / ``_REFRESH_TOKEN``
* ``CNSTRUCT_FRONTDESK_GMAIL_SINCE``: YYYY-MM-DD; older mail is ignored
* ``CNSTRUCT_FRONTDESK_GMAIL_POLL_SECONDS``: default 120 (minimum 60)
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email import policy
from email.parser import BytesHeaderParser
from email.utils import parseaddr
from typing import Any, Callable, Dict, List, Optional, Tuple

from .email_intake import MAX_EML_BYTES
from .workflow import ROLE_EDITOR, Actor, Conflict, FrontDeskError, FrontDeskStore

log = logging.getLogger("cnstruct.frontdesk.gmail")

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me/"
DEFAULT_POLL_S = 120
MIN_POLL_S = 60
MAX_PER_POLL = 25          # new messages fetched per poll; the rest wait for the next poll
LIST_PAGE = 100
MAX_LISTED = 1000          # ids looked at per poll (a long outage can leave a backlog)
FIRST_WAIT_S = 5.0
INGEST_ACTOR = Actor("gmail-ingest", frozenset({ROLE_EDITOR}), is_human=False)

# (method, url, headers, body) -> (status, body bytes). Injected in tests.
Http = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, bytes]]


class GmailRefused(Exception):
    """Configuration or token is not the narrow, read-only, one-inbox setup."""


# ── Health: what the Front Desk screen shows ────────────────────────────────
# In-process only (one machine, one poller thread). Plain words, no content,
# no ids, no secrets. After a restart it starts again from "starting".
FAILING_AFTER = 3          # this many bad polls in a row = "failing"
STALE_POLLS = 3            # no finished poll for this many intervals = "failing"

_REASONS = {
    "sign_in_refused": "Google refused the Gmail sign-in. Reconnect Gmail.",
    "wrong_scope": "The Gmail connection has more than read-only access. Reconnect Gmail.",
    "wrong_mailbox": "Gmail is signed in to a different inbox. Reconnect Gmail.",
    "not_configured": "Gmail is switched on but its settings are incomplete.",
    "google_error": "Gmail could not be reached. It will keep trying.",
    "no_recent_check": "Gmail has not checked for mail recently.",
}


class GmailHealth:
    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._s: Dict[str, Any] = {"state": "off", "since": None, "last_ok_at": None,
                                       "last_poll_at": None, "reason": None, "failures": 0,
                                       "poll_s": None}

    def _set(self, state: str, reason: Optional[str]) -> None:
        if self._s["state"] != state:
            self._s["since"] = self._clock()
        self._s["state"], self._s["reason"] = state, reason

    def started(self, poll_s: int) -> None:
        with self._lock:
            self._s["poll_s"] = poll_s
            self._set("starting", None)

    def refused(self, reason: str) -> None:
        with self._lock:
            self._s["last_poll_at"] = self._clock()
            self._set("stopped", reason)

    def polled(self, rep: Dict[str, Any]) -> None:
        with self._lock:
            now = self._clock()
            self._s["last_poll_at"] = now
            if rep.get("status") == "ok":
                self._s["last_ok_at"], self._s["failures"] = now, 0
                self._set("running", None)
                return
            self._s["failures"] += 1
            reason = "wrong_mailbox" if rep.get("status") == "refused_wrong_mailbox" else "google_error"
            if self._s["failures"] >= FAILING_AFTER or reason == "wrong_mailbox":
                self._set("failing", reason)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            s = dict(self._s)
        poll_s = s.pop("poll_s") or DEFAULT_POLL_S
        if s["state"] in ("running", "starting"):
            last = s["last_poll_at"] or s["since"]
            if last is not None and self._clock() - last > STALE_POLLS * poll_s + 60:
                s["state"], s["reason"] = "failing", "no_recent_check"
        code = s.pop("reason")
        s["reason_code"], s["reason"] = code, _REASONS.get(code) if code else None
        for k in ("since", "last_ok_at", "last_poll_at"):
            if s[k] is not None:
                s[k] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(s[k]))
        return s


HEALTH = GmailHealth()


def status() -> Dict[str, Any]:
    """The poller's health for the Front Desk screen (no content, no secrets)."""
    return HEALTH.snapshot()


def _urllib_http(method: str, url: str, headers: Dict[str, str],
                 body: Optional[bytes]) -> Tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


@dataclass(frozen=True)
class GmailConfig:
    address: str
    client_id: str
    client_secret: str
    refresh_token: str
    since: str                      # YYYY-MM-DD
    poll_s: int = DEFAULT_POLL_S

    @staticmethod
    def from_env(env=os.environ) -> Optional["GmailConfig"]:
        """None when ingestion is off. Raises GmailRefused when it is on but
        incomplete or malformed (so a half-configured inbox never runs)."""
        if env.get("CNSTRUCT_FRONTDESK_GMAIL_ENABLED", "").strip().lower() not in {"1", "true", "yes", "on"}:
            return None
        get = lambda k: env.get(f"CNSTRUCT_FRONTDESK_GMAIL_{k}", "").strip()  # noqa: E731
        missing = [k for k in ("ADDRESS", "CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN", "SINCE")
                   if not get(k)]
        if missing:
            raise GmailRefused(f"Gmail ingestion enabled but not configured: {', '.join(missing)}")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", get("SINCE")):
            raise GmailRefused("CNSTRUCT_FRONTDESK_GMAIL_SINCE must be YYYY-MM-DD")
        if "@" not in get("ADDRESS"):
            raise GmailRefused("CNSTRUCT_FRONTDESK_GMAIL_ADDRESS is not an email address")
        try:
            poll = max(MIN_POLL_S, int(get("POLL_SECONDS") or DEFAULT_POLL_S))
        except ValueError:
            raise GmailRefused("CNSTRUCT_FRONTDESK_GMAIL_POLL_SECONDS must be a whole number") from None
        return GmailConfig(get("ADDRESS").lower(), get("CLIENT_ID"), get("CLIENT_SECRET"),
                           get("REFRESH_TOKEN"), get("SINCE"), poll)


class GmailReadOnly:
    """The only Gmail calls Front Desk makes. GET-only by construction."""

    def __init__(self, cfg: GmailConfig, http: Http = _urllib_http):
        self.cfg = cfg
        self._http = http
        self._token: Optional[str] = None

    def _refresh(self) -> str:
        body = urllib.parse.urlencode({
            "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret,
            "refresh_token": self.cfg.refresh_token, "grant_type": "refresh_token"}).encode()
        status, raw = self._http("POST", TOKEN_URL,
                                 {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if status in (400, 401):
            # invalid_grant / revoked / expired consent: only a reconnect fixes it
            raise GmailRefused(f"token refresh failed ({status})", "sign_in_refused")
        if status != 200:
            # Google or network trouble: retried on the next poll
            raise FrontDeskError(f"Gmail token refresh failed ({status})")
        tok = json.loads(raw)
        scopes = set(str(tok.get("scope", "")).split())
        if scopes != {READONLY_SCOPE}:
            # Wider access than read-only (or none): refuse outright.
            raise GmailRefused("token scope is not exactly gmail.readonly", "wrong_scope")
        self._token = str(tok["access_token"])
        return self._token

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in (0, 1):
            token = self._token or self._refresh()
            status, raw = self._http("GET", url, {"Authorization": f"Bearer {token}"}, None)
            if status == 401 and attempt == 0:
                self._token = None
                continue
            if status != 200:
                raise FrontDeskError(f"Gmail read failed ({status})")
            return json.loads(raw)
        raise FrontDeskError("Gmail read failed (auth)")

    def mailbox(self) -> str:
        return str(self._get("profile").get("emailAddress", "")).lower()

    def list_ids(self) -> List[str]:
        y, m, d = self.cfg.since.split("-")
        q = f"in:inbox after:{y}/{m}/{d}"
        ids: List[str] = []
        page: Optional[str] = None
        while len(ids) < MAX_LISTED:
            params: Dict[str, Any] = {"q": q, "maxResults": LIST_PAGE}
            if page:
                params["pageToken"] = page
            res = self._get("messages", params)
            ids += [str(m["id"]) for m in res.get("messages", [])]
            page = res.get("nextPageToken")
            if not page:
                break
        return ids[:MAX_LISTED]                  # newest first, as Gmail lists them

    def raw(self, msg_id: str) -> Tuple[bytes, Optional[str]]:
        """(original .eml bytes, Gmail thread id)."""
        if not re.fullmatch(r"[0-9A-Za-z]+", msg_id):
            raise FrontDeskError("unexpected Gmail message id")
        res = self._get(f"messages/{msg_id}", {"format": "raw"})
        tid = str(res.get("threadId") or "") or None
        if tid and not re.fullmatch(r"[0-9A-Za-z]+", tid):
            tid = None
        return base64.urlsafe_b64decode(str(res["raw"]) + "=" * (-len(str(res["raw"])) % 4)), tid


def _message_id(raw: bytes) -> Optional[str]:
    try:
        h = BytesHeaderParser(policy=policy.default).parsebytes(raw)
        v = h.get("Message-ID")
        return (str(v).strip() or None) if v else None
    except Exception:
        return None


# Google's own account mail to the inbox (security alerts, 2-Step
# Verification, "Welcome to Google"). Matched on sender AND on the DKIM result
# Gmail recorded at delivery, never on wording, so a contractor's RFQ cannot be
# dropped because of what it says, and a forged From without Google's
# signature is still ingested (and reviewed) like any other email.
GOOGLE_NOTICE_SENDERS = frozenset({"no-reply@accounts.google.com", "no-reply@google.com"})
# Bid-portal vendor alerts (new bid, registration confirmation) arrive in the
# same inbox because the mailbox is registered as a vendor. They are public
# bid notices for Bid Search, never a customer's RFQ or order, so they get no
# draft. Same proof as above: the exact sender AND that sender's own signature.
BID_PORTAL_SENDERS = frozenset({"customercare@planetbids.com"})
_DKIM_PASS = re.compile(r"\bdkim=pass\b[^;]*?\bheader\.(?:i=@|d=)([a-z0-9.-]+)", re.I)


def _signed_by_sender(raw: bytes, senders: frozenset) -> bool:
    """True only for mail one of `senders` sent and signed with its own domain."""
    try:
        h = BytesHeaderParser(policy=policy.default).parsebytes(raw)
        addr = parseaddr(str(h.get("From") or ""))[1].strip().lower()
        if addr not in senders:
            return False
        results = h.get_all("Authentication-Results") or []
        top = str(results[0]) if results else ""         # Gmail adds its own on top
    except Exception:
        return False
    if not top.strip().lower().startswith("mx.google.com"):
        return False
    domain = addr.split("@", 1)[1]
    return any(m.group(1).lower() == domain for m in _DKIM_PASS.finditer(top))


def google_account_notice(raw: bytes) -> bool:
    """True only for mail Google itself sent and signed (see above)."""
    return _signed_by_sender(raw, GOOGLE_NOTICE_SENDERS)


def bid_portal_alert(raw: bytes) -> bool:
    """True only for a vendor alert the bid portal itself sent and signed."""
    return _signed_by_sender(raw, BID_PORTAL_SENDERS)


def poll_once(store: FrontDeskStore, client: GmailReadOnly, auto_read: bool = False) -> Dict[str, Any]:
    """One pass over the inbox. Counts-only report; never raises for one bad message."""
    rep: Dict[str, Any] = {"status": "ok", "listed": 0, "new_drafts": 0, "added_to_existing": 0,
                           "duplicates": 0, "skipped": 0, "failed": 0}
    box = client.cfg.address
    if client.mailbox() != box:
        rep["status"] = "refused_wrong_mailbox"
        return rep
    ids = client.list_ids()
    rep["listed"] = len(ids)
    fetched = 0
    for mid in reversed(ids):                    # oldest first
        if store.inbound_seen(box, mid):
            rep["duplicates"] += 1
            continue
        if fetched >= MAX_PER_POLL:
            rep["waiting"] = rep.get("waiting", 0) + 1   # next poll
            continue
        fetched += 1
        try:
            raw, thread_id = client.raw(mid)
        except Exception:
            rep["failed"] += 1                   # retried next poll
            continue
        sha = hashlib.sha256(raw).hexdigest()
        rfc_id = _message_id(raw)
        if store.inbound_seen(box, mid, rfc_message_id=rfc_id, raw_sha256=sha):
            # same email under another Gmail id: record the id so it is not refetched
            try:
                store.record_inbound_skip(box, mid, None, sha, len(raw), "duplicate", None)
            except Conflict:
                pass
            rep["duplicates"] += 1
            continue
        notice = ("google_account_notice" if google_account_notice(raw)
                  else "bid_portal_alert" if bid_portal_alert(raw) else None)
        if notice:
            # Not an RFQ/order: no draft, no source, no stored content; the
            # ledger row only stops it being fetched again.
            try:
                store.record_inbound_skip(box, mid, None, sha, len(raw), notice, rfc_id)
            except Conflict:
                pass
            rep["skipped"] += 1
            continue
        inbound = {"mailbox": box, "provider_id": mid, "thread_id": thread_id}
        try:
            existing = store.order_for_thread(box, thread_id)
            if existing:
                # A reply in the same Gmail thread belongs to that RFQ/order: it
                # is added to its Source & Communication History, verbatim. The
                # draft's fields do not change; the reviewer decides.
                store.add_source_eml(INGEST_ACTOR, existing, raw, inbound=inbound)
                rep["added_to_existing"] += 1
            else:
                made = store.intake_email(INGEST_ACTOR, raw, inbound=inbound)
                rep["new_drafts"] += 1
                if auto_read:
                    # Queue an AI read of the new draft's PDFs. Only a NEW
                    # draft gets here: a duplicate message, a thread reply and
                    # a skipped notice never queue one. The poller itself makes
                    # no model call; the reader thread does, within the budget.
                    try:
                        store.enqueue_read(INGEST_ACTOR, made["order_id"], "auto")
                        rep["reads_queued"] = rep.get("reads_queued", 0) + 1
                    except FrontDeskError:
                        pass                           # no PDF attachment: nothing to read
        except Conflict:
            rep["duplicates"] += 1
        except FrontDeskError:
            keep = raw if len(raw) <= MAX_EML_BYTES else None
            try:
                store.record_inbound_skip(box, mid, keep, sha, len(raw), "not_an_order_email", rfc_id)
            except Conflict:
                pass
            rep["skipped"] += 1
        except Exception:
            rep["failed"] += 1
    return rep


def _log(rep: Dict[str, Any]) -> None:
    level = logging.INFO if rep.get("status") == "ok" and not rep.get("failed") else logging.ERROR
    log.log(level, "frontdesk gmail poll %s", json.dumps(rep, sort_keys=True))


def start(store: FrontDeskStore, *, env=os.environ, http: Http = _urllib_http,
          stop: Optional[threading.Event] = None, auto_read: bool = False) -> Optional[threading.Thread]:
    """Start the poller when configured; None when off or refused."""
    HEALTH.reset()
    try:
        cfg = GmailConfig.from_env(env)
    except GmailRefused as exc:
        log.error("frontdesk gmail ingestion refused: %s", exc)
        HEALTH.refused("not_configured")
        return None
    if cfg is None:
        return None
    client = GmailReadOnly(cfg, http)
    stop = stop or threading.Event()
    HEALTH.started(cfg.poll_s)

    def loop() -> None:
        wait = FIRST_WAIT_S
        while not stop.wait(wait):
            try:
                rep = poll_once(store, client, auto_read)
                _log(rep)
                HEALTH.polled(rep)
            except GmailRefused as exc:
                log.error("frontdesk gmail ingestion stopped: %s", exc.args[0] if exc.args else exc)
                HEALTH.refused(exc.args[1] if len(exc.args) > 1 else "sign_in_refused")
                return                           # refused sign-in / wrong scope: stop for good
            except Exception as exc:             # never log content
                _log({"status": "failed", "error": type(exc).__name__})
                HEALTH.polled({"status": "failed"})
            wait = float(cfg.poll_s)

    t = threading.Thread(target=loop, name="frontdesk-gmail", daemon=True)
    t.start()
    log.info("frontdesk gmail ingestion: read-only, one inbox, every %ss", cfg.poll_s)
    return t
