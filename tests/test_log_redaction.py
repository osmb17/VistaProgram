"""Signed-link signatures and key-like query values never reach a log.

The audit log never contains a query string by construction, but uvicorn's
access log prints the full request target, so a signed read link would be
written down verbatim. `install_log_redaction` filters every logger that
prints request targets, and the root handlers as well, because a filter on a
logger does not see records that propagated up from a child.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("fastapi", reason="API deps not installed")

from src import pro_auth  # noqa: E402

SIG = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"


@pytest.mark.parametrize("raw,must_go", [
    (f"GET /api/v1/jobs/CN_x/pages/1?exp=1793496024&u=user_a&a=0&sig={SIG} HTTP/1.1", SIG),
    (f"/api/v1/jobs?api_key={SIG}", SIG),
    (f"/x?token={SIG}&next=/home", SIG),
    (f"/x?SIG={SIG}", SIG),
    (f"/x?signature={SIG}", SIG),
    (f"/x?secret={SIG}", SIG),
    (f"/x?password={SIG}", SIG),
])
def test_sensitive_query_values_are_redacted(raw, must_go):
    out = pro_auth.redact_query_secrets(raw)
    assert must_go not in out
    assert "<redacted>" in out


def test_harmless_parts_survive():
    out = pro_auth.redact_query_secrets(
        f"GET /api/v1/jobs/CN_abc/pages/3?exp=1793496024&u=user_a&a=0&sig={SIG} HTTP/1.1")
    for keep in ("/api/v1/jobs/CN_abc/pages/3", "exp=1793496024", "u=user_a", "a=0", "HTTP/1.1"):
        assert keep in out
    assert SIG not in out


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@pytest.fixture()
def capture():
    handler = _Capture()
    root = logging.getLogger()
    disabled_at = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    root.addHandler(handler)
    level = root.level
    root.setLevel(logging.DEBUG)
    pro_auth.install_log_redaction()
    try:
        yield handler.lines
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
        logging.disable(disabled_at)


def test_the_uvicorn_access_logger_is_filtered(capture):
    """uvicorn logs the target as a %s arg, not in the message template."""
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET",
        f"/api/v1/jobs/CN_x/pages/1?exp=1&u=user_a&a=0&sig={SIG}", "1.1", 200)
    written = "\n".join(capture)
    assert SIG not in written
    assert "sig=<redacted>" in written
    assert "/api/v1/jobs/CN_x/pages/1" in written   # still useful for an audit


def test_a_propagated_record_is_filtered_at_the_handler(capture):
    logging.getLogger("some.library.deep").warning("fetch failed for /x?api_key=%s", SIG)
    assert SIG not in "\n".join(capture)


def test_installing_twice_does_not_duplicate_the_filter():
    before = len(logging.getLogger("uvicorn.access").filters)
    pro_auth.install_log_redaction()
    pro_auth.install_log_redaction()
    after = len(logging.getLogger("uvicorn.access").filters)
    assert after == before or after == before + 1
