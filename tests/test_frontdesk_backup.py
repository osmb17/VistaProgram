"""Front Desk backup / verify / restore (src/frontdesk/backup.py).

Synthetic orders only. Backups must be consistent while the API writes, keep
drafts AND audit history, stay owner-only, never print customer data, and
restore must refuse silent loss of orders or audit events."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import threading
from datetime import date
from pathlib import Path

import pytest

from src import ops_backup
from src.frontdesk import backup as fb
from src.frontdesk.marked_copies import MarkedCopyStore, default_marked_dir
from src.frontdesk.workflow import ROLE_APPROVER, ROLE_EDITOR, Actor, FrontDeskStore
from tests.test_frontdesk_pro_takeoff import MARKED, MARKED_2, PDF, RFQ, marked_pdf, roomy_disk

FIX = Path(__file__).parent / "fixtures" / "frontdesk"
TODAY = date(2030, 1, 1)
STAFF = Actor("u_staff", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
SECRETS = ("Example Builders", "dana@example-builders.test", "Oak St Slab", "PO-6001", "Maple St")
MARKED_3 = marked_pdf("check laps")         # built once: fitz output is not byte-stable


def mode(p: Path) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def form():
    return json.loads((FIX / "form_complete.json").read_text())


@pytest.fixture
def live(tmp_path):
    db = tmp_path / "data" / "frontdesk.db"
    store = FrontDeskStore(db)
    r = store.intake(STAFF, "cnstruct_form", form=form(), today=TODAY)
    store.approve(STAFF, r["order_id"], r["version"], today=TODAY)
    store.intake(STAFF, "email", text=(FIX / "email_complete.txt").read_text(), today=TODAY)
    return store


def _contents(db: Path):
    c = sqlite3.connect(db)
    try:
        return (c.execute("SELECT order_id, status, version, draft_json FROM fd_orders ORDER BY order_id").fetchall(),
                c.execute("SELECT seq, order_id, action, details_json FROM fd_audit ORDER BY seq").fetchall())
    finally:
        c.close()


def test_backup_contains_drafts_and_audit_and_is_owner_only(live, tmp_path):
    dest = tmp_path / "backups"
    out = fb.backup(live.db_path, dest)
    assert _contents(out) == _contents(live.db_path)
    assert mode(out) == 0o600 and mode(out.with_suffix(".json")) == 0o600 and mode(dest) == 0o700
    s = fb.summary(out)
    assert s["orders"] == 2 and s["audit_events"] == 7 and s["integrity"] == "ok"
    assert not Path(str(out) + "-wal").exists()
    assert s["marked_versions"] == 0 and not (dest / "frontdesk_marked").exists()  # none: no folder


def test_summary_and_cli_output_never_contain_customer_data(live, tmp_path, capsys):
    assert fb.main(["backup", "--db", str(live.db_path), "--dest", str(tmp_path / "b")]) == 0
    assert fb.main(["verify", "--db", str(live.db_path)]) == 0
    printed = capsys.readouterr().out
    sidecar = next((tmp_path / "b").glob("*.json")).read_text()
    for blob in (printed, sidecar):
        for s in SECRETS:
            assert s not in blob
        for oid in [r["order_id"] for r in live.list()]:
            assert oid not in blob


def test_backup_during_concurrent_writes_is_consistent(live, tmp_path):
    stop, errors = threading.Event(), []

    def writer():
        while not stop.is_set():
            try:
                live.intake(STAFF, "cnstruct_form", form=form(), today=TODAY)
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

    t = threading.Thread(target=writer)
    t.start()
    try:
        backups = [fb.backup(live.db_path, tmp_path / "b") for _ in range(5)]
    finally:
        stop.set()
        t.join()
    assert not errors
    for b in backups:
        orders, audit = _contents(b)
        validated = {oid for _, oid, action, _ in audit if action == "validated"}
        # Every order in the snapshot has its full intake audit, and vice versa.
        assert {o[0] for o in orders} == validated
        assert fb.summary(b)["integrity"] == "ok"


def test_backup_of_missing_database_fails_cleanly(tmp_path, capsys):
    with pytest.raises(FileNotFoundError):
        fb.backup(tmp_path / "nope.db", tmp_path / "b")
    assert not (tmp_path / "nope.db").exists()
    assert fb.main(["verify", "--db", str(tmp_path / "nope.db")]) == fb.EXIT_FAILED
    assert "error" in capsys.readouterr().out


def test_round_trip_restore_offline(live, tmp_path):
    b = fb.backup(live.db_path, tmp_path / "b")
    before = _contents(live.db_path)
    r = live.intake(STAFF, "cnstruct_form", form=form(), today=TODAY)       # newer order
    with pytest.raises(ops_backup.RestoreRefused, match="--accept-order-loss 1"):
        fb.restore(live.db_path, b, offline=True, confirm=True)
    with pytest.raises(ops_backup.RestoreRefused, match="--accept-audit-loss 3"):
        fb.restore(live.db_path, b, accept_order_loss="1", offline=True, confirm=True)
    assert r["order_id"] in {o["order_id"] for o in live.list()}           # untouched so far
    rep = fb.restore(live.db_path, b, accept_order_loss="1", accept_audit_loss="3",
                     offline=True, confirm=True)
    assert rep["restored"] and _contents(live.db_path) == before
    assert mode(live.db_path) == 0o600
    kept = live.db_path.with_name(rep["previous_saved_as"])
    assert mode(kept) == 0o600 and r["order_id"] in {o[0] for o in _contents(kept)[0]}
    # Audit triggers survive the restore.
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(live.db_path).execute("DELETE FROM fd_audit")


def test_reverted_order_counts_as_loss(live, tmp_path):
    b = fb.backup(live.db_path, tmp_path / "b")
    rec = live.list()[0]
    live.reject(STAFF, rec["order_id"], rec["version"], "test")
    p = fb.restore(live.db_path, b, offline=True, accept_order_loss="1", accept_audit_loss="1")
    assert p["dry_run"] and p["plan"]["orders_reverted"] == 1 and p["plan"]["orders_lost"] == 0


def test_dry_run_changes_nothing(live, tmp_path):
    b = fb.backup(live.db_path, tmp_path / "b")
    before = live.db_path.read_bytes()
    rep = fb.restore(live.db_path, b, offline=True)
    assert rep["dry_run"] and live.db_path.read_bytes() == before
    assert not list(live.db_path.parent.glob("*pre_restore*"))


def test_restore_into_missing_live_database(live, tmp_path):
    b = fb.backup(live.db_path, tmp_path / "b")
    target = tmp_path / "fresh" / "frontdesk.db"
    target.parent.mkdir()
    rep = fb.restore(target, b, offline=True, confirm=True)
    assert rep["plan"]["live_database"] == "absent" and rep["previous_saved_as"] is None
    assert _contents(target) == _contents(b) and mode(target) == 0o600


@pytest.mark.parametrize("make", ["missing", "empty", "text", "dir", "pro_db", "wal"])
def test_bad_sources_refused_without_touching_live(live, tmp_path, make):
    src = tmp_path / "src.db"
    if make == "empty":
        src.write_bytes(b"")
    elif make == "text":
        src.write_text("not a database")
    elif make == "dir":
        src.mkdir()
    elif make == "pro_db":
        c = sqlite3.connect(src)
        c.execute("CREATE TABLE jobs (job_id TEXT)")
        c.commit()
        c.close()
    elif make == "wal":
        fb.backup(live.db_path, tmp_path / "b")
        src = next((tmp_path / "b").glob("*.db"))
        Path(str(src) + "-wal").write_bytes(b"x")
    before = live.db_path.read_bytes()
    with pytest.raises(ops_backup.RestoreRefused):
        fb.restore(live.db_path, src, offline=True, confirm=True)
    assert live.db_path.read_bytes() == before


def test_restore_requires_maintenance_mode_unless_offline(live, tmp_path):
    b = fb.backup(live.db_path, tmp_path / "b")
    with pytest.raises(ops_backup.RestoreRefused, match="maintenance"):
        fb.restore(live.db_path, b)
    main_db = live.db_path.with_name("cnstruct.db")
    ops_backup.maintenance_marker(main_db).write_text(json.dumps({"pid": 2 ** 22 + 7}))
    with pytest.raises(ops_backup.RestoreRefused, match="stale"):
        fb.restore(live.db_path, b)
    ops_backup.write_maintenance_marker(main_db)
    assert fb.restore(live.db_path, b)["dry_run"]


def test_restore_refused_while_another_process_holds_db(live, tmp_path, monkeypatch):
    b = fb.backup(live.db_path, tmp_path / "b")
    monkeypatch.setattr(ops_backup, "_other_holders", lambda db: [4242])
    with pytest.raises(ops_backup.RestoreRefused, match="open"):
        fb.restore(live.db_path, b, offline=True, confirm=True)


def test_failed_verification_puts_previous_database_back(live, tmp_path, monkeypatch):
    b = fb.backup(live.db_path, tmp_path / "b")
    live.intake(STAFF, "cnstruct_form", form=form(), today=TODAY)
    before = _contents(live.db_path)
    real, calls = fb.summary, {"n": 0}

    def flaky(db):
        calls["n"] += 1
        out = real(db)
        if Path(db) == live.db_path:              # post-switch verification
            out = {**out, "integrity": "corrupt"}
        return out

    monkeypatch.setattr(fb, "summary", flaky)
    with pytest.raises(ops_backup.RestoreFailed, match="put back"):
        fb.restore(live.db_path, b, accept_order_loss="1", accept_audit_loss="3",
                   offline=True, confirm=True)
    assert _contents(live.db_path) == before and mode(live.db_path) == 0o600
    assert not list(live.db_path.parent.glob("*staging*"))


def test_staged_copy_failure_leaves_live_untouched(live, tmp_path, monkeypatch):
    b = fb.backup(live.db_path, tmp_path / "b")
    before = live.db_path.read_bytes()

    def boom(conn, dest):
        Path(dest).write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(fb, "_copy_private", boom)
    with pytest.raises(OSError):
        fb.restore(live.db_path, b, offline=True, confirm=True)
    assert live.db_path.read_bytes() == before
    assert not list(live.db_path.parent.glob("*staging*"))


def test_cli_restore_exit_codes(live, tmp_path, capsys):
    b = fb.backup(live.db_path, tmp_path / "b")
    assert fb.main(["restore", "--db", str(live.db_path), "--from", str(b), "--offline"]) == fb.EXIT_DRY_RUN
    assert fb.main(["restore", "--db", str(live.db_path), "--from", str(tmp_path / "x.db"),
                    "--offline", "--confirm"]) == fb.EXIT_REFUSED
    out = capsys.readouterr().out
    assert '"live_database_modified": false' in out


# ── marked copies: rows in the database, files beside it ────────────────────

def marked_rfq(tmp_path, *versions: bytes):
    """An RFQ whose PDF (attachment 0) has marked copy 1, one stored version
    per item. The files go where the backup tools look for them
    (default_marked_dir: beside frontdesk.db), on a stubbed roomy disk."""
    store = FrontDeskStore(tmp_path / "data" / "frontdesk.db")
    mc = MarkedCopyStore(store, default_marked_dir(store.db_path), disk_usage=roomy_disk)
    oid = store.intake_email(STAFF, RFQ)["order_id"]
    for base, data in enumerate(versions):
        mc.save(STAFF, oid, 0, copy=1, base_version=base, data=data)
    return store, mc, oid


def _files(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_marked_save_changes_counts_and_digest(tmp_path):
    store, mc, oid = marked_rfq(tmp_path)
    before = fb.summary(store.db_path)
    assert before["marked_versions"] == 0 and fb.healthy(before)
    mc.save(STAFF, oid, 0, copy=1, base_version=0, data=MARKED)
    conn = sqlite3.connect(store.db_path)
    try:
        assert fb._inspect(conn)["marked_versions"] == {f"{oid}:0:1:1": sha(MARKED)}
    finally:
        conn.close()
    after = fb.summary(store.db_path)
    assert after["marked_versions"] == 1
    assert len(after["marked_versions_sha256"]) == 64
    assert after["marked_versions_sha256"] != before["marked_versions_sha256"]
    assert (after["marked_files_missing"], after["marked_files_mismatched"]) == (0, 0)
    assert fb.healthy(after)
    for s in (oid, "S-1 cages.pdf", "SYNTHETIC BUILDERS"):          # counts and digests only
        assert s not in json.dumps(after)


@pytest.mark.parametrize("damage", ["deleted", "altered"])
def test_a_deleted_or_altered_marked_file_makes_verify_fail(tmp_path, damage):
    store, _, _ = marked_rfq(tmp_path, MARKED, MARKED_2)
    f = default_marked_dir(store.db_path) / f"{sha(MARKED)}.pdf"
    if damage == "deleted":
        f.unlink()                                       # simulated loss
    else:
        f.write_bytes(MARKED + b"%damaged")              # simulated disk-level damage
    c = fb.summary(store.db_path)
    assert (c["marked_files_missing"], c["marked_files_mismatched"]) == (
        (1, 0) if damage == "deleted" else (0, 1))
    assert c["marked_versions"] == 2 and not fb.healthy(c)
    assert fb.main(["verify", "--db", str(store.db_path)]) == fb.EXIT_FAILED


def test_first_backup_copies_marked_files_and_a_second_copies_none(tmp_path):
    store, mc, oid = marked_rfq(tmp_path, MARKED, MARKED_2)
    # a conflict copy with the same bytes as copy 1 v1 shares its file
    assert mc.save(STAFF, oid, 0, copy=1, base_version=1, data=MARKED)["conflict"] is True
    src = default_marked_dir(store.db_path)
    src_before = _files(src)
    dest = tmp_path / "backups"
    first = fb.backup(store.db_path, dest)
    marked = dest / "frontdesk_marked"
    names = sorted(f"{sha(d)}.pdf" for d in (MARKED, MARKED_2))
    assert sorted(_files(marked)) == names                       # each file once, no temp files
    assert all(_files(marked)[n] == src_before[n] for n in names)
    assert mode(marked) == 0o700 and all(mode(p) == 0o600 for p in marked.iterdir())
    s1 = json.loads(first.with_suffix(".json").read_text())
    assert s1["marked_versions"] == 3 and (s1["marked_files_missing"], s1["marked_files_mismatched"]) == (0, 0)
    assert fb.healthy(s1) and s1 == fb.summary(first)
    # Pin the copies' times; a re-copy would bring a new inode and a new mtime.
    for p in marked.iterdir():
        os.utime(p, ns=(10**18, 10**18))
    kept = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in marked.iterdir()}
    second = fb.backup(store.db_path, dest)
    assert second != first and fb.healthy(fb.summary(second))
    assert {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in marked.iterdir()} == kept
    # A later save: the next backup copies exactly that file and leaves the rest alone.
    mc.save(STAFF, oid, 0, copy=1, base_version=2, data=MARKED_3)
    third = fb.backup(store.db_path, dest)
    assert sorted(_files(marked)) == sorted(names + [f"{sha(MARKED_3)}.pdf"])
    assert {n: (marked / n).stat().st_ino for n in names} == {n: kept[n][0] for n in names}
    assert all((marked / n).stat().st_mtime_ns == 10**18 for n in names)
    assert fb.summary(third)["marked_versions"] == 4 and fb.healthy(fb.summary(third))
    assert _files(src) == {**src_before, f"{sha(MARKED_3)}.pdf": MARKED_3}   # source only gained the save


def test_a_marked_file_that_does_not_match_its_name_is_left_out_of_the_backup(tmp_path):
    store, _, _ = marked_rfq(tmp_path, MARKED, MARKED_2)
    bad, good = sorted((MARKED, MARKED_2), key=sha)     # copied in name order: damage the first
    src = default_marked_dir(store.db_path)
    (src / f"{sha(bad)}.pdf").write_bytes(b"%PDF-1.7 damaged")          # disk-level damage
    live = fb.summary(store.db_path)
    assert (live["marked_files_missing"], live["marked_files_mismatched"]) == (0, 1)
    src_before = _files(src)
    out = fb.backup(store.db_path, tmp_path / "b")                      # the backup is still made
    assert sorted(_files(tmp_path / "b" / "frontdesk_marked")) == [f"{sha(good)}.pdf"]
    s = json.loads(out.with_suffix(".json").read_text())
    assert (s["marked_files_missing"], s["marked_files_mismatched"]) == (1, 0) and not fb.healthy(s)
    assert fb.main(["verify", "--db", str(out)]) == fb.EXIT_FAILED
    assert _files(src) == src_before                                    # the damaged file is kept as found


def test_a_damaged_marked_file_in_the_backup_is_reported_and_never_replaced(tmp_path):
    store, _, _ = marked_rfq(tmp_path, MARKED)
    dest = tmp_path / "b"
    fb.backup(store.db_path, dest)
    copy = dest / "frontdesk_marked" / f"{sha(MARKED)}.pdf"
    copy.write_bytes(b"damaged in the backup")
    out = fb.backup(store.db_path, dest)
    assert copy.read_bytes() == b"damaged in the backup"                 # never replaced or deleted
    s = fb.summary(out)
    assert (s["marked_files_missing"], s["marked_files_mismatched"]) == (0, 1) and not fb.healthy(s)


def test_pro_link_digest_carries_the_source_only_for_a_marked_copy(tmp_path):
    store, _, oid = marked_rfq(tmp_path, MARKED)
    original = store.claim_pro_takeoff(STAFF, oid, 0)["link"]
    marked = store.claim_pro_takeoff(STAFF, oid, 0, source=(1, 1), source_data=MARKED)["link"]
    conn = sqlite3.connect(store.db_path)
    try:
        links = fb._inspect(conn)["pro_links"]
    finally:
        conn.close()
    assert links == {
        original["link_id"]: sha(f"{oid}\0{0}\0{sha(PDF)}\0pending\0None".encode()),
        marked["link_id"]: sha(f"{oid}\0{0}\0{sha(MARKED)}\0pending\0None\0{1}\0{1}".encode())}


def test_a_database_from_before_marked_copies_still_verifies_backs_up_and_restores(tmp_path):
    """Backups made before marked copies have no source columns on
    fd_pro_links and no marked tables. They must still verify and restore,
    with their pro-link digests exactly as before."""
    db = tmp_path / "old" / "frontdesk.db"
    store = FrontDeskStore(db)
    oid = store.intake_email(STAFF, RFQ)["order_id"]
    link = store.claim_pro_takeoff(STAFF, oid, 0)["link"]
    conn = sqlite3.connect(db)
    try:
        conn.executescript("""
            DROP TABLE fd_marked_versions;
            DROP TABLE fd_marked_copies;
            DROP INDEX fd_pro_links_active_src;
            DROP TRIGGER fd_pro_links_final;
            ALTER TABLE fd_pro_links DROP COLUMN source_copy;
            ALTER TABLE fd_pro_links DROP COLUMN source_version;
        """)
        assert fb._inspect(conn)["pro_links"] == {
            link["link_id"]: sha(f"{oid}\0{0}\0{sha(PDF)}\0pending\0None".encode())}
    finally:
        conn.close()
    c = fb.summary(db)
    assert c["pro_links"] == 1 and c["marked_versions"] == 0 and fb.healthy(c)
    b = fb.backup(db, tmp_path / "b")
    assert not (tmp_path / "b" / "frontdesk_marked").exists()
    target = tmp_path / "fresh" / "frontdesk.db"
    target.parent.mkdir()
    assert fb.restore(target, b, offline=True, confirm=True)["restored"]
    assert fb.summary(target)["pro_links_sha256"] == c["pro_links_sha256"]
