"""Scheduled Front Desk backups + attachment counts in verification.

Synthetic orders only. Every report and log line is checked to carry counts
and digests, never customer content, names, contacts or file names.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import stat
import threading

import pytest

from src.frontdesk import backup as fb
from src.frontdesk import scheduled_backup as sb
from src.frontdesk.marked_copies import MarkedCopyStore, default_marked_dir
from src.frontdesk.workflow import FrontDeskStore
from tests.test_frontdesk_email import EDITOR, HEADER_BODY, ITEMS, TODAY, _eml, _pdf
from tests.test_frontdesk_pro_takeoff import MARKED, roomy_disk

SECRETS = ("Example Builders", "dana@", "Dana Example", "555-010", "123 Example Rd",
           "Maple St", "order.pdf", "scan.pdf", "PO-5531")


def _seed(db, n=2):
    s = FrontDeskStore(db)
    for _ in range(n):
        s.intake_email(EDITOR, _eml(HEADER_BODY, attachments=[
            ("order.pdf", "application/pdf", _pdf(ITEMS)),
            ("scan.pdf", "application/pdf", _pdf(None))]), today=TODAY)
    return s


def _no_customer_data(text: str):
    for s in SECRETS:
        assert s not in text, s


def test_verify_reports_attachment_counts_and_integrity(tmp_path):
    db = tmp_path / "frontdesk.db"
    _seed(db)
    c = fb.summary(db)
    assert c["orders"] == 2 and c["attachments"] == 4
    assert c["attachments_bytes"] > 0 and c["attachments_mismatched"] == 0
    assert len(c["attachments_sha256"]) == 64 and fb.healthy(c)
    _no_customer_data(json.dumps(c))


def test_a_tampered_original_is_reported_but_still_backed_up(tmp_path, capsys):
    db = tmp_path / "frontdesk.db"
    _seed(db, 1)
    con = sqlite3.connect(db)
    con.execute("DROP TRIGGER fd_attachments_no_update")      # simulate disk-level damage
    con.execute("UPDATE fd_attachments SET data=? WHERE idx=0", (b"damaged",))
    con.commit()
    con.close()
    assert fb.summary(db)["attachments_mismatched"] == 1
    out = fb.backup(db, tmp_path / "b")                         # a copy is kept anyway
    assert json.loads(out.with_suffix(".json").read_text())["attachments_mismatched"] == 1
    assert fb.main(["verify", "--db", str(db)]) == fb.EXIT_FAILED
    _no_customer_data(capsys.readouterr().out)


def test_pre_attachment_databases_still_verify(tmp_path):
    db = tmp_path / "frontdesk.db"
    _seed(db, 1)
    con = sqlite3.connect(db)
    con.execute("DROP TABLE fd_attachments")
    con.commit()
    con.close()
    c = fb.summary(db)
    assert c["attachments"] == 0 and fb.healthy(c)


def test_scheduled_run_backs_up_skips_unchanged_and_never_deletes(tmp_path):
    db, dest = tmp_path / "frontdesk.db", tmp_path / "backups" / "frontdesk"
    assert sb.run_once(db, dest)["status"] == "skipped"          # no database yet
    s = _seed(db, 1)
    r1 = sb.run_once(db, dest)
    assert r1["status"] == "ok" and r1["orders"] == 1 and r1["attachments"] == 2
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    b1 = dest / r1["backup"]
    assert stat.S_IMODE(b1.stat().st_mode) == 0o600
    assert stat.S_IMODE(b1.with_suffix(".json").stat().st_mode) == 0o600
    assert sb.run_once(db, dest)["status"] == "unchanged"        # no duplicate copy
    assert len(list(dest.glob("frontdesk_*.db"))) == 1
    s.intake_email(EDITOR, _eml(), today=TODAY)                  # new order -> new backup
    r3 = sb.run_once(db, dest)
    assert r3["status"] == "ok" and r3["orders"] == 2 and r3["backups_kept"] == 2
    assert b1.exists()                                           # nothing deleted
    _no_customer_data(json.dumps([r1, r3]))


def test_scheduled_backup_restores(tmp_path):
    db, dest = tmp_path / "frontdesk.db", tmp_path / "bk"
    _seed(db, 2)
    r = sb.run_once(db, dest)
    before = fb.summary(db)
    restored_into = tmp_path / "restored" / "frontdesk.db"
    restored_into.parent.mkdir()
    rep = fb.restore(restored_into, dest / r["backup"], offline=True, confirm=True)
    assert rep["restored"] is True
    after = fb.summary(restored_into)
    for k in ("orders", "audit_events", "attachments", "attachments_sha256", "order_ids_sha256"):
        assert after[k] == before[k], k


def test_concurrent_run_is_skipped(tmp_path):
    import fcntl
    import os
    db, dest = tmp_path / "frontdesk.db", tmp_path / "bk"
    _seed(db, 1)
    dest.mkdir(mode=0o700)
    fd = os.open(str(dest / ".backup.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert sb.run_once(db, dest)["status"] == "skipped"
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_schedule_runs_logs_counts_only_and_can_be_turned_off(tmp_path, monkeypatch, caplog):
    db = tmp_path / "frontdesk.db"
    _seed(db, 1)
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_BACKUP_HOURS", "24")
    caplog.set_level(logging.INFO, logger="cnstruct.frontdesk.backup")
    stop = threading.Event()
    t = sb.start(db, stop=stop, first_delay_s=0.01)
    assert t is not None
    for _ in range(200):
        if list((tmp_path / "bk").glob("frontdesk_*.db")):
            break
        stop.wait(0.02)
    stop.set()
    t.join(2)
    assert list((tmp_path / "bk").glob("frontdesk_*.db"))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert '"status": "ok"' in text and '"attachments": 2' in text
    _no_customer_data(text)
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_BACKUP_HOURS", "0")
    assert sb.start(db) is None


def test_scheduler_starts_only_with_front_desk(monkeypatch, tmp_path):
    """Off (today): no store, no backup thread. On: one daily backup thread."""
    from tests.pro_auth_support import secured_client
    started = []
    monkeypatch.setattr(sb, "start", lambda db, **k: started.append(str(db)))
    with secured_client(monkeypatch, tmp_path):
        assert started == []
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1"):
        assert len(started) == 1 and started[0].endswith("frontdesk.db")


def test_a_marked_save_is_backed_up_with_its_file(tmp_path):
    db, dest = tmp_path / "frontdesk.db", tmp_path / "backups" / "frontdesk"
    s = _seed(db, 1)
    assert sb.run_once(db, dest)["status"] == "ok"
    assert sb.run_once(db, dest)["status"] == "unchanged"
    mc = MarkedCopyStore(s, default_marked_dir(db), disk_usage=roomy_disk)
    mc.save(EDITOR, s.list()[0]["order_id"], 0, copy=1, base_version=0, data=MARKED)
    r = sb.run_once(db, dest)
    assert r["status"] == "ok" and r["backups_kept"] == 2           # not "unchanged"
    info = json.loads((dest / r["backup"]).with_suffix(".json").read_text())
    assert info["marked_versions"] == 1 and fb.healthy(info)
    copied = dest / "frontdesk_marked" / f"{hashlib.sha256(MARKED).hexdigest()}.pdf"
    assert copied.read_bytes() == MARKED and stat.S_IMODE(copied.stat().st_mode) == 0o600
    assert sb.run_once(db, dest)["status"] == "unchanged"           # quiet again afterwards
    _no_customer_data(json.dumps(r))


def test_marked_rows_alone_trigger_a_scheduled_backup(tmp_path):
    """A save also writes an audit event, which would trigger the next backup
    by itself. Marked rows that arrive without one must trigger it too, so
    the marked-version digest is one of the compared keys."""
    db, dest = tmp_path / "frontdesk.db", tmp_path / "bk"
    s = _seed(db, 1)
    oid = s.list()[0]["order_id"]
    assert sb.run_once(db, dest)["status"] == "ok"
    before = fb.summary(db)
    digest = hashlib.sha256(MARKED).hexdigest()
    files = default_marked_dir(db)
    files.mkdir(mode=0o700)
    (files / f"{digest}.pdf").write_bytes(MARKED)
    con = sqlite3.connect(db)
    att = con.execute("SELECT sha256 FROM fd_attachments WHERE order_id=? AND idx=0", (oid,)).fetchone()[0]
    con.execute("INSERT INTO fd_marked_copies VALUES (?,0,1,'copy',?,NULL,NULL,'u_editor',"
                "'2030-01-01T00:00:00+00:00')", (oid, att))
    con.execute("INSERT INTO fd_marked_versions VALUES (?,0,1,1,0,?,?,'u_editor',"
                "'2030-01-01T00:00:00+00:00')", (oid, digest, len(MARKED)))
    con.commit()
    con.close()
    after = fb.summary(db)
    assert [k for k in sb._DIGEST_KEYS if before[k] != after[k]] == ["marked_versions_sha256"]
    r = sb.run_once(db, dest)
    assert r["status"] == "ok"
    assert (dest / "frontdesk_marked" / f"{digest}.pdf").read_bytes() == MARKED


def _marked_seed(db):
    s = _seed(db, 1)
    mc = MarkedCopyStore(s, default_marked_dir(db), disk_usage=roomy_disk)
    mc.save(EDITOR, s.list()[0]["order_id"], 0, copy=1, base_version=0, data=MARKED)
    return default_marked_dir(db) / f"{hashlib.sha256(MARKED).hexdigest()}.pdf"


def test_a_failed_marked_copy_is_repaired_by_the_next_run(tmp_path, caplog):
    db, dest = tmp_path / "frontdesk.db", tmp_path / "bk"
    live = _marked_seed(db)
    aside = tmp_path / "aside.pdf"
    live.rename(aside)                                    # run 1 cannot copy it
    r1 = sb.run_once(db, dest)
    assert r1["status"] != "ok" and r1["marked_files_missing"] == 1
    assert not (dest / "frontdesk_marked" / live.name).exists()
    aside.rename(live)                                    # the file is back; nothing else changed
    caplog.set_level(logging.INFO, logger="cnstruct.frontdesk.backup")
    r2 = sb.run_once(db, dest)
    assert r2["status"] == "marked_files_copied" and r2["marked_files_copied"] == 1
    assert (dest / "frontdesk_marked" / live.name).read_bytes() == MARKED
    assert len(list(dest.glob("frontdesk_*.db"))) == 1       # no new database copy
    r3 = sb.run_once(db, dest)
    assert r3["status"] == "unchanged" and r3["marked_files_copied"] == 0
    sb._log(r2)
    assert any('"marked_files_copied": 1' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("damage", ["deleted", "altered"])
def test_live_marked_file_loss_is_never_unchanged(tmp_path, caplog, damage):
    db, dest = tmp_path / "frontdesk.db", tmp_path / "bk"
    live = _marked_seed(db)
    r1 = sb.run_once(db, dest)
    assert r1["status"] == "ok" and r1["marked_bytes_total"] == len(MARKED)
    if damage == "deleted":
        live.unlink()
    else:
        live.write_bytes(b"damaged")
    r = sb.run_once(db, dest)
    assert r["status"] == "unhealthy"
    key = "marked_files_missing" if damage == "deleted" else "marked_files_mismatched"
    assert r[key] == 1 and r["marked_versions"] == 1
    assert (dest / "frontdesk_marked" / live.name).read_bytes() == MARKED   # backup copy untouched
    caplog.set_level(logging.INFO, logger="cnstruct.frontdesk.backup")
    sb._log(r)
    assert [x.levelno for x in caplog.records if "scheduled backup" in x.getMessage()] == [logging.ERROR]
    _no_customer_data(json.dumps(r))


def test_marked_bytes_total_counts_each_file_once(tmp_path):
    db = tmp_path / "frontdesk.db"
    s = _seed(db, 1)
    mc = MarkedCopyStore(s, default_marked_dir(db), disk_usage=roomy_disk)
    oid = s.list()[0]["order_id"]
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=MARKED)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=MARKED)     # conflict copy, same bytes
    c = fb.summary(db)
    assert c["marked_versions"] == 2 and c["marked_bytes_total"] == len(MARKED)
    assert "marked_bytes_total" not in sb._DIGEST_KEYS
