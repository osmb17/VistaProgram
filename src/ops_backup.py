"""PRO database backup / verify / restore, runnable inside the production image.

`scripts/` is excluded from the image (.dockerignore), so the operational
recovery steps live here:

    python -m src.ops_backup backup  --db /data/cnstruct.db --dest /data/backups
    python -m src.ops_backup verify  --db /data/cnstruct.db [--out-root /data/jobs]
    python -m src.ops_backup restore --db /data/cnstruct.db --from <backup.db>        (dry run)
    python -m src.ops_backup restore --db /data/cnstruct.db --from <backup.db> \
        [--accept-loss N] [--accept-ownership-changes M] --confirm
    python -m src.ops_backup files   --out-root /data/jobs --write <manifest.json>
    python -m src.ops_backup files   --out-root /data/jobs --compare <manifest.json>

Output is counts, schema facts and digests only: never job ids, filenames,
contents or customer identifiers.

Restore safety
--------------
* The source must be an existing, non-empty, SQLite file with the CNSTRUCT
  `jobs` schema, opened READ-ONLY (it is never created), with no pending
  `-wal`, and must pass integrity_check. Any failure: nothing is modified.
* Jobs present in the live database but not in the backup would disappear.
  The restore refuses unless `--accept-loss N` names exactly that count.
  Owned jobs whose owner would change need `--accept-ownership-changes M`.
* Writers must be stopped. CNSTRUCT_PRO_LOCKDOWN only blocks HTTP: the
  in-process extraction threads keep writing. Restore therefore requires the
  server to be running in maintenance mode (CNSTRUCT_PRO_MAINTENANCE=1: no
  database, no worker threads; it leaves a marker next to the database), or
  `--offline` when no server runs at all. On Linux it also refuses while any
  other process has the database, -wal or -shm open.
* The backup is first copied to a staging file next to the database and
  verified; the live database is copied to `<stem>.pre_restore_<ts>.db`; the
  live WAL is checkpointed (refused if a writer holds it); then the staging
  file atomically replaces the database (rename). An interruption before the
  rename leaves the live database untouched; after it, the database is the
  complete verified copy. The result is verified (count + digest) and, if
  verification fails, the previous database is put back.
* After a restore, start the app normally: startup re-applies the additive
  ownership columns.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

SQLITE_MAGIC = b"SQLite format 3\x00"
REQUIRED_JOB_COLUMNS = {"job_id", "status", "filename", "pdf_path", "out_dir", "model", "created_at"}
JOB_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,128}")
MAINTENANCE_ENV = "CNSTRUCT_PRO_MAINTENANCE"

EXIT_OK, EXIT_FAILED, EXIT_DRY_RUN, EXIT_REFUSED = 0, 1, 2, 3


class RestoreRefused(Exception):
    """Validation failed before anything was modified."""

    def __init__(self, reason: str, report: Optional[dict] = None):
        super().__init__(reason)
        self.reason = reason
        self.report = report or {}


class RestoreFailed(Exception):
    """A step after validation failed; the message says where the old data is."""


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")


def _sidecar(db: Path, suffix: str) -> Path:
    return db.with_name(db.name + suffix)


def maintenance_marker(db: Path) -> Path:
    return _sidecar(Path(db), ".maintenance")


def write_maintenance_marker(db: Path) -> None:
    maintenance_marker(db).write_text(json.dumps({"pid": os.getpid()}))


def clear_maintenance_marker(db: Path) -> None:
    try:
        maintenance_marker(db).unlink()
    except FileNotFoundError:
        pass


def _fsync(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _open_ro(path: Path, immutable: bool = False) -> sqlite3.Connection:
    """Read-only connection; never creates a missing database."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path.name}")
    uri = path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    return sqlite3.connect(uri, uri=True, timeout=30)


def _inspect(conn: sqlite3.Connection) -> Dict[str, Any]:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")} if "jobs" in tables else set()
    has_owner = {"owner_id", "owner_source"} <= cols
    owners: Dict[str, Optional[str]] = {}
    if "job_id" in cols:
        q = "SELECT job_id, owner_id FROM jobs" if has_owner else "SELECT job_id, NULL FROM jobs"
        owners = {r[0]: r[1] for r in conn.execute(q)}
    return {"integrity": integrity, "schema_ok": REQUIRED_JOB_COLUMNS <= cols,
            "has_owner_columns": has_owner, "owners": owners}


def _digest(ids) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def _counts(info: Dict[str, Any]) -> Dict[str, Any]:
    owners = info["owners"]
    out = {"integrity": info["integrity"], "schema_ok": info["schema_ok"], "jobs": len(owners),
           "has_owner_columns": info["has_owner_columns"]}
    if info["has_owner_columns"]:
        out["unclaimed_jobs"] = sum(1 for o in owners.values() if o is None)
    out["ids_failing_validation"] = sum(1 for i in owners if not JOB_ID_RE.fullmatch(i or ""))
    out["job_ids_sha256"] = _digest(owners)
    return out


def summary(db: Path) -> dict:
    """Counts and digests for a database, opened read-only (never created)."""
    conn = _open_ro(Path(db))
    try:
        return _counts(_inspect(conn))
    finally:
        conn.close()


def backup(db: Path, dest_dir: Path) -> Path:
    """Consistent single-file copy (includes committed WAL content)."""
    db, dest_dir = Path(db), Path(dest_dir)
    if not db.is_file():
        raise SystemExit(f"source database not found: {db.name}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"cnstruct_{_ts()}.db"
    src, dst = _open_ro(db), sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")    # self-contained file, no -wal
    finally:
        dst.close()
        src.close()
    _fsync(dest)
    info = summary(dest)
    if info["integrity"] != "ok" or not info["schema_ok"]:
        raise SystemExit(f"backup failed verification: integrity={info['integrity']}")
    dest.with_suffix(".json").write_text(json.dumps(info, indent=2))
    return dest


# ── restore ──────────────────────────────────────────────────────────────────

def validate_source(source: Path) -> Dict[str, Any]:
    source = Path(source)
    if not source.exists():
        raise RestoreRefused("backup source does not exist")
    if not source.is_file():
        raise RestoreRefused("backup source is not a regular file")
    if source.stat().st_size == 0:
        raise RestoreRefused("backup source is empty")
    with open(source, "rb") as fh:
        if fh.read(16) != SQLITE_MAGIC:
            raise RestoreRefused("backup source is not an SQLite database")
    wal = _sidecar(source, "-wal")
    if wal.exists() and wal.stat().st_size > 0:
        raise RestoreRefused("backup source has an un-checkpointed -wal file; "
                             "use a backup made by `ops_backup backup`")
    try:
        conn = _open_ro(source, immutable=True)
        try:
            info = _inspect(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise RestoreRefused(f"backup source is unreadable ({type(exc).__name__})")
    if info["integrity"] != "ok":
        raise RestoreRefused("backup source failed integrity_check")
    if not info["schema_ok"]:
        raise RestoreRefused("backup source does not have the CNSTRUCT jobs schema")
    return info


def _inspect_live(db: Path) -> Optional[Dict[str, Any]]:
    """None when there is no live database; {'readable': False} when unreadable."""
    if not db.exists():
        return None
    try:
        conn = _open_ro(db)
        try:
            info = _inspect(conn)
        finally:
            conn.close()
        info["readable"] = True
        return info
    except sqlite3.DatabaseError:
        return {"readable": False}


def plan(live: Optional[Dict[str, Any]], src: Dict[str, Any]) -> Dict[str, Any]:
    s_own = src["owners"]
    out: Dict[str, Any] = {"backup_jobs": len(s_own)}
    if live is None:
        out.update(current_jobs=0, live_database="absent", jobs_lost=0, owned_jobs_lost=0,
                   unclaimed_jobs_lost=0, ownership_changes=0, jobs_added=len(s_own))
        return out
    if not live.get("readable"):
        out.update(current_jobs=None, live_database="unreadable", jobs_lost="unknown",
                   owned_jobs_lost="unknown", unclaimed_jobs_lost="unknown",
                   ownership_changes="unknown", jobs_added="unknown")
        return out
    l_own = live["owners"]
    lost = set(l_own) - set(s_own)
    owned_lost = sum(1 for j in lost if l_own[j] is not None)
    changed = sum(1 for j in set(l_own) & set(s_own)
                  if l_own[j] is not None and s_own.get(j) != l_own[j])
    out.update(current_jobs=len(l_own), live_database="ok" if live["integrity"] == "ok" else "damaged",
               jobs_lost=len(lost), owned_jobs_lost=owned_lost,
               unclaimed_jobs_lost=len(lost) - owned_lost, ownership_changes=changed,
               jobs_added=len(set(s_own) - set(l_own)))
    return out


def _other_holders(db: Path) -> Optional[list]:
    """PIDs of other processes holding the db/-wal/-shm open (None: cannot tell)."""
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    targets = {str(p.resolve()) for p in (db, _sidecar(db, "-wal"), _sidecar(db, "-shm"))}
    me, holders = os.getpid(), []
    for d in proc.iterdir():
        if not d.name.isdigit() or int(d.name) == me:
            continue
        try:
            for fd in (d / "fd").iterdir():
                try:
                    if os.readlink(fd) in targets:
                        holders.append(int(d.name))
                        break
                except OSError:
                    continue
        except OSError:
            continue
    return sorted(holders)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def check_writers(db: Path, offline: bool) -> Dict[str, Any]:
    holders = _other_holders(db)
    if holders:
        raise RestoreRefused(f"{len(holders)} other process(es) have the live database open "
                             f"(pids {holders}); stop all writers first")
    info: Dict[str, Any] = {"open_file_scan": "clean" if holders == [] else "unavailable"}
    if offline:
        info["writers"] = "offline (operator: no server process running)"
        return info
    marker = maintenance_marker(db)
    if not marker.exists():
        raise RestoreRefused("server is not in maintenance mode: set CNSTRUCT_PRO_MAINTENANCE=1 "
                             "and wait for the restart (CNSTRUCT_PRO_LOCKDOWN does NOT stop "
                             "background writers), or use --offline with no server running")
    try:
        pid = int(json.loads(marker.read_text())["pid"])
    except Exception:
        raise RestoreRefused("maintenance marker is unreadable")
    if not _pid_alive(pid):
        raise RestoreRefused("maintenance marker is stale (its server is not running)")
    info["writers"] = "maintenance mode (server running without database or workers)"
    return info


def _enforce(p: Dict[str, Any], accept_loss: Optional[str], accept_changes: Optional[str]) -> None:
    def check(actual, given, flag, what):
        if actual == "unknown":
            if given != "unknown":
                raise RestoreRefused(f"live database is unreadable, so {what} cannot be counted; "
                                     f"re-run with {flag} unknown", p)
            return
        if given is None:
            if actual:
                raise RestoreRefused(f"{actual} {what}; re-run with {flag} {actual}", p)
            return
        if given != str(actual):
            raise RestoreRefused(f"{flag} {given} does not match the actual count ({actual})", p)
    check(p["jobs_lost"], accept_loss, "--accept-loss", "job(s) would disappear")
    check(p["ownership_changes"], accept_changes, "--accept-ownership-changes",
          "owned job(s) would change owner")


def _copy_db(src_conn: sqlite3.Connection, dest: Path) -> None:
    dst = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
    _fsync(dest)


def restore(db: Path, source: Path, *, accept_loss: Optional[str] = None,
            accept_ownership_changes: Optional[str] = None, offline: bool = False,
            confirm: bool = False) -> Dict[str, Any]:
    db, source = Path(db), Path(source)
    src = validate_source(source)                      # 1. source (read-only)
    live = _inspect_live(db)                           # 2. what would be lost
    p = plan(live, src)
    _enforce(p, accept_loss, accept_ownership_changes)
    try:                                               # 3. writers stopped
        writers = check_writers(db, offline)
    except RestoreRefused as exc:
        exc.report = p
        raise
    report: Dict[str, Any] = {"plan": p, **writers}
    if not confirm:
        report["dry_run"] = True
        return report

    ts = _ts()
    stage = _sidecar(db, f".restore_staging_{ts}")
    keep = db.with_name(f"{db.stem}.pre_restore_{ts}.db")
    expected = _digest(src["owners"])
    try:                                               # 4. staged, verified copy
        sconn = _open_ro(source, immutable=True)
        try:
            _copy_db(sconn, stage)
        finally:
            sconn.close()
        staged = summary(stage)
        if staged["integrity"] != "ok" or staged["job_ids_sha256"] != expected:
            raise RestoreFailed("staged copy failed verification; live database untouched")

        if db.exists():                                # 5. keep the current database
            try:
                lconn = _open_ro(db)
                try:
                    _copy_db(lconn, keep)
                finally:
                    lconn.close()
            except sqlite3.DatabaseError:
                shutil.copy2(db, keep)                 # unreadable: raw copy of every file
                for suf in ("-wal", "-shm"):
                    if _sidecar(db, suf).exists():
                        shutil.copy2(_sidecar(db, suf), _sidecar(keep, suf))
                report["pre_restore_copy"] = "raw"
            if _sidecar(db, "-journal").exists():
                raise RestoreFailed("live database has a hot rollback journal; live database untouched")
            try:                                       # 6. fold the live WAL in
                c = sqlite3.connect(str(db), timeout=5)
                try:
                    busy = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
                finally:
                    c.close()
                if busy:
                    raise RestoreFailed("a writer holds the live WAL; live database untouched")
            except sqlite3.DatabaseError:
                pass                                   # damaged; raw copy above has the WAL
            wal = _sidecar(db, "-wal")
            if wal.exists() and wal.stat().st_size > 0 and report.get("pre_restore_copy") != "raw":
                raise RestoreFailed("live WAL still has data; live database untouched")
            for suf in ("-wal", "-shm"):               # stale sidecars must not touch the new file
                if _sidecar(db, suf).exists():
                    os.replace(_sidecar(db, suf), _sidecar(keep, suf + ".old"))
    except BaseException:
        if stage.exists():
            stage.unlink()
        raise

    os.replace(stage, db)                              # 7. atomic switch
    try:
        dfd = os.open(str(db.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass

    after = summary(db)                                # 8. verify
    if after["integrity"] != "ok" or after["job_ids_sha256"] != expected or after["jobs"] != len(src["owners"]):
        if keep.exists():
            back = _sidecar(db, f".rollback_{ts}")
            shutil.copy2(keep, back)
            os.replace(back, db)
        raise RestoreFailed(f"restore verification failed; previous database put back from {keep.name}")
    report.update(restored=True, previous_saved_as=keep.name if keep.exists() else None, result=after)
    return report


def files_manifest(out_root: Path) -> dict:
    digest, count, size = hashlib.sha256(), 0, 0
    for p in sorted(Path(out_root).rglob("*")):
        if p.is_file():
            rel = p.relative_to(out_root).as_posix()
            data = p.read_bytes()
            digest.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
            count, size = count + 1, size + len(data)
    return {"files": count, "bytes": size, "sha256": digest.hexdigest()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m src.ops_backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup"); b.add_argument("--db", type=Path, required=True)
    b.add_argument("--dest", type=Path, required=True)
    v = sub.add_parser("verify"); v.add_argument("--db", type=Path, required=True)
    v.add_argument("--out-root", type=Path)
    r = sub.add_parser("restore"); r.add_argument("--db", type=Path, required=True)
    r.add_argument("--from", dest="source", type=Path, required=True)
    r.add_argument("--accept-loss", metavar="N")
    r.add_argument("--accept-ownership-changes", metavar="M")
    r.add_argument("--offline", action="store_true",
                   help="no server process is running (local / volume recovery only)")
    r.add_argument("--confirm", action="store_true")
    f = sub.add_parser("files"); f.add_argument("--out-root", type=Path, required=True)
    g = f.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", type=Path); g.add_argument("--compare", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "backup":
        dest = backup(a.db, a.dest)
        print(json.dumps({"backup": dest.name, **summary(dest)}))
    elif a.cmd == "verify":
        try:
            out = summary(a.db)
        except FileNotFoundError as exc:
            print(json.dumps({"error": str(exc)})); return EXIT_FAILED
        if a.out_root:
            out["files"] = files_manifest(a.out_root)
        print(json.dumps(out))
        return 0 if out["integrity"] == "ok" else EXIT_FAILED
    elif a.cmd == "restore":
        try:
            rep = restore(a.db, a.source, accept_loss=a.accept_loss,
                          accept_ownership_changes=a.accept_ownership_changes,
                          offline=a.offline, confirm=a.confirm)
        except RestoreRefused as exc:
            print(json.dumps({"refused": exc.reason, **({"plan": exc.report} if exc.report else {}),
                              "live_database_modified": False}))
            return EXIT_REFUSED
        except RestoreFailed as exc:
            print(json.dumps({"failed": str(exc)}))
            return EXIT_FAILED
        print(json.dumps(rep))
        if rep.get("dry_run"):
            print("dry run: nothing changed; re-run with --confirm to restore", file=sys.stderr)
            return EXIT_DRY_RUN
    elif a.cmd == "files":
        m = files_manifest(a.out_root)
        if a.write:
            a.write.write_text(json.dumps(m))
            print(json.dumps(m))
        else:
            expected = json.loads(a.compare.read_text())
            same = expected == m
            print(json.dumps({"match": same, **m}))
            return 0 if same else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
