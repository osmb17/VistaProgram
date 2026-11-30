"""Front Desk marked copies: schema, store and HTTP routes (synthetic data only)."""
import functools
import hashlib
import inspect
import json
import logging
import os
import sqlite3
import stat
from collections import namedtuple
from datetime import date
from email.message import EmailMessage

import fitz  # type: ignore
import pytest

from src.frontdesk import marked_copies
from src.frontdesk.marked_copies import (STORAGE_FULL_MSG, MarkedCopyStore, StorageFull,
                                         default_marked_dir, markup_enabled)
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict, FrontDeskError,
                                    FrontDeskStore, Forbidden, NotFound)
from starlette.requests import Request

from tests.pro_auth_support import bearer, secured_client

EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
SERVICE = Actor("service", frozenset({ROLE_EDITOR}), is_human=False)
NOBODY = Actor("u_none", frozenset())


OLD_LINKS_DDL = """
    CREATE TABLE fd_pro_links (
        link_id TEXT PRIMARY KEY,
        order_id TEXT NOT NULL,
        attachment_idx INTEGER NOT NULL,
        attachment_sha256 TEXT NOT NULL,
        filename TEXT,
        status TEXT NOT NULL CHECK (status IN ('pending','linked','failed')),
        pro_job_id TEXT,
        pro_input_sha256 TEXT,
        requested_by TEXT NOT NULL,
        requested_at TEXT NOT NULL,
        finished_at TEXT,
        failure TEXT
    );
    CREATE UNIQUE INDEX fd_pro_links_active
        ON fd_pro_links(order_id, attachment_idx) WHERE status IN ('pending','linked');
    CREATE UNIQUE INDEX fd_pro_links_job
        ON fd_pro_links(pro_job_id) WHERE pro_job_id IS NOT NULL;
    CREATE TRIGGER fd_pro_links_final BEFORE UPDATE ON fd_pro_links
        WHEN OLD.status <> 'pending' OR NEW.link_id <> OLD.link_id
          OR NEW.order_id <> OLD.order_id OR NEW.attachment_idx <> OLD.attachment_idx
          OR NEW.attachment_sha256 <> OLD.attachment_sha256
          OR NEW.requested_by <> OLD.requested_by OR NEW.requested_at <> OLD.requested_at
        BEGIN SELECT RAISE(ABORT, 'PRO links are permanent'); END;
    CREATE TRIGGER fd_pro_links_no_delete BEFORE DELETE ON fd_pro_links
        BEGIN SELECT RAISE(ABORT, 'PRO links are permanent'); END;
"""

# What the release before marked copies runs on every start (the same DDL
# with IF NOT EXISTS). A rollback to that release runs it on a migrated database.
OLD_STARTUP_DDL = (OLD_LINKS_DDL.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ")
                   .replace("CREATE UNIQUE INDEX ", "CREATE UNIQUE INDEX IF NOT EXISTS ")
                   .replace("CREATE TRIGGER ", "CREATE TRIGGER IF NOT EXISTS "))


def make_pre_markup_db(db):
    """A frontdesk.db as it was before marked copies: old fd_pro_links
    (no source columns, old unique index and freeze trigger) with one linked row."""
    with sqlite3.connect(db) as c:
        c.executescript(OLD_LINKS_DDL)
        c.execute("INSERT INTO fd_pro_links VALUES ('pl_old','o1',0,'abc','S-1.pdf','linked',"
                  "'job1','abc','u','2030-01-01T00:00:00+00:00','2030-01-01T00:00:01+00:00',NULL)")
    return db


def link(c, link_id, copy=None, version=None, status="pending", order="o"):
    c.execute("INSERT INTO fd_pro_links(link_id,order_id,attachment_idx,attachment_sha256,status,"
              "requested_by,requested_at,source_copy,source_version) VALUES (?,?,?,?,?,?,?,?,?)",
              (link_id, order, 0, "h", status, "u", "t", copy, version))


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def schema_state(db):
    with sqlite3.connect(db) as c:
        cols = [tuple(r) for r in c.execute("PRAGMA table_info(fd_pro_links)")]
        objs = {(r[0], r[1]): " ".join((r[2] or "").split()) for r in c.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE tbl_name='fd_pro_links' "
            "AND type IN ('index','trigger')")}
    return cols, objs


def test_marked_tables_are_write_once(store):
    with sqlite3.connect(store.db_path) as c:
        c.execute("INSERT INTO fd_marked_copies VALUES ('o',0,1,'L','s',NULL,NULL,'u','t')")
        c.execute("INSERT INTO fd_marked_versions VALUES ('o',0,1,1,1,'s',10,'u','t')")
        for sql in ("UPDATE fd_marked_copies SET label='x'", "DELETE FROM fd_marked_copies",
                    "UPDATE fd_marked_versions SET sha256='x'", "DELETE FROM fd_marked_versions"):
            with pytest.raises(sqlite3.DatabaseError, match="write-once"):
                c.execute(sql)


def test_old_database_gains_source_columns(tmp_path):
    db = tmp_path / "frontdesk.db"
    make_pre_markup_db(db)
    FrontDeskStore(db)
    with sqlite3.connect(db) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(fd_pro_links)")}
        idx = {r[1] for r in c.execute("PRAGMA index_list(fd_pro_links)")}
        assert {"source_copy", "source_version"} <= cols
        assert "fd_pro_links_active" in idx and "fd_pro_links_active_src" not in idx
        sql = c.execute("SELECT sql FROM sqlite_master WHERE name='fd_pro_links_active'").fetchone()[0]
        assert "source_copy" in sql                  # the old name now holds the per-source rule
        row = c.execute("SELECT link_id, status, source_copy, source_version FROM fd_pro_links").fetchall()
        assert row == [("pl_old", "linked", None, None)]


def test_old_and_fresh_databases_end_identical(tmp_path):
    old = make_pre_markup_db(tmp_path / "old.db")
    FrontDeskStore(old)
    FrontDeskStore(old)  # restarting is a no-op
    FrontDeskStore(tmp_path / "fresh.db")
    assert schema_state(old) == schema_state(tmp_path / "fresh.db")


def test_a_rollback_to_the_previous_release_still_starts(tmp_path):
    """With an original and a marked copy of one attachment both linked, the
    previous release must still start. Its CREATE UNIQUE INDEX IF NOT EXISTS
    fd_pro_links_active must find the per-source index under that name and do
    nothing; under any other name it is built, fails on the two rows, and the
    whole PRO API stops at startup."""
    db = make_pre_markup_db(tmp_path / "frontdesk.db")     # pl_old: original of o1/0, linked
    FrontDeskStore(db)
    with sqlite3.connect(db) as c:
        link(c, "pl_marked", 1, 1, status="linked", order="o1")
        c.executescript(OLD_STARTUP_DDL)                     # the previous release starting
        with pytest.raises(sqlite3.IntegrityError):          # still one active link per original
            link(c, "pl_again", order="o1")


def test_a_database_from_an_earlier_build_ends_like_a_fresh_one(tmp_path):
    """Earlier builds of this change named the per-source index
    fd_pro_links_active_src; such a database must end like a fresh one."""
    db = tmp_path / "frontdesk.db"
    FrontDeskStore(db)
    with sqlite3.connect(db) as c:
        sql = c.execute("SELECT sql FROM sqlite_master WHERE name='fd_pro_links_active'").fetchone()[0]
        c.execute("DROP INDEX fd_pro_links_active")
        c.execute(sql.replace("fd_pro_links_active", "fd_pro_links_active_src", 1))
    FrontDeskStore(db)
    FrontDeskStore(tmp_path / "fresh.db")
    assert schema_state(db) == schema_state(tmp_path / "fresh.db")


def test_migrated_freeze_trigger_covers_source_columns(tmp_path):
    db = make_pre_markup_db(tmp_path / "frontdesk.db")
    FrontDeskStore(db)
    with sqlite3.connect(db) as c:
        link(c, "pl_new", 1, 1)
        for col in ("source_copy", "source_version"):
            with pytest.raises(sqlite3.DatabaseError, match="permanent"):
                c.execute(f"UPDATE fd_pro_links SET {col}=9 WHERE link_id='pl_new'")
        with pytest.raises(sqlite3.DatabaseError, match="permanent"):
            c.execute("UPDATE fd_pro_links SET source_copy=NULL WHERE link_id='pl_new'")
        c.execute("UPDATE fd_pro_links SET status='failed' WHERE link_id='pl_new'")  # pending may finish


def test_freeze_trigger_refuses_setting_source_from_null(store):
    with sqlite3.connect(store.db_path) as c:
        link(c, "pl1")
        with pytest.raises(sqlite3.DatabaseError, match="permanent"):
            c.execute("UPDATE fd_pro_links SET source_copy=1, source_version=1 WHERE link_id='pl1'")


def test_one_active_link_per_source(store):
    with sqlite3.connect(store.db_path) as c:
        link(c, "pl_orig")
        link(c, "pl_m11", 1, 1)
        link(c, "pl_m12", 1, 2)
        with pytest.raises(sqlite3.IntegrityError):
            link(c, "pl_orig2")
        with pytest.raises(sqlite3.IntegrityError):
            link(c, "pl_m11b", 1, 1, status="linked")
        link(c, "pl_old_failed", 1, 1, status="failed")  # failed rows are history, not active


def test_link_out_has_source_fields(store):
    with sqlite3.connect(store.db_path) as c:
        c.row_factory = sqlite3.Row
        link(c, "pl1", 2, 3)
        out = FrontDeskStore._link_out(c.execute("SELECT * FROM fd_pro_links").fetchone())
    assert out["source_copy"] == 2 and out["source_version"] == 3


# ── MarkedCopyStore: save, read, summary ─────────────────────────────────────
def synthetic_pdf(freetext=None) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "SYNTHETIC DRAWING S-1")
    if freetext:
        page.add_freetext_annot(fitz.Rect(72, 100, 300, 140), freetext)
    data = doc.tobytes()
    doc.close()
    return data


ORIGINAL = synthetic_pdf()


@functools.lru_cache(maxsize=None)
def marked_pdf(note="check cover") -> bytes:      # cached: fitz output is not byte-stable
    return synthetic_pdf(note)


def zero_page_pdf() -> bytes:
    """A syntactically valid PDF whose page tree is empty."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [] /Count 0 >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 3\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size 3 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


def rfq() -> bytes:
    m = EmailMessage()
    m["From"] = "Jo Example <jo@example-builders.test>"
    m["Subject"] = "RFQ synthetic marked copies"
    m["Message-ID"] = "<synthetic-marked@example-builders.test>"
    m["Date"] = "Mon, 01 Jan 2030 08:00:00 -0800"
    m.set_content("Please quote the attached.\n")
    m.add_attachment(ORIGINAL, maintype="application", subtype="pdf", filename="S-1 cages.pdf")
    return bytes(m)


def order_with_pdf(store) -> str:
    return store.intake_email(EDITOR, rfq(), today=date(2030, 1, 10))["order_id"]


@pytest.fixture
def mc(store, tmp_path):
    return MarkedCopyStore(store, tmp_path / "marked", disk_usage=roomy_disk)


Usage = namedtuple("Usage", "total used free")


def roomy_disk(path):          # tests never depend on the real disk's free space
    return Usage(10**12, 10**11, 9 * 10**11)


def full_disk(path):
    return Usage(1000, 850, 150)


def marked_rows(store):
    with sqlite3.connect(store.db_path) as c:
        return c.execute("SELECT COUNT(*) FROM fd_marked_versions").fetchone()[0]


def pdf_files(m):
    return list(m.files_dir.glob("*.pdf")) if m.files_dir.exists() else []


def test_first_save_creates_copy_1_version_1_and_keeps_original(mc, store):
    oid = order_with_pdf(store)
    before = store.attachment(oid, 0)["data"]
    out = mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    assert out == {"copy": 1, "version": 1, "conflict": False, "label": "S-1 cages.pdf"}
    assert store.attachment(oid, 0)["data"] == before
    assert mc.read(oid, 0, 1) == marked_pdf()
    f = mc.files_dir / f"{hashlib.sha256(marked_pdf()).hexdigest()}.pdf"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and stat.S_IMODE(mc.files_dir.stat().st_mode) == 0o700


def test_next_save_on_current_base_is_version_2(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    out = mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("b"))
    assert (out["copy"], out["version"], out["conflict"]) == (1, 2, False)
    assert mc.read(oid, 0, 1) == marked_pdf("b")            # no version = latest
    assert mc.read(oid, 0, 1, 1) == marked_pdf("a")


def test_stale_base_makes_conflict_copy(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("b"))
    out = mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("c"))
    assert out == {"copy": 2, "version": 1, "conflict": True,
                   "label": f"S-1 cages.pdf (conflict {date.today().isoformat()})"}
    s = mc.summary(oid, 0)["copies"]
    assert [c["copy"] for c in s] == [1, 2]
    assert [v["version"] for v in s[0]["versions"]] == [1, 2]
    assert (s[1]["forked_from_copy"], s[1]["forked_from_version"]) == (1, 1)
    assert mc.read(oid, 0, 2) == marked_pdf("c")


@pytest.mark.parametrize("case,exc", [
    ("empty", FrontDeskError), ("not_pdf", FrontDeskError), ("broken", FrontDeskError),
    ("zero_pages", FrontDeskError), ("base_above_latest", FrontDeskError),
    ("missing_copy", NotFound), ("rejected", Conflict), ("service", Forbidden),
    ("no_roles", Forbidden), ("full_disk", StorageFull)])
def test_refused_saves_store_nothing(mc, store, tmp_path, case, exc):
    oid = order_with_pdf(store)
    actor, data, copy, base, target = EDITOR, marked_pdf(), 1, 0, mc
    if case == "empty":
        data = b""
    elif case == "not_pdf":
        data = b"not a pdf"
    elif case == "broken":
        data = b"%PDF-1.7 broken"
    elif case == "zero_pages":
        data = zero_page_pdf()
    elif case == "base_above_latest":
        base = 5
    elif case == "missing_copy":
        copy = 2
    elif case == "rejected":
        store.reject(APPROVER, oid, store.get(oid)["version"], "synthetic")
    elif case == "service":
        actor = SERVICE
    elif case == "no_roles":
        actor = NOBODY
    elif case == "full_disk":
        target = MarkedCopyStore(store, tmp_path / "marked_full", disk_usage=full_disk)
    with pytest.raises(exc) as e:
        target.save(actor, oid, 0, copy=copy, base_version=base, data=data)
    if case == "full_disk":
        assert str(e.value) == STORAGE_FULL_MSG and e.value.status_code == 507
    assert marked_rows(store) == 0
    assert pdf_files(mc) == [] and pdf_files(target) == []


def test_unknown_order_or_attachment_is_not_found(mc, store):
    oid = order_with_pdf(store)
    with pytest.raises(NotFound):
        mc.save(EDITOR, "fd_nope", 0, copy=1, base_version=0, data=marked_pdf())
    with pytest.raises(NotFound):
        mc.save(EDITOR, oid, 9, copy=1, base_version=0, data=marked_pdf())
    assert marked_rows(store) == 0 and pdf_files(mc) == []


def test_same_bytes_twice_share_one_file(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf())
    assert marked_rows(store) == 2 and len(pdf_files(mc)) == 1


def test_read_refuses_a_tampered_file(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    pdf_files(mc)[0].write_bytes(marked_pdf("tampered"))
    with pytest.raises(Conflict, match="does not match its SHA-256"):
        mc.read(oid, 0, 1)


def test_read_original_and_unknown_targets(mc, store):
    oid = order_with_pdf(store)
    assert mc.read(oid, 0) == ORIGINAL
    with pytest.raises(NotFound):
        mc.read(oid, 0, 1)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    with pytest.raises(NotFound):
        mc.read(oid, 0, 1, 7)


def test_audit_has_ids_not_names(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    ev = [a for a in store.audit(oid) if a["action"] == "marked_copy_saved"]
    assert len(ev) == 1
    assert set(ev[0]["details"]) == {"attachment_index", "copy", "version", "base_version",
                                     "sha256", "size_bytes"}
    assert "S-1" not in json.dumps(ev[0]["details"])


def test_summary_lists_original_and_copies(mc, store):
    oid = order_with_pdf(store)
    assert mc.summary(oid, 0)["copies"] == []
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("b"))
    s = mc.summary(oid, 0)
    assert s["original"] == {"filename": "S-1 cages.pdf", "size_bytes": len(ORIGINAL),
                             "sha256": hashlib.sha256(ORIGINAL).hexdigest()}
    c = s["copies"][0]
    assert (c["copy"], c["label"], c["created_by"]) == (1, "S-1 cages.pdf", "u_editor")
    assert c["forked_from_copy"] is None and c["forked_from_version"] is None and c["created_at"]
    assert [v["version"] for v in c["versions"]] == [1, 2]
    assert [v["base_version"] for v in c["versions"]] == [0, 1]
    v2 = c["versions"][1]
    assert v2["sha256"] == hashlib.sha256(marked_pdf("b")).hexdigest()
    assert v2["size_bytes"] == len(marked_pdf("b")) and v2["saved_by"] == "u_editor" and v2["saved_at"]


def test_plain_insert_never_replaces_an_existing_key(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    with sqlite3.connect(store.db_path) as c:
        for sql in ("INSERT INTO fd_marked_versions VALUES (?,0,1,1,0,'x',1,'u','t')",
                    "INSERT INTO fd_marked_copies VALUES (?,0,1,'L','x',NULL,NULL,'u','t')"):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(sql, (oid,))
    src = inspect.getsource(marked_copies).upper()
    assert "OR REPLACE" not in src and "ON CONFLICT" not in src


def test_markup_enabled_reads_the_env_flag(monkeypatch):
    monkeypatch.delenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", raising=False)
    assert markup_enabled() is False
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "1")
    assert markup_enabled() is True


def test_default_marked_dir_sits_beside_the_database(tmp_path):
    assert default_marked_dir(tmp_path / "frontdesk.db") == tmp_path / "frontdesk_marked"


def test_two_saves_from_the_original_both_survive(mc, store):
    oid = order_with_pdf(store)
    a = mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    b = mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("b"))
    assert a == {"copy": 1, "version": 1, "conflict": False, "label": "S-1 cages.pdf"}
    assert b == {"copy": 2, "version": 1, "conflict": True,
                 "label": f"S-1 cages.pdf (conflict {date.today().isoformat()})"}
    s = mc.summary(oid, 0)["copies"]
    assert (s[1]["forked_from_copy"], s[1]["forked_from_version"]) == (1, 0)
    assert mc.read(oid, 0, 1) == marked_pdf("a") and mc.read(oid, 0, 2) == marked_pdf("b")
    assert mc.read(oid, 0) == ORIGINAL


def test_conflict_copy_v1_row_stores_base_zero(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("b"))
    mc.save(EDITOR, oid, 0, copy=1, base_version=1, data=marked_pdf("c"))
    assert mc.summary(oid, 0)["copies"][1]["versions"][0]["base_version"] == 0


@pytest.mark.parametrize("base", [-1, 5])
def test_unknown_base_on_existing_copy_is_refused(mc, store, base):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    with pytest.raises(FrontDeskError) as e:
        mc.save(EDITOR, oid, 0, copy=1, base_version=base, data=marked_pdf("b"))
    assert str(e.value) == "Unknown base version." and e.value.status_code == 400
    assert marked_rows(store) == 1


def test_conflict_save_audits_marked_copy_conflict(mc, store):
    oid = order_with_pdf(store)
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("a"))
    mc.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf("b"))
    ev = [a for a in store.audit(oid) if a["action"].startswith("marked_copy_")]
    assert [a["action"] for a in ev] == ["marked_copy_saved", "marked_copy_conflict"]
    d = ev[1]["details"]
    assert set(d) == {"attachment_index", "copy", "version", "base_version", "forked_from_copy",
                      "forked_from_version", "sha256", "size_bytes"}
    assert (d["copy"], d["version"], d["base_version"], d["forked_from_copy"],
            d["forked_from_version"]) == (2, 1, 0, 1, 0)
    assert "S-1" not in json.dumps(d)


def test_storage_full_refusal_is_logged_without_file_names(mc, store, tmp_path, caplog):
    oid = order_with_pdf(store)
    full = MarkedCopyStore(store, tmp_path / "marked_full", disk_usage=full_disk)
    with caplog.at_level(logging.WARNING, logger="cnstruct.frontdesk"):
        with pytest.raises(StorageFull):
            full.save(EDITOR, oid, 0, copy=1, base_version=0, data=marked_pdf())
    msgs = [r.getMessage() for r in caplog.records if "storage nearly full" in r.getMessage()]
    assert len(msgs) == 1 and oid in msgs[0] and "needed_bytes=%d" % len(marked_pdf()) in msgs[0]
    assert "S-1" not in msgs[0] and ".pdf" not in msgs[0]


# ── HTTP: routes, switch and upload cap ──────────────────────────────────────
ORDERS = "/api/v1/admin/frontdesk/orders"
ENABLED = "/api/v1/admin/frontdesk/marked-copies/enabled"
MIB = 1024 * 1024
HUGE = "99999999999999999999"          # above 2**63: SQLite cannot bind it


def _env(**extra):
    return dict(CNSTRUCT_FRONTDESK_ENABLED="1", CNSTRUCT_ADMIN_IDS="admin_d,user_b,user_a",
                CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d", CNSTRUCT_FRONTDESK_EDITOR_IDS="user_b",
                **extra)


def _markup(monkeypatch, on: bool, disk_usage=roomy_disk) -> list:
    """Turn the Markup switch on or off, and make the app build its store with
    ``disk_usage`` injected, never this machine's real free space. Returns
    the stores the app builds."""
    built = []

    def build(*a, **k):
        built.append(MarkedCopyStore(*a, disk_usage=disk_usage, **k))
        return built[-1]

    monkeypatch.setattr(marked_copies, "MarkedCopyStore", build)
    if on:
        monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "1")
    else:
        monkeypatch.delenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", raising=False)
    return built


def _intake(c) -> str:
    r = c.post(f"{ORDERS}/email", headers=bearer("admin_d"),
               files={"file": ("rfq.eml", rfq(), "message/rfc822")})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


def _copies(oid, index=0) -> str:
    return f"{ORDERS}/{oid}/attachments/{index}/marked-copies"


def _save(c, oid, copy, base, data, who="user_b"):
    return c.post(f"{_copies(oid)}/{copy}/versions?base_version={base}",
                  headers={**bearer(who), "Content-Type": "application/pdf"}, content=data)


def _file(c, oid, query="", who="user_b"):
    return c.get(f"{_copies(oid)}/file{query}", headers=bearer(who))


def _route_paths(c) -> list:
    return [getattr(r, "path", "") for r in c.app.routes]


def noise_pdf(nbytes: int) -> bytes:
    """One page carrying an image of random noise: it cannot compress, so the
    PDF stays about ``nbytes`` long."""
    side = int((nbytes / 3) ** 0.5) + 1
    pix = fitz.Pixmap(fitz.csRGB, side, side, os.urandom(side * side * 3), False)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pix)
    data = doc.tobytes()
    doc.close()
    return data


def test_routes_absent_when_switch_off(monkeypatch, tmp_path):
    built = _markup(monkeypatch, on=False)
    with secured_client(monkeypatch, tmp_path / "off", **_env()) as c:
        oid = _intake(c)
        assert c.get(ENABLED, headers=bearer("user_b")).status_code == 404
        assert c.get(_copies(oid), headers=bearer("user_b")).status_code == 404
        assert _file(c, oid).status_code == 404
        assert _file(c, oid, "?copy=1").status_code == 404
        assert _save(c, oid, 1, 0, b"%PDF-1.7\n" + b"0" * (3 * MIB)).status_code == 413
        off = _route_paths(c)
    assert built == [] and not (tmp_path / "off" / "frontdesk_marked").exists()
    assert not [p for p in off if "marked-copies" in p]
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path / "on", **_env()) as c:
        on = _route_paths(c)
    # the switch adds exactly these four routes; off, the route count is unchanged
    assert len(on) == len(off) + 4
    assert sorted(set(on) - set(off)) == sorted("/api/v1/admin/frontdesk" + p for p in (
        "/marked-copies/enabled",
        "/orders/{order_id}/attachments/{index}/marked-copies",
        "/orders/{order_id}/attachments/{index}/marked-copies/file",
        "/orders/{order_id}/attachments/{index}/marked-copies/{copy}/versions"))


def test_large_save_accepted_only_when_on(monkeypatch, tmp_path):
    big = noise_pdf(21 * MIB)
    assert len(big) > 20 * MIB                     # ten times the 2 MiB default body cap
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path / "on", **_env()) as c:
        oid = _intake(c)
        r = _save(c, oid, 1, 0, big)
        assert r.status_code == 200, r.text
        assert (r.json()["copy"], r.json()["version"], r.json()["conflict"]) == (1, 1, False)
        assert _file(c, oid, "?copy=1").content == big
    _markup(monkeypatch, on=False)
    with secured_client(monkeypatch, tmp_path / "off", **_env()) as c:
        oid = _intake(c)
        assert _save(c, oid, 1, 0, big).status_code == 413


def test_editor_saves_and_downloads(monkeypatch, tmp_path):
    built = _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        r = c.get(ENABLED, headers=bearer("user_b"))
        assert r.status_code == 200 and r.json() == {"enabled": True}
        r = _save(c, oid, 1, 0, marked_pdf())
        assert r.status_code == 200, r.text
        assert r.json() == {"copy": 1, "version": 1, "conflict": False, "label": "S-1 cages.pdf"}
        for query in ("?copy=1", "?copy=1&version=1"):
            f = _file(c, oid, query)
            assert f.status_code == 200 and f.content == marked_pdf()
            assert f.headers["content-type"] == "application/octet-stream"
            assert f.headers["content-disposition"].startswith("attachment")
            assert f.headers["x-content-type-options"] == "nosniff"
        o = _file(c, oid)
        assert o.status_code == 200 and o.content == ORIGINAL
        assert o.headers["content-disposition"].startswith("attachment")
        assert o.headers["x-content-type-options"] == "nosniff"
    [mc] = built                                   # beside frontdesk.db, as default_marked_dir says
    assert mc.files_dir == tmp_path / "frontdesk_marked"
    assert (mc.files_dir / f"{hashlib.sha256(marked_pdf()).hexdigest()}.pdf").read_bytes() == marked_pdf()


def test_service_key_and_strangers_cannot_save(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env(CNSTRUCT_SERVICE_KEY="svc-test-key")) as c:
        oid = _intake(c)
        url = f"{_copies(oid)}/1/versions?base_version=0"
        reads = []
        real_body = Request.body

        async def spy_body(self):
            reads.append(self.url.path)
            return await real_body(self)

        monkeypatch.setattr(Request, "body", spy_body)
        r = c.post(url, headers={"X-Service-Key": "svc-test-key"}, content=marked_pdf())
        assert r.status_code == 403                                        # never the service key
        assert r.json()["detail"] == "A marked copy must be saved by a signed-in person."
        assert reads == []                                                 # refused before the body is read
        assert _save(c, oid, 1, 0, marked_pdf(), who="user_a").status_code == 403   # no Front Desk role
        assert _save(c, oid, 1, 0, marked_pdf(), who="free_c").status_code == 403   # not staff
        assert c.post(url, content=marked_pdf()).status_code == 401
        assert c.get(_copies(oid), headers=bearer("user_a")).status_code == 403
        assert _file(c, oid, who="user_a").status_code == 403
        assert c.get(_copies(oid), headers=bearer("admin_d")).json()["copies"] == []
    assert not list(tmp_path.glob("frontdesk_marked/*.pdf"))


def test_storage_full_is_507(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True, disk_usage=full_disk)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        r = _save(c, oid, 1, 0, marked_pdf())
        assert r.status_code == 507 and r.json()["detail"] == STORAGE_FULL_MSG
        assert c.get(_copies(oid), headers=bearer("user_b")).json()["copies"] == []
    assert not list(tmp_path.glob("frontdesk_marked/*.pdf"))


def test_http_two_saves_from_the_original_both_download(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        a = _save(c, oid, 1, 0, marked_pdf("a"))
        b = _save(c, oid, 1, 0, marked_pdf("b"), who="admin_d")
        assert a.status_code == 200 and b.status_code == 200, b.text
        assert (a.json()["copy"], a.json()["version"], a.json()["conflict"]) == (1, 1, False)
        assert (b.json()["copy"], b.json()["version"], b.json()["conflict"]) == (2, 1, True)
        assert _file(c, oid, "?copy=1").content == marked_pdf("a")
        assert _file(c, oid, "?copy=2").content == marked_pdf("b")
        assert _file(c, oid, "?copy=2&version=1").content == marked_pdf("b")
        assert _file(c, oid).content == ORIGINAL


def test_summary_labels_who_saved_without_user_ids(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        assert _save(c, oid, 1, 0, marked_pdf("a")).status_code == 200
        assert _save(c, oid, 1, 1, marked_pdf("b"), who="admin_d").status_code == 200
        r = c.get(_copies(oid), headers=bearer("user_b"))
        assert r.status_code == 200, r.text
    s = r.json()
    assert s["original"] == {"filename": "S-1 cages.pdf", "size_bytes": len(ORIGINAL),
                             "sha256": hashlib.sha256(ORIGINAL).hexdigest()}
    [cp] = s["copies"]
    assert set(cp) == {"copy", "label", "forked_from_copy", "forked_from_version", "created_at",
                       "versions"}
    assert [set(v) for v in cp["versions"]] == [{"version", "base_version", "sha256", "size_bytes",
                                                 "saved_by_label", "saved_at"}] * 2
    assert [v["saved_by_label"] for v in cp["versions"]] == ["Editor", "Owner"]
    assert [v["version"] for v in cp["versions"]] == [1, 2]
    assert "user_b" not in r.text and "admin_d" not in r.text


def test_file_refuses_a_version_without_a_copy(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        assert _file(c, oid, "?copy=1").status_code == 404          # nothing saved yet
        assert _save(c, oid, 1, 0, marked_pdf()).status_code == 200
        assert _file(c, oid, "?version=1").status_code == 400       # never falls back to the original
        assert _file(c, oid, "?copy=1&version=2").status_code == 404
        assert _file(c, oid, "?copy=2").status_code == 404
        assert c.get(f"{ORDERS}/fd_nope/attachments/0/marked-copies",
                     headers=bearer("user_b")).status_code == 404
        assert _file(c, oid).content == ORIGINAL


def test_out_of_range_numbers_are_4xx_not_500(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        assert _save(c, oid, 1, 0, marked_pdf()).status_code == 200
        base = _copies(oid)
        gets = [_copies(oid, HUGE), f"{_copies(oid, HUGE)}/file", _copies(oid, -1),
                f"{_copies(oid, 2**31)}/file", f"{base}/file?copy={HUGE}",
                f"{base}/file?copy=1&version={HUGE}", f"{base}/file?copy=-1"]
        for url in gets:
            r = c.get(url, headers=bearer("user_b"))
            assert r.status_code == 422, (url, r.status_code)
        posts = [f"{_copies(oid, HUGE)}/1/versions?base_version=0",
                 f"{base}/{HUGE}/versions?base_version=0",
                 f"{base}/1/versions?base_version={HUGE}",
                 f"{base}/1/versions?base_version=-1",
                 f"{base}/1/versions"]                              # a save must state its base
        for url in posts:
            r = c.post(url, headers=bearer("user_b"), content=marked_pdf("x"))
            assert r.status_code == 422, (url, r.status_code)
        [cp] = c.get(base, headers=bearer("user_b")).json()["copies"]
        assert [v["version"] for v in cp["versions"]] == [1]               # nothing more was stored


def test_refused_saves_answer_4xx_with_the_reason_and_store_nothing(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, **_env()) as c:
        oid = _intake(c)
        for copy, base, data, code, detail in [
                (1, 0, b"", 400, "The marked copy is not a PDF."),
                (1, 0, b"not a pdf", 400, "The marked copy is not a PDF."),
                (1, 0, b"%PDF-1.7 broken", 400, "The marked copy could not be opened as a PDF."),
                (1, 5, marked_pdf(), 400, "Unknown base version."),
                (7, 0, marked_pdf(), 404, "No such marked copy.")]:
            r = _save(c, oid, copy, base, data)
            assert (r.status_code, r.json()["detail"]) == (code, detail)
        r = c.post(f"{ORDERS}/fd_nope/attachments/0/marked-copies/1/versions?base_version=0",
                   headers=bearer("user_b"), content=marked_pdf())
        assert r.status_code == 404
        version = c.get(f"{ORDERS}/{oid}", headers=bearer("admin_d")).json()["version"]
        r = c.post(f"{ORDERS}/{oid}/reject", headers=bearer("admin_d"),
                   json={"expected_version": version, "reason": "synthetic"})
        assert r.status_code == 200, r.text
        r = _save(c, oid, 1, 0, marked_pdf())
        assert (r.status_code, r.json()["detail"]) == (409, "A rejected order cannot be marked up.")
        assert c.get(_copies(oid), headers=bearer("user_b")).json()["copies"] == []
    assert not list(tmp_path.glob("frontdesk_marked/*.pdf"))


@pytest.mark.parametrize("path,exempt", [
    ("/api/v1/admin/frontdesk/orders/fd_20300110_ab12/attachments/0/marked-copies/1/versions", True),
    ("/api/v1/admin/frontdesk/orders/fd.x-y_Z9/attachments/12/marked-copies/34/versions", True),
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies/1/versions/", False),
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies/1/versions\n", False),
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies/x/versions", False),
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies", False),
    ("/api/v1/admin/frontdesk/orders/fd_1/sources/file", False),
    ("/api/v1/admin/frontdesk/orders/fd 1/attachments/0/marked-copies/1/versions", False),
    ("/api/v1/admin/frontdesk/orders/" + "a" * 129 + "/attachments/0/marked-copies/1/versions", False),
    ("/x/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies/1/versions", False),
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/\u0661/marked-copies/1/versions", False),  # Arabic-Indic 1
    ("/api/v1/admin/frontdesk/orders/fd_1/attachments/0/marked-copies/\uff11/versions", False),  # fullwidth 1
])
def test_save_path_gets_the_upload_cap_only_when_on(monkeypatch, path, exempt):
    from src.pro_auth import BodySizeLimitMiddleware
    for name in ("CNSTRUCT_MAX_UPLOAD_MB", "CNSTRUCT_MAX_BODY_KB", "CNSTRUCT_FRONTDESK_MARKUP_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CNSTRUCT_FRONTDESK_ENABLED", raising=False)
    limit = BodySizeLimitMiddleware._limit
    assert limit(path) == 2048 * 1024
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "1")
    assert limit(path) == 2048 * 1024                     # Markup on, Front Desk off: no exemption
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_ENABLED", "1")
    assert limit(path) == (51 * MIB if exempt else 2048 * 1024)
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "")
    assert limit(path) == 2048 * 1024                     # Front Desk on, Markup off: no exemption
    monkeypatch.setenv("CNSTRUCT_FRONTDESK_MARKUP_ENABLED", "1")
    monkeypatch.setenv("CNSTRUCT_MAX_UPLOAD_MB", "60")
    assert limit(path) == (61 * MIB if exempt else 2048 * 1024)


def test_markup_on_without_front_desk_keeps_the_default_cap(monkeypatch, tmp_path):
    _markup(monkeypatch, on=True)
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="") as c:
        assert not [p for p in _route_paths(c) if "frontdesk" in p]
        r = c.post(f"{_copies('fd_x')}/1/versions?base_version=0",
                   headers={**bearer("admin_d"), "Content-Type": "application/pdf"},
                   content=b"%PDF-1.7\n" + b"0" * (3 * MIB))
        assert r.status_code == 413
