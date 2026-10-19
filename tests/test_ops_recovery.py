"""Backup / verify / restore tooling that ships in the production image.

Synthetic databases only. Restore must never modify the live database unless
every check passes, must refuse silent data loss, and must refuse to run while
writers may be active.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from src import ops_backup
from src.cnstruct_store import JobStore

V13_JOBS = """CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL, message TEXT,
    error TEXT, filename TEXT NOT NULL, pdf_path TEXT NOT NULL, out_dir TEXT NOT NULL,
    model TEXT NOT NULL, ocr INTEGER NOT NULL DEFAULT 0, pages_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')))"""


def _legacy_db(path, ids=("CN_1", "CN_2"), wal=False):
    """A pre-ownership (v13-shaped) database."""
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(V13_JOBS)
    for jid in ids:
        _add(conn, jid)
    conn.commit(); conn.close()


def _add(conn, jid, owner=None):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "owner_id" in cols:
        conn.execute("INSERT INTO jobs (job_id, status, filename, pdf_path, out_dir, model, owner_id, owner_source) "
                     "VALUES (?, 'completed', 'f.pdf', '/x', '/x', 'm', ?, ?)",
                     (jid, owner, "clerk" if owner else None))
    else:
        conn.execute("INSERT INTO jobs (job_id, status, filename, pdf_path, out_dir, model) "
                     "VALUES (?, 'completed', 'f.pdf', '/x', '/x', 'm')", (jid,))


@contextmanager
def _db(path):
    """Commit and CLOSE (a lingering connection would checkpoint later)."""
    conn = sqlite3.connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _ids(db):
    with _db(db) as c:
        return sorted(r[0] for r in c.execute("SELECT job_id FROM jobs"))


def _snapshot(db):
    """Durable state: the database file and any WAL content (-shm is a rebuildable index;
    an empty -wal left by a read-only open holds no data)."""
    import gc
    gc.collect()        # JobStore leaves connections to the GC; close them first
    out = {db.name: db.read_bytes()}
    wal = db.with_name(db.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        out[wal.name] = wal.read_bytes()
    return out


def _restore(db, src, *extra):
    return ops_backup.main(["restore", "--db", str(db), "--from", str(src), "--offline", *extra])


@pytest.fixture
def deployed(tmp_path):
    """Live db after the release: 2 legacy (unclaimed) + 1 owned job; backup = pre-deploy."""
    db = tmp_path / "cnstruct.db"
    _legacy_db(db)
    bk = ops_backup.backup(db, tmp_path / "backups")
    JobStore(db)                                       # release startup: additive migration
    with _db(db) as c:
        _add(c, "CN_3_user_a", owner="user_a")
    return db, bk


def _out(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


# ── backup / migration round trip ────────────────────────────────────────────

def test_backup_migrate_restore_round_trip(tmp_path, capsys):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db)
    before = ops_backup.summary(db)
    assert before["has_owner_columns"] is False and before["jobs"] == 2
    bk = ops_backup.backup(db, tmp_path / "backups")
    assert json.loads(bk.with_suffix(".json").read_text())["jobs"] == 2
    JobStore(db)
    migrated = ops_backup.summary(db)
    assert migrated["has_owner_columns"] and migrated["unclaimed_jobs"] == 2
    assert migrated["job_ids_sha256"] == before["job_ids_sha256"]
    with _db(db) as conn:                  # damage: a row disappears
        conn.execute("DELETE FROM jobs WHERE job_id='CN_2'")
    assert _restore(db, bk) == ops_backup.EXIT_DRY_RUN  # dry run without --confirm
    assert _out(capsys)["plan"]["jobs_lost"] == 0
    assert _ids(db) == ["CN_1"]
    assert _restore(db, bk, "--confirm") == 0
    rep = _out(capsys)
    assert rep["restored"] and rep["result"]["jobs"] == 2
    assert ops_backup.summary(db)["job_ids_sha256"] == before["job_ids_sha256"]
    assert list(tmp_path.glob("cnstruct.pre_restore_*.db"))
    JobStore(db)                                       # restart re-applies the migration
    s = ops_backup.summary(db)
    assert s["has_owner_columns"] and s["unclaimed_jobs"] == 2   # historical jobs stay unclaimed


# ── source validation: nothing modified, nothing created ─────────────────────

@pytest.mark.parametrize("kind", ["missing", "empty", "not_sqlite", "corrupt", "wrong_schema", "directory"])
def test_bad_source_is_refused_without_side_effects(tmp_path, capsys, kind):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db)
    src = tmp_path / "src.db"
    if kind == "empty":
        src.write_bytes(b"")
    elif kind == "not_sqlite":
        src.write_bytes(b"not a database" * 100)
    elif kind == "corrupt":
        _legacy_db(src, ids=[f"CN_{i}" for i in range(400)])
        raw = bytearray(src.read_bytes())
        raw[4096:4096 * 3] = b"\xff" * (4096 * 2)      # trash pages after the header
        src.write_bytes(bytes(raw))
    elif kind == "wrong_schema":
        with _db(src) as c:
            c.execute("CREATE TABLE other (x)")
    elif kind == "directory":
        src.mkdir()
    before = _snapshot(db)
    before_src = src.read_bytes() if src.is_file() else None
    assert _restore(db, src, "--confirm") == ops_backup.EXIT_REFUSED
    out = _out(capsys)
    assert out["live_database_modified"] is False
    assert _snapshot(db) == before
    if kind == "missing":
        assert not src.exists()                        # never creates the source
    if before_src is not None:
        assert src.read_bytes() == before_src
    assert not list(tmp_path.glob("cnstruct.db.restore_staging_*"))


def test_source_with_pending_wal_is_refused(tmp_path, capsys):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db)
    src = tmp_path / "src.db"
    _legacy_db(src, wal=True)
    holder = sqlite3.connect(src)                      # keeps a non-empty -wal beside it
    holder.execute("PRAGMA wal_autocheckpoint=0")
    _add(holder, "CN_9"); holder.commit()
    try:
        assert (tmp_path / "src.db-wal").stat().st_size > 0
        assert _restore(db, src, "--confirm") == ops_backup.EXIT_REFUSED
        assert "wal" in _out(capsys)["refused"]
    finally:
        holder.close()
    assert _ids(db) == ["CN_1", "CN_2"]


def test_verify_never_creates_a_database(tmp_path, capsys):
    assert ops_backup.main(["verify", "--db", str(tmp_path / "nope.db")]) == ops_backup.EXIT_FAILED
    assert not (tmp_path / "nope.db").exists()


# ── data-loss protection ─────────────────────────────────────────────────────

def test_missing_owned_job_requires_exact_accept_loss(deployed, capsys):
    db, bk = deployed
    before = _snapshot(db)
    assert _restore(db, bk, "--confirm") == ops_backup.EXIT_REFUSED
    out = _out(capsys)
    plan = out["plan"]
    assert plan == {**plan, "current_jobs": 3, "backup_jobs": 2, "jobs_lost": 1,
                    "owned_jobs_lost": 1, "unclaimed_jobs_lost": 0}
    assert "CN_3" not in json.dumps(out) and "f.pdf" not in json.dumps(out)   # counts only
    for wrong in ("0", "2", "unknown"):
        assert _restore(db, bk, "--accept-loss", wrong, "--confirm") == ops_backup.EXIT_REFUSED
        capsys.readouterr()
    assert _snapshot(db) == before
    assert _restore(db, bk, "--accept-loss", "1") == ops_backup.EXIT_DRY_RUN   # still needs --confirm
    capsys.readouterr()
    assert _snapshot(db) == before
    assert _restore(db, bk, "--accept-loss", "1", "--confirm") == 0
    assert _ids(db) == ["CN_1", "CN_2"]


def test_missing_unclaimed_job_requires_accept_loss(tmp_path, capsys):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db, ids=("CN_1",))
    bk = ops_backup.backup(db, tmp_path / "backups")
    with _db(db) as c:
        _add(c, "CN_2")                                # later legacy-style (unclaimed) job
    assert _restore(db, bk, "--confirm") == ops_backup.EXIT_REFUSED
    plan = _out(capsys)["plan"]
    assert plan["jobs_lost"] == 1 and plan["unclaimed_jobs_lost"] == 1 and plan["owned_jobs_lost"] == 0
    assert _restore(db, bk, "--accept-loss", "1", "--confirm") == 0
    assert _ids(db) == ["CN_1"]


def test_ownership_change_requires_acceptance(tmp_path, capsys):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db)
    JobStore(db)
    bk = ops_backup.backup(db, tmp_path / "backups")   # CN_1 unclaimed in the backup
    with _db(db) as c:
        c.execute("UPDATE jobs SET owner_id='user_a', owner_source='admin' WHERE job_id='CN_1'")
    assert _restore(db, bk, "--confirm") == ops_backup.EXIT_REFUSED
    assert _out(capsys)["plan"]["ownership_changes"] == 1
    assert _restore(db, bk, "--accept-ownership-changes", "1", "--confirm") == 0


# ── writer safety ────────────────────────────────────────────────────────────

def test_restore_refuses_unless_writers_are_stopped(deployed, capsys):
    db, bk = deployed
    args = ["restore", "--db", str(db), "--from", str(bk), "--accept-loss", "1", "--confirm"]
    assert ops_backup.main(args) == ops_backup.EXIT_REFUSED            # no maintenance marker
    assert "maintenance" in _out(capsys)["refused"]
    ops_backup.maintenance_marker(db).write_text(json.dumps({"pid": 2 ** 22 + 12345}))
    assert ops_backup.main(args) == ops_backup.EXIT_REFUSED            # stale marker
    assert "stale" in _out(capsys)["refused"]
    ops_backup.write_maintenance_marker(db)                            # live maintenance server
    assert ops_backup.main(args) == 0
    assert _ids(db) == ["CN_1", "CN_2"]


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="needs /proc")
def test_restore_refuses_while_another_process_holds_the_db(deployed, capsys):
    import subprocess, sys, time
    db, bk = deployed
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sqlite3,sys,time;c=sqlite3.connect(sys.argv[1]);"
                               "c.execute('select 1 from jobs').fetchall();print('ready',flush=True);time.sleep(30)",
                               str(db)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "ready"
        before = _snapshot(db)
        assert _restore(db, bk, "--accept-loss", "1", "--confirm") == ops_backup.EXIT_REFUSED
        assert "other process" in _out(capsys)["refused"]
        assert _snapshot(db) == before
    finally:
        holder.kill(); holder.wait()


def test_maintenance_app_never_opens_the_database(tmp_path):
    from src.cnstruct_api import create_maintenance_app, create_app
    db = tmp_path / "cnstruct.db"
    app = create_maintenance_app(db)
    with TestClient(app) as c:
        assert ops_backup.maintenance_marker(db).exists()
        r = c.get("/api/v1/health")
        assert r.status_code == 200 and r.json()["mode"] == "maintenance"
        for m, path in [("GET", "/api/v1/jobs"), ("POST", "/api/v1/jobs/upload"), ("GET", "/")]:
            assert c.request(m, path).status_code == 503
    assert not db.exists()                             # no database opened or created
    assert not ops_backup.maintenance_marker(db).exists()   # cleared on shutdown
    ops_backup.write_maintenance_marker(db)            # a normal start ends maintenance mode
    create_app(out_root=tmp_path / "jobs", db_path=db, redis_url="local://inproc")
    assert not ops_backup.maintenance_marker(db).exists()


# ── atomicity / WAL ──────────────────────────────────────────────────────────

def test_wal_mode_live_database_recovery(tmp_path, capsys):
    db = tmp_path / "cnstruct.db"
    _legacy_db(db, wal=True)
    bk = ops_backup.backup(db, tmp_path / "backups")
    assert not (bk.parent / (bk.name + "-wal")).exists()        # backups are self-contained
    c = sqlite3.connect(db)                                      # leave committed data in the WAL
    c.execute("PRAGMA wal_autocheckpoint=0")
    _add(c, "CN_3"); c.commit()
    assert (tmp_path / "cnstruct.db-wal").stat().st_size > 0
    c.close()
    # reopen + keep pending WAL data on disk for the restore to deal with
    c = sqlite3.connect(db); c.execute("PRAGMA wal_autocheckpoint=0"); _add(c, "CN_4"); c.commit()
    rc = _restore(db, bk, "--accept-loss", "2", "--confirm")
    c.close()
    assert rc == 0, capsys.readouterr()
    assert _ids(db) == ["CN_1", "CN_2"]
    keep = next(tmp_path.glob("cnstruct.pre_restore_*.db"))
    with _db(keep) as k:                             # WAL content preserved in the copy
        assert sorted(r[0] for r in k.execute("SELECT job_id FROM jobs")) == ["CN_1", "CN_2", "CN_3", "CN_4"]
    with _db(db) as d:                               # no stale WAL replayed onto it
        assert d.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert d.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2


def test_failure_during_restore_leaves_live_database_intact(deployed, monkeypatch, capsys):
    db, bk = deployed
    before = _ids(db)
    real = ops_backup._copy_db
    calls = []

    def flaky(conn, dest):
        calls.append(dest)
        if len(calls) == 2:                            # dies while saving the pre-restore copy
            raise KeyboardInterrupt("simulated interruption")
        return real(conn, dest)

    monkeypatch.setattr(ops_backup, "_copy_db", flaky)
    with pytest.raises(KeyboardInterrupt):
        ops_backup.restore(db, bk, accept_loss="1", offline=True, confirm=True)
    assert _ids(db) == before
    assert not list(db.parent.glob("cnstruct.db.restore_staging_*"))


def test_failed_verification_puts_previous_database_back(deployed, monkeypatch, capsys):
    db, bk = deployed
    before = _ids(db)
    real = ops_backup.summary

    def lying(path):
        out = real(path)
        if path == db:
            out = {**out, "job_ids_sha256": "0" * 64}  # post-switch verification mismatch
        return out

    monkeypatch.setattr(ops_backup, "summary", lying)
    with pytest.raises(ops_backup.RestoreFailed):
        ops_backup.restore(db, bk, accept_loss="1", offline=True, confirm=True)
    assert _ids(db) == before


def test_files_manifest_detects_changes(tmp_path):
    root = tmp_path / "jobs"
    (root / "CN_1").mkdir(parents=True)
    (root / "CN_1" / "a.pdf").write_bytes(b"x")
    m = tmp_path / "m.json"
    assert ops_backup.main(["files", "--out-root", str(root), "--write", str(m)]) == 0
    assert ops_backup.main(["files", "--out-root", str(root), "--compare", str(m)]) == 0
    (root / "CN_1" / "a.pdf").write_bytes(b"y")
    assert ops_backup.main(["files", "--out-root", str(root), "--compare", str(m)]) == 1
