"""Read-only Gmail ingestion: synthetic messages and a fake Gmail, no network."""
import base64
import json
import sqlite3
import urllib.parse
from email.message import EmailMessage

import pytest

from src.frontdesk import backup as fb
from src.frontdesk import gmail_ingest as gi
from src.frontdesk.workflow import ROLE_APPROVER, Actor, Forbidden, FrontDeskStore

BOX = "test-inbox@example.invalid"


def eml(i, *, msg_id=None, attach=True):
    """Deterministic synthetic email (fixed MIME boundary)."""
    m = EmailMessage()
    m["From"] = "buyer@example.invalid"
    m["Subject"] = f"SYNTHETIC PO {i}"
    m["Message-ID"] = msg_id or f"<synthetic-{i}@example.invalid>"
    m.set_content(f"Customer: SYNTH\nPO: S-{i}\n10 pcs #4 Gr60 10'-0\" straight\n")
    if attach:
        m.add_attachment(b"synthetic pdf bytes %d" % i, maintype="application",
                         subtype="pdf", filename="order.pdf")
    if m.is_multipart():
        m.set_boundary(f"synthetic-boundary-{i}")
    return bytes(m)


class FakeGmail:
    """Records every request; serves a fixed inbox."""

    def __init__(self, messages, *, scope=gi.READONLY_SCOPE, address=BOX):
        self.messages = dict(messages)          # gmail id -> raw bytes (newest last)
        self.scope, self.address = scope, address
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if url == gi.TOKEN_URL:
            assert method == "POST"
            return 200, json.dumps({"access_token": "t", "scope": self.scope}).encode()
        assert method == "GET" and url.startswith(gi.API)
        path = url[len(gi.API):].split("?")[0]
        if path == "profile":
            return 200, json.dumps({"emailAddress": self.address}).encode()
        if path == "messages":
            ids = list(self.messages)[::-1]     # Gmail lists newest first
            return 200, json.dumps({"messages": [{"id": i} for i in ids]}).encode()
        mid = path.split("/")[1]
        q = urllib.parse.parse_qs(url.split("?")[1])
        assert q["format"] == ["raw"]
        raw = base64.urlsafe_b64encode(self.messages[mid]).decode().rstrip("=")
        return 200, json.dumps({"id": mid, "raw": raw}).encode()


def cfg():
    return gi.GmailConfig(BOX, "cid", "csecret", "rtoken", "2026-11-01")


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


def test_new_messages_become_review_drafts_with_originals(store, tmp_path):
    fake = FakeGmail({"a1": eml(1), "a2": eml(2)})
    rep = gi.poll_once(store, gi.GmailReadOnly(cfg(), fake))
    assert rep == {"status": "ok", "listed": 2, "new_drafts": 2, "duplicates": 0,
                   "skipped": 0, "failed": 0}
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        statuses = [r[0] for r in c.execute("SELECT status FROM fd_orders")]
        raws = dict(c.execute("SELECT provider_id, raw FROM fd_inbound"))
        atts = c.execute("SELECT COUNT(*) FROM fd_attachments").fetchone()[0]
    assert statuses == ["needs_review", "needs_review"]
    assert raws["a1"] == eml(1) and raws["a2"] == eml(2)        # whole .eml kept byte-for-byte
    assert atts == 2


def test_read_only_no_write_calls_and_no_other_hosts(store):
    fake = FakeGmail({"a1": eml(1)})
    gi.poll_once(store, gi.GmailReadOnly(cfg(), fake))
    for method, url in fake.calls:
        assert (method, url) == ("POST", gi.TOKEN_URL) or (method == "GET" and url.startswith(gi.API))
    assert not any(k in url for _, url in fake.calls
                   for k in ("send", "trash", "delete", "modify", "batchModify", "drafts"))


@pytest.mark.parametrize("scope", [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://mail.google.com/",
    f"{gi.READONLY_SCOPE} https://www.googleapis.com/auth/gmail.send",
    ""])
def test_wider_or_missing_scope_is_refused_before_reading(store, scope):
    fake = FakeGmail({"a1": eml(1)}, scope=scope)
    with pytest.raises(gi.GmailRefused):
        gi.poll_once(store, gi.GmailReadOnly(cfg(), fake))
    assert [m for m, _ in fake.calls] == ["POST"]                # nothing read
    assert store.inbound_seen(BOX, "a1") is False


def test_wrong_mailbox_ingests_nothing(store):
    fake = FakeGmail({"a1": eml(1)}, address="someone-else@example.invalid")
    rep = gi.poll_once(store, gi.GmailReadOnly(cfg(), fake))
    assert rep["status"] == "refused_wrong_mailbox" and rep["new_drafts"] == 0
    assert not any("messages" in u for _, u in fake.calls)


def test_same_email_never_makes_two_drafts(store, tmp_path):
    client = gi.GmailReadOnly(cfg(), FakeGmail({"a1": eml(1)}))
    gi.poll_once(store, client)
    rep = gi.poll_once(store, client)                            # next poll / restart
    assert rep["new_drafts"] == 0 and rep["duplicates"] == 1
    # the same email under a second Gmail id (e.g. re-delivered) is still one order
    client2 = gi.GmailReadOnly(cfg(), FakeGmail({"a1": eml(1), "b9": eml(1)}))
    rep = gi.poll_once(store, client2)
    assert rep["new_drafts"] == 0 and rep["duplicates"] == 2
    # same Message-ID, different bytes: still one order
    client3 = gi.GmailReadOnly(cfg(), FakeGmail({"c3": eml(1, attach=False)}))
    assert gi.poll_once(store, client3)["new_drafts"] == 0
    with sqlite3.connect(tmp_path / "frontdesk.db") as c:
        assert c.execute("SELECT COUNT(*) FROM fd_orders").fetchone()[0] == 1


def test_duplicate_guard_holds_inside_the_transaction(store):
    actor = gi.INGEST_ACTOR
    store.intake_email(actor, eml(5), inbound={"mailbox": BOX, "provider_id": "x1"})
    from src.frontdesk.workflow import Conflict
    with pytest.raises(Conflict):        # same Message-ID: the unique key refuses it
        store.intake_email(actor, eml(5), inbound={"mailbox": BOX, "provider_id": "x2"})
    with sqlite3.connect(store.db_path) as c:   # rolled back: no orphan draft
        assert c.execute("SELECT COUNT(*) FROM fd_orders").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM fd_inbound").fetchone()[0] == 1


def test_not_an_email_is_kept_and_not_retried(store):
    fake = FakeGmail({"z1": b"   "})
    client = gi.GmailReadOnly(cfg(), fake)
    assert gi.poll_once(store, client)["skipped"] == 1
    assert gi.poll_once(store, client)["duplicates"] == 1


def test_ingest_actor_cannot_approve():
    assert ROLE_APPROVER not in gi.INGEST_ACTOR.roles
    with pytest.raises(Forbidden):
        Actor("gmail-ingest", frozenset({ROLE_APPROVER}), is_human=False).require(ROLE_APPROVER, "x")


def test_originals_are_read_only_and_in_backups(store, tmp_path):
    gi.poll_once(store, gi.GmailReadOnly(cfg(), FakeGmail({"a1": eml(1)})))
    db = tmp_path / "frontdesk.db"
    with sqlite3.connect(db) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE fd_inbound SET raw=x'00'")
    b = fb.backup(db, tmp_path / "bk")
    s = fb.summary(b)
    assert s["inbound"] == 1 and s["inbound_bytes"] == len(eml(1)) and s["inbound_mismatched"] == 0
    assert fb.healthy(s)


def test_logs_hold_counts_only(store, caplog):
    caplog.set_level("INFO")
    gi._log(gi.poll_once(store, gi.GmailReadOnly(cfg(), FakeGmail({"a1": eml(1)}))))
    text = caplog.text
    for secret in ("SYNTHETIC PO", "buyer@", "order.pdf", "S-1", BOX, "rtoken", "csecret"):
        assert secret not in text


def test_config_off_by_default_and_refuses_half_setup():
    assert gi.GmailConfig.from_env({}) is None
    with pytest.raises(gi.GmailRefused):
        gi.GmailConfig.from_env({"CNSTRUCT_FRONTDESK_GMAIL_ENABLED": "1",
                                 "CNSTRUCT_FRONTDESK_GMAIL_ADDRESS": BOX})
    full = {"CNSTRUCT_FRONTDESK_GMAIL_ENABLED": "1", "CNSTRUCT_FRONTDESK_GMAIL_ADDRESS": BOX.upper(),
            "CNSTRUCT_FRONTDESK_GMAIL_CLIENT_ID": "a", "CNSTRUCT_FRONTDESK_GMAIL_CLIENT_SECRET": "b",
            "CNSTRUCT_FRONTDESK_GMAIL_REFRESH_TOKEN": "c", "CNSTRUCT_FRONTDESK_GMAIL_SINCE": "2026-11-12"}
    c = gi.GmailConfig.from_env(full)
    assert c is not None and c.address == BOX and c.poll_s == gi.DEFAULT_POLL_S
    assert gi.start(None, env={}) is None                        # off: no thread


def test_only_known_google_urls():
    """gmail_ingest.py names no host or Gmail action beyond token + read API."""
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path("src/frontdesk/gmail_ingest.py").read_text())
    urls = {n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "://" in n.value}
    assert urls == {gi.TOKEN_URL, gi.API, gi.READONLY_SCOPE}
    strings = {n.value.lower() for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    for verb in ("send", "trash", "delete", "modify", "batchmodify", "import", "insert"):
        assert not any(s.startswith(verb) or f"/{verb}" in s for s in strings), verb
    methods = {n.args[0].value for n in ast.walk(tree)
               if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "_http"
               and n.args and isinstance(n.args[0], ast.Constant)}
    assert methods == {"GET", "POST"}
