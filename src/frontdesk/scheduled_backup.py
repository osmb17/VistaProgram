"""Scheduled Front Desk backups, run inside the PRO API process.

Started only when Front Desk itself is enabled (src/cnstruct_api.py), so it is
dormant while the feature is off. Every run:

* skips quietly if ``frontdesk.db`` does not exist yet;
* takes a consistent, verified, owner-only copy with ``backup.backup``
  (0600 file, 0700 folder) into ``<db dir>/backups/frontdesk/``, which also
  copies the marked-copy files that folder's ``frontdesk_marked/`` does not
  have yet;
* skips the database copy when nothing changed since the newest backup
  (same order, audit, attachment and marked-copy digests: ``_DIGEST_KEYS``),
  so identical copies do not pile up. Such a run still copies any marked
  file the backup folder lacks (status ``marked_files_copied``) and is
  ``unhealthy`` (ERROR) when a live original or marked file, or a backed-up
  marked copy, is missing or damaged; only a clean run is ``unchanged``;
* logs counts and digests only: never order content, names, addresses or
  file names.

It never deletes anything: no rotation, no pruning. How long backups are kept
is a retention decision for the owner (docs/FRONTDESK_FOUNDATION.md).

Settings (server env):
* ``CNSTRUCT_FRONTDESK_BACKUP_HOURS``: interval, default 24; ``0`` turns the
  schedule off.
* ``CNSTRUCT_FRONTDESK_BACKUP_DIR``: destination, default
  ``<db dir>/backups/frontdesk``.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from . import backup as fb

log = logging.getLogger("cnstruct.frontdesk.backup")

DEFAULT_HOURS = 24.0
FIRST_RUN_DELAY_S = 10 * 60      # let a fresh deploy settle first
_DIGEST_KEYS = ("order_ids_sha256", "audit_sha256", "attachments_sha256", "audit_max_seq",
                "sources_sha256", "inbound_sha256", "pro_links_sha256",
                "read_jobs_sha256", "page_reads_sha256", "marked_versions_sha256")


def backup_dir(db: Path) -> Path:
    env = os.getenv("CNSTRUCT_FRONTDESK_BACKUP_DIR", "").strip()
    return Path(env) if env else Path(db).parent / "backups" / "frontdesk"


def interval_hours() -> float:
    raw = os.getenv("CNSTRUCT_FRONTDESK_BACKUP_HOURS", "").strip()
    if not raw:
        return DEFAULT_HOURS
    try:
        return max(0.0, float(raw))
    except ValueError:
        log.warning("CNSTRUCT_FRONTDESK_BACKUP_HOURS is not a number; using %s", DEFAULT_HOURS)
        return DEFAULT_HOURS


def _newest_summary(dest: Path) -> Optional[Dict[str, Any]]:
    js = sorted(dest.glob("frontdesk_*.json"))
    if not js:
        return None
    try:
        return json.loads(js[-1].read_text())
    except (OSError, ValueError):
        return None


def run_once(db: Path, dest: Optional[Path] = None) -> Dict[str, Any]:
    """One scheduled backup. Returns a counts-only report (also logged)."""
    db = Path(db)
    dest = Path(dest) if dest else backup_dir(db)
    if not db.is_file():
        return {"status": "skipped", "reason": "no Front Desk database yet"}
    dest.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(dest, 0o700)
    lock_path = dest / ".backup.lock"
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "skipped", "reason": "another backup is running"}
        now = fb.summary(db)
        last = _newest_summary(dest)
        if last and all(last.get(k) == now.get(k) for k in _DIGEST_KEYS):
            # No new database copy, but never "unchanged" without checking: the
            # marked files live outside the database, so copy any the backup
            # folder still lacks (a copy that failed before is retried here)
            # and report damage to the live files or the backed-up copies.
            sync = fb.sync_marked_files(db, dest)
            bad = (not fb.healthy(now) or sync["backup_marked_files_missing"]
                   or sync["backup_marked_files_mismatched"])
            status = ("unhealthy" if bad else
                      "marked_files_copied" if sync["marked_files_copied"] else "unchanged")
            return {"status": status, **_counts_only(now), **sync}
        out = fb.backup(db, dest)
        info = json.loads(out.with_suffix(".json").read_text())
        status = "ok" if fb.healthy(info) else "attachments_mismatched"
        kept = sorted(dest.glob("frontdesk_*.db"))
        return {"status": status, "backup": out.name, **_counts_only(info),
                "backups_kept": len(kept), "backups_bytes": sum(p.stat().st_size for p in kept)}
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _counts_only(info: Dict[str, Any]) -> Dict[str, Any]:
    return {k: info.get(k) for k in ("integrity", "orders", "audit_events", "attachments",
                                     "attachments_bytes", "attachments_mismatched",
                                     "marked_versions", "marked_bytes_total",
                                     "marked_files_missing", "marked_files_mismatched")}


def _log(report: Dict[str, Any]) -> None:
    level = (logging.INFO if report.get("status") in {"ok", "unchanged", "skipped", "marked_files_copied"}
             else logging.ERROR)
    log.log(level, "frontdesk scheduled backup %s", json.dumps(report, sort_keys=True))


def start(db: Path, *, stop: Optional[threading.Event] = None,
          first_delay_s: float = FIRST_RUN_DELAY_S) -> Optional[threading.Thread]:
    """Start the daemon thread; None when the schedule is turned off."""
    hours = interval_hours()
    if hours <= 0:
        log.info("frontdesk scheduled backup: off (CNSTRUCT_FRONTDESK_BACKUP_HOURS=0)")
        return None
    stop = stop or threading.Event()

    def loop() -> None:
        wait = first_delay_s
        while not stop.wait(wait):
            try:
                _log(run_once(db))
            except Exception as exc:      # never let the schedule die; no content logged
                _log({"status": "failed", "error": type(exc).__name__})
            wait = hours * 3600.0

    t = threading.Thread(target=loop, name="frontdesk-backup", daemon=True)
    t.start()
    log.info("frontdesk scheduled backup: every %sh into %s", hours, backup_dir(db))
    return t
