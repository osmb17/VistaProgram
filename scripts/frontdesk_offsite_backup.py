"""Off-site Front Desk backup: production -> the owner's machine, verified.

The scheduled backups live on the same Fly volume as ``frontdesk.db``. This
script makes a copy that does not depend on that volume, that machine or Fly:

1. takes a fresh verified backup on the server (``src.frontdesk.backup``);
2. copies the backup and its summary here with ``fly ssh sftp get``
   (folder 0700, files 0600; keep it on an encrypted disk, e.g. FileVault);
3. checks the SHA-256 on both ends;
4. fetches the marked-copy files the backup names that ``<dest>/frontdesk_marked/``
   does not have yet (only those), from the server's backup folder; each must
   hash to its name, or that file is not kept and the run fails (after
   fetching the others);
5. re-verifies the local copy (integrity, schema, attachment hashes,
   marked-copy files) and checks its counts and digests against the server's;
6. restore drill: restores the local copy into a throwaway folder with the
   real restore command and checks it matches exactly, then removes only
   that throwaway folder.

Output and the local ``offsite_log.jsonl`` hold counts, digests and file
names only, never order content. Nothing here deletes a backup.

    python scripts/frontdesk_offsite_backup.py \\
        --dest ~/VistaSteel/_private_backups/frontdesk
Exit 0 = copied and verified; 1 = failed (the report says which step).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Protocol

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.frontdesk import backup as fb  # noqa: E402

MATCH_KEYS = ("orders", "audit_events", "audit_max_seq", "order_ids_sha256", "audit_sha256",
              "attachments", "attachments_bytes", "attachments_sha256",
              "sources", "sources_sha256",
              "inbound", "inbound_bytes", "inbound_sha256",
              "pro_links", "pro_links_sha256",
              "read_jobs", "read_jobs_sha256", "page_reads", "page_reads_sha256",
              "marked_versions", "marked_versions_sha256")


class Remote(Protocol):
    def backup(self, db: str, dest: str) -> Dict[str, Any]: ...
    def sha256(self, path: str) -> str: ...
    def get(self, remote: str, local: Path) -> None: ...


class FlyRemote:
    """The production machine, through ``fly ssh`` (no shell on the remote side)."""

    def __init__(self, app: str):
        self.app = app

    def _ssh(self, cmd: str) -> str:
        r = subprocess.run(["fly", "ssh", "console", "-a", self.app, "-C", cmd],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"remote command failed ({r.returncode})")
        return r.stdout

    def backup(self, db: str, dest: str) -> Dict[str, Any]:
        out = self._ssh(f"python -m src.frontdesk.backup backup --db {db} --dest {dest}")
        lines = [ln for ln in out.splitlines() if ln.startswith("{")]
        if not lines:
            raise RuntimeError("no backup report from the server")
        return json.loads(lines[-1])

    def sha256(self, path: str) -> str:
        return self._ssh(f"sha256sum {path}").split()[0]

    def get(self, remote: str, local: Path) -> None:
        r = subprocess.run(["fly", "ssh", "sftp", "get", remote, str(local), "-a", self.app],
                           capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 or not local.is_file():
            raise RuntimeError("sftp copy failed")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# The marked-copy keys' values when nothing is marked. A server still on the
# release before marked copies reports no such keys; for a copy with no
# marked versions that is the same fact, so the off-site copy taken just
# before the deploy still verifies.
_MARKED_NONE = {"marked_versions": 0, "marked_versions_sha256": fb._digest(())}


def _mismatch(a: Dict[str, Any], b: Dict[str, Any]) -> list:
    """The MATCH_KEYS whose values differ between summary ``a`` (this side)
    and ``b``. A marked-copy key that ``b`` lacks matches only while ``a``
    holds nothing marked for it."""
    return [k for k in MATCH_KEYS if a.get(k) != b.get(k)
            and not (k not in b and k in _MARKED_NONE and a.get(k) == _MARKED_NONE[k])]


def pull(remote: Remote, *, remote_db: str, remote_dest: str, dest: Path) -> Dict[str, Any]:
    """One off-site copy + verification + restore drill. Counts-only report."""
    rep: Dict[str, Any] = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    os.umask(0o077)
    dest.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(dest, 0o700)

    def fail(step: str) -> Dict[str, Any]:
        rep.update(status="failed", step=step)
        return rep

    try:
        server = remote.backup(remote_db, remote_dest)
    except Exception as exc:
        rep["error"] = type(exc).__name__
        return fail("server backup")
    if "backup" not in server:
        return fail("server backup")
    name = server["backup"]
    rep.update(backup=name, server={k: server.get(k) for k in ("integrity", *MATCH_KEYS[:2],
                                                              "attachments", "attachments_mismatched")})
    local = dest / name
    try:
        remote_sha = remote.sha256(f"{remote_dest}/{name}")
        remote.get(f"{remote_dest}/{name}", local)
        remote.get(f"{remote_dest}/{Path(name).with_suffix('.json')}", local.with_suffix(".json"))
    except Exception as exc:
        rep["error"] = type(exc).__name__
        return fail("copy")
    for p in (local, local.with_suffix(".json")):
        os.chmod(p, 0o600)
    rep["sha256_match"] = _sha256(local) == remote_sha
    if not rep["sha256_match"]:
        return fail("sha256")

    # Marked-copy files sit beside a backup, outside the database, named by
    # their SHA-256; the server's backup keeps them in <remote_dest>/frontdesk_marked/.
    # Fetch only the ones not here yet, each into a throwaway folder first:
    # it gets its place only when its bytes hash to its name. One file that
    # cannot be fetched or is refused does not hold back the others; the run
    # then fails at the first such step, and the next run asks for it again.
    rep["marked_files_fetched"] = 0
    marked = fb.default_marked_dir(local)
    try:
        missing = [sha for sha in fb.marked_shas(local) if not (marked / f"{sha}.pdf").exists()]
    except Exception as exc:
        rep["error"] = type(exc).__name__
        return fail("marked files copy")
    failed_step = None
    if missing:
        marked.mkdir(mode=0o700, exist_ok=True)
        os.chmod(marked, 0o700)
        incoming = Path(tempfile.mkdtemp(prefix="fd_marked_incoming_", dir=dest))
        try:
            for sha in missing:
                got = incoming / f"{sha}.pdf"
                try:
                    remote.get(f"{remote_dest}/{marked.name}/{sha}.pdf", got)
                    same = _sha256(got) == sha
                except Exception as exc:
                    rep["error"] = type(exc).__name__
                    failed_step = failed_step or "marked files copy"
                    continue
                if not same:                                   # refused: never kept
                    failed_step = failed_step or "marked files sha256"
                    continue
                os.chmod(got, 0o600)
                if not (marked / got.name).exists():
                    os.replace(got, marked / got.name)
                    rep["marked_files_fetched"] += 1
        finally:
            shutil.rmtree(incoming, ignore_errors=True)        # the throwaway incoming folder only
    if failed_step:
        return fail(failed_step)

    here = fb.summary(local)
    rep["local_healthy"] = fb.healthy(here)
    rep["local_vs_server_mismatch"] = _mismatch(here, server)
    if not rep["local_healthy"] or rep["local_vs_server_mismatch"]:
        return fail("local verify")

    drill = Path(tempfile.mkdtemp(prefix="fd_restore_drill_"))
    try:
        os.chmod(drill, 0o700)
        fb.restore(drill / "frontdesk.db", local, offline=True, confirm=True)
        rep["restore_mismatch"] = _mismatch(fb.summary(drill / "frontdesk.db"), here)
    except Exception as exc:
        rep["error"] = type(exc).__name__
        return fail("restore drill")
    finally:
        shutil.rmtree(drill, ignore_errors=True)        # the throwaway drill copy only
    if rep["restore_mismatch"]:
        return fail("restore drill")
    rep["status"] = "ok"
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Off-site Front Desk backup, verified + restore drill")
    ap.add_argument("--app", default="cnstruct-pro-api")
    ap.add_argument("--remote-db", default="/data/frontdesk.db")
    ap.add_argument("--remote-dest", default="/data/backups/frontdesk")
    ap.add_argument("--dest", type=Path, required=True, help="local folder on an encrypted disk")
    a = ap.parse_args(argv)
    rep = pull(FlyRemote(a.app), remote_db=a.remote_db, remote_dest=a.remote_dest,
               dest=a.dest.expanduser())
    line = json.dumps(rep, sort_keys=True)
    log = a.dest.expanduser() / "offsite_log.jsonl"
    with log.open("a") as f:
        f.write(line + "\n")
    os.chmod(log, 0o600)
    print(line)
    return 0 if rep["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
