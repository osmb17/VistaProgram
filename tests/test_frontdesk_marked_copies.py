"""Front Desk marked copies: schema (synthetic data only)."""
import sqlite3

import pytest

from src.frontdesk.workflow import FrontDeskStore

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


def make_pre_markup_db(db):
    """A frontdesk.db as it was before marked copies: old fd_pro_links
    (no source columns, old unique index and freeze trigger) with one linked row."""
    with sqlite3.connect(db) as c:
        c.executescript(OLD_LINKS_DDL)
        c.execute("INSERT INTO fd_pro_links VALUES ('pl_old','o1',0,'abc','S-1.pdf','linked',"
                  "'job1','abc','u','2030-01-01T00:00:00+00:00','2030-01-01T00:00:01+00:00',NULL)")
    return db


def link(c, link_id, copy=None, version=None, status="pending"):
    c.execute("INSERT INTO fd_pro_links(link_id,order_id,attachment_idx,attachment_sha256,status,"
              "requested_by,requested_at,source_copy,source_version) VALUES (?,?,?,?,?,?,?,?,?)",
              (link_id, "o", 0, "h", status, "u", "t", copy, version))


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
        assert "fd_pro_links_active_src" in idx and "fd_pro_links_active" not in idx
        row = c.execute("SELECT link_id, status, source_copy, source_version FROM fd_pro_links").fetchall()
        assert row == [("pl_old", "linked", None, None)]


def test_old_and_fresh_databases_end_identical(tmp_path):
    old = make_pre_markup_db(tmp_path / "old.db")
    FrontDeskStore(old)
    FrontDeskStore(old)  # restarting is a no-op
    FrontDeskStore(tmp_path / "fresh.db")
    assert schema_state(old) == schema_state(tmp_path / "fresh.db")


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
