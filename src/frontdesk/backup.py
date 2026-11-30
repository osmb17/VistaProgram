"""Front Desk database backup / verify / restore (frontdesk.db).

Companion to ``src/ops_backup.py`` (which covers ``cnstruct.db`` only) and
built on the same safety primitives. Runnable in the production image:

    python -m src.frontdesk.backup backup  --db /data/frontdesk.db --dest /data/backups
    python -m src.frontdesk.backup verify  --db /data/frontdesk.db
    python -m src.frontdesk.backup restore --db /data/frontdesk.db --from <backup.db>   (dry run)
    python -m src.frontdesk.backup restore --db /data/frontdesk.db --from <backup.db> \\
        [--accept-order-loss N] [--accept-audit-loss M] [--offline] --confirm

What a backup contains: the whole database — every order draft (including
original order text and contact details) and the complete append-only audit
history. It is therefore customer data:

* backup files, their ``.json`` summaries, staging and pre-restore copies are
  created owner-only (0600); a backup directory this tool creates is 0700;
* output (stdout, summaries, exceptions) is counts, schema facts and SHA-256
  digests only — never order ids, names, contact details or order text.

Marked copies (Markup) keep their PDF bytes outside the database, one
write-once file per SHA-256 in ``frontdesk_marked/`` beside it
(``marked_copies.default_marked_dir``). A backup copies the files its rows
name into ``<dest>/frontdesk_marked/`` (0700, files 0600), only those the
folder does not have yet, each re-hashed before it gets its name. Nothing in
either folder is ever replaced or deleted. A restore puts back the database
only; it never touches the marked files.

Restore safety (nothing is modified until every check passes):

* the source must be an existing, non-empty SQLite file with the Front Desk
  schema and append-only audit triggers, opened read-only, with no pending
  ``-wal``, passing ``integrity_check``;
* orders in the live database that are missing from the backup, and audit
  events the backup does not have, would be lost. The restore refuses unless
  ``--accept-order-loss N`` / ``--accept-audit-loss M`` name exactly those
  counts. Losing audit history is never silent;
* writers must be stopped: no other process may hold the database files open
  (Linux /proc scan), and the PRO server must be in maintenance mode (marker
  next to the sibling ``cnstruct.db``, which never opens frontdesk.db) or the
  operator passes ``--offline`` with no server running;
* the backup is staged next to the database and verified, the live database
  is kept as ``frontdesk.pre_restore_<ts>.db``, then the staged file
  atomically replaces it; the result is verified and on failure the previous
  database is put back.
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
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .. import ops_backup as ob
from ..ops_backup import RestoreFailed, RestoreRefused
from .marked_copies import default_marked_dir

ORDER_COLUMNS = {"order_id", "status", "version", "draft_json", "issues_json", "created_at",
                 "updated_at", "created_by", "approved_by", "approved_at"}
AUDIT_COLUMNS = {"seq", "order_id", "at", "actor", "action", "from_status", "to_status", "details_json"}
AUDIT_TRIGGERS = {"fd_audit_no_update", "fd_audit_no_delete"}
MAIN_DB_NAME = "cnstruct.db"

EXIT_OK, EXIT_FAILED, EXIT_DRY_RUN, EXIT_REFUSED = ob.EXIT_OK, ob.EXIT_FAILED, ob.EXIT_DRY_RUN, ob.EXIT_REFUSED


# ── owner-only files ─────────────────────────────────────────────────────────

def _private_new(path: Path) -> None:
    """Create ``path`` empty with mode 0600 before SQLite writes to it."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)


def _write_private_text(path: Path, text: str) -> None:
    _private_new(path)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _copy_private(src_conn: sqlite3.Connection, dest: Path) -> None:
    """Consistent single-file copy via the SQLite backup API, mode 0600."""
    _private_new(dest)
    dst = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")    # self-contained, no -wal
    finally:
        dst.close()
    os.chmod(dest, 0o600)
    ob._fsync(dest)


# ── inspection (counts + digests only) ───────────────────────────────────────

def _inspect(conn: sqlite3.Connection) -> Dict[str, Any]:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    objs = {(r[0], r[1]) for r in conn.execute("SELECT type, name FROM sqlite_master")}
    tables = {n for t, n in objs if t == "table"}
    triggers = {n for t, n in objs if t == "trigger"}
    ocols = {r[1] for r in conn.execute("PRAGMA table_info(fd_orders)")} if "fd_orders" in tables else set()
    acols = {r[1] for r in conn.execute("PRAGMA table_info(fd_audit)")} if "fd_audit" in tables else set()
    schema_ok = ORDER_COLUMNS <= ocols and AUDIT_COLUMNS <= acols and AUDIT_TRIGGERS <= triggers
    orders: Dict[str, int] = {}
    statuses: Dict[str, int] = {}
    audit: Dict[int, str] = {}
    if schema_ok:
        for oid, status, ver in conn.execute("SELECT order_id, status, version FROM fd_orders"):
            orders[oid] = ver
            statuses[status] = statuses.get(status, 0) + 1
        for seq, oid, action, at in conn.execute("SELECT seq, order_id, action, at FROM fd_audit"):
            audit[seq] = hashlib.sha256(f"{seq}\0{oid}\0{action}\0{at}".encode()).hexdigest()
    # Original email attachments (counts + digests only, never content or
    # names). Each file is re-hashed against the SHA-256 recorded at intake,
    # so a backup also proves the originals are byte-for-byte intact.
    attachments: Dict[str, str] = {}
    att_bytes = 0
    att_mismatched = 0
    if "fd_attachments" in tables:
        for oid, idx, sha, data in conn.execute(
                "SELECT order_id, idx, sha256, data FROM fd_attachments"):
            blob = bytes(data or b"")
            att_bytes += len(blob)
            if hashlib.sha256(blob).hexdigest() != sha:
                att_mismatched += 1
            attachments[f"{oid}#{idx}"] = sha
    # Added customer communications (Source & Communication History):
    # counts + digests only; each text re-hashed against its stored hash.
    sources: Dict[str, str] = {}
    src_mismatched = 0
    if "fd_sources" in tables:
        for sid, body, sha in conn.execute("SELECT source_id, body, body_sha256 FROM fd_sources"):
            if hashlib.sha256((body or "").encode("utf-8")).hexdigest() != sha:
                src_mismatched += 1
            sources[sid] = sha
    # Original mailbox messages (.eml), same rule: counts + digests only.
    inbound: Dict[str, str] = {}
    in_bytes = 0
    in_mismatched = 0
    if "fd_inbound" in tables:
        for box, pid, sha, data in conn.execute(
                "SELECT mailbox, provider_id, raw_sha256, raw FROM fd_inbound"):
            if data is not None:
                blob = bytes(data)
                in_bytes += len(blob)
                if hashlib.sha256(blob).hexdigest() != sha:
                    in_mismatched += 1
            inbound[f"{box}#{pid}"] = sha
    # Send to PRO Takeoff links (order, attachment, PRO job): digests only.
    # A link from a marked copy also hashes its source (copy, version). A
    # link from the original (both NULL, and every row of a database from
    # before marked copies, which has no source columns) hashes exactly as
    # it always has, so older backups and digests stay comparable.
    pro_links: Dict[str, str] = {}
    if "fd_pro_links" in tables:
        lcols = {r[1] for r in conn.execute("PRAGMA table_info(fd_pro_links)")}
        source = ", ".join(col if col in lcols else "NULL" for col in ("source_copy", "source_version"))
        for lid, oid, idx, sha, status, job, copy, version in conn.execute(
                "SELECT link_id, order_id, attachment_idx, attachment_sha256, status, pro_job_id, "
                f"{source} FROM fd_pro_links"):
            text = f"{oid}\0{idx}\0{sha}\0{status}\0{job}"
            if copy is not None or version is not None:
                text += f"\0{copy}\0{version}"
            pro_links[lid] = hashlib.sha256(text.encode()).hexdigest()
    # Marked copies: one write-once row per saved version. Its bytes are a
    # file named by its SHA-256 outside the database (summary re-hashes it).
    marked: Dict[str, str] = {}
    marked_sizes: Dict[Any, int] = {}          # one size per distinct file
    if "fd_marked_versions" in tables:
        for oid, idx, copy, ver, sha, size in conn.execute(
                "SELECT order_id, attachment_idx, copy_no, version, sha256, size_bytes "
                "FROM fd_marked_versions"):
            marked[f"{oid}:{idx}:{copy}:{ver}"] = sha
            marked_sizes[sha] = int(size or 0)
    # AI page reading: read jobs (state and cost: today's budget is computed
    # from them) and stored page readings. Digests only, no page content.
    read_jobs: Dict[str, str] = {}
    read_cost = 0.0
    if "fd_read_jobs" in tables:
        for jid, oid, status, cost in conn.execute("SELECT job_id, order_id, status, cost_usd FROM fd_read_jobs"):
            read_jobs[jid] = hashlib.sha256(f"{oid}\0{status}\0{cost}".encode()).hexdigest()
            read_cost += float(cost or 0.0)
    page_reads: Dict[str, str] = {}
    if "fd_page_reads" in tables:
        for key, reading in conn.execute("SELECT cache_key, reading_json FROM fd_page_reads"):
            page_reads[key] = hashlib.sha256(str(reading).encode()).hexdigest()
    return {"integrity": integrity, "schema_ok": schema_ok, "orders": orders,
            "pro_links": pro_links, "read_jobs": read_jobs, "read_cost_usd": round(read_cost, 4),
            "page_reads": page_reads,
            "statuses": statuses, "audit": audit, "attachments": attachments,
            "attachments_bytes": att_bytes, "attachments_mismatched": att_mismatched,
            "sources": sources, "sources_mismatched": src_mismatched,
            "inbound": inbound, "inbound_bytes": in_bytes, "inbound_mismatched": in_mismatched,
            "marked_versions": marked, "marked_sizes": marked_sizes}


def _digest(items) -> str:
    return hashlib.sha256("\n".join(sorted(map(str, items))).encode()).hexdigest()


def _counts(info: Dict[str, Any]) -> Dict[str, Any]:
    return {"integrity": info["integrity"], "schema_ok": info["schema_ok"],
            "orders": len(info["orders"]), "orders_by_status": dict(sorted(info["statuses"].items())),
            "audit_events": len(info["audit"]), "audit_max_seq": max(info["audit"], default=0),
            "order_ids_sha256": _digest(info["orders"]),
            "audit_sha256": _digest(info["audit"].values()),
            "attachments": len(info.get("attachments", {})),
            "attachments_bytes": info.get("attachments_bytes", 0),
            "attachments_mismatched": info.get("attachments_mismatched", 0),
            "attachments_sha256": _digest(f"{k}={v}" for k, v in info.get("attachments", {}).items()),
            "sources": len(info.get("sources", {})),
            "sources_mismatched": info.get("sources_mismatched", 0),
            "sources_sha256": _digest(f"{k}={v}" for k, v in info.get("sources", {}).items()),
            "inbound": len(info.get("inbound", {})),
            "inbound_bytes": info.get("inbound_bytes", 0),
            "inbound_mismatched": info.get("inbound_mismatched", 0),
            "inbound_sha256": _digest(f"{k}={v}" for k, v in info.get("inbound", {}).items()),
            "pro_links": len(info.get("pro_links", {})),
            "pro_links_sha256": _digest(f"{k}={v}" for k, v in info.get("pro_links", {}).items()),
            "read_jobs": len(info.get("read_jobs", {})),
            "read_jobs_sha256": _digest(f"{k}={v}" for k, v in info.get("read_jobs", {}).items()),
            "read_cost_usd": info.get("read_cost_usd", 0.0),
            "page_reads": len(info.get("page_reads", {})),
            "page_reads_sha256": _digest(f"{k}={v}" for k, v in info.get("page_reads", {}).items()),
            "marked_versions": len(info.get("marked_versions", {})),
            "marked_versions_sha256": _digest(f"{k}={v}"
                                              for k, v in info.get("marked_versions", {}).items()),
            # storage the marked copies take: identical saves share one file
            "marked_bytes_total": sum(info.get("marked_sizes", {}).values())}


# ── marked-copy files (outside the database) ─────────────────────────────────

_SHA256_NAME = re.compile(r"[0-9a-f]{64}")


def _is_sha256(value: Any) -> bool:
    """A file name the store can have written; anything else never becomes a path."""
    return isinstance(value, str) and _SHA256_NAME.fullmatch(value) is not None


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _marked_files(shas: Iterable[Any], files_dir: Path) -> Dict[str, int]:
    """Re-hash each marked-copy file the rows name, once per distinct file.

    Missing: no ``<sha256>.pdf`` in ``files_dir`` (a row whose hash is not a
    SHA-256 can have no file). Mismatched: the file's bytes do not hash to
    its name, or it cannot be read."""
    missing = mismatched = 0
    for sha in set(shas):
        path = files_dir / f"{sha}.pdf" if _is_sha256(sha) else None
        if path is None or not path.is_file():
            missing += 1
            continue
        try:
            same = _file_sha256(path) == sha
        except OSError:
            same = False
        if not same:
            mismatched += 1
    return {"marked_files_missing": missing, "marked_files_mismatched": mismatched}


def marked_shas(db: Path) -> List[str]:
    """The marked-copy file names (SHA-256) that ``db``'s rows refer to,
    distinct and sorted. Read-only; ``[]`` for a database from before
    marked copies."""
    conn = ob._open_ro(Path(db))
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='fd_marked_versions'").fetchone() is None:
            return []
        return sorted({sha for (sha,) in conn.execute("SELECT DISTINCT sha256 FROM fd_marked_versions")
                       if _is_sha256(sha)})
    finally:
        conn.close()


def _copy_marked_files(shas: Iterable[Any], src_dir: Path, dest_dir: Path) -> int:
    """Copy each named marked-copy file that ``dest_dir`` does not have yet.

    The files are write-once and named by their SHA-256, so a file already in
    ``dest_dir`` is never copied again or replaced (a damaged one stays as it
    is and ``summary`` reports it), and nothing in either folder is moved or
    deleted. Each copy goes to a temporary name in ``dest_dir``, is fsynced
    and re-hashed from disk, and gets its name only when its bytes hash to
    it. A refused or unfinished copy is that temporary file, removed here.
    A file not copied for any reason (absent or damaged at the source,
    unreadable, disk full) is then missing from ``dest_dir``, so the
    backup's summary counts it in ``marked_files_missing``: never silent.
    Returns how many files this call copied."""
    names = sorted({sha for sha in shas if _is_sha256(sha)})
    if not names:
        return 0
    try:
        dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(dest_dir, 0o700)
    except OSError:
        return 0                     # no folder: the summary counts every file as missing
    copied = 0
    for sha in names:
        final, source = dest_dir / f"{sha}.pdf", src_dir / f"{sha}.pdf"
        if final.exists() or not source.is_file():
            continue
        tmp = ""
        try:
            fd, tmp = tempfile.mkstemp(dir=dest_dir, prefix=".copy-", suffix=".part")   # 0600
            with os.fdopen(fd, "wb") as out, open(source, "rb") as inp:
                shutil.copyfileobj(inp, out, 1 << 20)
                out.flush()
                os.fsync(out.fileno())
            if _file_sha256(Path(tmp)) == sha and not final.exists():
                os.chmod(tmp, 0o600)
                os.replace(tmp, final)
                copied += 1
        except OSError:
            pass                     # not copied: the summary counts it as missing
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)       # this call's own temporary copy, never a backup file
    return copied


def sync_marked_files(db: Path, dest_dir: Path) -> Dict[str, int]:
    """Bring ``<dest_dir>/frontdesk_marked/`` up to date with the files
    ``db``'s rows name, without a new database copy: copies only the missing
    ones (re-hashed, never replacing), then re-hashes what the folder holds
    for those rows. Used when nothing else changed, so a copy that failed
    earlier is retried. Counts only."""
    shas = marked_shas(db)
    folder = default_marked_dir(Path(dest_dir) / "frontdesk.db")
    copied = _copy_marked_files(shas, default_marked_dir(Path(db)), folder)
    check = _marked_files(shas, folder)
    return {"marked_files_copied": copied,
            "backup_marked_files_missing": check["marked_files_missing"],
            "backup_marked_files_mismatched": check["marked_files_mismatched"]}


def healthy(c: Dict[str, Any]) -> bool:
    """Integrity, schema, every stored original matching its intake hash, and
    every marked-copy file present and matching its name."""
    return (c["integrity"] == "ok" and bool(c["schema_ok"]) and c.get("attachments_mismatched", 0) == 0
            and c.get("sources_mismatched", 0) == 0 and c.get("inbound_mismatched", 0) == 0
            and c.get("marked_files_missing", 0) == 0 and c.get("marked_files_mismatched", 0) == 0)


def _summarize(info: Dict[str, Any], marked_dir: Path) -> Dict[str, Any]:
    return {**_counts(info), **_marked_files(info["marked_versions"].values(), marked_dir)}


def summary(db: Path) -> Dict[str, Any]:
    """Counts and digests of ``db``, plus a re-hash of the marked-copy files
    its rows name, looked for beside it (``default_marked_dir``)."""
    db = Path(db)
    conn = ob._open_ro(db)
    try:
        info = _inspect(conn)
    finally:
        conn.close()
    return _summarize(info, default_marked_dir(db))


# ── backup ───────────────────────────────────────────────────────────────────

def backup(db: Path, dest_dir: Path) -> Path:
    """Consistent copy of drafts + audit history, verified, owner-only.

    Safe while the API is writing: the SQLite backup API copies a single
    committed snapshot (readers never see a half-applied transaction).

    The marked-copy files that snapshot's rows name are copied from beside
    ``db`` into ``<dest_dir>/frontdesk_marked/`` when that folder does not
    have them yet (``_copy_marked_files``), so the backup's own summary
    (written next to it, equal to ``summary(<backup>)``) checks the copies."""
    db, dest_dir = Path(db), Path(dest_dir)
    if not db.is_file():
        raise FileNotFoundError("Front Desk database not found")
    if not dest_dir.exists():
        dest_dir.mkdir(parents=True, mode=0o700)
    if not dest_dir.is_dir():
        raise NotADirectoryError("backup destination is not a directory")
    dest = dest_dir / f"frontdesk_{ob._ts()}.db"
    src = ob._open_ro(db)
    try:
        _copy_private(src, dest)
    except BaseException:
        if dest.exists():
            dest.unlink()
        raise
    finally:
        src.close()
    conn = ob._open_ro(dest)
    try:
        info = _inspect(conn)
    finally:
        conn.close()
    if info["integrity"] != "ok" or not info["schema_ok"]:
        dest.unlink()
        raise RestoreFailed(f"backup failed verification (integrity={info['integrity']}, "
                            f"schema_ok={info['schema_ok']}); nothing kept")
    _copy_marked_files(info["marked_versions"].values(), default_marked_dir(db), default_marked_dir(dest))
    out = _summarize(info, default_marked_dir(dest))
    # An original whose bytes no longer match its intake hash, or a marked-copy
    # file that is missing or does not match its name, does not stop the
    # backup (a copy is most needed then); it is recorded in the summary and
    # `verify` / the scheduled job report it as a failure.
    _write_private_text(dest.with_suffix(".json"), json.dumps(out, indent=2))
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
        if fh.read(16) != ob.SQLITE_MAGIC:
            raise RestoreRefused("backup source is not an SQLite database")
    wal = ob._sidecar(source, "-wal")
    if wal.exists() and wal.stat().st_size > 0:
        raise RestoreRefused("backup source has an un-checkpointed -wal file; "
                             "use a backup made by `src.frontdesk.backup backup`")
    try:
        conn = ob._open_ro(source, immutable=True)
        try:
            info = _inspect(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise RestoreRefused(f"backup source is unreadable ({type(exc).__name__})")
    if info["integrity"] != "ok":
        raise RestoreRefused("backup source failed integrity_check")
    if not info["schema_ok"]:
        raise RestoreRefused("backup source does not have the Front Desk schema and audit triggers")
    return info


def _inspect_live(db: Path) -> Optional[Dict[str, Any]]:
    if not db.exists():
        return None
    try:
        conn = ob._open_ro(db)
        try:
            info = _inspect(conn)
        finally:
            conn.close()
        info["readable"] = info["schema_ok"]
        return info
    except sqlite3.DatabaseError:
        return {"readable": False}


def plan(live: Optional[Dict[str, Any]], src: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"backup_orders": len(src["orders"]), "backup_audit_events": len(src["audit"])}
    if live is None:
        out.update(live_database="absent", current_orders=0, orders_lost=0, orders_reverted=0,
                   audit_events_lost=0)
        return out
    if not live.get("readable"):
        out.update(live_database="unreadable", current_orders=None, orders_lost="unknown",
                   orders_reverted="unknown", audit_events_lost="unknown")
        return out
    lo, so = live["orders"], src["orders"]
    la, sa = live["audit"], src["audit"]
    out.update(
        live_database="ok" if live["integrity"] == "ok" else "damaged",
        current_orders=len(lo),
        orders_lost=len(set(lo) - set(so)),
        orders_reverted=sum(1 for k in set(lo) & set(so) if lo[k] != so[k]),
        audit_events_lost=sum(1 for k, h in la.items() if sa.get(k) != h),
    )
    return out


def _enforce(p: Dict[str, Any], accept_order_loss: Optional[str], accept_audit_loss: Optional[str]) -> None:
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
    # A reverted order loses its newer edits/approvals: count it as order loss.
    lost = p["orders_lost"]
    if lost != "unknown":
        lost = lost + p["orders_reverted"]
    check(lost, accept_order_loss, "--accept-order-loss", "order(s) would disappear or revert")
    check(p["audit_events_lost"], accept_audit_loss, "--accept-audit-loss",
          "audit event(s) would be lost")


def check_writers(db: Path, offline: bool, main_db: Optional[Path] = None) -> Dict[str, Any]:
    holders = ob._other_holders(db)
    if holders:
        raise RestoreRefused(f"{len(holders)} other process(es) have the Front Desk database open; "
                             "stop all writers first")
    info: Dict[str, Any] = {"open_file_scan": "clean" if holders == [] else "unavailable"}
    if offline:
        info["writers"] = "offline (operator: no server process running)"
        return info
    main = Path(main_db) if main_db else db.with_name(MAIN_DB_NAME)
    marker = ob.maintenance_marker(main)
    if not marker.exists():
        raise RestoreRefused("server is not in maintenance mode: set CNSTRUCT_PRO_MAINTENANCE=1 "
                             "and wait for the restart, or use --offline with no server running")
    try:
        pid = int(json.loads(marker.read_text())["pid"])
    except Exception:
        raise RestoreRefused("maintenance marker is unreadable")
    if not ob._pid_alive(pid):
        raise RestoreRefused("maintenance marker is stale (its server is not running)")
    info["writers"] = "maintenance mode (server running without databases or workers)"
    return info


def restore(db: Path, source: Path, *, accept_order_loss: Optional[str] = None,
            accept_audit_loss: Optional[str] = None, offline: bool = False,
            confirm: bool = False, main_db: Optional[Path] = None) -> Dict[str, Any]:
    db, source = Path(db), Path(source)
    src = validate_source(source)
    p = plan(_inspect_live(db), src)
    _enforce(p, accept_order_loss, accept_audit_loss)
    try:
        writers = check_writers(db, offline, main_db)
    except RestoreRefused as exc:
        exc.report = p
        raise
    report: Dict[str, Any] = {"plan": p, **writers}
    if not confirm:
        report["dry_run"] = True
        return report

    ts = ob._ts()
    stage = ob._sidecar(db, f".restore_staging_{ts}")
    keep = db.with_name(f"{db.stem}.pre_restore_{ts}.db")
    expected = (_digest(src["orders"]), _digest(src["audit"].values()))
    try:
        sconn = ob._open_ro(source, immutable=True)
        try:
            _copy_private(sconn, stage)
        finally:
            sconn.close()
        staged = summary(stage)
        if staged["integrity"] != "ok" or (staged["order_ids_sha256"], staged["audit_sha256"]) != expected:
            raise RestoreFailed("staged copy failed verification; live database untouched")
        if db.exists():
            if ob._sidecar(db, "-journal").exists():
                raise RestoreFailed("live database has a hot rollback journal; live database untouched")
            try:
                lconn = ob._open_ro(db)
                try:
                    _copy_private(lconn, keep)
                finally:
                    lconn.close()
            except sqlite3.DatabaseError:
                _private_new(keep)
                shutil.copyfile(db, keep)              # unreadable: raw copy, still 0600
                report["pre_restore_copy"] = "raw"
            for suf in ("-wal", "-shm"):
                side = ob._sidecar(db, suf)
                if side.exists():
                    if suf == "-wal" and side.stat().st_size > 0 and report.get("pre_restore_copy") != "raw":
                        raise RestoreFailed("live WAL still has data; live database untouched")
                    os.replace(side, ob._sidecar(keep, suf + ".old"))
    except BaseException:
        if stage.exists():
            stage.unlink()
        raise

    os.replace(stage, db)
    os.chmod(db, 0o600)
    try:
        dfd = os.open(str(db.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass

    after = summary(db)
    if after["integrity"] != "ok" or (after["order_ids_sha256"], after["audit_sha256"]) != expected:
        if keep.exists():
            back = ob._sidecar(db, f".rollback_{ts}")
            _private_new(back)
            shutil.copyfile(keep, back)
            os.replace(back, db)
        raise RestoreFailed(f"restore verification failed; previous database put back from {keep.name}")
    report.update(restored=True, previous_saved_as=keep.name if keep.exists() else None, result=after)
    return report


# ── CLI ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m src.frontdesk.backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--db", type=Path, required=True)
    b.add_argument("--dest", type=Path, required=True)
    v = sub.add_parser("verify")
    v.add_argument("--db", type=Path, required=True)
    r = sub.add_parser("restore")
    r.add_argument("--db", type=Path, required=True)
    r.add_argument("--from", dest="source", type=Path, required=True)
    r.add_argument("--accept-order-loss", metavar="N")
    r.add_argument("--accept-audit-loss", metavar="M")
    r.add_argument("--main-db", type=Path, help="PRO database whose maintenance marker to check")
    r.add_argument("--offline", action="store_true")
    r.add_argument("--confirm", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "backup":
            dest = backup(a.db, a.dest)
            print(json.dumps({"backup": dest.name, **summary(dest)}))
        elif a.cmd == "verify":
            out = summary(a.db)
            print(json.dumps(out))
            return EXIT_OK if healthy(out) else EXIT_FAILED
        else:
            rep = restore(a.db, a.source, accept_order_loss=a.accept_order_loss,
                          accept_audit_loss=a.accept_audit_loss, offline=a.offline,
                          confirm=a.confirm, main_db=a.main_db)
            print(json.dumps(rep))
            if rep.get("dry_run"):
                print("dry run: nothing changed; re-run with --confirm to restore", file=sys.stderr)
                return EXIT_DRY_RUN
    except RestoreRefused as exc:
        print(json.dumps({"refused": exc.reason, **({"plan": exc.report} if exc.report else {}),
                          "live_database_modified": False}))
        return EXIT_REFUSED
    except RestoreFailed as exc:
        print(json.dumps({"failed": str(exc)}))
        return EXIT_FAILED
    except (FileNotFoundError, NotADirectoryError, sqlite3.DatabaseError) as exc:
        # Type and our own fixed messages only; never paths' contents or data.
        msg = str(exc) if isinstance(exc, (FileNotFoundError, NotADirectoryError)) else type(exc).__name__
        print(json.dumps({"error": msg}))
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
