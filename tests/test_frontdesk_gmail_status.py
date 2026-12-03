"""Gmail health for the Front Desk screen: a refused sign-in stops and says so,
Google trouble is retried, a silent poller shows as failing. Fake Gmail, no network."""
import json
import threading
import time

import pytest

from src.frontdesk import gmail_ingest as gi
from src.frontdesk.workflow import FrontDeskError, FrontDeskStore
from tests.test_frontdesk_gmail_ingest import BOX, FakeGmail, cfg, eml

ENV = {"CNSTRUCT_FRONTDESK_GMAIL_ENABLED": "1", "CNSTRUCT_FRONTDESK_GMAIL_ADDRESS": BOX,
       "CNSTRUCT_FRONTDESK_GMAIL_CLIENT_ID": "cid", "CNSTRUCT_FRONTDESK_GMAIL_CLIENT_SECRET": "csecret",
       "CNSTRUCT_FRONTDESK_GMAIL_REFRESH_TOKEN": "rtoken", "CNSTRUCT_FRONTDESK_GMAIL_SINCE": "2026-11-01"}


class TokenStatus(FakeGmail):
    """FakeGmail whose token refresh answers with a chosen status, in turn."""

    def __init__(self, statuses, **kw):
        super().__init__({"a1": eml(1)}, **kw)
        self.statuses = list(statuses)

    def __call__(self, method, url, headers, body):
        if url == gi.TOKEN_URL and self.statuses:
            code = self.statuses.pop(0)
            if code != 200:
                self.calls.append((method, url))
                return code, b""
        return super().__call__(method, url, headers, body)


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "frontdesk.db")


@pytest.fixture(autouse=True)
def fresh_health(monkeypatch):
    monkeypatch.setattr(gi, "FIRST_WAIT_S", 0.0)
    gi.HEALTH.reset()
    yield
    gi.HEALTH.reset()


def run_until(store, http, cond):
    stop = threading.Event()
    env = dict(ENV)
    t = gi.start(store, env=env, http=http, stop=stop)
    assert t is not None
    deadline = time.time() + 5
    while time.time() < deadline and not cond():
        time.sleep(0.02)
    stop.set()
    t.join(2)
    return gi.status()


# ── refresh errors ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", [400, 401])
def test_refused_sign_in_stops_and_says_reconnect(code):
    c = gi.GmailReadOnly(cfg(), TokenStatus([code]))
    with pytest.raises(gi.GmailRefused) as e:
        c.mailbox()
    assert e.value.args[1] == "sign_in_refused"


@pytest.mark.parametrize("code", [429, 500, 503])
def test_google_trouble_is_retried_not_fatal(code):
    c = gi.GmailReadOnly(cfg(), TokenStatus([code]))
    with pytest.raises(FrontDeskError):
        c.mailbox()
    assert c.mailbox() == BOX                                     # next try works


def test_poller_marks_stopped_on_refused_sign_in(store):
    s = run_until(store, TokenStatus([400]), lambda: gi.status()["state"] == "stopped")
    assert s["state"] == "stopped" and s["reason_code"] == "sign_in_refused"
    assert "Reconnect Gmail" in s["reason"] and s["last_ok_at"] is None


def test_poller_survives_a_google_outage(store, monkeypatch):
    monkeypatch.setattr(gi, "MIN_POLL_S", 0)
    monkeypatch.setattr(gi, "DEFAULT_POLL_S", 0)
    s = run_until(store, TokenStatus([503]), lambda: gi.status()["state"] == "running")
    assert s["state"] == "running" and s["failures"] == 0 and s["last_ok_at"]
    assert store.list()                                            # the email still arrived


def test_wider_scope_still_stops_for_good(store):
    s = run_until(store, FakeGmail({}, scope=gi.READONLY_SCOPE + " https://mail.google.com/"),
                  lambda: gi.status()["state"] == "stopped")
    assert s["reason_code"] == "wrong_scope"


# ── health states ────────────────────────────────────────────────────────────

def test_off_starting_running_failing():
    clk = Clock()
    h = gi.GmailHealth(clk)
    assert h.snapshot()["state"] == "off"
    h.started(120)
    assert h.snapshot()["state"] == "starting"
    h.polled({"status": "ok"})
    snap = h.snapshot()
    assert snap["state"] == "running" and snap["reason"] is None
    for _ in range(gi.FAILING_AFTER - 1):
        h.polled({"status": "failed"})
    assert h.snapshot()["state"] == "running"                     # one or two blips: no alarm
    h.polled({"status": "failed"})
    snap = h.snapshot()
    assert snap["state"] == "failing" and snap["reason_code"] == "google_error"
    h.polled({"status": "ok"})
    assert h.snapshot()["state"] == "running"


def test_wrong_mailbox_alarms_at_once():
    h = gi.GmailHealth(Clock())
    h.started(120)
    h.polled({"status": "refused_wrong_mailbox"})
    assert h.snapshot()["reason_code"] == "wrong_mailbox"


def test_a_silent_poller_shows_as_failing():
    clk = Clock()
    h = gi.GmailHealth(clk)
    h.started(120)
    h.polled({"status": "ok"})
    clk.t += 3 * 120 + 30
    assert h.snapshot()["state"] == "running"
    clk.t += 60
    snap = h.snapshot()
    assert snap["state"] == "failing" and snap["reason_code"] == "no_recent_check"


def test_half_setup_shows_not_configured(store):
    assert gi.start(store, env={"CNSTRUCT_FRONTDESK_GMAIL_ENABLED": "1"}) is None
    assert gi.status()["reason_code"] == "not_configured"


def test_status_holds_no_secrets_or_content(store):
    run_until(store, TokenStatus([]), lambda: gi.status()["state"] == "running")
    text = json.dumps(gi.status())
    for secret in ("rtoken", "csecret", "cid", BOX, "SYNTHETIC"):
        assert secret not in text


# ── route ────────────────────────────────────────────────────────────────────

def test_route_is_staff_only(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    url = "/api/v1/admin/frontdesk/gmail-status"
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_ADMIN_IDS="admin_d",
                        CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d") as c:
        assert c.get(url).status_code == 401
        assert c.get(url, headers=bearer("user_a")).status_code == 403
        r = c.get(url, headers=bearer("admin_d"))
        assert r.status_code == 200 and r.json()["state"] in ("off", "stopped")


# ── backlog after an outage ──────────────────────────────────────────────────

class PagedGmail(FakeGmail):
    """Lists in pages of 2 with nextPageToken, newest first."""

    def __call__(self, method, url, headers, body):
        if url.startswith(gi.API + "messages?"):
            import urllib.parse
            self.calls.append((method, url))
            q = urllib.parse.parse_qs(url.split("?")[1])
            ids = list(self.messages)[::-1]
            start = int(q.get("pageToken", ["0"])[0])
            out = {"messages": [{"id": i} for i in ids[start:start + 2]]}
            if start + 2 < len(ids):
                out["nextPageToken"] = str(start + 2)
            return 200, json.dumps(out).encode()
        return super().__call__(method, url, headers, body)


def test_a_backlog_past_one_page_is_all_read_oldest_first(store, monkeypatch):
    monkeypatch.setattr(gi, "MAX_PER_POLL", 3)
    msgs = {f"m{i}": eml(i) for i in range(1, 8)}               # 7 messages, pages of 2
    client = gi.GmailReadOnly(cfg(), PagedGmail(msgs))
    assert client.list_ids() == [f"m{i}" for i in range(7, 0, -1)]
    r1 = gi.poll_once(store, client)
    assert (r1["new_drafts"], r1["waiting"]) == (3, 4)
    r2 = gi.poll_once(store, client)
    r3 = gi.poll_once(store, client)
    assert r2["new_drafts"] == 3 and r3["new_drafts"] == 1 and "waiting" not in r3
    assert len(store.list()) == 7                                  # nothing lost, nothing doubled


def test_listing_stops_at_the_cap(monkeypatch):
    monkeypatch.setattr(gi, "MAX_LISTED", 5)
    client = gi.GmailReadOnly(cfg(), PagedGmail({f"m{i}": eml(i) for i in range(1, 12)}))
    assert len(client.list_ids()) == 5
