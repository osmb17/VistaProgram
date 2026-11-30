from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class ClearanceConflict(Exception):
    """The latest clearance decision is not the one the caller acted on."""

    def __init__(self, head_id: Optional[int]):
        super().__init__(f"latest decision is {head_id}")
        self.head_id = head_id


class JobStore:
    """
    Lightweight SQLite metadata store for Cnstruct web jobs.

    Why this exists:
    - JSON status files are easy to lose/overwrite and hard to query.
    - We need stable job state for API polling, retries, and addendum comparison.
    - SQLite keeps setup simple while preserving transactional updates.

    Schema additions (Tier 3 / Tier 4):
    - job_progress      — milestone events for SSE streaming
    - barlist_overrides — user corrections to individual barlist rows
    - worker_heartbeat  — watchdog signal from background worker
    - job_metrics       — timing/cost metadata per job
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")   # allow concurrent reads during write
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    message TEXT,
                    error TEXT,
                    filename TEXT NOT NULL,
                    pdf_path TEXT NOT NULL,
                    out_dir TEXT NOT NULL,
                    model TEXT NOT NULL,
                    ocr INTEGER NOT NULL DEFAULT 0,
                    pages_json TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS addendum_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    old_job_id TEXT NOT NULL,
                    new_job_id TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            # ── Tier 3: Real-time progress events ───────────────────────────
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_progress (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    message TEXT,
                    pct INTEGER NOT NULL DEFAULT 0,
                    page_current INTEGER,
                    page_total INTEGER,
                    ts TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            # ── Tier 3: Barlist row overrides ────────────────────────────────
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS barlist_overrides (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    row_idx INTEGER NOT NULL,
                    field TEXT NOT NULL,
                    old_value TEXT,
                    new_value TEXT,
                    override_by TEXT DEFAULT 'user',
                    feed_to_gold INTEGER NOT NULL DEFAULT 0,
                    note TEXT,
                    curation_status TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(job_id, row_idx, field)
                )
                """
            )
            # ── Tier 3: Job-level customer feedback ──────────────────────────
            # The customer's overall read on a barlist ("didn't feel good about
            # this one") — distinct from the engine's per-row NeedsReview and
            # from individual row edits. One row per job; upserted.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_feedback (
                    job_id TEXT PRIMARY KEY,
                    low_confidence INTEGER NOT NULL DEFAULT 0,
                    comment TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            # ── Tier 3: Bug reports (from 'bug'-triaged edits) ───────────────
            # Resolution lifecycle for edits triaged 'bug' in the weekly review.
            # Keyed to the correction (job_id, row_idx, field); the bug list is
            # driven by barlist_overrides.curation_status='bug' joined to this
            # for open/resolved state, so re-triaging away from bug drops it.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bug_reports (
                    job_id TEXT NOT NULL,
                    row_idx INTEGER NOT NULL,
                    field TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    resolution TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (job_id, row_idx, field)
                )
                """
            )
            # ── Tier 4: Worker heartbeat ─────────────────────────────────────
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_heartbeat (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_seen TEXT NOT NULL,
                    current_job_id TEXT,
                    worker_pid INTEGER
                )
                """
            )
            # ── Tier 4: Per-job metrics ──────────────────────────────────────
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_metrics (
                    job_id TEXT PRIMARY KEY,
                    pages_processed INTEGER DEFAULT 0,
                    pages_skipped INTEGER DEFAULT 0,
                    llm_calls INTEGER DEFAULT 0,
                    llm_errors INTEGER DEFAULT 0,
                    llm_tokens INTEGER DEFAULT 0,
                    processing_seconds REAL DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT
                )
                """
            )
            # ── Plan workspace: markups + per-page scale ─────────────────────
            # Detailer markup drawn over the rendered sheet. The original PDF is
            # never modified. `geometry` is JSON in canonical PAGE SPACE (the
            # sheet's own pixel grid), so markup stays aligned through zoom,
            # pan, fit, resize and DPR changes.
            #
            # `source` and `type` are deliberately open text, not enums: the
            # same table will later carry source='ai'/'system' overlays
            # (ai_evidence, structure_region, bar_callout, discrepancy,
            # correction) without a migration.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_markups (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    page INTEGER NOT NULL,
                    type TEXT NOT NULL,
                    geometry TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user',
                    metadata TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            # Two-point scale calibration, per job page. Stored as real inches
            # per unit of PAGE-space distance, so it is immune to zoom/pan/DPR.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_page_calibration (
                    job_id TEXT NOT NULL,
                    page INTEGER NOT NULL,
                    inches_per_page_px REAL NOT NULL,
                    ref_page_px REAL NOT NULL,
                    ref_inches REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual_calibration',
                    status TEXT NOT NULL DEFAULT 'confirmed',
                    label TEXT,
                    scale_factor REAL,
                    confidence REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (job_id, page)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_row_review (
                    job_id TEXT NOT NULL,
                    row_idx INTEGER NOT NULL,
                    -- 'confirmed' = a human inspected the row and accepted it.
                    -- 'corrected' = a human changed at least one value.
                    -- Absent = unreviewed. An AI row is NEVER written here by
                    -- the pipeline; only an explicit human action creates a row.
                    status TEXT NOT NULL,
                    corrector TEXT,
                    note TEXT,
                    -- Identity hash the correction bank uses, stored so a
                    -- review stays attached to its banked event.
                    row_key TEXT,
                    reviewed_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (job_id, row_idx)
                )
                """
            )
            # Engineering clearance approvals (src/clearance_approval.py). APPEND-ONLY:
            # a decision is never edited or removed. A revocation is a new row; an
            # approval that no longer applies (its calc_fingerprint does not match
            # the cage's current engineering inputs) simply stops being effective.
            # The two triggers make that a property of the database, not of the
            # callers: UPDATE and DELETE are refused, including on job deletion.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS clearance_approvals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    structure_key TEXT NOT NULL,     -- page|structure_ref|structure_label
                    family TEXT NOT NULL,            -- engine rule of the bar family
                    field TEXT NOT NULL,             -- top_clear_in | bot_clear_in
                    action TEXT NOT NULL CHECK (action IN ('approve', 'revoke')),
                    value_in REAL,                   -- approved clearance, inches (NULL on revoke)
                    reason TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,       -- from the verified session, never the request body
                    reviewer_kind TEXT NOT NULL,
                    reviewer_email TEXT,
                    decided_at TEXT NOT NULL,        -- server clock, UTC
                    calc_fingerprint TEXT NOT NULL,  -- the engineering inputs the decision was made on
                    drawing_revision TEXT NOT NULL,  -- sha256 of the job's drawing file
                    request_id TEXT NOT NULL,        -- client nonce: one decision per request
                    UNIQUE (job_id, request_id)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_clearance_job ON clearance_approvals(job_id, id)")
            # What the reviewer was shown when deciding (value, source, the drawing's own words),
            # kept on the decision so a later re-run of the job cannot change the record. Nullable:
            # earlier decisions and an older release's inserts leave it empty.
            self._ensure_columns(conn, "clearance_approvals", {"original_evidence": "TEXT"})
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS clearance_approvals_no_update
                BEFORE UPDATE ON clearance_approvals
                BEGIN SELECT RAISE(ABORT, 'clearance_approvals is append-only'); END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS clearance_approvals_no_delete
                BEFORE DELETE ON clearance_approvals
                BEGIN SELECT RAISE(ABORT, 'clearance_approvals is append-only'); END
                """
            )
            # Indexes for common query patterns
            conn.execute("CREATE INDEX IF NOT EXISTS idx_markups_job_page ON job_markups(job_id, page)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_progress_job ON job_progress(job_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_overrides_job ON barlist_overrides(job_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_row_review_job ON job_row_review(job_id)")
            # ── Schema migrations (idempotent ALTER TABLE for existing DBs) ──────
            for _col_sql in (
                # Track B4: page scale becomes a first-class concept — where a
                # scale came from matters as much as the number, so the row
                # carries its source, trust status, display label and (for
                # machine-proposed scales) a confidence.
                "ALTER TABLE job_page_calibration ADD COLUMN source TEXT NOT NULL DEFAULT 'manual_calibration'",
                "ALTER TABLE job_page_calibration ADD COLUMN status TEXT NOT NULL DEFAULT 'confirmed'",
                "ALTER TABLE job_page_calibration ADD COLUMN label TEXT",
                "ALTER TABLE job_page_calibration ADD COLUMN scale_factor REAL",
                "ALTER TABLE job_page_calibration ADD COLUMN confidence REAL",
                "ALTER TABLE job_page_calibration ADD COLUMN created_at TEXT",
                "ALTER TABLE job_metrics ADD COLUMN llm_tokens INTEGER DEFAULT 0",
                "ALTER TABLE barlist_overrides ADD COLUMN note TEXT",
                "ALTER TABLE barlist_overrides ADD COLUMN curation_status TEXT",
                # Evidence the reviewer saw when confirming/correcting a row
                # (src/row_evidence.py snapshot plus any location the reviewer
                # pointed at). JSON; NULL for reviews made before it existed.
                "ALTER TABLE job_row_review ADD COLUMN evidence_json TEXT",
            ):
                try:
                    conn.execute(_col_sql)
                except sqlite3.OperationalError:
                    pass  # column already exists
            # PRO ownership: the Clerk user id that uploaded the job, and how
            # ownership was established. NULL = unclaimed (every job created
            # before ownership existed); unclaimed jobs are admin-only and are
            # never auto-assigned. Additive and nullable: no existing row is
            # rewritten, and older releases simply ignore the columns.
            self._ensure_columns(conn, "jobs", {"owner_id": "TEXT", "owner_source": "TEXT"})
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner ON jobs(owner_id)")

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection, table: str, columns: Dict[str, str]) -> None:
        """Add missing columns idempotently, and FAIL startup if they are still
        missing. Unlike the blanket try/except above, only "duplicate column"
        (another process added it first) is tolerated: a locked or read-only
        database must not leave the authorization columns silently absent."""
        def present() -> set:
            return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            if name in present():
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        missing = set(columns) - present()
        if missing:
            raise RuntimeError(f"{table} is missing required columns: {sorted(missing)}")

    # ── Job CRUD ─────────────────────────────────────────────────────────────

    def create_job(
        self,
        job_id: str,
        filename: str,
        pdf_path: str,
        out_dir: str,
        model: str,
        ocr: bool,
        pages: Optional[List[int]] = None,
        owner_id: Optional[str] = None,
        owner_source: Optional[str] = None,
    ) -> Dict[str, Any]:
        pages_json = json.dumps(pages) if pages else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (job_id, status, message, filename, pdf_path, out_dir, model, ocr,
                                  pages_json, owner_id, owner_source)
                VALUES (?, 'queued', 'Queued for processing', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, filename, pdf_path, out_dir, model, 1 if ocr else 0, pages_json,
                 owner_id, owner_source if owner_id else None),
            )
        return self.get_job(job_id) or {}

    def update_job_status(
        self,
        job_id: str,
        status: str,
        message: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    message = COALESCE(?, message),
                    error = ?,
                    updated_at = datetime('now')
                WHERE job_id = ?
                """,
                (status, message, error, job_id),
            )

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        pages_json = data.get("pages_json")
        data["pages"] = json.loads(pages_json) if pages_json else None
        data["ocr"] = bool(data.get("ocr", 0))
        return data

    def list_jobs(
        self,
        limit: int = 100,
        q: Optional[str] = None,
        status: Optional[str] = None,
        after: Optional[str] = None,
        before: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List jobs with optional search/filter.

        owner_id restricts the list to one owner's jobs (unclaimed jobs never
        match); None lists every job and is for administrators only.

        Args:
            limit:  max results (capped at 500)
            q:      substring match on filename
            status: exact status filter (queued/processing/completed/failed)
            after:  only jobs created after this ISO date string
            before: only jobs created before this ISO date string
        """
        conditions = []
        params: List[Any] = []
        if owner_id is not None:
            conditions.append("owner_id = ?")
            params.append(owner_id)
        if q:
            conditions.append("LOWER(filename) LIKE LOWER(?)")
            params.append(f"%{q}%")
        if status:
            conditions.append("status = ?")
            params.append(status)
        if after:
            conditions.append("datetime(created_at) >= datetime(?)")
            params.append(after)
        if before:
            conditions.append("datetime(created_at) <= datetime(?)")
            params.append(before)

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(int(min(limit, 500)))

        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs {where} ORDER BY datetime(updated_at) DESC LIMIT ?",
                params,
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["ocr"] = bool(d.get("ocr", 0))
            d["pages"] = json.loads(d["pages_json"]) if d.get("pages_json") else None
            out.append(d)
        return out

    def delete_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Delete job record and all related rows. Returns job dict (for file cleanup) or None."""
        job = self.get_job(job_id)
        if not job:
            return None
        with self._connect() as conn:
            conn.execute("DELETE FROM job_progress WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM barlist_overrides WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM job_feedback WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM bug_reports WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM chat_log WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM job_metrics WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
        return job

    # ── Engineering clearance approvals (append-only) ────────────────────────
    _CLEARANCE_COLS = ("job_id", "structure_key", "family", "field", "action", "value_in", "reason",
                       "reviewer_id", "reviewer_kind", "reviewer_email", "decided_at",
                       "calc_fingerprint", "drawing_revision", "request_id")
    _CLEARANCE_OPTIONAL_COLS = ("original_evidence",)

    def append_clearance_decision(self, expected_head_id: Optional[int] = None,
                                  **record: Any) -> Tuple[Dict[str, Any], bool]:
        """Append one decision. Returns (stored record, created).

        * A request_id already stored for this job returns THAT record with
          created=False: a duplicate or replayed submission adds nothing.
        * ``expected_head_id`` is the id of the latest decision the caller saw for
          this (structure, family, field), or None for "no decision yet". If the
          head has moved, ClearanceConflict is raised and nothing is written.
        The check and the insert run in one IMMEDIATE transaction.
        """
        missing = [c for c in self._CLEARANCE_COLS if c not in record]
        if missing:
            raise ValueError(f"clearance decision is missing {missing}")
        conn = self._connect()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            dup = conn.execute("SELECT * FROM clearance_approvals WHERE job_id = ? AND request_id = ?",
                               (record["job_id"], record["request_id"])).fetchone()
            if dup:
                conn.execute("COMMIT")
                return dict(dup), False
            head = conn.execute(
                "SELECT id FROM clearance_approvals WHERE job_id = ? AND structure_key = ? AND family = ? "
                "AND field = ? ORDER BY id DESC LIMIT 1",
                (record["job_id"], record["structure_key"], record["family"], record["field"])).fetchone()
            head_id = int(head["id"]) if head else None
            if head_id != expected_head_id:
                conn.execute("ROLLBACK")
                raise ClearanceConflict(head_id)
            cols = self._CLEARANCE_COLS + tuple(c for c in self._CLEARANCE_OPTIONAL_COLS if c in record)
            cur = conn.execute(
                f"INSERT INTO clearance_approvals ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                tuple(record[c] for c in cols))
            row = conn.execute("SELECT * FROM clearance_approvals WHERE id = ?", (cur.lastrowid,)).fetchone()
            conn.execute("COMMIT")
            return dict(row), True
        finally:
            conn.close()

    def list_clearance_decisions(self, job_id: str) -> List[Dict[str, Any]]:
        """Every decision for the job, oldest first. History is never filtered."""
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM clearance_approvals WHERE job_id = ? ORDER BY id", (job_id,)).fetchall()]

    # ── Chat ─────────────────────────────────────────────────────────────────

    def append_chat(self, job_id: str, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO chat_log (job_id, role, content) VALUES (?, ?, ?)",
                (job_id, role, content),
            )

    def get_recent_chat(self, job_id: str, limit: int = 12) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, created_at
                FROM chat_log
                WHERE job_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (job_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ── Addendum ─────────────────────────────────────────────────────────────

    def save_addendum_summary(self, old_job_id: str, new_job_id: str, summary: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO addendum_runs (old_job_id, new_job_id, summary_json) VALUES (?, ?, ?)",
                (old_job_id, new_job_id, json.dumps(summary)),
            )

    # ── Tier 3: Progress events ───────────────────────────────────────────────

    def push_progress(
        self,
        job_id: str,
        stage: str,
        message: str,
        pct: int,
        page_current: Optional[int] = None,
        page_total: Optional[int] = None,
    ) -> None:
        """Write a progress milestone. Consumed by the SSE endpoint."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO job_progress (job_id, stage, message, pct, page_current, page_total)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, stage, message, int(pct), page_current, page_total),
            )

    def get_progress_since(self, job_id: str, since_id: int = 0) -> List[Dict[str, Any]]:
        """Return progress events newer than since_id (for SSE polling loop)."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, stage, message, pct, page_current, page_total, ts
                FROM job_progress
                WHERE job_id = ? AND id > ?
                ORDER BY id ASC
                """,
                (job_id, since_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_progress(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_progress WHERE job_id = ? ORDER BY id DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        return dict(row) if row else None

    # ── Tier 3: Barlist overrides ─────────────────────────────────────────────

    def upsert_override(
        self,
        job_id: str,
        row_idx: int,
        field: str,
        old_value: Optional[str],
        new_value: str,
        feed_to_gold: bool = False,
        note: Optional[str] = None,
        override_by: str = "user",
    ) -> None:
        # Empty/whitespace notes stored as NULL so the column stays meaningful.
        # override_by: 'user' (a correction of the extraction) or 'revision'
        # (a customer change to what the drawing specifies; never extraction
        # feedback). old_value keeps the first value seen, so a revision always
        # remembers the drawing value it replaced.
        note = (note or "").strip() or None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO barlist_overrides (job_id, row_idx, field, old_value, new_value, feed_to_gold, note, override_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, row_idx, field) DO UPDATE SET
                    new_value = excluded.new_value,
                    feed_to_gold = excluded.feed_to_gold,
                    note = COALESCE(excluded.note, note),
                    override_by = excluded.override_by,
                    created_at = datetime('now')
                """,
                (job_id, row_idx, field, old_value, new_value, 1 if feed_to_gold else 0, note, override_by),
            )

    def get_overrides(self, job_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM barlist_overrides WHERE job_id = ? ORDER BY row_idx, field",
                (job_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Human review state (Track B7) ─────────────────────────────────────────
    # Separate from barlist_overrides on purpose: an override says a VALUE
    # changed, a review says a PERSON looked. Confirming a row changes no value
    # and must never be stored as a correction where old == new.

    REVIEW_STATUSES = ("confirmed", "corrected", "revised")

    def set_row_review(
        self,
        job_id: str,
        row_idx: int,
        status: str,
        *,
        corrector: str = "",
        note: str = "",
        row_key: Optional[str] = None,
        evidence_json: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record that a human reviewed one row. Re-reviewing updates in place;
        the audit trail of what changed lives in barlist_overrides and the
        correction bank, both of which are append-only."""
        if status not in self.REVIEW_STATUSES:
            raise ValueError(f"unknown review status {status!r}")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO job_row_review (job_id, row_idx, status, corrector, note, row_key, evidence_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, row_idx) DO UPDATE SET
                    status = excluded.status,
                    corrector = excluded.corrector,
                    note = COALESCE(excluded.note, note),
                    row_key = COALESCE(excluded.row_key, row_key),
                    evidence_json = COALESCE(excluded.evidence_json, evidence_json),
                    reviewed_at = datetime('now')
                """,
                (job_id, row_idx, status, corrector.strip() or None,
                 note.strip() or None, row_key, evidence_json),
            )
            row = conn.execute(
                "SELECT * FROM job_row_review WHERE job_id = ? AND row_idx = ?",
                (job_id, row_idx),
            ).fetchone()
        return dict(row) if row else {}

    def get_row_reviews(self, job_id: str) -> Dict[int, Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM job_row_review WHERE job_id = ?", (job_id,),
            ).fetchall()
        return {int(r["row_idx"]): dict(r) for r in rows}

    def clear_row_review(self, job_id: str, row_idx: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM job_row_review WHERE job_id = ? AND row_idx = ?",
                (job_id, row_idx),
            )
        return cur.rowcount > 0

    # ── Customer-feedback triage ──────────────────────────────────────────────
    # Every substantive row edit a customer makes is feedback we review weekly.
    # curation_status holds the team's triage outcome for each edit:
    #   NULL/'' → pending (untriaged), 'gold', 'bug', 'dismissed'.
    # Only 'gold' teaches the retrieval memory (see retrieval_memory). feed_to_gold
    # is the customer's capture-time hint ("worth teaching"), surfaced in triage
    # so team members can fast-track those to gold — it no longer gates the corpus.

    # The accept-all path writes NeedsReview=false overrides; those are bulk
    # acceptances, not feedback, so the weekly bank excludes them.
    # Also excluded: values the deterministic engine recalculated as a
    # consequence of a human correction (see src/derived_recalc.py). The
    # customer edited the bar SIZE; the engine moved the deduction and cut
    # length. Surfacing those as customer edits would put words in the
    # reviewer's mouth and — since triage can promote an edit to gold — teach
    # the retrieval memory from the engine's own arithmetic.
    _FEEDBACK_EXCLUDED_FIELDS = (
        "NeedsReview",
        "JipDeduction", "FabricatorCutLength", "CutLengthFinal",
    )

    def list_feedback_corrections(self, only_gold: bool = False) -> List[Dict[str, Any]]:
        """Every customer row edit across jobs, newest first, joined to the
        job filename, with its triage outcome and the customer's feed_to_gold
        hint. Excludes NeedsReview accept-all rows. only_gold restricts to the
        team-approved gold subset (what actually teaches)."""
        clauses = ["o.field NOT IN (%s)" % ",".join("?" * len(self._FEEDBACK_EXCLUDED_FIELDS)),
                   # A customer revision changes the job, not the reading of the
                   # drawing; promoting it to gold would teach the extractor that
                   # the drawing said something it did not.
                   "COALESCE(o.override_by, 'user') != 'revision'"]
        params: List[Any] = list(self._FEEDBACK_EXCLUDED_FIELDS)
        if only_gold:
            clauses.append("o.curation_status = 'gold'")
        where = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT o.job_id, j.filename, o.row_idx, o.field,
                       o.old_value, o.new_value, o.note, o.feed_to_gold,
                       COALESCE(NULLIF(o.curation_status, ''), 'pending') AS curation_status,
                       o.created_at
                FROM barlist_overrides o
                LEFT JOIN jobs j ON j.job_id = o.job_id
                WHERE {where}
                ORDER BY o.created_at DESC, o.job_id, o.row_idx, o.field
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def set_triage_status(
        self, job_id: str, row_idx: int, field: str, status: Optional[str]
    ) -> int:
        """Set one edit's triage outcome; 'pending'/None clears it back to the
        untriaged default. Returns rows updated (0 = no such edit)."""
        stored = None if status in (None, "", "pending") else status
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE barlist_overrides SET curation_status = ?
                WHERE job_id = ? AND row_idx = ? AND field = ?
                """,
                (stored, job_id, row_idx, field),
            )
        return cur.rowcount

    # ── Job-level customer sentiment ──────────────────────────────────────────

    def set_job_feedback(
        self, job_id: str, low_confidence: bool, comment: Optional[str] = None
    ) -> None:
        """Upsert the customer's overall read on a job's barlist."""
        comment = (comment or "").strip() or None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO job_feedback (job_id, low_confidence, comment)
                VALUES (?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    low_confidence = excluded.low_confidence,
                    comment = excluded.comment,
                    updated_at = datetime('now')
                """,
                (job_id, 1 if low_confidence else 0, comment),
            )

    def get_job_feedback(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_feedback WHERE job_id = ?", (job_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["low_confidence"] = bool(d.get("low_confidence", 0))
        return d

    def list_job_feedback(self) -> List[Dict[str, Any]]:
        """All job-level feedback, joined to filename, newest first — for the
        weekly review to show which whole barlists customers distrusted."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.job_id, j.filename, f.low_confidence, f.comment, f.updated_at
                FROM job_feedback f
                LEFT JOIN jobs j ON j.job_id = f.job_id
                ORDER BY f.updated_at DESC, f.job_id
                """
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["low_confidence"] = bool(d.get("low_confidence", 0))
            out.append(d)
        return out

    # ── Bug list ──────────────────────────────────────────────────────────────
    # Every edit triaged 'bug' is an engine/product issue to fix. The list is
    # driven by the live triage outcome joined to bug_reports for open/resolved
    # state, so an item re-triaged away from 'bug' leaves the list automatically.

    _BUG_STATUSES = ("open", "resolved")

    def list_bugs(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Bug-triaged edits with resolution state, newest first. The customer's
        note is the engine-problem description. status filters open/resolved;
        None returns all."""
        clauses = ["o.curation_status = 'bug'", "o.field NOT IN (%s)" %
                   ",".join("?" * len(self._FEEDBACK_EXCLUDED_FIELDS))]
        params: List[Any] = list(self._FEEDBACK_EXCLUDED_FIELDS)
        if status in self._BUG_STATUSES:
            clauses.append("COALESCE(b.status, 'open') = ?")
            params.append(status)
        where = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT o.job_id, j.filename, o.row_idx, o.field,
                       o.old_value, o.new_value, o.note, o.created_at,
                       COALESCE(b.status, 'open') AS status,
                       b.resolution, b.updated_at AS resolved_at
                FROM barlist_overrides o
                LEFT JOIN jobs j ON j.job_id = o.job_id
                LEFT JOIN bug_reports b
                    ON b.job_id = o.job_id AND b.row_idx = o.row_idx AND b.field = o.field
                WHERE {where}
                ORDER BY o.created_at DESC, o.job_id, o.row_idx, o.field
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def set_bug_status(
        self, job_id: str, row_idx: int, field: str,
        status: str, resolution: Optional[str] = None,
    ) -> None:
        """Upsert a bug's open/resolved state. Only meaningful for edits still
        triaged 'bug'; the list join enforces that at read time."""
        resolution = (resolution or "").strip() or None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bug_reports (job_id, row_idx, field, status, resolution)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(job_id, row_idx, field) DO UPDATE SET
                    status = excluded.status,
                    resolution = excluded.resolution,
                    updated_at = datetime('now')
                """,
                (job_id, row_idx, field, status, resolution),
            )

    def count_open_bugs(self) -> int:
        """Open bug count for the admin badge — bug-triaged edits not resolved."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM barlist_overrides o
                LEFT JOIN bug_reports b
                    ON b.job_id = o.job_id AND b.row_idx = o.row_idx AND b.field = o.field
                WHERE o.curation_status = 'bug' AND COALESCE(b.status, 'open') = 'open'
                """
            ).fetchone()
        return int(row["n"]) if row else 0

    # ── Tier 4: Worker heartbeat ─────────────────────────────────────────────

    def write_heartbeat(self, current_job_id: Optional[str] = None, worker_pid: Optional[int] = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO worker_heartbeat (id, last_seen, current_job_id, worker_pid)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    current_job_id = excluded.current_job_id,
                    worker_pid = excluded.worker_pid
                """,
                (now, current_job_id, worker_pid),
            )

    def get_heartbeat(self) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM worker_heartbeat WHERE id = 1").fetchone()
        return dict(row) if row else None

    # ── Tier 4: Job metrics ──────────────────────────────────────────────────

    def init_metrics(self, job_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO job_metrics (job_id, started_at)
                VALUES (?, ?)
                """,
                (job_id, now),
            )

    def update_metrics(self, job_id: str, **kwargs: Any) -> None:
        """Update any combination of metric fields."""
        allowed = {
            "pages_processed", "pages_skipped", "llm_calls", "llm_errors",
            "llm_tokens", "processing_seconds", "finished_at",
        }
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [job_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE job_metrics SET {sets} WHERE job_id = ?", vals)

    def get_metrics(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM job_metrics WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def get_aggregate_metrics(self) -> Dict[str, Any]:
        """Return system-wide health stats for the /health endpoint."""
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            by_status = dict(
                conn.execute(
                    "SELECT status, COUNT(*) FROM jobs GROUP BY status"
                ).fetchall()
            )
            avg_sec = conn.execute(
                "SELECT AVG(processing_seconds) FROM job_metrics WHERE processing_seconds > 0"
            ).fetchone()[0]
            recent_failures = conn.execute(
                """
                SELECT COUNT(*) FROM jobs
                WHERE status='failed'
                  AND datetime(updated_at) >= datetime('now', '-1 hour')
                """
            ).fetchone()[0]
            queue_depth = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','processing')"
            ).fetchone()[0]
        return {
            "total_jobs": total,
            "by_status": by_status,
            "avg_processing_seconds": round(float(avg_sec or 0), 1),
            "recent_failures_1h": recent_failures,
            "queue_depth": queue_depth,
        }

    # ── Plan-workspace markups ───────────────────────────────────────────────
    # Detailer markup over the rendered sheet. Geometry is canonical PAGE
    # SPACE; the source PDF is never touched.

    @staticmethod
    def _markup_row(row: sqlite3.Row) -> Optional[Dict[str, Any]]:
        """Row -> dict with geometry/metadata decoded, or None when the stored
        JSON is malformed. A corrupt row must never break the whole page, so
        callers skip Nones rather than raising."""
        d = dict(row)
        try:
            d["geometry"] = json.loads(d["geometry"])
        except (TypeError, ValueError):
            logger.warning("job_markups: dropping %s — unparseable geometry", d.get("id"))
            return None
        if not isinstance(d["geometry"], dict):
            logger.warning("job_markups: dropping %s — geometry is not an object", d.get("id"))
            return None
        try:
            d["metadata"] = json.loads(d["metadata"]) if d.get("metadata") else {}
        except (TypeError, ValueError):
            d["metadata"] = {}          # metadata is advisory; never fatal
        return d

    def list_markups(self, job_id: str, page: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM job_markups WHERE job_id = ?"
        args: List[Any] = [job_id]
        if page is not None:
            sql += " AND page = ?"
            args.append(int(page))
        sql += " ORDER BY created_at, id"
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        out = [self._markup_row(r) for r in rows]
        return [m for m in out if m is not None]

    def upsert_markup(
        self,
        job_id: str,
        markup_id: str,
        page: int,
        type_: str,
        geometry: Dict[str, Any],
        source: str = "user",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Create or edit one markup. Same call serves both so the client can
        drag-edit without tracking whether the row exists yet."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO job_markups (id, job_id, page, type, geometry, source, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    page = excluded.page,
                    type = excluded.type,
                    geometry = excluded.geometry,
                    source = excluded.source,
                    metadata = excluded.metadata,
                    updated_at = datetime('now')
                """,
                (markup_id, job_id, int(page), type_, json.dumps(geometry),
                 source, json.dumps(metadata or {})),
            )
            row = conn.execute("SELECT * FROM job_markups WHERE id = ?", (markup_id,)).fetchone()
        return self._markup_row(row) or {}

    def delete_markup(self, job_id: str, markup_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM job_markups WHERE job_id = ? AND id = ?", (job_id, markup_id)
            )
        return cur.rowcount > 0

    def clear_markups(self, job_id: str, page: Optional[int] = None) -> int:
        sql = "DELETE FROM job_markups WHERE job_id = ?"
        args: List[Any] = [job_id]
        if page is not None:
            sql += " AND page = ?"
            args.append(int(page))
        with self._connect() as conn:
            cur = conn.execute(sql, args)
        return cur.rowcount

    # ── Per-page scale calibration ───────────────────────────────────────────

    # Sources whose scale a human established. A machine-proposed scale must
    # never silently overwrite one of these — enforced here in the store, not
    # only in the UI, so no client can bypass it.
    CONFIRMED_SOURCES = ("manual_calibration", "manual_scale_entry")

    @staticmethod
    def _status_for_source(source: str) -> str:
        return "confirmed" if source in JobStore.CONFIRMED_SOURCES else "suggested"

    def get_calibrations(self, job_id: str) -> Dict[int, Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM job_page_calibration WHERE job_id = ?", (job_id,)
            ).fetchall()
        out: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            out[int(r["page"])] = {
                "inches_per_page_px": float(r["inches_per_page_px"]),
                "ref_page_px": float(r["ref_page_px"]),
                "ref_inches": float(r["ref_inches"]),
                "source": d.get("source") or "manual_calibration",
                "status": d.get("status") or "confirmed",
                "label": d.get("label") or "",
                "scale_factor": d.get("scale_factor"),
                "confidence": d.get("confidence"),
                "created_at": d.get("created_at"),
                "updated_at": d.get("updated_at"),
            }
        return out

    def set_calibration(
        self, job_id: str, page: int, inches_per_page_px: float,
        ref_page_px: float, ref_inches: float,
        source: str = "manual_calibration",
        label: str = "",
        scale_factor: Optional[float] = None,
        confidence: Optional[float] = None,
    ) -> bool:
        """Set a page's scale. Returns False (and changes nothing) when a
        machine-proposed scale would have overwritten a human-confirmed one."""
        status = self._status_for_source(source)
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT status FROM job_page_calibration WHERE job_id = ? AND page = ?",
                (job_id, int(page)),
            ).fetchone()
            if existing and status != "confirmed" and (existing["status"] or "") == "confirmed":
                logger.info(
                    "job_page_calibration: refusing %s scale for %s p%s — "
                    "a confirmed scale is already set",
                    source, job_id, page,
                )
                return False
            conn.execute(
                """
                INSERT INTO job_page_calibration
                    (job_id, page, inches_per_page_px, ref_page_px, ref_inches,
                     source, status, label, scale_factor, confidence, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(job_id, page) DO UPDATE SET
                    inches_per_page_px = excluded.inches_per_page_px,
                    ref_page_px = excluded.ref_page_px,
                    ref_inches = excluded.ref_inches,
                    source = excluded.source,
                    status = excluded.status,
                    label = excluded.label,
                    scale_factor = excluded.scale_factor,
                    confidence = excluded.confidence,
                    updated_at = datetime('now')
                """,
                (job_id, int(page), float(inches_per_page_px),
                 float(ref_page_px), float(ref_inches),
                 source, status, label or None,
                 float(scale_factor) if scale_factor else None,
                 float(confidence) if confidence is not None else None),
            )
        return True

    def clear_calibration(self, job_id: str, page: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM job_page_calibration WHERE job_id = ? AND page = ?",
                (job_id, int(page)),
            )
        return cur.rowcount > 0
