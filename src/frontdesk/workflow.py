"""Draft store, approval state machine, audit log and authorization.

State machine (no other transitions exist):

    received -> extracted -> needs_review -> approved -> ready_for_entry
                                  ^              |
                                  +---- edit ----+   (an edit revokes approval)
    any non-terminal state -> rejected

* Approval is an explicit human action by a Front Desk approver. It is refused
  while validation has ``error`` issues, and while ``review`` issues exist
  unless the approver acknowledges exactly those issue codes.
* ``ready_for_entry`` additionally needs a clean Pinnacle dry-run mapping.
  Nothing in this package submits an order anywhere.
* Every mutation appends to an append-only audit table, in the same SQLite
  transaction as the change. Edits record field-level before/after values.
* Optimistic concurrency: mutations carry ``expected_version``.
* Logs carry order ids and action names only, never customer data.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from . import pinnacle_mock
from .parsers import FormOrderAdapter, TextOrderExtractor, now_iso
from .schema import (FieldProvenance, OrderDraft, OrderSource, OrderStatus, SourceAttachment,
                     SourceKind)
from .validation import Issue, duplicate_order_issues, has_errors, validate_order

log = logging.getLogger("cnstruct.frontdesk")

SOURCE_CHANNELS = ("email", "phone", "text", "document", "other")
CONTENT_KINDS = ("verbatim", "summary")
_FIRST_CHANNEL = {"email": "email", "message": "text", "phone_transcript": "phone",
                  "cnstruct_form": "form"}
ROLE_EDITOR = "editor"
ROLE_APPROVER = "approver"
MAX_RAW_TEXT = 200_000
LOCK_TIMEOUT_S = 5.0
PRO_PENDING_STALE_S = 10 * 60   # a Send-to-PRO claim older than this is a crashed attempt

_OPEN = (OrderStatus.EXTRACTED, OrderStatus.NEEDS_REVIEW)
_ACTIVE_FOR_DUP = ("extracted", "needs_review", "approved", "ready_for_entry")


class FrontDeskError(Exception):
    status_code = 400


class NotFound(FrontDeskError):
    status_code = 404


class Forbidden(FrontDeskError):
    status_code = 403


class Conflict(FrontDeskError):
    status_code = 409


@dataclass(frozen=True)
class Actor:
    """An authenticated human (or service) with server-assigned roles."""
    user_id: str
    roles: frozenset = field(default_factory=frozenset)
    is_human: bool = True

    def require(self, role: str, action: str) -> None:
        if role not in self.roles:
            raise Forbidden(f"{action} requires the Front Desk {role} role.")
        if role == ROLE_APPROVER and not self.is_human:
            raise Forbidden("Approval must be performed by a signed-in person.")


def _diff(before: Any, after: Any, path: str = "") -> List[Dict[str, Any]]:
    if isinstance(before, dict) and isinstance(after, dict):
        out: List[Dict[str, Any]] = []
        for k in sorted(set(before) | set(after)):
            out += _diff(before.get(k), after.get(k), f"{path}.{k}" if path else k)
        return out
    if isinstance(before, list) and isinstance(after, list):
        out = []
        for i in range(max(len(before), len(after))):
            b = before[i] if i < len(before) else None
            a = after[i] if i < len(after) else None
            out += _diff(b, a, f"{path}[{i}]")
        return out
    return [] if before == after else [{"field": path, "before": before, "after": after}]


def _secure_file(path: Path) -> None:
    """Create the DB owner-only (0600) and tighten an existing one: it holds
    customer contact details and original order text. SQLite gives its
    journal files the same mode as the database."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)


def apply_readings(draft: OrderDraft) -> List[str]:
    """Offer page readings as suggestions for EMPTY order fields only. Each
    is recorded with method "ai" and the page it came from, so validation
    flags it until a person confirms or edits it. A value a person typed, or
    one read from the email itself, is never replaced. Returns the field
    paths that received a suggestion."""
    applied: List[str] = []
    prov = draft.provenance

    def src(r: Dict[str, Any], ev: Optional[str]) -> str:
        return f'{r.get("attachment")} p{r.get("page")}: "{ev}"' if ev else f'{r.get("attachment")} p{r.get("page")}'

    for r in draft.attachment_readings:
        if draft.customer.name is None:
            p = next((p for p in r.get("parties") or [] if p.get("role") in ("customer", "contractor")
                      and p.get("name")), None)
            if p:
                draft.customer.name = p["name"]
                prov["customer.name"] = FieldProvenance("ai", src(r, p.get("evidence") or p["name"]), 0.5)
                applied.append("customer.name")
        proj = r.get("project") or {}
        for key, path in (("name", "job_name"), ("number", "job_number"), ("site", "site_address")):
            if proj.get(key) and getattr(draft.project, path) is None:
                setattr(draft.project, path, proj[key])
                prov[f"project.{path}"] = FieldProvenance("ai", src(r, proj.get("evidence") or proj[key]), 0.5)
                applied.append(f"project.{path}")
        for a in r.get("assemblies") or []:
            if a.get("count") and a.get("name"):
                where = f'{r.get("attachment")} p{r.get("page")} (AI reading)'
                rec = {"count": str(a["count"]), "what": a["name"], "where": where,
                       "evidence": a.get("count_evidence") or a["name"]}
                if not any(c.get("where") == where and c.get("count") == rec["count"]
                           and c.get("what") == rec["what"] for c in draft.requested_counts):
                    draft.requested_counts.append(rec)
                    applied.append("requested_counts")
    return applied


class FrontDeskStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        _secure_file(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS fd_orders (
                    order_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    draft_json TEXT NOT NULL,
                    issues_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    approved_by TEXT,
                    approved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS fd_audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id TEXT NOT NULL,
                    at TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS fd_audit_order ON fd_audit(order_id, seq);
                CREATE TABLE IF NOT EXISTS fd_attachments (
                    order_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    filename TEXT,
                    content_type TEXT,
                    sha256 TEXT NOT NULL,
                    data BLOB NOT NULL,
                    PRIMARY KEY (order_id, idx)
                );
                -- the original files are evidence: written once at intake,
                -- never changed (deletion is left to the retention runbook)
                CREATE TRIGGER IF NOT EXISTS fd_attachments_no_update BEFORE UPDATE ON fd_attachments
                    BEGIN SELECT RAISE(ABORT, 'attachments are read-only'); END;
                -- inbound mailbox messages (e.g. the Gmail test inbox): the
                -- original .eml exactly as fetched, one row per message. The
                -- unique keys are what stops one email becoming two orders.
                CREATE TABLE IF NOT EXISTS fd_inbound (
                    mailbox TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    rfc_message_id TEXT,
                    raw_sha256 TEXT NOT NULL,
                    raw BLOB,
                    raw_bytes INTEGER NOT NULL,
                    thread_id TEXT,
                    order_id TEXT,
                    outcome TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    PRIMARY KEY (mailbox, provider_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS fd_inbound_msgid ON fd_inbound(mailbox, rfc_message_id);
                CREATE INDEX IF NOT EXISTS fd_inbound_sha ON fd_inbound(mailbox, raw_sha256);
                CREATE TRIGGER IF NOT EXISTS fd_inbound_no_update BEFORE UPDATE ON fd_inbound
                    BEGIN SELECT RAISE(ABORT, 'inbound messages are read-only'); END;
                CREATE TRIGGER IF NOT EXISTS fd_audit_no_update BEFORE UPDATE ON fd_audit
                    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS fd_audit_no_delete BEFORE DELETE ON fd_audit
                    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
                -- Source & Communication History: every further customer
                -- communication on this order (call transcripts, texts, more
                -- emails, RFQ documents/drawings), exactly as supplied.
                -- Append-only: never edited or deleted here.
                CREATE TABLE IF NOT EXISTS fd_sources (
                    source_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    added_by TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    content_kind TEXT NOT NULL,
                    summary_by TEXT,
                    occurred_at TEXT,
                    participants TEXT,
                    subject TEXT,
                    body TEXT NOT NULL,
                    body_sha256 TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS fd_sources_order ON fd_sources(order_id, added_at);
                CREATE TRIGGER IF NOT EXISTS fd_sources_no_update BEFORE UPDATE ON fd_sources
                    BEGIN SELECT RAISE(ABORT, 'sources are read-only'); END;
                CREATE TRIGGER IF NOT EXISTS fd_sources_no_delete BEFORE DELETE ON fd_sources
                    BEGIN SELECT RAISE(ABORT, 'sources are read-only'); END;
            """)
            # Send to PRO Takeoff: the permanent link between an order (RFQ),
            # one of its original attachments and the PRO job made from it.
            # A row starts "pending" (claimed before the upload, so a double
            # click cannot make two jobs) and ends "linked" (the PRO job's
            # input matched the attachment's SHA-256) or "failed". Finished
            # rows are never changed or deleted; failed ones stay as history.
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS fd_pro_links (
                    link_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    attachment_idx INTEGER NOT NULL,
                    attachment_sha256 TEXT NOT NULL,
                    filename TEXT,
                    status TEXT NOT NULL CHECK (status IN ('pending','linked','failed')),
                    pro_job_id TEXT,
                    pro_input_sha256 TEXT,
                    requested_by TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    finished_at TEXT,
                    failure TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS fd_pro_links_active
                    ON fd_pro_links(order_id, attachment_idx) WHERE status IN ('pending','linked');
                CREATE UNIQUE INDEX IF NOT EXISTS fd_pro_links_job
                    ON fd_pro_links(pro_job_id) WHERE pro_job_id IS NOT NULL;
                CREATE TRIGGER IF NOT EXISTS fd_pro_links_final BEFORE UPDATE ON fd_pro_links
                    WHEN OLD.status <> 'pending' OR NEW.link_id <> OLD.link_id
                      OR NEW.order_id <> OLD.order_id OR NEW.attachment_idx <> OLD.attachment_idx
                      OR NEW.attachment_sha256 <> OLD.attachment_sha256
                      OR NEW.requested_by <> OLD.requested_by OR NEW.requested_at <> OLD.requested_at
                    BEGIN SELECT RAISE(ABORT, 'PRO links are permanent'); END;
                CREATE TRIGGER IF NOT EXISTS fd_pro_links_no_delete BEFORE DELETE ON fd_pro_links
                    BEGIN SELECT RAISE(ABORT, 'PRO links are permanent'); END;
            """)
            # attachments of added sources: additive, NULL = the order's first source
            if "source_id" not in {r[1] for r in conn.execute("PRAGMA table_info(fd_attachments)")}:
                conn.execute("ALTER TABLE fd_attachments ADD COLUMN source_id TEXT")
        finally:
            conn.close()

    @contextmanager
    def _conn(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """One transaction. Writes take SQLite's write lock up front
        (BEGIN IMMEDIATE), so the version check, re-validation and update of a
        mutation are atomic across threads AND processes (several API workers
        share one file). A writer that cannot get the lock in time is refused
        with 409 instead of acting on a stale read."""
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=LOCK_TIMEOUT_S, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                try:
                    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                except sqlite3.OperationalError:
                    raise Conflict("Order store is busy; retry.") from None
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            finally:
                conn.close()

    @staticmethod
    def _update(c: sqlite3.Connection, sql: str, params: tuple, order_id: str, version: int) -> None:
        """Version-guarded UPDATE: ``sql`` must end with ``WHERE order_id=? AND version=?``."""
        cur = c.execute(sql, (*params, order_id, version))
        if cur.rowcount != 1:
            raise Conflict("Order changed since it was loaded; reload and retry.")

    # ── reads ────────────────────────────────────────────────────────────────
    def _row(self, c: sqlite3.Connection, order_id: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM fd_orders WHERE order_id=?", (order_id,)).fetchone()
        if row is None:
            raise NotFound("Order not found")
        return row

    @staticmethod
    def _out(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "order_id": row["order_id"], "status": row["status"], "version": row["version"],
            "draft": json.loads(row["draft_json"]), "issues": json.loads(row["issues_json"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "created_by": row["created_by"], "approved_by": row["approved_by"],
            "approved_at": row["approved_at"],
        }

    def get(self, order_id: str) -> Dict[str, Any]:
        with self._conn() as c:
            return self._out(self._row(c, order_id))

    def list(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._conn() as c:
            q = "SELECT order_id,status,version,draft_json,issues_json,updated_at FROM fd_orders"
            rows = (c.execute(q + " WHERE status=? ORDER BY updated_at DESC", (status,))
                    if status else c.execute(q + " ORDER BY updated_at DESC")).fetchall()
        out = []
        for r in rows:
            d = json.loads(r["draft_json"])
            issues = json.loads(r["issues_json"])
            out.append({"order_id": r["order_id"], "status": r["status"], "version": r["version"],
                        "customer": (d.get("customer") or {}).get("name"),
                        "job": (d.get("project") or {}).get("job_name"),
                        "items": len(d.get("items") or []),
                        "errors": sum(i["severity"] == "error" for i in issues),
                        "reviews": sum(i["severity"] == "review" for i in issues),
                        "updated_at": r["updated_at"]})
        return out

    def audit(self, order_id: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            self._row(c, order_id)
            rows = c.execute("SELECT * FROM fd_audit WHERE order_id=? ORDER BY seq", (order_id,)).fetchall()
        return [{"seq": r["seq"], "at": r["at"], "actor": r["actor"], "action": r["action"],
                 "from_status": r["from_status"], "to_status": r["to_status"],
                 "details": json.loads(r["details_json"])} for r in rows]

    # ── helpers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _audit(c, order_id, actor: Actor, action, frm, to, details) -> None:
        c.execute("INSERT INTO fd_audit(order_id,at,actor,action,from_status,to_status,details_json)"
                  " VALUES (?,?,?,?,?,?,?)",
                  (order_id, now_iso(), actor.user_id, action, frm, to, json.dumps(details, default=str)))
        log.info("frontdesk action=%s order=%s %s->%s", action, order_id, frm, to)

    def _validate(self, c, order_id: str, draft: OrderDraft, today: Optional[date]) -> List[Issue]:
        others = []
        for r in c.execute("SELECT order_id, draft_json FROM fd_orders WHERE order_id<>? AND status IN "
                           f"({','.join('?' * len(_ACTIVE_FOR_DUP))})", (order_id, *_ACTIVE_FOR_DUP)):
            try:
                others.append((r["order_id"], OrderDraft.from_dict(json.loads(r["draft_json"]))))
            except ValueError:
                continue
        return validate_order(draft, today) + duplicate_order_issues(draft, others)

    @staticmethod
    def _check_version(row, expected_version: int) -> None:
        if expected_version != row["version"]:
            raise Conflict("Order changed since it was loaded; reload and retry.")

    # ── intake (received -> extracted -> needs_review) ───────────────────────
    def intake(self, actor: Actor, kind: str, *, text: Optional[str] = None,
               form: Optional[Dict[str, Any]] = None, source_ref: Optional[str] = None,
               today: Optional[date] = None) -> Dict[str, Any]:
        actor.require(ROLE_EDITOR, "Intake")
        try:
            sk = SourceKind(kind)
        except ValueError:
            raise FrontDeskError("Unknown source kind.") from None
        if sk == SourceKind.CNSTRUCT_FORM:
            if not isinstance(form, dict) or text:
                raise FrontDeskError("A CNStruct form intake needs a form object only.")
            raw = json.dumps(form, sort_keys=True)
        else:
            if not isinstance(text, str) or not text.strip() or form is not None:
                raise FrontDeskError("A text intake needs non-empty text only.")
            raw = text
        if len(raw) > MAX_RAW_TEXT:
            raise FrontDeskError("Order source is too large.")
        order_id = "fd_" + uuid.uuid4().hex[:16]
        source = OrderSource(kind=sk, source_ref=source_ref, received_at=now_iso(), raw_text=raw)
        empty = OrderDraft(source=source).to_dict()
        with self._conn(write=True) as c:
            ts = now_iso()
            c.execute("INSERT INTO fd_orders(order_id,status,version,draft_json,issues_json,created_at,"
                      "updated_at,created_by) VALUES (?,?,?,?,?,?,?,?)",
                      (order_id, OrderStatus.RECEIVED.value, 1, json.dumps(empty), "[]", ts, ts, actor.user_id))
            self._audit(c, order_id, actor, "received", None, "received",
                        {"source_kind": sk.value, "source_ref": source_ref})
            try:
                draft = (FormOrderAdapter().extract(source, form) if sk == SourceKind.CNSTRUCT_FORM  # type: ignore[arg-type]
                         else TextOrderExtractor().extract(source))
            except ValueError as exc:
                raise FrontDeskError(f"Malformed order: {exc}") from None
            self._audit(c, order_id, actor, "extracted", "received", "extracted",
                        {"extractor": "form" if form is not None else "text",
                         "items": len(draft.items)})
            issues = self._validate(c, order_id, draft, today)
            c.execute("UPDATE fd_orders SET status=?, version=version+1, draft_json=?, issues_json=?, "
                      "updated_at=? WHERE order_id=? AND version=?",
                      (OrderStatus.NEEDS_REVIEW.value, json.dumps(draft.to_dict()),
                       json.dumps([i.to_dict() for i in issues]), now_iso(), order_id, 1))
            self._audit(c, order_id, actor, "validated", "extracted", "needs_review",
                        {"issue_codes": sorted({i.code for i in issues})})
            return self._out(self._row(c, order_id))

    # ── inbound mailbox ledger (duplicate guard + original .eml) ─────────────
    def inbound_seen(self, mailbox: str, provider_id: str, *,
                     rfc_message_id: Optional[str] = None,
                     raw_sha256: Optional[str] = None) -> bool:
        """True if this mailbox message was already taken in (same provider
        id, same Message-ID, or byte-identical content)."""
        with self._conn() as c:
            r = c.execute("SELECT 1 FROM fd_inbound WHERE mailbox=? AND (provider_id=? "
                          "OR (rfc_message_id IS NOT NULL AND rfc_message_id=?) OR raw_sha256=?) LIMIT 1",
                          (mailbox, provider_id, rfc_message_id, raw_sha256)).fetchone()
        return r is not None

    def record_inbound_skip(self, mailbox: str, provider_id: str, raw: Optional[bytes],
                            raw_sha256: str, raw_bytes: int, reason: str,
                            rfc_message_id: Optional[str] = None) -> None:
        """A message that could not become a draft (not an email, too large):
        kept on record so it is not retried forever and can be looked at."""
        with self._conn(write=True) as c:
            try:
                c.execute("INSERT INTO fd_inbound(mailbox,provider_id,rfc_message_id,raw_sha256,raw,"
                          "raw_bytes,order_id,outcome,received_at) VALUES (?,?,?,?,?,?,?,?,?)",
                          (mailbox, provider_id, rfc_message_id, raw_sha256, raw, raw_bytes, None,
                           f"skipped:{reason}", now_iso()))
            except sqlite3.IntegrityError:
                raise Conflict("Duplicate inbound message.") from None

    def intake_email(self, actor: Actor, raw_eml: bytes, *,
                     today: Optional[date] = None,
                     inbound: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """A raw .eml upload: body + attachments. The original files are kept
        (owner-only DB) for the reviewer; the text extractor reads the body
        and any attachment whose text could be read. Nothing is sent.

        ``inbound`` ({"mailbox", "provider_id"}) marks a message fetched from
        a mailbox: the whole original .eml is stored in ``fd_inbound`` in the
        SAME transaction as the draft, and a message already taken in (same
        provider id, Message-ID or bytes) is refused with Conflict and no
        draft is created."""
        from .email_intake import EmailIntakeError, parse_eml
        actor.require(ROLE_EDITOR, "Intake")
        try:
            em = parse_eml(raw_eml)
        except EmailIntakeError as exc:
            raise FrontDeskError(str(exc)) from None
        text = em.extraction_text()
        if len(text) > MAX_RAW_TEXT:
            raise FrontDeskError("Order source is too large.")
        order_id = "fd_" + uuid.uuid4().hex[:16]
        atts = [SourceAttachment(index=a.index, filename=a.filename, content_type=a.content_type,
                                 size_bytes=len(a.data), sha256=a.sha256,
                                 read_status=a.read_status, read_note=a.read_note,
                                 text_chars=len(a.text) if a.text else 0,
                                 text_excerpt=(a.text.strip()[:1500] if a.text and a.text.strip() else None))
                for a in em.attachments]
        from .email_intake import header_date_iso
        source = OrderSource(kind=SourceKind.EMAIL, source_ref=em.message_id,
                             received_at=now_iso(), raw_text=text, subject=em.subject,
                             attachments=atts, sent_at=header_date_iso(em.date))
        empty = OrderDraft(source=source).to_dict()
        with self._conn(write=True) as c:
            ts = now_iso()
            c.execute("INSERT INTO fd_orders(order_id,status,version,draft_json,issues_json,created_at,"
                      "updated_at,created_by) VALUES (?,?,?,?,?,?,?,?)",
                      (order_id, OrderStatus.RECEIVED.value, 1, json.dumps(empty), "[]", ts, ts, actor.user_id))
            for a in em.attachments:
                c.execute("INSERT INTO fd_attachments(order_id,idx,filename,content_type,sha256,data) "
                          "VALUES (?,?,?,?,?,?)",
                          (order_id, a.index, a.filename, a.content_type, a.sha256, a.data))
            if inbound is not None:
                self._ledger(c, inbound, raw_eml, em.message_id, order_id, "draft", ts)
            self._audit(c, order_id, actor, "received", None, "received",
                        {"source_kind": "email", "source_ref": em.message_id,
                         "via": "mailbox" if inbound is not None else "upload",
                         "attachments": [{"filename": a.filename, "read_status": a.read_status}
                                         for a in em.attachments]})
            draft = TextOrderExtractor().extract(source)
            self._audit(c, order_id, actor, "extracted", "received", "extracted",
                        {"extractor": "email", "items": len(draft.items)})
            issues = self._validate(c, order_id, draft, today)
            c.execute("UPDATE fd_orders SET status=?, version=version+1, draft_json=?, issues_json=?, "
                      "updated_at=? WHERE order_id=? AND version=?",
                      (OrderStatus.NEEDS_REVIEW.value, json.dumps(draft.to_dict()),
                       json.dumps([i.to_dict() for i in issues]), now_iso(), order_id, 1))
            self._audit(c, order_id, actor, "validated", "extracted", "needs_review",
                        {"issue_codes": sorted({i.code for i in issues})})
            return self._out(self._row(c, order_id))

    def attachment(self, order_id: str, index: int) -> Dict[str, Any]:
        """The original attachment bytes, for the reviewer to open."""
        with self._conn() as c:
            self._row(c, order_id)           # NotFound for an unknown order
            r = c.execute("SELECT filename, content_type, data FROM fd_attachments "
                          "WHERE order_id=? AND idx=?", (order_id, int(index))).fetchone()
        if r is None:
            raise NotFound("No such attachment.")
        return {"filename": r["filename"], "content_type": r["content_type"], "data": r["data"]}

    # ── Source & Communication History ───────────────────────────────────────
    def add_source(self, actor: Actor, order_id: str, *, channel: str, content_kind: str,
                   body: str = "", summary_by: Optional[str] = None,
                   occurred_at: Optional[str] = None, participants: Optional[str] = None,
                   subject: Optional[str] = None,
                   files: Sequence[Tuple[Optional[str], str, bytes]] = (),
                   inbound: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Attach one more customer communication to an order, exactly as given.

        ``inbound`` ({"mailbox", "provider_id", "thread_id", "raw", "rfc_message_id"})
        marks a mailbox message: its ledger row (duplicate guard + original
        .eml) is written in the SAME transaction as the source.

        Nothing is extracted or changed in the draft: the reviewer reads the
        new source and edits fields (with a reason) if the order changed.
        ``content_kind`` must be stated: ``verbatim`` (the customer's own
        words) or ``summary`` (someone's account of them, ``summary_by``
        names who or what wrote it). Nothing is ever generated here."""
        actor.require(ROLE_EDITOR, "Adding a source")
        if channel not in SOURCE_CHANNELS:
            raise FrontDeskError("channel must be one of " + ", ".join(SOURCE_CHANNELS))
        if content_kind not in CONTENT_KINDS:
            raise FrontDeskError("Say whether this is the verbatim text or a summary.")
        summary_by = (summary_by or "").strip() or None
        if content_kind == "summary" and not summary_by:
            raise FrontDeskError("A summary needs who or what wrote it (e.g. 'Dane's call notes').")
        if content_kind == "verbatim" and summary_by:
            raise FrontDeskError("Verbatim text has no summary author.")
        body = body if isinstance(body, str) else ""
        if not body.strip() and not files:
            raise FrontDeskError("Paste the text or attach the file.")
        if len(body) > MAX_RAW_TEXT:
            raise FrontDeskError("Source text is too large.")
        for name, v, limit in (("occurred_at", occurred_at, 100), ("participants", participants, 500),
                               ("subject", subject, 300), ("summary_by", summary_by, 200)):
            if v is not None and len(v) > limit:
                raise FrontDeskError(f"{name} is too long.")
        from .email_intake import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS
        if len(files) > MAX_ATTACHMENTS or any(len(d) > MAX_ATTACHMENT_BYTES for _, _, d in files):
            raise FrontDeskError("Too many or too large files.")
        source_id = "src_" + uuid.uuid4().hex[:16]
        with self._conn(write=True) as c:
            self._row(c, order_id)                                  # NotFound
            ts = now_iso()
            c.execute("INSERT INTO fd_sources(source_id,order_id,added_at,added_by,channel,content_kind,"
                      "summary_by,occurred_at,participants,subject,body,body_sha256) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (source_id, order_id, ts, actor.user_id, channel, content_kind, summary_by,
                       (occurred_at or "").strip() or None, (participants or "").strip() or None,
                       (subject or "").strip() or None, body,
                       hashlib.sha256(body.encode("utf-8")).hexdigest()))
            nxt = c.execute("SELECT COALESCE(MAX(idx), -1) + 1 FROM fd_attachments WHERE order_id=?",
                            (order_id,)).fetchone()[0]
            for i, (fname, ctype, data) in enumerate(files):
                c.execute("INSERT INTO fd_attachments(order_id,idx,filename,content_type,sha256,data,source_id) "
                          "VALUES (?,?,?,?,?,?,?)",
                          (order_id, nxt + i, fname, ctype or "application/octet-stream",
                           hashlib.sha256(data).hexdigest(), data, source_id))
            if inbound is not None:
                self._ledger(c, inbound, inbound["raw"], inbound.get("rfc_message_id"), order_id,
                             "source:" + source_id, ts)
            row = self._row(c, order_id)
            self._audit(c, order_id, actor, "source_added", row["status"], row["status"],
                        {"source_id": source_id, "channel": channel, "content_kind": content_kind,
                         "chars": len(body), "files": len(files)})
        return self.source(order_id, source_id)

    @staticmethod
    def _ledger(c, inbound: Dict[str, Any], raw: bytes, rfc_id: Optional[str], order_id: Optional[str],
                outcome: str, ts: str) -> None:
        try:
            c.execute("INSERT INTO fd_inbound(mailbox,provider_id,rfc_message_id,raw_sha256,raw,"
                      "raw_bytes,thread_id,order_id,outcome,received_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (inbound["mailbox"], inbound["provider_id"], rfc_id,
                       hashlib.sha256(raw).hexdigest(), raw, len(raw), inbound.get("thread_id"),
                       order_id, outcome, ts))
        except sqlite3.IntegrityError:
            raise Conflict("Duplicate inbound message.") from None

    def order_for_thread(self, mailbox: str, thread_id: Optional[str]) -> Optional[str]:
        """The order an earlier message of this mailbox thread created, if any."""
        if not thread_id:
            return None
        with self._conn() as c:
            r = c.execute("SELECT order_id FROM fd_inbound WHERE mailbox=? AND thread_id=? AND order_id "
                          "IS NOT NULL ORDER BY received_at, rowid LIMIT 1", (mailbox, thread_id)).fetchone()
        return r["order_id"] if r else None

    def add_source_eml(self, actor: Actor, order_id: str, raw_eml: bytes,
                       inbound: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """A further email (.eml) on this order: its text and attachments,
        verbatim, with sender/recipients and date as the email states them."""
        from email import policy as _policy
        from email.parser import BytesHeaderParser

        from .email_intake import EmailIntakeError, header_date_iso, parse_eml
        try:
            em = parse_eml(raw_eml)
        except EmailIntakeError as exc:
            raise FrontDeskError(str(exc)) from None
        h = BytesHeaderParser(policy=_policy.default).parsebytes(raw_eml)
        who = "; ".join(f"{k}: {h.get(k)}" for k in ("From", "To", "Cc") if h.get(k))
        return self.add_source(actor, order_id, channel="email", content_kind="verbatim",
                               body=em.extraction_text(), occurred_at=header_date_iso(em.date),
                               participants=who or None, subject=em.subject,
                               files=[(a.filename, a.content_type, a.data) for a in em.attachments],
                               inbound=None if inbound is None else
                               {**inbound, "raw": raw_eml, "rfc_message_id": em.message_id})

    @staticmethod
    def _att_meta(rows) -> List[Dict[str, Any]]:
        return [{"index": r["idx"], "filename": r["filename"], "content_type": r["content_type"],
                 "size_bytes": r["n"], "sha256": r["sha256"]} for r in rows]

    def sources(self, order_id: str) -> List[Dict[str, Any]]:
        """The order's first source, then every added one, oldest first."""
        with self._conn() as c:
            row = self._row(c, order_id)
            d = json.loads(row["draft_json"])
            src = d.get("source") or {}
            kind = src.get("kind")
            first_atts = c.execute("SELECT idx, filename, content_type, sha256, length(data) AS n "
                                   "FROM fd_attachments WHERE order_id=? AND source_id IS NULL ORDER BY idx",
                                   (order_id,)).fetchall()
            out: List[Dict[str, Any]] = [{
                "source_id": "first", "first": True,
                "channel": _FIRST_CHANNEL.get(str(kind), "other"),
                # an email / text / form is the customer's own text; a pasted
                # call transcript at intake did not say whether it is verbatim
                "content_kind": "verbatim" if kind in ("email", "message", "cnstruct_form") else "not_stated",
                # the email's own Date header when it parsed at intake; else none
                "summary_by": None, "occurred_at": src.get("sent_at"), "participants": None,
                "subject": src.get("subject"), "body": src.get("raw_text") or "",
                "added_at": src.get("received_at") or row["created_at"], "added_by": row["created_by"],
                "attachments": self._att_meta(first_atts)}]
            for r in c.execute("SELECT * FROM fd_sources WHERE order_id=? ORDER BY added_at, rowid",
                               (order_id,)).fetchall():
                atts = c.execute("SELECT idx, filename, content_type, sha256, length(data) AS n "
                                 "FROM fd_attachments WHERE order_id=? AND source_id=? ORDER BY idx",
                                 (order_id, r["source_id"])).fetchall()
                out.append({"source_id": r["source_id"], "first": False, "channel": r["channel"],
                            "content_kind": r["content_kind"], "summary_by": r["summary_by"],
                            "occurred_at": r["occurred_at"], "participants": r["participants"],
                            "subject": r["subject"], "body": r["body"], "added_at": r["added_at"],
                            "added_by": r["added_by"], "attachments": self._att_meta(atts)})
        return out

    def source(self, order_id: str, source_id: str) -> Dict[str, Any]:
        for s_ in self.sources(order_id):
            if s_["source_id"] == source_id:
                return s_
        raise NotFound("No such source.")

    # ── Send to PRO Takeoff (link table; the upload itself is pro_takeoff.py) ─
    @staticmethod
    def _link_out(r: sqlite3.Row) -> Dict[str, Any]:
        return {k: r[k] for k in ("link_id", "order_id", "attachment_idx", "attachment_sha256", "filename",
                                  "status", "pro_job_id", "pro_input_sha256", "requested_by",
                                  "requested_at", "finished_at", "failure")}

    def pro_links(self, order_id: str) -> List[Dict[str, Any]]:
        """Every Send-to-PRO attempt on this order, oldest first."""
        with self._conn() as c:
            self._row(c, order_id)
            rows = c.execute("SELECT * FROM fd_pro_links WHERE order_id=? ORDER BY requested_at, rowid",
                             (order_id,)).fetchall()
        return [self._link_out(r) for r in rows]

    def claim_pro_takeoff(self, actor: Actor, order_id: str, index: int, *,
                          stale_after_s: float = PRO_PENDING_STALE_S) -> Dict[str, Any]:
        """Reserve one attachment for a PRO upload, before the upload starts.

        Returns ``{"link": ..., "existing": True}`` when the attachment is
        already linked (a repeat click opens the same job), or a new pending
        link plus the original bytes (``"data"``). A second claim while one
        is pending is refused (409) unless the pending one is older than
        ``stale_after_s`` (a crashed attempt), which is closed as failed."""
        actor.require(ROLE_EDITOR, "Sending to PRO")
        if not actor.is_human:
            raise Forbidden("Sending to PRO must be started by a signed-in person.")
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            if row["status"] == OrderStatus.REJECTED.value:
                raise Conflict("A rejected order cannot be sent to PRO.")
            a = c.execute("SELECT filename, sha256, data FROM fd_attachments WHERE order_id=? AND idx=?",
                          (order_id, int(index))).fetchone()
            if a is None:
                raise NotFound("No such attachment.")
            data = bytes(a["data"])
            if hashlib.sha256(data).hexdigest() != a["sha256"]:
                # the stored original no longer matches its intake hash
                raise Conflict("The stored attachment does not match its recorded SHA-256; not sent.")
            if data[:4] != b"%PDF":
                raise FrontDeskError("Only PDF drawings can be sent to PRO Takeoff.")
            cur = c.execute("SELECT * FROM fd_pro_links WHERE order_id=? AND attachment_idx=? "
                            "AND status IN ('pending','linked')", (order_id, int(index))).fetchone()
            ts = now_iso()
            if cur is not None and cur["status"] == "linked":
                return {"link": self._link_out(cur), "existing": True}
            if cur is not None:
                from datetime import datetime
                age = (datetime.fromisoformat(ts) - datetime.fromisoformat(cur["requested_at"])).total_seconds()
                if age < stale_after_s:
                    raise Conflict("This drawing is already being sent to PRO; reload in a moment.")
                c.execute("UPDATE fd_pro_links SET status='failed', finished_at=?, failure=? WHERE link_id=?",
                          (ts, "abandoned: the earlier attempt did not finish", cur["link_id"]))
                self._audit(c, order_id, actor, "pro_takeoff_failed", row["status"], row["status"],
                            {"link_id": cur["link_id"], "attachment_index": int(index),
                             "failure": "abandoned"})
            link_id = "pl_" + uuid.uuid4().hex[:16]
            c.execute("INSERT INTO fd_pro_links(link_id,order_id,attachment_idx,attachment_sha256,filename,"
                      "status,requested_by,requested_at) VALUES (?,?,?,?,?,?,?,?)",
                      (link_id, order_id, int(index), a["sha256"], a["filename"], "pending",
                       actor.user_id, ts))
            self._audit(c, order_id, actor, "pro_takeoff_requested", row["status"], row["status"],
                        {"link_id": link_id, "attachment_index": int(index),
                         "attachment_sha256": a["sha256"], "extract": False})
            link = self._link_out(c.execute("SELECT * FROM fd_pro_links WHERE link_id=?",
                                            (link_id,)).fetchone())
        return {"link": link, "existing": False, "data": data}

    def finish_pro_takeoff(self, actor: Actor, link_id: str, *, pro_job_id: Optional[str],
                           pro_input_sha256: Optional[str], failure: Optional[str] = None) -> Dict[str, Any]:
        """Close a pending link. It becomes ``linked`` only when the PRO job's
        input file hashes to the attachment's SHA-256; any other outcome is
        ``failed`` (kept, with the PRO job id when one was made)."""
        with self._conn(write=True) as c:
            r = c.execute("SELECT * FROM fd_pro_links WHERE link_id=?", (link_id,)).fetchone()
            if r is None:
                raise NotFound("No such PRO link.")
            if r["status"] != "pending":
                raise Conflict("This PRO link is already final.")
            order = self._row(c, r["order_id"])
            ok = (failure is None and bool(pro_job_id)
                  and pro_input_sha256 is not None and pro_input_sha256 == r["attachment_sha256"])
            if failure is None and not ok:
                failure = ("sha256_mismatch: the PRO job input does not match the attachment"
                           if pro_job_id else "no PRO job was created")
            ts = now_iso()
            c.execute("UPDATE fd_pro_links SET status=?, pro_job_id=?, pro_input_sha256=?, finished_at=?, "
                      "failure=? WHERE link_id=?",
                      ("linked" if ok else "failed", pro_job_id, pro_input_sha256, ts,
                       None if ok else failure, link_id))
            self._audit(c, r["order_id"], actor, "pro_takeoff_linked" if ok else "pro_takeoff_failed",
                        order["status"], order["status"],
                        {"link_id": link_id, "attachment_index": r["attachment_idx"],
                         "pro_job_id": pro_job_id, "attachment_sha256": r["attachment_sha256"],
                         "pro_input_sha256": pro_input_sha256, "sha256_match": ok, "extract": False,
                         **({} if ok else {"failure": failure})})
            return self._link_out(c.execute("SELECT * FROM fd_pro_links WHERE link_id=?",
                                            (link_id,)).fetchone())

    # ── reading attachments (page reader; see attachment_reader.py) ──────────
    def read_attachments(self, actor: Actor, order_id: str, call, model: Optional[str], *,
                         max_pages_total: int = 8, today: Optional[date] = None) -> Dict[str, Any]:
        """Read this order's PDF attachments page by page and store what each
        page says as suggestions (``attachment_readings``), with empty order
        fields filled only as flagged, unconfirmed suggestions. The original
        files are not changed; nothing is approved, sent or multiplied.

        ``call`` is the page reader (prompt, image) -> answer; the model calls
        happen before the write transaction, so a slow read never holds the
        database."""
        from . import attachment_reader as ar
        actor.require(ROLE_EDITOR, "Reading attachments")
        with self._conn() as c:
            row = self._row(c, order_id)
            version = row["version"]
            if OrderStatus(row["status"]) not in _OPEN:
                raise Conflict("Attachments are read while the draft is still open for review.")
            files = [(r["idx"], r["filename"], bytes(r["data"])) for r in c.execute(
                "SELECT idx, filename, data FROM fd_attachments WHERE order_id=? ORDER BY idx", (order_id,))]
        usage = ar.Usage()
        readings: List[Dict[str, Any]] = []
        left = max_pages_total
        for idx, filename, data in files:
            if left <= 0:
                usage.notes.append("page limit for one order reached; remaining files not read")
                break
            if data[:4] != b"%PDF":
                continue
            name = filename or f"attachment-{idx}.pdf"
            try:
                got = ar.read_pdf(name, data, call, model, usage, max_pages=min(ar.READ_MAX_PAGES, left))
            except Exception as exc:
                usage.failed += 1
                usage.notes.append(f"{name}: {type(exc).__name__}")
                continue
            for g in got:
                g["attachment_index"] = idx
            left -= max(1, len(got))
            readings.extend(got)
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            status = OrderStatus(row["status"])
            draft = OrderDraft.from_dict(json.loads(row["draft_json"]))
            draft.attachment_readings = readings
            applied = apply_readings(draft)
            issues = self._validate(c, order_id, draft, today)
            self._update(c, "UPDATE fd_orders SET version=version+1, draft_json=?, issues_json=?, updated_at=? "
                         "WHERE order_id=? AND version=?",
                         (json.dumps(draft.to_dict()), json.dumps([i.to_dict() for i in issues]), now_iso()),
                         order_id, version)
            self._audit(c, order_id, actor, "attachments_read", status.value, status.value,
                        {"pages_read": len(readings), "model_calls": usage.calls, "failed": usage.failed,
                         "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                         "model": model, "suggested_fields": applied, "notes": usage.notes[:10]})
            out = self._out(self._row(c, order_id))
        out["read_usage"] = {"pages_read": len(readings), "model_calls": usage.calls, "failed": usage.failed,
                             "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
        return out

    # ── human edits ──────────────────────────────────────────────────────────
    EDITABLE = ("customer", "contact", "project", "fulfillment", "items", "special_instructions",
                "request_type")

    def edit(self, actor: Actor, order_id: str, expected_version: int, changes: Dict[str, Any],
             reason: Optional[str] = None, today: Optional[date] = None) -> Dict[str, Any]:
        actor.require(ROLE_EDITOR, "Editing")
        if not isinstance(changes, dict) or not changes:
            raise FrontDeskError("No changes supplied.")
        bad = set(changes) - set(self.EDITABLE)
        if bad:
            raise FrontDeskError(f"Not editable: {sorted(bad)}")
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            self._check_version(row, expected_version)
            status = OrderStatus(row["status"])
            if status not in (*_OPEN, OrderStatus.APPROVED):
                raise Conflict(f"An order in status {status.value} cannot be edited.")
            before = json.loads(row["draft_json"])
            merged = dict(before)
            for k, v in changes.items():
                if k in ("items", "special_instructions", "request_type"):
                    merged[k] = v
                else:
                    if not isinstance(v, dict):
                        raise FrontDeskError(f"{k} must be an object.")
                    merged[k] = {**(before.get(k) or {}), **v}
            try:
                draft = OrderDraft.from_dict(merged)
            except (ValueError, TypeError) as exc:
                raise FrontDeskError(f"Malformed edit: {exc}") from None
            after = draft.to_dict()
            diffs = [d for d in _diff({k: before.get(k) for k in self.EDITABLE},
                                      {k: after.get(k) for k in self.EDITABLE})]
            if not diffs:
                raise FrontDeskError("Edit does not change anything.")
            for d in diffs:
                draft.provenance[d["field"]] = FieldProvenance(method="human", actor=actor.user_id, confidence=None)
            issues = self._validate(c, order_id, draft, today)
            revoked = status == OrderStatus.APPROVED
            new_status = OrderStatus.NEEDS_REVIEW
            self._update(c, "UPDATE fd_orders SET status=?, version=version+1, draft_json=?, issues_json=?, "
                         "updated_at=?, approved_by=NULL, approved_at=NULL WHERE order_id=? AND version=?",
                         (new_status.value, json.dumps(draft.to_dict()),
                          json.dumps([i.to_dict() for i in issues]), now_iso()), order_id, expected_version)
            self._audit(c, order_id, actor, "edited", status.value, new_status.value,
                        {"changes": diffs, "reason": reason, "approval_revoked": revoked,
                         "issue_codes": sorted({i.code for i in issues})})
            return self._out(self._row(c, order_id))

    # ── approval ─────────────────────────────────────────────────────────────
    def approve(self, actor: Actor, order_id: str, expected_version: int,
                acknowledged: Sequence[str] = (), note: Optional[str] = None,
                today: Optional[date] = None) -> Dict[str, Any]:
        actor.require(ROLE_APPROVER, "Approval")
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            self._check_version(row, expected_version)
            if row["status"] != OrderStatus.NEEDS_REVIEW.value:
                raise Conflict(f"Only orders in needs_review can be approved (is {row['status']}).")
            draft = OrderDraft.from_dict(json.loads(row["draft_json"]))
            issues = self._validate(c, order_id, draft, today)  # re-check at approval time
            if has_errors(issues):
                raise Conflict("Order has blocking validation errors: "
                               + ", ".join(sorted({i.code for i in issues if i.severity == "error"})))
            review = {i.code for i in issues if i.severity == "review"}
            missing = review - set(acknowledged)
            if missing:
                raise Conflict("Acknowledge review flags before approving: " + ", ".join(sorted(missing)))
            ts = now_iso()
            self._update(c, "UPDATE fd_orders SET status=?, version=version+1, issues_json=?, updated_at=?, "
                         "approved_by=?, approved_at=? WHERE order_id=? AND version=?",
                         (OrderStatus.APPROVED.value, json.dumps([i.to_dict() for i in issues]), ts,
                          actor.user_id, ts), order_id, expected_version)
            self._audit(c, order_id, actor, "approved", row["status"], "approved",
                        {"acknowledged": sorted(review), "note": note})
            return self._out(self._row(c, order_id))

    def reject(self, actor: Actor, order_id: str, expected_version: int, reason: str) -> Dict[str, Any]:
        actor.require(ROLE_APPROVER, "Rejection")
        if not isinstance(reason, str) or not reason.strip():
            raise FrontDeskError("A rejection reason is required.")
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            self._check_version(row, expected_version)
            if row["status"] in (OrderStatus.REJECTED.value, OrderStatus.READY_FOR_ENTRY.value):
                raise Conflict(f"An order in status {row['status']} cannot be rejected.")
            self._update(c, "UPDATE fd_orders SET status=?, version=version+1, updated_at=?, approved_by=NULL, "
                         "approved_at=NULL WHERE order_id=? AND version=?",
                         (OrderStatus.REJECTED.value, now_iso()), order_id, expected_version)
            self._audit(c, order_id, actor, "rejected", row["status"], "rejected", {"reason": reason.strip()})
            return self._out(self._row(c, order_id))

    def dry_run(self, order_id: str) -> Dict[str, Any]:
        rec = self.get(order_id)
        return pinnacle_mock.dry_run(rec).to_dict()

    def mark_ready(self, actor: Actor, order_id: str, expected_version: int) -> Dict[str, Any]:
        actor.require(ROLE_APPROVER, "Marking ready for entry")
        with self._conn(write=True) as c:
            row = self._row(c, order_id)
            self._check_version(row, expected_version)
            if row["status"] != OrderStatus.APPROVED.value:
                raise Conflict("Only approved orders can be marked ready for entry.")
            if json.loads(row["draft_json"]).get("request_type") != "order":
                raise Conflict("Only a confirmed order (not an RFQ or an unclassified request) "
                               "can be marked ready for order entry.")
            report = pinnacle_mock.dry_run(self._out(row))
            if not report.ok:
                raise Conflict("Pinnacle dry run has blocking gaps: " + "; ".join(report.blocking))
            self._update(c, "UPDATE fd_orders SET status=?, version=version+1, updated_at=? "
                         "WHERE order_id=? AND version=?",
                         (OrderStatus.READY_FOR_ENTRY.value, now_iso()), order_id, expected_version)
            self._audit(c, order_id, actor, "ready_for_entry", "approved", "ready_for_entry",
                        {"dry_run_lines": len(report.entry.get("lines", [])),
                         "unsupported_fields": report.unsupported_fields, "submitted": False})
            return self._out(self._row(c, order_id))
