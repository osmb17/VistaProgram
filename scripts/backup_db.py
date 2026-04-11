#!/usr/bin/env python3
"""
backup_db.py — SQLite hot-backup for Cnstruct
==============================================
Safely copies the live SQLite database to a timestamped backup file
using the built-in sqlite3.backup() API (online backup — no lock contention,
works while the app is running with WAL mode).

Usage
-----
  # One-shot:
  python scripts/backup_db.py

  # Via cron (daily at 2am):
  0 2 * * * /usr/local/bin/python /app/scripts/backup_db.py

  # Via docker-compose (add to the backup service's command).

Environment variables
---------------------
  CNSTRUCT_DB_PATH        Source database path (default: out/cnstruct/cnstruct.db)
  CNSTRUCT_BACKUP_DIR     Backup destination directory (default: out/cnstruct/backups)
  CNSTRUCT_BACKUP_KEEP    Number of backups to retain (default: 14)

Exit codes
----------
  0  Backup succeeded.
  1  Backup failed (source DB missing, disk full, permission error, etc.).
"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


def main() -> None:
    db_path = Path(os.getenv("CNSTRUCT_DB_PATH", "out/cnstruct/cnstruct.db"))
    backup_dir = Path(os.getenv("CNSTRUCT_BACKUP_DIR", "out/cnstruct/backups"))
    keep = int(os.getenv("CNSTRUCT_BACKUP_KEEP", "14"))

    if not db_path.exists():
        print(f"[backup] ERROR: source DB not found: {db_path}", file=sys.stderr)
        sys.exit(1)

    backup_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"cnstruct_{ts}.db"

    # sqlite3.backup() is the recommended online backup API.
    # It works with WAL-mode databases and won't block readers/writers.
    try:
        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    except Exception as exc:
        print(f"[backup] ERROR: backup failed: {exc}", file=sys.stderr)
        # Remove partial backup file
        if dest.exists():
            dest.unlink(missing_ok=True)
        sys.exit(1)

    size_kb = dest.stat().st_size // 1024
    print(f"[backup] OK  {dest.name}  ({size_kb} KB)")

    # ── Rotate old backups ────────────────────────────────────────────────────
    all_backups = sorted(backup_dir.glob("cnstruct_*.db"), key=lambda p: p.name)
    to_delete = all_backups[:-keep] if len(all_backups) > keep else []
    for old in to_delete:
        try:
            old.unlink()
            print(f"[backup] Removed old backup: {old.name}")
        except Exception as exc:
            print(f"[backup] WARNING: could not remove {old.name}: {exc}", file=sys.stderr)

    print(f"[backup] Retained {min(len(all_backups), keep)} backup(s) in {backup_dir}")


if __name__ == "__main__":
    main()
