from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


class JobStore:
    """
    Lightweight SQLite metadata store for Cnstruct web jobs.

    Why this exists:
    - JSON status files are easy to lose/overwrite and hard to query.
    - We need stable job state for API polling, retries, and addendum comparison.
    - SQLite keeps setup simple while preserving transactional updates.
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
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

    def create_job(
        self,
        job_id: str,
        filename: str,
        pdf_path: str,
        out_dir: str,
        model: str,
        ocr: bool,
        pages: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        pages_json = json.dumps(pages) if pages else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (job_id, status, message, filename, pdf_path, out_dir, model, ocr, pages_json)
                VALUES (?, 'queued', 'Queued for processing', ?, ?, ?, ?, ?, ?)
                """,
                (job_id, filename, pdf_path, out_dir, model, 1 if ocr else 0, pages_json),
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

    def list_jobs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                ORDER BY datetime(updated_at) DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["ocr"] = bool(d.get("ocr", 0))
            d["pages"] = json.loads(d["pages_json"]) if d.get("pages_json") else None
            out.append(d)
        return out

    def append_chat(self, job_id: str, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_log (job_id, role, content)
                VALUES (?, ?, ?)
                """,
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
        # Return oldest->newest for prompt order stability.
        return [dict(r) for r in reversed(rows)]

    def save_addendum_summary(self, old_job_id: str, new_job_id: str, summary: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO addendum_runs (old_job_id, new_job_id, summary_json)
                VALUES (?, ?, ?)
                """,
                (old_job_id, new_job_id, json.dumps(summary)),
            )

