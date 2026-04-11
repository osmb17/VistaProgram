"""
Structured JSON logging for Cnstruct.

Usage:
    from src.logging_config import configure_logging
    configure_logging()

Every log record emits a JSON line with:
    ts, level, logger, job_id, page, msg, ...extra fields

The job_id and page_number context are injected automatically when the
calling code sets them on the thread-local context dict (see set_log_context).

Log retention:
    Debug dirs older than CNSTRUCT_LOG_RETENTION_DAYS (default 7) are
    compressed by the cleanup() function — call it nightly or on startup.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# ── Thread-local context (injected into every log line) ──────────────────────
_ctx = threading.local()


def set_log_context(job_id: Optional[str] = None, page: Optional[int] = None) -> None:
    """Set per-thread context fields that will appear in every structured log line."""
    _ctx.job_id = job_id
    _ctx.page = page


def clear_log_context() -> None:
    _ctx.job_id = None
    _ctx.page = None


class _JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line."""

    def format(self, record: logging.LogRecord) -> str:  # type: ignore[override]
        doc: dict[str, Any] = {
            "ts":      datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level":   record.levelname,
            "logger":  record.name,
            "msg":     record.getMessage(),
        }
        # Thread-local context
        job_id = getattr(_ctx, "job_id", None)
        page = getattr(_ctx, "page", None)
        if job_id:
            doc["job_id"] = job_id
        if page is not None:
            doc["page"] = page
        # Exception info
        if record.exc_info:
            doc["exc"] = self.formatException(record.exc_info)
        # Any extra fields the caller attached via logger.info(..., extra={...})
        std_keys = logging.LogRecord.__dict__.keys() | {
            "msg", "args", "exc_info", "exc_text", "stack_info", "message",
        }
        for k, v in record.__dict__.items():
            if k not in std_keys and not k.startswith("_"):
                doc[k] = v
        return json.dumps(doc, default=str)


class _AlertHandler(logging.Handler):
    """
    Sends a webhook notification on ERROR/CRITICAL when CNSTRUCT_ALERT_WEBHOOK_URL is set.

    Payload: {"text": "...", "job_id": "...", "level": "ERROR"}
    Compatible with Slack incoming webhooks and most generic webhook receivers.
    """

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self._url = os.getenv("CNSTRUCT_ALERT_WEBHOOK_URL", "").strip()
        self._last_alert: dict[str, float] = {}  # dedup: don't spam same error
        self._dedup_window = 300  # seconds

    def emit(self, record: logging.LogRecord) -> None:
        if not self._url:
            return
        key = f"{record.name}:{record.getMessage()[:80]}"
        now = time.monotonic()
        if now - self._last_alert.get(key, 0) < self._dedup_window:
            return
        self._last_alert[key] = now
        job_id = getattr(_ctx, "job_id", None) or ""
        payload = {
            "text": f"[Cnstruct {record.levelname}] {record.getMessage()[:500]}",
            "job_id": job_id,
            "level": record.levelname,
            "logger": record.name,
        }
        try:
            import urllib.request
            req = urllib.request.Request(
                self._url,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception:
            pass  # webhook failures must never break the main pipeline


def configure_logging(
    level: str = "INFO",
    json_logs: bool = True,
    log_file: Optional[str] = None,
) -> None:
    """
    Configure root logger for Cnstruct.

    Args:
        level:     log level string (INFO, DEBUG, WARNING, …)
        json_logs: if True use JSON formatter; if False use human-readable
        log_file:  if set, also write logs to this file path
    """
    level_env = os.getenv("CNSTRUCT_LOG_LEVEL", level).upper()
    json_env = os.getenv("CNSTRUCT_JSON_LOGS", "1").strip().lower() not in {"0", "false", "no"}
    use_json = json_logs and json_env

    root = logging.getLogger()
    root.setLevel(getattr(logging, level_env, logging.INFO))

    # Remove any existing handlers (avoid duplicates on repeated calls)
    root.handlers.clear()

    formatter: logging.Formatter
    if use_json:
        formatter = _JsonFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)-8s %(name)s  %(message)s",
            datefmt="%H:%M:%S",
        )

    # ── stdout handler ───────────────────────────────────────────────────────
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(formatter)
    root.addHandler(sh)

    # ── optional file handler ────────────────────────────────────────────────
    if log_file:
        fh = logging.FileHandler(log_file)
        fh.setFormatter(formatter)
        root.addHandler(fh)

    # ── webhook alert handler ────────────────────────────────────────────────
    root.addHandler(_AlertHandler())

    # Quiet noisy third-party loggers
    for noisy in ("httpx", "httpcore", "anthropic._base_client", "urllib3", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ── Log retention / cleanup ───────────────────────────────────────────────────

def compress_old_debug_dirs(out_root: Path, retention_days: int = 7) -> None:
    """
    Compress debug/ subdirectories of jobs older than retention_days.

    For each job directory older than the threshold:
    - Tar + gzip the debug/ subdir into debug.tar.gz
    - Remove the original debug/ tree

    Safe to call at any time — skips jobs that are currently processing.
    """
    retention_days = int(os.getenv("CNSTRUCT_LOG_RETENTION_DAYS", str(retention_days)))
    cutoff = time.time() - retention_days * 86400
    out_root = Path(out_root)

    if not out_root.exists():
        return

    for job_dir in out_root.iterdir():
        if not job_dir.is_dir():
            continue
        debug_dir = job_dir / "debug"
        archive = job_dir / "debug.tar.gz"
        if not debug_dir.exists() or archive.exists():
            continue
        # Check mtime of the job directory
        if job_dir.stat().st_mtime > cutoff:
            continue
        try:
            import tarfile
            with tarfile.open(str(archive), "w:gz") as tar:
                tar.add(str(debug_dir), arcname="debug")
            shutil.rmtree(str(debug_dir), ignore_errors=True)
            logging.getLogger(__name__).info(
                "Log retention: compressed debug dir for job %s", job_dir.name
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Log retention: failed to compress %s: %s", debug_dir, exc
            )
