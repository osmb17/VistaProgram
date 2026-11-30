"""Off-site Front Desk copy: verified transfer + restore drill (synthetic data)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import stat
from pathlib import Path

from src.frontdesk import backup as fb
from src.frontdesk.marked_copies import MarkedCopyStore, default_marked_dir
from tests.test_frontdesk_email import EDITOR
from tests.test_frontdesk_pro_takeoff import MARKED, MARKED_2, marked_pdf, roomy_disk
from tests.test_frontdesk_scheduled_backup import _no_customer_data, _seed

_spec = importlib.util.spec_from_file_location(
    "frontdesk_offsite_backup",
    Path(__file__).resolve().parents[1] / "scripts" / "frontdesk_offsite_backup.py")
off = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(off)  # type: ignore[union-attr]


class LocalRemote:
    """Stands in for the Fly machine: a separate local folder. Records every
    path it is asked for; can damage the database transfer, or the transfer
    of the marked files named in ``corrupt_marked``."""

    def __init__(self, corrupt_copy: bool = False, corrupt_marked=()):
        self.corrupt_copy = corrupt_copy
        self.corrupt_marked = set(corrupt_marked)
        self.gets: list = []

    def backup(self, db, dest):
        out = fb.backup(Path(db), Path(dest))
        return {"backup": out.name, **fb.summary(out)}

    def sha256(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def get(self, remote, local):
        self.gets.append(remote)
        shutil.copyfile(remote, local)
        if (self.corrupt_copy and local.suffix == ".db") or Path(remote).name in self.corrupt_marked:
            data = bytearray(local.read_bytes())
            data[-100] ^= 0xFF                      # one flipped byte in transit
            local.write_bytes(bytes(data))

    def marked_gets(self) -> list:
        return sorted(Path(p).name for p in self.gets if Path(p).parent.name == "frontdesk_marked")


def test_offsite_copy_verifies_and_restores(tmp_path):
    db = tmp_path / "server" / "frontdesk.db"
    db.parent.mkdir()
    _seed(db, 2)
    dest = tmp_path / "offsite"
    rep = off.pull(LocalRemote(), remote_db=str(db), remote_dest=str(tmp_path / "server" / "bk"),
                   dest=dest)
    assert rep["status"] == "ok", rep
    assert rep["sha256_match"] and rep["local_healthy"]
    assert rep["local_vs_server_mismatch"] == [] and rep["restore_mismatch"] == []
    assert rep["server"]["attachments"] == 4
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    copy = dest / rep["backup"]
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert not list(Path(dest).glob("fd_restore_drill_*"))
    assert rep["marked_files_fetched"] == 0 and not (dest / "frontdesk_marked").exists()
    _no_customer_data(json.dumps(rep))


def test_a_damaged_transfer_is_caught(tmp_path):
    db = tmp_path / "frontdesk.db"
    _seed(db, 1)
    rep = off.pull(LocalRemote(corrupt_copy=True), remote_db=str(db),
                   remote_dest=str(tmp_path / "bk"), dest=tmp_path / "offsite")
    assert rep["status"] == "failed" and rep["step"] == "sha256"


def test_missing_server_database_fails_cleanly(tmp_path):
    rep = off.pull(LocalRemote(), remote_db=str(tmp_path / "none.db"),
                   remote_dest=str(tmp_path / "bk"), dest=tmp_path / "offsite")
    assert rep["status"] == "failed" and rep["step"] == "server backup"


MARKED_3 = marked_pdf("check laps")         # built once: fitz output is not byte-stable


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _marked_server(tmp_path, *versions: bytes):
    """A server database whose first order has marked copy 1, one version per item."""
    db = tmp_path / "server" / "frontdesk.db"
    db.parent.mkdir()
    s = _seed(db, 1)
    mc = MarkedCopyStore(s, default_marked_dir(db), disk_usage=roomy_disk)
    oid = s.list()[0]["order_id"]
    for base, data in enumerate(versions):
        mc.save(EDITOR, oid, 0, copy=1, base_version=base, data=data)
    return db, mc, oid


def test_offsite_pull_fetches_only_the_missing_marked_files(tmp_path):
    db, mc, oid = _marked_server(tmp_path, MARKED, MARKED_2)
    bk, dest = tmp_path / "server" / "bk", tmp_path / "offsite"
    first = LocalRemote()
    rep = off.pull(first, remote_db=str(db), remote_dest=str(bk), dest=dest)
    assert rep["status"] == "ok", rep
    assert rep["marked_files_fetched"] == 2 and rep["local_vs_server_mismatch"] == []
    names = sorted(f"{_sha(d)}.pdf" for d in (MARKED, MARKED_2))
    assert first.marked_gets() == names
    assert all(p.startswith(f"{bk}/frontdesk_marked/") for p in first.gets if p.endswith(".pdf"))
    marked = dest / "frontdesk_marked"
    assert stat.S_IMODE(marked.stat().st_mode) == 0o700
    assert sorted(p.name for p in marked.iterdir()) == names
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in marked.iterdir())
    assert {p.name: p.read_bytes() for p in marked.iterdir()} == {
        f"{_sha(d)}.pdf": d for d in (MARKED, MARKED_2)}
    # One more save on the server: the next pull asks for exactly that file.
    mc.save(EDITOR, oid, 0, copy=1, base_version=2, data=MARKED_3)
    second = LocalRemote()
    rep2 = off.pull(second, remote_db=str(db), remote_dest=str(bk), dest=dest)
    assert rep2["status"] == "ok", rep2
    assert rep2["marked_files_fetched"] == 1 and second.marked_gets() == [f"{_sha(MARKED_3)}.pdf"]
    assert sorted(p.name for p in marked.iterdir()) == sorted(names + [f"{_sha(MARKED_3)}.pdf"])
    assert not list(dest.glob("fd_marked_incoming_*"))
    _no_customer_data(json.dumps([rep, rep2]))


def test_a_marked_file_whose_hash_differs_is_refused(tmp_path):
    db, _, _ = _marked_server(tmp_path, MARKED, MARKED_2)
    bk, dest = tmp_path / "server" / "bk", tmp_path / "offsite"
    # Files are fetched in name order; damaging the first shows it holds nothing back.
    bad, good = sorted(f"{_sha(d)}.pdf" for d in (MARKED, MARKED_2))
    rep = off.pull(LocalRemote(corrupt_marked={bad}), remote_db=str(db), remote_dest=str(bk), dest=dest)
    assert rep["status"] == "failed" and rep["step"] == "marked files sha256"
    marked = dest / "frontdesk_marked"
    assert rep["marked_files_fetched"] == 1 and sorted(p.name for p in marked.iterdir()) == [good]
    assert not list(dest.glob("fd_marked_incoming_*"))          # the refused copy is not kept
    # A clean transfer next time asks for exactly the refused file.
    again = LocalRemote()
    rep2 = off.pull(again, remote_db=str(db), remote_dest=str(bk), dest=dest)
    assert rep2["status"] == "ok", rep2
    assert again.marked_gets() == [bad] and rep2["marked_files_fetched"] == 1
    assert {p.name: p.read_bytes() for p in marked.iterdir()} == {
        f"{_sha(d)}.pdf": d for d in (MARKED, MARKED_2)}


def test_a_damaged_local_marked_file_is_reported_and_never_replaced(tmp_path):
    db, _, _ = _marked_server(tmp_path, MARKED)
    bk, dest = tmp_path / "server" / "bk", tmp_path / "offsite"
    assert off.pull(LocalRemote(), remote_db=str(db), remote_dest=str(bk), dest=dest)["status"] == "ok"
    local = dest / "frontdesk_marked" / f"{_sha(MARKED)}.pdf"
    local.write_bytes(b"damaged on the local disk")
    again = LocalRemote()
    rep = off.pull(again, remote_db=str(db), remote_dest=str(bk), dest=dest)
    assert rep["status"] == "failed" and rep["step"] == "local verify" and rep["local_healthy"] is False
    assert again.marked_gets() == [] and rep["marked_files_fetched"] == 0   # present: not fetched again
    assert local.read_bytes() == b"damaged on the local disk"               # never replaced or deleted


class PreMarkupServer(LocalRemote):
    """A server still on the release before marked copies: its backup report
    has no marked-copy keys."""

    def backup(self, db, dest):
        return {k: v for k, v in super().backup(db, dest).items() if not k.startswith("marked_")}


def test_a_server_from_before_marked_copies_still_verifies(tmp_path):
    """The off-site copy taken just before the deploy runs this script against
    a server that reports no marked-copy keys. With nothing marked in the
    copy, that is a match, not a failed check."""
    db = tmp_path / "server" / "frontdesk.db"
    db.parent.mkdir()
    _seed(db, 2)
    rep = off.pull(PreMarkupServer(), remote_db=str(db), remote_dest=str(tmp_path / "server" / "bk"),
                   dest=tmp_path / "offsite")
    assert rep["status"] == "ok", rep
    assert rep["local_vs_server_mismatch"] == [] and rep["restore_mismatch"] == []


def test_marked_versions_a_server_does_not_report_still_fail_the_check(tmp_path):
    """Missing keys count as a match only while the copy holds no marked
    versions: marked rows the server's report does not vouch for fail."""
    db, _, _ = _marked_server(tmp_path, MARKED)
    rep = off.pull(PreMarkupServer(), remote_db=str(db), remote_dest=str(tmp_path / "server" / "bk"),
                   dest=tmp_path / "offsite")
    assert rep["status"] == "failed" and rep["step"] == "local verify", rep
    assert set(rep["local_vs_server_mismatch"]) == {"marked_versions", "marked_versions_sha256"}
