"""Takeoff marked copies: an estimator's PDF Studio markups saved on the job.

The job's original PDF is never touched and the pipeline never reads a marked
copy: extraction, reprocess and the page pictures all come from the original.
Each save is a write-once version row pointing at a PDF file named by its
SHA-256. Copy and version numbers start at 1; ``base_version`` 0 means "the
original, nothing saved yet". A save based on an older version than the copy's
latest becomes version 1 of a new conflict copy, so nothing is overwritten.

Same rules as the Front Desk store this replaces (never released): %PDF check,
20% free-disk floor, files 0600 in a 0700 folder. Tables live in the job DB.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger("cnstruct.takeoff.studio")

SWITCH = "CNSTRUCT_TAKEOFF_PDF_STUDIO"
FREE_SPACE_FLOOR = 0.20
STORAGE_FULL_MSG = "Storage is nearly full; nothing was saved"


def studio_enabled() -> bool:
    return os.getenv(SWITCH, "").strip().lower() in {"1", "true", "yes", "on"}


def default_marked_dir(job_db: Path) -> Path:
    return Path(job_db).parent / "job_marked"


class MarkedCopyError(Exception):
    status_code = 400


class NotFound(MarkedCopyError):
    status_code = 404


class Conflict(MarkedCopyError):
    status_code = 409


class StorageFull(MarkedCopyError):
    status_code = 507


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_pdf(data: bytes) -> None:
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(b"%PDF-"):
        raise MarkedCopyError("The marked copy is not a PDF.")
    try:
        import fitz  # type: ignore
        doc = fitz.open(stream=bytes(data), filetype="pdf")
        try:
            pages = doc.page_count
        finally:
            doc.close()
    except Exception:
        raise MarkedCopyError("The marked copy could not be opened as a PDF.") from None
    if pages < 1:
        raise MarkedCopyError("The marked copy has no pages.")


class JobMarkedCopyStore:
    def __init__(self, db_path: Path, files_dir: Path, *,
                 free_floor: float = FREE_SPACE_FLOOR, disk_usage=shutil.disk_usage):
        self.db_path = Path(db_path)
        self.files_dir = Path(files_dir)
        self.free_floor = free_floor
        self._disk_usage = disk_usage
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS job_marked_copies (
                    job_id TEXT NOT NULL,
                    copy_no INTEGER NOT NULL CHECK (copy_no >= 1),
                    label TEXT NOT NULL,
                    forked_from_copy INTEGER,
                    forked_from_version INTEGER,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, copy_no)
                )""")
            c.execute("""
                CREATE TABLE IF NOT EXISTS job_marked_versions (
                    job_id TEXT NOT NULL,
                    copy_no INTEGER NOT NULL,
                    version INTEGER NOT NULL CHECK (version >= 1),
                    base_version INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    saved_by TEXT NOT NULL,
                    saved_by_email TEXT,
                    saved_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, copy_no, version)
                )""")
            # Which marked version was current each time the job went to AI
            # takeoff (copy_no/version NULL = nothing was saved yet). A record
            # only: the AI reads the original either way.
            c.execute("""
                CREATE TABLE IF NOT EXISTS job_marked_sent (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    copy_no INTEGER,
                    version INTEGER,
                    sent_at TEXT NOT NULL
                )""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_marked_sent_job ON job_marked_sent(job_id, id)")
            for table in ("job_marked_copies", "job_marked_versions", "job_marked_sent"):
                for verb in ("UPDATE", "DELETE"):
                    c.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()}
                        BEFORE {verb} ON {table}
                        BEGIN SELECT RAISE(ABORT, '{table} is write-once'); END""")

    # ── files ────────────────────────────────────────────────────────────────
    def _path(self, sha: str) -> Path:
        return self.files_dir / f"{sha}.pdf"

    def _check_space(self, nbytes: int, job_id: str) -> None:
        probe = self.files_dir
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        u = self._disk_usage(str(probe))
        frac = (u.free - nbytes) / u.total if u.total > 0 else 0.0
        if frac < self.free_floor:
            log.warning("takeoff marked copy refused: storage nearly full job=%s "
                        "free_fraction_after=%.3f needed_bytes=%d", job_id, frac, nbytes)
            raise StorageFull(STORAGE_FULL_MSG)

    def _write_file(self, sha: str, data: bytes) -> None:
        self.files_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.files_dir, 0o700)
        dest = self._path(sha)
        if dest.exists():
            return
        fd, tmp = tempfile.mkstemp(dir=self.files_dir, prefix=".tmp-", suffix=".part")
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ── reads ────────────────────────────────────────────────────────────────
    def _latest(self, c: sqlite3.Connection, job_id: str) -> Optional[sqlite3.Row]:
        """The newest save on the job, across copies (what "the current marked
        copy" means when the job is sent or reopened)."""
        return c.execute("SELECT copy_no, version FROM job_marked_versions WHERE job_id=? "
                         "ORDER BY saved_at DESC, copy_no DESC, version DESC LIMIT 1",
                         (job_id,)).fetchone()

    def summary(self, job_id: str) -> Dict[str, Any]:
        with self._connect() as c:
            copies = c.execute("SELECT * FROM job_marked_copies WHERE job_id=? ORDER BY copy_no",
                               (job_id,)).fetchall()
            versions = c.execute("SELECT * FROM job_marked_versions WHERE job_id=? "
                                 "ORDER BY copy_no, version", (job_id,)).fetchall()
            latest = self._latest(c, job_id)
            sent = c.execute("SELECT copy_no, version, sent_at FROM job_marked_sent WHERE job_id=? "
                             "ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
        return {
            "copies": [{
                "copy": cp["copy_no"], "label": cp["label"],
                "forked_from_copy": cp["forked_from_copy"],
                "forked_from_version": cp["forked_from_version"],
                "created_at": cp["created_at"],
                "versions": [{"version": v["version"], "base_version": v["base_version"],
                              "sha256": v["sha256"], "size_bytes": v["size_bytes"],
                              "saved_by_label": v["saved_by_email"] or "signed-in user",
                              "saved_at": v["saved_at"]}
                             for v in versions if v["copy_no"] == cp["copy_no"]]} for cp in copies],
            "latest": ({"copy": latest["copy_no"], "version": latest["version"]} if latest else None),
            "sent": ({"copy": sent["copy_no"], "version": sent["version"], "sent_at": sent["sent_at"]}
                     if sent else None),
        }

    def read(self, job_id: str, copy: int, version: Optional[int] = None) -> bytes:
        """No ``version`` = the copy's latest."""
        with self._connect() as c:
            if version is None:
                row = c.execute("SELECT sha256 FROM job_marked_versions WHERE job_id=? AND copy_no=? "
                                "ORDER BY version DESC LIMIT 1", (job_id, int(copy))).fetchone()
            else:
                row = c.execute("SELECT sha256 FROM job_marked_versions WHERE job_id=? AND copy_no=? "
                                "AND version=?", (job_id, int(copy), int(version))).fetchone()
        if row is None:
            raise NotFound("No such marked copy.")
        try:
            data = self._path(row["sha256"]).read_bytes()
        except FileNotFoundError:
            raise Conflict("The stored marked copy file is missing.") from None
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise Conflict("The stored marked copy does not match its SHA-256.")
        return data

    # ── writes ───────────────────────────────────────────────────────────────
    def save(self, job_id: str, filename: str, copy: int, base_version: int, data: bytes, *,
             user_id: str, email: Optional[str] = None) -> Dict[str, Any]:
        """Save ``data`` as the next version of ``copy``; a save based on an
        older version becomes version 1 of a new conflict copy. A copy's first
        save has ``base_version`` 0. The caller has already checked the job
        exists and that ``user_id`` is a signed-in person allowed on it."""
        if not user_id:
            raise MarkedCopyError("A marked copy must be saved by a signed-in person.")
        _check_pdf(data)
        data = bytes(data)
        self._check_space(len(data), job_id)
        sha = hashlib.sha256(data).hexdigest()
        copy, base_version = int(copy), int(base_version)
        conn = self._connect()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            c = conn
            latest = c.execute("SELECT MAX(version) FROM job_marked_versions WHERE job_id=? AND copy_no=?",
                               (job_id, copy)).fetchone()[0]
            # Decide first, write second: every refusal happens before the
            # file or any row exists.
            new_copy = None   # (copy_no, label, forked_from_copy, forked_from_version)
            conflict = False
            if latest is None:
                if copy != 1:
                    raise NotFound("No such marked copy.")
                if base_version != 0:
                    raise MarkedCopyError("Unknown base version.")
                version, label = 1, (filename or "drawing")
                new_copy = (1, label, None, None)
            else:
                if base_version < 0 or base_version > latest:
                    raise MarkedCopyError("Unknown base version.")
                parent = c.execute("SELECT label FROM job_marked_copies WHERE job_id=? AND copy_no=?",
                                   (job_id, copy)).fetchone()["label"]
                if base_version == latest:
                    version, label = latest + 1, parent
                else:
                    copy_no = c.execute("SELECT MAX(copy_no) FROM job_marked_copies WHERE job_id=?",
                                        (job_id,)).fetchone()[0] + 1
                    label = f"{parent} (conflict {date.today().isoformat()})"
                    new_copy = (copy_no, label, copy, base_version)
                    version, conflict, copy = 1, True, copy_no
            self._write_file(sha, data)
            ts = _now()
            if new_copy is not None:
                c.execute("INSERT INTO job_marked_copies(job_id,copy_no,label,forked_from_copy,"
                          "forked_from_version,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                          (job_id, new_copy[0], new_copy[1], new_copy[2], new_copy[3], user_id, ts))
            c.execute("INSERT INTO job_marked_versions(job_id,copy_no,version,base_version,sha256,"
                      "size_bytes,saved_by,saved_by_email,saved_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (job_id, copy, version, 0 if conflict else base_version, sha, len(data),
                       user_id, email, ts))
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()
        return {"copy": copy, "version": version, "conflict": conflict, "label": label}

    def record_sent(self, job_id: str) -> Dict[str, Any]:
        """Note which marked version is current as the job goes to AI takeoff."""
        with self._connect() as c:
            latest = self._latest(c, job_id)
            ts = _now()
            c.execute("INSERT INTO job_marked_sent(job_id,copy_no,version,sent_at) VALUES (?,?,?,?)",
                      (job_id, latest["copy_no"] if latest else None,
                       latest["version"] if latest else None, ts))
        return {"copy": latest["copy_no"] if latest else None,
                "version": latest["version"] if latest else None, "sent_at": ts}
