"""Off-site Front Desk copy: verified transfer + restore drill (synthetic data)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import stat
from pathlib import Path

from src.frontdesk import backup as fb
from tests.test_frontdesk_scheduled_backup import _no_customer_data, _seed

_spec = importlib.util.spec_from_file_location(
    "frontdesk_offsite_backup",
    Path(__file__).resolve().parents[1] / "scripts" / "frontdesk_offsite_backup.py")
off = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(off)  # type: ignore[union-attr]


class LocalRemote:
    """Stands in for the Fly machine: a separate local folder."""

    def __init__(self, corrupt_copy: bool = False):
        self.corrupt_copy = corrupt_copy

    def backup(self, db, dest):
        out = fb.backup(Path(db), Path(dest))
        return {"backup": out.name, **fb.summary(out)}

    def sha256(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def get(self, remote, local):
        shutil.copyfile(remote, local)
        if self.corrupt_copy and local.suffix == ".db":
            data = bytearray(local.read_bytes())
            data[-100] ^= 0xFF                      # one flipped byte in transit
            local.write_bytes(bytes(data))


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
