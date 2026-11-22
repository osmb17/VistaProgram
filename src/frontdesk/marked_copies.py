"""Front Desk marked copies: an estimator's markups saved as new PDF versions.

The contractor's original attachment is never touched. Each save is a
write-once version row (plain INSERT only: a replacing insert deletes the old
row without firing the write-once DELETE trigger) pointing at a PDF
file named by its SHA-256. Copy numbers and version numbers start at 1; 0 is
reserved for "the original" (``base_version`` 0 = nothing saved yet).
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional

from .parsers import now_iso
from .workflow import (ROLE_EDITOR, Actor, Conflict, Forbidden, FrontDeskError, FrontDeskStore,
                       NotFound)

log = logging.getLogger("cnstruct.frontdesk")

FREE_SPACE_FLOOR = 0.20
STORAGE_FULL_MSG = "Storage is nearly full; nothing was saved"


class StorageFull(FrontDeskError):
    status_code = 507


def default_marked_dir(frontdesk_db: Path) -> Path:
    return Path(frontdesk_db).parent / "frontdesk_marked"


def markup_enabled() -> bool:
    return os.getenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def _check_pdf(data: bytes) -> None:
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(b"%PDF-"):
        raise FrontDeskError("The marked copy is not a PDF.")
    try:
        import fitz  # type: ignore
        doc = fitz.open(stream=bytes(data), filetype="pdf")
        try:
            pages = doc.page_count
        finally:
            doc.close()
    except Exception:
        raise FrontDeskError("The marked copy could not be opened as a PDF.") from None
    if pages < 1:
        raise FrontDeskError("The marked copy has no pages.")


class MarkedCopyStore:
    def __init__(self, store: FrontDeskStore, files_dir: Path, *,
                 free_floor: float = FREE_SPACE_FLOOR, disk_usage=shutil.disk_usage):
        self.store = store
        self.files_dir = Path(files_dir)
        self.free_floor = free_floor
        self._disk_usage = disk_usage

    # ── files ────────────────────────────────────────────────────────────────
    def _path(self, sha: str) -> Path:
        return self.files_dir / f"{sha}.pdf"

    def _check_space(self, nbytes: int, order_id: str, index: int) -> None:
        probe = self.files_dir
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        u = self._disk_usage(str(probe))
        frac = (u.free - nbytes) / u.total if u.total > 0 else 0.0
        if frac < self.free_floor:
            log.warning("frontdesk marked copy refused: storage nearly full order=%s attachment=%s "
                        "free_fraction_after=%.3f needed_bytes=%d", order_id, index, frac, nbytes)
            raise StorageFull(STORAGE_FULL_MSG)

    def _write_file(self, sha: str, data: bytes) -> bool:
        """Store the bytes under their hash; True when this call created the file."""
        self.files_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.files_dir, 0o700)
        dest = self._path(sha)
        if dest.exists():
            return False
        fd, tmp = tempfile.mkstemp(dir=self.files_dir, prefix=".tmp-", suffix=".part")
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dest)
            return True
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ── reads ────────────────────────────────────────────────────────────────
    def summary(self, order_id: str, index: int) -> Dict[str, Any]:
        with self.store._conn() as c:
            self.store._row(c, order_id)
            a = c.execute("SELECT filename, sha256, length(data) AS n FROM fd_attachments "
                          "WHERE order_id=? AND idx=?", (order_id, int(index))).fetchone()
            if a is None:
                raise NotFound("No such attachment.")
            copies = c.execute("SELECT * FROM fd_marked_copies WHERE order_id=? AND attachment_idx=? "
                               "ORDER BY copy_no", (order_id, int(index))).fetchall()
            versions = c.execute("SELECT * FROM fd_marked_versions WHERE order_id=? AND attachment_idx=? "
                                 "ORDER BY copy_no, version", (order_id, int(index))).fetchall()
        out = []
        for cp in copies:
            out.append({
                "copy": cp["copy_no"], "label": cp["label"],
                "forked_from_copy": cp["forked_from_copy"],
                "forked_from_version": cp["forked_from_version"],
                "created_by": cp["created_by"], "created_at": cp["created_at"],
                "versions": [{"version": v["version"], "base_version": v["base_version"],
                              "sha256": v["sha256"], "size_bytes": v["size_bytes"],
                              "saved_by": v["saved_by"], "saved_at": v["saved_at"]}
                             for v in versions if v["copy_no"] == cp["copy_no"]]})
        return {"original": {"filename": a["filename"], "size_bytes": a["n"], "sha256": a["sha256"]},
                "copies": out}

    def read(self, order_id: str, index: int, copy: Optional[int] = None,
             version: Optional[int] = None) -> bytes:
        """No ``copy`` = the original attachment; no ``version`` = the latest."""
        if copy is None:
            return self.store.attachment(order_id, index)["data"]
        with self.store._conn() as c:
            self.store._row(c, order_id)
            if version is None:
                row = c.execute("SELECT sha256, size_bytes FROM fd_marked_versions WHERE order_id=? "
                                "AND attachment_idx=? AND copy_no=? ORDER BY version DESC LIMIT 1",
                                (order_id, int(index), int(copy))).fetchone()
            else:
                row = c.execute("SELECT sha256, size_bytes FROM fd_marked_versions WHERE order_id=? "
                                "AND attachment_idx=? AND copy_no=? AND version=?",
                                (order_id, int(index), int(copy), int(version))).fetchone()
        if row is None:
            raise NotFound("No such marked copy.")
        try:
            data = self._path(row["sha256"]).read_bytes()
        except FileNotFoundError:
            raise Conflict("The stored marked copy file is missing.") from None
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise Conflict("The stored marked copy does not match its SHA-256.")
        return data

    # ── save ─────────────────────────────────────────────────────────────────
    def save(self, actor: Actor, order_id: str, index: int, copy: int, base_version: int,
             data: bytes) -> Dict[str, Any]:
        """Save ``data`` as the next version of ``copy``, or, when ``base_version``
        is behind the copy's latest version, as version 1 of a new conflict copy.
        A copy's first save has ``base_version`` 0."""
        actor.require(ROLE_EDITOR, "Saving a marked copy")
        if not actor.is_human:
            raise Forbidden("A marked copy must be saved by a signed-in person.")
        _check_pdf(data)
        data = bytes(data)
        index = int(index)
        self._check_space(len(data), order_id, index)
        sha = hashlib.sha256(data).hexdigest()
        copy, base_version = int(copy), int(base_version)
        # A file left behind by a failure after it was written is an accepted orphan:
        # files are shared by sha256, so deleting one could orphan a row another save
        # committed meanwhile.
        with self.store._conn(write=True) as c:
            row = self.store._row(c, order_id)
            if row["status"] == "rejected":
                raise Conflict("A rejected order cannot be marked up.")
            att = c.execute("SELECT filename, sha256 FROM fd_attachments WHERE order_id=? AND idx=?",
                            (order_id, index)).fetchone()
            if att is None:
                raise NotFound("No such attachment.")
            latest = c.execute("SELECT MAX(version) FROM fd_marked_versions WHERE order_id=? "
                               "AND attachment_idx=? AND copy_no=?",
                               (order_id, index, copy)).fetchone()[0]
            # Decide first, write second: every refusal happens before the
            # file or any row exists.
            fork = None
            new_copy = None   # (copy_no, label, forked_from_copy, forked_from_version)
            if latest is None:
                if copy != 1:
                    raise NotFound("No such marked copy.")
                if base_version != 0:
                    raise FrontDeskError("Unknown base version.")
                version, conflict = 1, False
                label = att["filename"] or f"attachment {index}"
                new_copy = (copy, label, None, None)
            else:
                if base_version < 0 or base_version > latest:
                    raise FrontDeskError("Unknown base version.")
                parent = c.execute("SELECT label FROM fd_marked_copies WHERE order_id=? AND "
                                   "attachment_idx=? AND copy_no=?",
                                   (order_id, index, copy)).fetchone()["label"]
                if base_version == latest:
                    version, conflict, label = latest + 1, False, parent
                else:
                    copy_no = c.execute("SELECT MAX(copy_no) FROM fd_marked_copies WHERE order_id=? "
                                        "AND attachment_idx=?", (order_id, index)).fetchone()[0] + 1
                    label = f"{parent} (conflict {date.today().isoformat()})"
                    new_copy = (copy_no, label, copy, base_version)
                    version, conflict, fork, copy = 1, True, (copy, base_version), copy_no
            self._write_file(sha, data)
            ts = now_iso()
            if new_copy is not None:
                c.execute("INSERT INTO fd_marked_copies(order_id,attachment_idx,copy_no,label,"
                          "from_sha256,forked_from_copy,forked_from_version,created_by,created_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?)",
                          (order_id, index, new_copy[0], new_copy[1], att["sha256"],
                           new_copy[2], new_copy[3], actor.user_id, ts))
            c.execute("INSERT INTO fd_marked_versions(order_id,attachment_idx,copy_no,version,"
                      "base_version,sha256,size_bytes,saved_by,saved_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (order_id, index, copy, version, 0 if conflict else base_version, sha,
                       len(data), actor.user_id, ts))
            details = {"attachment_index": index, "copy": copy, "version": version,
                       "base_version": 0 if conflict else base_version,
                       "sha256": sha, "size_bytes": len(data)}
            if conflict:   # the fork point lives in fd_marked_copies and here, not in the v1 row
                details.update(forked_from_copy=fork[0], forked_from_version=fork[1])
            self.store._audit(c, order_id, actor,
                              "marked_copy_conflict" if conflict else "marked_copy_saved",
                              row["status"], row["status"], details)
        return {"copy": copy, "version": version, "conflict": conflict, "label": label}
